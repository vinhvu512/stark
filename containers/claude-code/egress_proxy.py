"""Egress proxy: the only way out of a worker container to the internet.

Accepts HTTP CONNECT to allow-listed host:port pairs, resolves the name itself, refuses non-public
addresses, and requires the TLS ClientHello SNI to equal the CONNECT host. Standard library only.
"""

import argparse
import asyncio
import ipaddress
import json
import signal
import socket
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial

MAX_REQUEST_HEAD_BYTES = 8192
MAX_TLS_RECORD_BYTES = 16384
READ_TIMEOUT_SECONDS = 5.0
CONNECT_TIMEOUT_SECONDS = 10.0
RESOLVE_TIMEOUT_SECONDS = 10.0
CHUNK_BYTES = 65536
DISCARD_TIMEOUT_SECONDS = 0.2
BIND_ADDRESS = "0.0.0.0"

TLS_HANDSHAKE_RECORD = 0x16
CLIENT_HELLO_MESSAGE = 0x01
SERVER_NAME_EXTENSION = 0x0000
HOST_NAME_TYPE = 0x00

ESTABLISHED_RESPONSE = b"HTTP/1.1 200 Connection established\r\n\r\n"
STATUS_REASONS = {
    400: "Bad Request",
    403: "Forbidden",
    405: "Method Not Allowed",
    502: "Bad Gateway",
    503: "Service Unavailable",
}


@dataclass(frozen=True)
class Target:
    host: str
    port: int


@dataclass(frozen=True)
class RelaySpec:
    listen_port: int
    target: Target


@dataclass(frozen=True)
class Settings:
    listen_port: int
    allowed_targets: frozenset[Target]
    relays: tuple[RelaySpec, ...]
    deadline_seconds: float | None
    max_connections: int
    max_bytes: int


@dataclass(frozen=True)
class Channel:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter


@dataclass
class Flow:
    bytes_moved: int = 0


@dataclass
class ByteBudget:
    remaining: int
    was_exceeded: bool = False

    def spend(self, size: int) -> bool:
        if size > self.remaining:
            self.remaining = 0
            self.was_exceeded = True
            return False
        self.remaining -= size
        return True


UNKNOWN_TARGET = Target("", 0)


class RequestError(Exception):
    def __init__(self, status: int, reason: str, *, target: Target = UNKNOWN_TARGET) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.target = target


@dataclass
class Cursor:
    payload: bytes
    offset: int = field(default=0, init=False)

    def has_remaining(self) -> bool:
        return self.offset < len(self.payload)

    def get_bytes(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.payload):
            raise ValueError("truncated TLS data")
        chunk = self.payload[self.offset : end]
        self.offset = end
        return chunk

    def get_int(self, size: int) -> int:
        return int.from_bytes(self.get_bytes(size), "big")


def publish_event(event: str, **fields: object) -> None:
    line = {"event": event, "time": datetime.now(UTC).isoformat(), **fields}
    sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()


def to_status_response(status: int) -> bytes:
    status_line = f"HTTP/1.1 {status} {STATUS_REASONS[status]}"
    return f"{status_line}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode("ascii")


def to_target(text: str) -> Target:
    """Convert `host:port` or `[ipv6]:port` into a Target with a lower-case host."""
    host, separator, port_text = text.rpartition(":")
    if not separator or not port_text.isascii() or not port_text.isdigit():
        raise RequestError(400, "target is not host:port")
    port = int(port_text)
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not 1 <= port <= 65535:
        raise RequestError(400, "target port out of range")
    is_valid_host = 0 < len(host) <= 253 and all(
        c.isascii() and (c.isalnum() or c in ".-_:") for c in host
    )
    if not is_valid_host:
        raise RequestError(400, "target host is malformed")
    return Target(host.lower(), port)


def to_connect_target(head: bytes) -> Target:
    """Convert a complete request head into the CONNECT target, or raise RequestError."""
    head_text, _, trailing = head.partition(b"\r\n\r\n")
    if trailing:
        raise RequestError(400, "bytes after request head")
    try:
        request_line = head_text.split(b"\r\n", 1)[0].decode("ascii")
    except UnicodeDecodeError:
        raise RequestError(400, "request line is not ASCII") from None
    if request_line.split(" ", 1)[0] != "CONNECT":
        raise RequestError(405, "only CONNECT is supported")
    parts = request_line.split(" ")
    if len(parts) != 3 or parts[2] != "HTTP/1.1":
        raise RequestError(400, "malformed request line")
    return to_target(parts[1])


