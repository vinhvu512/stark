"""A stand-in for the model API and LiteLLM's key routes, driven by a list of model turns."""

import json
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TASK_KEY = "sk-stand-in-task-key-0123456789abcdef"
DONE_TURN: dict[str, Any] = {"text": "done"}


@dataclass
class ModelApiStandIn:
    url: str
    turns: list[dict[str, Any]]
    requests: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    next_turn: int = 0

    def find_paths(self) -> list[str]:
        return [request["path"] for request in self.requests]


def build_sse(events: list[tuple[str, dict[str, Any]]]) -> bytes:
    lines = [
        f"event: {name}\ndata: {json.dumps({'type': name, **fields})}\n\n"
        for name, fields in events
    ]
    return "".join(lines).encode()


def build_turn_events(turn: dict[str, Any], *, model: str, number: int) -> bytes:
    if "tool" in turn:
        block: dict[str, Any] = {
            "type": "tool_use",
            "id": f"toolu_{number:02d}",
            "name": turn["tool"],
            "input": {},
        }
        delta = {"type": "input_json_delta", "partial_json": json.dumps(turn["input"])}
        stop_reason = "tool_use"
    else:
        block = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": turn["text"]}
        stop_reason = "end_turn"
    usage = {"input_tokens": 100, "output_tokens": 10}
    message: dict[str, Any] = {
        "id": f"msg_{number}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "usage": usage,
    }
    return build_sse(
        [
            ("message_start", {"message": message}),
            ("content_block_start", {"index": 0, "content_block": block}),
            ("content_block_delta", {"index": 0, "delta": delta}),
            ("content_block_stop", {"index": 0}),
            ("message_delta", {"delta": {"stop_reason": stop_reason}, "usage": usage}),
            ("message_stop", {}),
        ]
    )


def build_handler(stand_in_holder: list[ModelApiStandIn]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self) -> None:
            self.send_reply(200, b"{}", "application/json")

        def do_POST(self) -> None:
            stand_in = stand_in_holder[0]
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            path = self.path.split("?")[0]
            stand_in.requests.append(
                {"path": path, "authorization": self.headers.get("Authorization"), "body": body}
            )
            if path == "/key/generate":
                self.send_reply(200, build_key_reply(body), "application/json")
            elif path == "/v1/messages" and body.get("tools"):
                self.send_reply(200, self.build_next_turn(stand_in, body), "text/event-stream")
            elif path == "/v1/messages":
                self.send_reply(
                    200,
                    build_turn_events(DONE_TURN, model=body["model"], number=0),
                    "text/event-stream",
                )
            else:
                self.send_reply(200, b'{"input_tokens": 5}', "application/json")

        def build_next_turn(self, stand_in: ModelApiStandIn, body: dict[str, Any]) -> bytes:
            turn = (
                stand_in.turns[stand_in.next_turn]
                if stand_in.next_turn < len(stand_in.turns)
                else DONE_TURN
            )
            stand_in.next_turn += 1
            return build_turn_events(turn, model=body["model"], number=stand_in.next_turn)

        def send_reply(self, status: int, payload: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            return None

    return Handler


def build_key_reply(body: dict[str, Any]) -> bytes:
    reply = {
        "key": TASK_KEY,
        "models": body["models"],
        "max_budget": body["max_budget"],
        "expires": "2099-01-01T00:00:00Z",
        "allowed_routes": body["allowed_routes"],
    }
    return json.dumps(reply).encode()


@contextmanager
def serve_model_api(turns: list[dict[str, Any]], *, port: int = 0) -> Generator[ModelApiStandIn]:
    holder: list[ModelApiStandIn] = []
    server = ThreadingHTTPServer(("127.0.0.1", port), build_handler(holder))
    holder.append(ModelApiStandIn(url=f"http://127.0.0.1:{server.server_address[1]}", turns=turns))
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield holder[0]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
