import json
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from typing import Any

ADMIN_KEY = "admin-key-for-tests-0123456789"
TASK_KEY = "sk-task-key-for-tests-0123456789"


@dataclass
class Received:
    path: str
    authorization: str | None
    body: dict[str, Any]


@dataclass
class StandInGateway:
    url: str
    received: list[Received] = field(default_factory=list[Received])
    status: int = 200
    reply_edits: dict[str, Any] = field(default_factory=dict[str, Any])
    raw_reply: bytes | None = None
    redirect_hits: int = 0

    def paths(self) -> list[str]:
        return [request.path for request in self.received]


def build_handler(gateway_holder: list[StandInGateway]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            gateway = gateway_holder[0]
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            if self.path == "/redirected":
                gateway.redirect_hits += 1
            else:
                gateway.received.append(
                    Received(self.path, self.headers.get("Authorization"), body)
                )
            if self.path == "/key/generate" and gateway.status == 307:
                self.send_response(307)
                self.send_header("Location", "/redirected")
                self.end_headers()
                return
            self.send_response(gateway.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(self.build_reply(gateway, body))

        def build_reply(self, gateway: StandInGateway, body: dict[str, Any]) -> bytes:
            if gateway.raw_reply is not None:
                return gateway.raw_reply
            if self.path != "/key/generate":
                return b"{}"
            reply = {
                "key": TASK_KEY,
                "models": body["models"],
                "max_budget": body["max_budget"],
                "expires": "2099-01-01T00:00:00Z",
                "allowed_routes": body["allowed_routes"],
            }
            reply.update(gateway.reply_edits)
            return json.dumps({k: v for k, v in reply.items() if v is not None}).encode()

        def log_message(self, format: str, *args: Any) -> None:
            return None

    return Handler