def is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_public_address(str(ip.ipv4_mapped))
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def find_host_name(extension_body: Cursor) -> str | None:
    entries = Cursor(extension_body.get_bytes(extension_body.get_int(2)))
    while entries.has_remaining():
        name_type = entries.get_int(1)
        name_bytes = entries.get_bytes(entries.get_int(2))
        if name_type == HOST_NAME_TYPE:
            return name_bytes.decode("ascii")
    return None


def find_server_name(extensions: Cursor) -> str | None:
    while extensions.has_remaining():
        extension_type = extensions.get_int(2)
        extension_body = Cursor(extensions.get_bytes(extensions.get_int(2)))
        if extension_type == SERVER_NAME_EXTENSION:
            return find_host_name(extension_body)
    return None


def to_hello_extensions(record: bytes) -> Cursor:
    """Walk a TLS record down to the ClientHello extensions; raises ValueError when malformed."""
    record_cursor = Cursor(record)
    if record_cursor.get_int(1) != TLS_HANDSHAKE_RECORD:
        raise ValueError("not a TLS handshake record")
    record_cursor.get_bytes(2)
    handshake = Cursor(record_cursor.get_bytes(record_cursor.get_int(2)))
    if handshake.get_int(1) != CLIENT_HELLO_MESSAGE:
        raise ValueError("not a ClientHello")
    hello = Cursor(handshake.get_bytes(handshake.get_int(3)))
    hello.get_bytes(2 + 32)
    for length_size in (1, 2, 1):
        hello.get_bytes(hello.get_int(length_size))
    return Cursor(hello.get_bytes(hello.get_int(2)))


def find_sni(record: bytes) -> str | None:
    """Return the ClientHello server_name, or None when absent or the bytes are malformed."""
    try:
        return find_server_name(to_hello_extensions(record))
    except ValueError:
        return None


def assert_sni_matches(record: bytes, target: Target) -> None:
    sni = find_sni(record)
    if sni is None:
        raise RequestError(400, "no SNI in first TLS record", target=target)
    if sni.lower() != target.host:
        raise RequestError(403, "SNI does not match CONNECT host", target=target)


async def read_request_head(
    reader: asyncio.StreamReader, *, timeout: float = READ_TIMEOUT_SECONDS
) -> bytes:
    try:
        return await asyncio.wait_for(read_until_blank_line(reader), timeout)
    except TimeoutError:
        raise RequestError(400, "request head not completed in time") from None


async def read_until_blank_line(reader: asyncio.StreamReader) -> bytes:
    buffered = b""
    while True:
        end = buffered.find(b"\r\n\r\n")
        if end != -1 and end + 4 <= MAX_REQUEST_HEAD_BYTES:
            return buffered
        if len(buffered) >= MAX_REQUEST_HEAD_BYTES:
            raise RequestError(400, "request head too large")
        chunk = await reader.read(CHUNK_BYTES)
        if not chunk:
            raise RequestError(400, "connection closed before request head ended")
        buffered += chunk


async def read_tls_record(reader: asyncio.StreamReader) -> bytes:
    header = await reader.readexactly(5)
    if header[0] != TLS_HANDSHAKE_RECORD or header[1] != 3:
        raise RequestError(400, "first bytes are not a TLS handshake")
    length = int.from_bytes(header[3:5], "big")
    if not 0 < length <= MAX_TLS_RECORD_BYTES:
        raise RequestError(400, "TLS record length out of range")
    return header + await reader.readexactly(length)


async def read_client_hello(
    reader: asyncio.StreamReader, *, timeout: float = READ_TIMEOUT_SECONDS
) -> bytes:
    try:
        return await asyncio.wait_for(read_tls_record(reader), timeout)
    except (asyncio.IncompleteReadError, OSError):
        raise RequestError(400, "client hello not received") from None


