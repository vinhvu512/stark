import asyncio
import json
import queue
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "containers" / "claude-code" / "egress_proxy.py"
WAIT_SECONDS = 5.0


def load_script() -> Any:  # loaded by path, so it has no static type
    spec = spec_from_file_location("egress_proxy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules["egress_proxy"] = module
    spec.loader.exec_module(module)
    return module


proxy_module: Any = load_script()


def build_client_hello(server_name: str | None) -> bytes:
    extensions = b""
    if server_name is not None:
        name = server_name.encode("ascii")
        entry = b"\x00" + len(name).to_bytes(2, "big") + name
        listing = len(entry).to_bytes(2, "big") + entry
        extensions += b"\x00\x00" + len(listing).to_bytes(2, "big") + listing
    extensions += b"\x00\x0a\x00\x04\x00\x02\x00\x1d"
    body = b"\x03\x03" + bytes(32) + b"\x00"
    body += b"\x00\x02\x13\x01" + b"\x01\x00"
    body += len(extensions).to_bytes(2, "big") + extensions
    handshake = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + len(handshake).to_bytes(2, "big") + handshake


class RunningProxy:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.raw_lines: list[str] = []
        self.events: list[dict[str, Any]] = []
        threading.Thread(target=self.collect_lines, daemon=True).start()
        self.port: int = self.wait_for_event("ready")["port"]

    def collect_lines(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def wait_for_event(self, name: str) -> dict[str, Any]:
        end = time.monotonic() + WAIT_SECONDS
        while True:
            try:
                line = self.lines.get(timeout=max(end - time.monotonic(), 0.01))
            except queue.Empty:
                raise AssertionError(f"no {name!r} event within {WAIT_SECONDS}s") from None
            if line is None:
                raise AssertionError(f"proxy exited before a {name!r} event")
            self.raw_lines.append(line)
            event: dict[str, Any] = json.loads(line)
            self.events.append(event)
            if event["event"] == name:
                return event


@pytest.fixture
def start_proxy() -> Iterator[Any]:
    started: list[RunningProxy] = []

    def start(*arguments: str) -> RunningProxy:
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(SCRIPT),
                "--listen-port",
                "0",
                "--deadline-seconds",
                "30",
                *arguments,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        running = RunningProxy(process)
        started.append(running)
        return running

    yield start
    for running in started:
        running.process.terminate()
        running.process.wait(timeout=WAIT_SECONDS)


def exchange(port: int, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_SECONDS) as client:
        client.sendall(payload)
        received = b""
        while chunk := client.recv(4096):
            received += chunk
    return received


def pick_free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def echo_port() -> Iterator[int]:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def echo_once() -> None:
        connection, _ = server.accept()
        with connection:
            while chunk := connection.recv(4096):
                connection.sendall(chunk)

    threading.Thread(target=echo_once, daemon=True).start()
    yield int(server.getsockname()[1])
    server.close()


def test_ready_line_comes_first_with_listening_port(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    first = json.loads(proxy.raw_lines[0])
    assert first["event"] == "ready"
    assert first["port"] == proxy.port
    datetime.fromisoformat(first["time"])
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=WAIT_SECONDS):
        pass


def test_non_connect_method_is_refused_with_405(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    response = exchange(
        proxy.port, b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n"
    )
    assert response.startswith(b"HTTP/1.1 405")
    event = proxy.wait_for_event("connect")
    assert event["allowed"] is False
    assert event["reason"]


@pytest.mark.parametrize(
    "request_head",
    [
        b"CONNECT example.com HTTP/1.1\r\n\r\n",
        b"CONNECT example.com:443 HTTP/1.0\r\n\r\n",
        b"\xff\xfe\r\n\r\n",
    ],
)
def test_malformed_request_line_is_refused_with_400(start_proxy: Any, request_head: bytes) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    assert exchange(proxy.port, request_head).startswith(b"HTTP/1.1 400")
    assert proxy.wait_for_event("connect")["allowed"] is False


def test_overlong_request_head_is_refused_with_400(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    assert exchange(proxy.port, b"CONNECT " + b"a" * 9000).startswith(b"HTTP/1.1 400")
    assert "too large" in proxy.wait_for_event("connect")["reason"]


def test_host_outside_allow_list_is_refused_with_403(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    response = exchange(proxy.port, b"CONNECT evil.example.org:443 HTTP/1.1\r\n\r\n")
    assert response.startswith(b"HTTP/1.1 403")
    event = proxy.wait_for_event("connect")
    assert (event["host"], event["port"], event["allowed"]) == ("evil.example.org", 443, False)


def test_allowed_host_on_other_port_is_refused(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443")
    assert exchange(proxy.port, b"CONNECT example.com:8443 HTTP/1.1\r\n\r\n").startswith(
        b"HTTP/1.1 403"
    )


@pytest.mark.parametrize(
    ("allowed", "target"),
    [
        ("127.0.0.1:443", "127.0.0.1:443"),
        ("localhost:443", "LocalHost:443"),
        ("169.254.169.254:80", "169.254.169.254:80"),
        ("[::1]:443", "[::1]:443"),
    ],
)
def test_non_public_target_is_refused_even_when_allowed(
    start_proxy: Any, allowed: str, target: str
) -> None:
    proxy = start_proxy("--allow", allowed)
    response = exchange(proxy.port, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode("ascii"))
    assert response.startswith(b"HTTP/1.1 403")
    event = proxy.wait_for_event("connect")
    assert event["allowed"] is False
    assert "non-public" in event["reason"]


def test_unresolvable_host_is_refused_with_502(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.invalid:443")
    assert exchange(proxy.port, b"CONNECT example.invalid:443 HTTP/1.1\r\n\r\n").startswith(
        b"HTTP/1.1 502"
    )
    assert proxy.wait_for_event("connect")["allowed"] is False


def test_relay_reaches_private_target_and_reports_byte_counts(
    start_proxy: Any, echo_port: int
) -> None:
    relay_port = pick_free_port()
    proxy = start_proxy("--relay", f"{relay_port}=127.0.0.1:{echo_port}")
    with socket.create_connection(("127.0.0.1", relay_port), timeout=WAIT_SECONDS) as client:
        client.sendall(b"hello")
        assert client.recv(16) == b"hello"
    event = proxy.wait_for_event("relay")
    assert (event["allowed"], event["bytes_up"], event["bytes_down"]) == (True, 5, 5)
    assert event["byte_cap"] is False
    assert event["port"] == echo_port


def test_connection_over_the_byte_cap_is_cut_and_says_so(start_proxy: Any, echo_port: int) -> None:
    relay_port = pick_free_port()
    proxy = start_proxy("--relay", f"{relay_port}=127.0.0.1:{echo_port}", "--max-bytes", "8")
    with socket.create_connection(("127.0.0.1", relay_port), timeout=WAIT_SECONDS) as client:
        client.sendall(b"0123456789abcdef")
        client.settimeout(WAIT_SECONDS)
        while client.recv(64):
            pass
    assert proxy.wait_for_event("relay")["byte_cap"] is True


def test_logs_never_contain_payload_or_headers(start_proxy: Any, echo_port: int) -> None:
    relay_port = pick_free_port()
    proxy = start_proxy(
        "--allow", "example.com:443", "--relay", f"{relay_port}=127.0.0.1:{echo_port}"
    )
    exchange(
        proxy.port,
        b"CONNECT evil.example.org:443 HTTP/1.1\r\nProxy-Authorization: Basic c2VjcmV0\r\n\r\n",
    )
    proxy.wait_for_event("connect")
    with socket.create_connection(("127.0.0.1", relay_port), timeout=WAIT_SECONDS) as client:
        client.sendall(b"SECRET-PAYLOAD-123")
        client.recv(64)
    proxy.wait_for_event("relay")
    logged = "".join(proxy.raw_lines)
    assert "c2VjcmV0" not in logged
    assert "SECRET-PAYLOAD-123" not in logged


def test_connection_cap_refuses_extra_connection_with_503(start_proxy: Any) -> None:
    proxy = start_proxy("--allow", "example.com:443", "--max-connections", "1")
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=WAIT_SECONDS):
        response = exchange(proxy.port, b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
        assert response.startswith(b"HTTP/1.1 503")
        event = proxy.wait_for_event("connect")
        assert event["allowed"] is False
        assert "too many" in event["reason"]


def test_process_exits_zero_at_deadline() -> None:
    process = subprocess.Popen(
        [sys.executable, "-I", str(SCRIPT), "--listen-port", "0", "--allow", "a.example:443"]
        + ["--deadline-seconds", "0.5"],
        stdout=subprocess.PIPE,
        text=True,
    )
    output, _ = process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 0
    events = [json.loads(line) for line in output.splitlines()]
    assert [event["event"] for event in events] == ["ready", "deadline"]


@pytest.mark.parametrize(
    "arguments", [[], ["--allow", "not-a-target"], ["--relay", "80"], ["--allow", "a.example:0"]]
)
def test_invalid_command_line_is_rejected(arguments: list[str]) -> None:
    with pytest.raises(SystemExit):
        proxy_module.read_settings(arguments)


def test_relay_alone_satisfies_the_command_line() -> None:
    settings = proxy_module.read_settings(["--relay", "8080=host.docker.internal:8080"])
    assert settings.allowed_targets == frozenset()
    assert settings.relays[0].target == proxy_module.Target("host.docker.internal", 8080)


def test_sni_is_read_from_client_hello() -> None:
    assert proxy_module.find_sni(build_client_hello("API.Example.com")) == "API.Example.com"


def test_missing_sni_yields_none() -> None:
    assert proxy_module.find_sni(build_client_hello(None)) is None


def test_plain_http_has_no_sni() -> None:
    assert proxy_module.find_sni(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n") is None


def test_truncated_client_hello_never_raises_and_has_no_sni() -> None:
    hello = build_client_hello("example.com")
    assert all(proxy_module.find_sni(hello[:size]) is None for size in range(len(hello)))


def test_sni_check_accepts_case_insensitive_match() -> None:
    target = proxy_module.Target("example.com", 443)
    proxy_module.assert_sni_matches(build_client_hello("EXAMPLE.com"), target)


@pytest.mark.parametrize("server_name", ["other.example.com", None])
def test_sni_check_rejects_mismatch_and_missing_name(server_name: str | None) -> None:
    target = proxy_module.Target("example.com", 443)
    with pytest.raises(proxy_module.RequestError) as caught:
        proxy_module.assert_sni_matches(build_client_hello(server_name), target)
    assert caught.value.status in (400, 403)


def test_client_hello_reader_rejects_plain_http() -> None:
    async def read_plain_http() -> None:
        reader = asyncio.StreamReader()
        reader.feed_data(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n")
        await proxy_module.read_client_hello(reader)

    with pytest.raises(proxy_module.RequestError):
        asyncio.run(read_plain_http())


def test_client_hello_reader_returns_whole_record() -> None:
    hello = build_client_hello("example.com")

    async def read_hello() -> bytes:
        reader = asyncio.StreamReader()
        reader.feed_data(hello)
        return await proxy_module.read_client_hello(reader)

    assert asyncio.run(read_hello()) == hello


def test_request_head_that_never_ends_times_out() -> None:
    async def read_stalled_head() -> None:
        reader = asyncio.StreamReader()
        reader.feed_data(b"CONNECT example.com:443 HTTP/1.1\r\n")
        await proxy_module.read_request_head(reader, timeout=0.05)

    with pytest.raises(proxy_module.RequestError) as caught:
        asyncio.run(read_stalled_head())
    assert caught.value.status == 400


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("8.8.8.8", True),
        ("2001:4860:4860::8888", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("240.0.0.1", False),
        ("::1", False),
        ("::", False),
        ("fe80::1", False),
        ("fd00::1", False),
        ("ff02::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:10.0.0.1", False),
        ("::127.0.0.1", False),
        ("not-an-address", False),
    ],
)
def test_address_checker_accepts_only_public_addresses(address: str, expected: bool) -> None:
    assert proxy_module.is_public_address(address) is expected


def test_connect_request_head_is_converted_to_lower_case_target() -> None:
    head = b"CONNECT API.Example.com:443 HTTP/1.1\r\nHost: api.example.com:443\r\n\r\n"
    assert proxy_module.to_connect_target(head) == proxy_module.Target("api.example.com", 443)
    assert proxy_module.to_connect_target(b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n").host == "::1"


@pytest.mark.parametrize(
    ("head", "status"),
    [
        (b"GET / HTTP/1.1\r\n\r\n", 405),
        (b"POST http://a.example/ HTTP/1.1\r\n\r\n", 405),
        (b"CONNECT a.example HTTP/1.1\r\n\r\n", 400),
        (b"CONNECT a.example:0 HTTP/1.1\r\n\r\n", 400),
        (b"CONNECT a.example:70000 HTTP/1.1\r\n\r\n", 400),
        (b"CONNECT a.example:443 HTTP/1.0\r\n\r\n", 400),
        (b"CONNECT a.example:443\r\n\r\n", 400),
        (b"CONNECT a/b.example:443 HTTP/1.1\r\n\r\n", 400),
        (b"CONNECT a.example:443 HTTP/1.1\r\n\r\nextra", 400),
    ],
)
def test_bad_request_heads_raise_matching_status(head: bytes, status: int) -> None:
    with pytest.raises(proxy_module.RequestError) as caught:
        proxy_module.to_connect_target(head)
    assert caught.value.status == status
