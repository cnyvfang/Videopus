from __future__ import annotations

from typing import Any, TypedDict


class UsageCounts(TypedDict):
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int
    total_tokens: int


def usage_counts(
    usage: dict[str, Any],
    api_mode: str | None = None,
) -> UsageCounts:
    """Normalize Responses and Chat Completions usage into one shape."""
    is_chat = api_mode == "chat_completions"
    input_details = (
        usage.get("input_tokens_details")
        or (usage.get("prompt_tokens_details") if is_chat else None)
        or {}
    )
    output_details = (
        usage.get("output_tokens_details")
        or (usage.get("completion_tokens_details") if is_chat else None)
        or {}
    )
    return {
        "input_tokens": int(
            usage.get("input_tokens")
            or (usage.get("prompt_tokens") if is_chat else 0)
            or 0
        ),
        "cached_input_tokens": int(
            (
                input_details.get("cached_tokens")
                if isinstance(input_details, dict)
                else 0
            )
            or 0
        ),
        "output_tokens": int(
            usage.get("output_tokens")
            or (usage.get("completion_tokens") if is_chat else 0)
            or 0
        ),
        "reasoning_output_tokens": int(
            (
                output_details.get("reasoning_tokens")
                if isinstance(output_details, dict)
                else 0
            )
            or 0
        ),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }
