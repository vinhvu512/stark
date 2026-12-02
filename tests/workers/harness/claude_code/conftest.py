import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from .gateway_stand_in import StandInGateway, build_handler


def build_assistant_event(**edits: Any) -> dict[str, Any]:
    message = {
        "id": "message-1",
        "model": "claude-sonnet-5-5",
        "usage": {
            "input_tokens": 2,
            "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 10,
            "output_tokens": 5,
        },
    }
    return {"type": "assistant", "message": {**message, **edits}}


def build_final_event(**edits: Any) -> dict[str, Any]:
    event = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "structured_output": {"winner_id": "idea-01", "rationale": "Cheaper to refute."},
        "total_cost_usd": 0.01,
        "modelUsage": {
            "claude-sonnet-5-5": {
                "inputTokens": 2,
                "cacheCreationInputTokens": 1000,
                "cacheReadInputTokens": 200,
                "outputTokens": 50,
            }
        },
    }
    return {**event, **edits}


@pytest.fixture
def gateway() -> Iterator[StandInGateway]:
    holder: list[StandInGateway] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), build_handler(holder))
    holder.append(StandInGateway(url=f"http://127.0.0.1:{server.server_address[1]}"))
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield holder[0]
    server.shutdown()
    server.server_close()
    thread.join()