async def resolve_public_addresses(target: Target) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM),
            RESOLVE_TIMEOUT_SECONDS,
        )
    except (OSError, TimeoutError):
        raise RequestError(502, "name resolution failed", target=target) from None
    addresses = [str(info[4][0]) for info in infos]
    if not addresses:
        raise RequestError(502, "name resolved to no address", target=target)
    for address in addresses:
        if not is_public_address(address):
            raise RequestError(403, f"resolves to non-public address {address}", target=target)
    return addresses


async def open_channel(host: str, port: int) -> Channel:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port), CONNECT_TIMEOUT_SECONDS
    )
    return Channel(reader, writer)


async def open_first_reachable(addresses: list[str], target: Target) -> Channel:
    for address in addresses:
        try:
            return await open_channel(address, target.port)
        except OSError:
            continue
    raise RequestError(502, "upstream connect failed", target=target)


async def close_writer(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with suppress(OSError):
        await writer.wait_closed()


async def pump(source: Channel, sink: Channel, flow: Flow, budget: ByteBudget) -> None:
    while True:
        chunk = await source.reader.read(CHUNK_BYTES)
        if not chunk or not budget.spend(len(chunk)):
            return
        sink.writer.write(chunk)
        await sink.writer.drain()
        flow.bytes_moved += len(chunk)


async def relay_channels(
    client: Channel, upstream: Channel, *, max_bytes: int, prefix_bytes: int = 0
) -> tuple[int, int, bool]:
    """Copy both ways until a side ends or the byte cap is hit; return (up, down, was_capped)."""
    bytes_up, bytes_down = Flow(prefix_bytes), Flow()
    budget = ByteBudget(max_bytes - prefix_bytes)
    tasks = [
        asyncio.create_task(pump(client, upstream, bytes_up, budget)),
        asyncio.create_task(pump(upstream, client, bytes_down, budget)),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return bytes_up.bytes_moved, bytes_down.bytes_moved, budget.was_exceeded


async def post_refusal(client: Channel, error: RequestError) -> None:
    publish_event(
        "connect",
        host=error.target.host,
        port=error.target.port,
        allowed=False,
        reason=error.reason,
    )
    client.writer.write(to_status_response(error.status))
    with suppress(OSError):
        await client.writer.drain()
    # Closing with unread request bytes would reset the connection and drop the status line.
    with suppress(OSError, TimeoutError):
        await asyncio.wait_for(client.reader.read(CHUNK_BYTES), DISCARD_TIMEOUT_SECONDS)


class EgressProxy:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.active_connections = 0

    @contextmanager
    def hold_connection_slot(self) -> Generator[None]:
        if self.active_connections >= self.settings.max_connections:
            raise RequestError(503, "too many connections")
        self.active_connections += 1
        try:
            yield
        finally:
            self.active_connections -= 1

    def assert_allowed(self, target: Target) -> None:
        if target not in self.settings.allowed_targets:
            raise RequestError(403, "target not in allow list", target=target)

    async def handle_proxy_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            with self.hold_connection_slot():
                await self.serve_tunnel(Channel(reader, writer))
        except RequestError as error:
            await post_refusal(Channel(reader, writer), error)
        except OSError:
            pass
        finally:
            await close_writer(writer)

    async def serve_tunnel(self, client: Channel) -> None:
        target = to_connect_target(await read_request_head(client.reader))
        self.assert_allowed(target)
        addresses = await resolve_public_addresses(target)
        upstream = await open_first_reachable(addresses, target)
        try:
            await self.forward_tunnel(client, upstream, target)
        finally:
            await close_writer(upstream.writer)

    async def forward_tunnel(self, client: Channel, upstream: Channel, target: Target) -> None:
        try:
            client.writer.write(ESTABLISHED_RESPONSE)
            await client.writer.drain()
            first_record = await read_client_hello(client.reader)
            assert_sni_matches(first_record, target)
        except RequestError as error:
            publish_event(
                "connect", host=target.host, port=target.port, allowed=False, reason=error.reason
            )
            return
        publish_event("connect", host=target.host, port=target.port, allowed=True, reason="allowed")
        upstream.writer.write(first_record)
        bytes_up, bytes_down, was_capped = await relay_channels(
            client, upstream, max_bytes=self.settings.max_bytes, prefix_bytes=len(first_record)
        )
        publish_event(
            "closed",
            host=target.host,
            port=target.port,
            bytes_up=bytes_up,
            bytes_down=bytes_down,
            byte_cap=was_capped,
        )

    async def handle_relay_client(
        self, relay: RelaySpec, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            with self.hold_connection_slot():
                await self.forward_relay(relay, Channel(reader, writer))
        except RequestError as error:
            publish_event(
                "relay",
                host=relay.target.host,
                port=relay.target.port,
                listen_port=relay.listen_port,
                allowed=False,
                reason=error.reason,
            )
        except OSError:
            pass
        finally:
            await close_writer(writer)

    async def forward_relay(self, relay: RelaySpec, client: Channel) -> None:
        try:
            upstream = await open_channel(relay.target.host, relay.target.port)
        except OSError:
            raise RequestError(502, "relay target unreachable") from None
        try:
            bytes_up, bytes_down, was_capped = await relay_channels(
                client, upstream, max_bytes=self.settings.max_bytes
            )
        finally:
            await close_writer(upstream.writer)
        publish_event(
            "relay",
            host=relay.target.host,
            port=relay.target.port,
            listen_port=relay.listen_port,
            allowed=True,
            reason="relay",
            bytes_up=bytes_up,
            bytes_down=bytes_down,
            byte_cap=was_capped,
        )


def to_port(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) > 65535:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port")
    return int(text)


def to_positive_int(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive integer")
    return int(text)


def to_positive_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not seconds > 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not positive")
    return seconds


def to_allowed_target(text: str) -> Target:
    try:
        return to_target(text)
    except RequestError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: {error.reason}") from None


def to_relay_spec(text: str) -> RelaySpec:
    listen_text, separator, target_text = text.partition("=")
    if not separator:
        raise argparse.ArgumentTypeError(f"{text!r} is not LISTEN_PORT=HOST:PORT")
    return RelaySpec(to_port(listen_text), to_allowed_target(target_text))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Allow-list CONNECT proxy for worker containers.")
    parser.add_argument("--listen-port", type=to_port, default=3128)
    parser.add_argument(
        "--allow", action="append", type=to_allowed_target, default=[], metavar="HOST:PORT"
    )
    parser.add_argument(
        "--relay", action="append", type=to_relay_spec, default=[], metavar="LISTEN_PORT=HOST:PORT"
    )
    parser.add_argument("--deadline-seconds", type=to_positive_seconds, default=None)
    parser.add_argument("--max-connections", type=to_positive_int, default=32)
    # Each turn resends the whole context on one kept-alive connection; long sessions need room.
    parser.add_argument("--max-bytes", type=to_positive_int, default=8 * 1024**3)
    return parser


def read_settings(argv: Sequence[str] | None) -> Settings:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if not arguments.allow and not arguments.relay:
        parser.error("at least one --allow or --relay is required")
    return Settings(
        listen_port=arguments.listen_port,
        allowed_targets=frozenset(arguments.allow),
        relays=tuple(arguments.relay),
        deadline_seconds=arguments.deadline_seconds,
        max_connections=arguments.max_connections,
        max_bytes=arguments.max_bytes,
    )


async def start_servers(proxy: EgressProxy) -> list[asyncio.Server]:
    servers = [
        await asyncio.start_server(
            proxy.handle_proxy_client, BIND_ADDRESS, proxy.settings.listen_port
        )
    ]
    for relay in proxy.settings.relays:
        handler = partial(proxy.handle_relay_client, relay)
        servers.append(await asyncio.start_server(handler, BIND_ADDRESS, relay.listen_port))
    return servers


async def serve(settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for stop_signal in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(stop_signal, stop.set)
    servers = await start_servers(EgressProxy(settings))
    publish_event("ready", port=int(servers[0].sockets[0].getsockname()[1]))
    try:
        await asyncio.wait_for(stop.wait(), settings.deadline_seconds)
    except TimeoutError:
        publish_event("deadline")
    finally:
        for server in servers:
            server.close()


def main(argv: Sequence[str] | None = None) -> int:
    asyncio.run(serve(read_settings(argv)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
