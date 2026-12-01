from typing import Any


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
