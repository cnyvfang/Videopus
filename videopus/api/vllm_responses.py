"""Compatibility for vLLM's Responses endpoint; other providers are untouched."""
from __future__ import annotations

import copy

from ..config import resolve_agent_config_value
from ..content import to_plain_dict


def responses_extra_body(config: dict, role: str, *, final: bool = False) -> dict | None:
    if config.get("api_client_type") != "vllm":
        return None
    body = copy.deepcopy(resolve_agent_config_value(config, role, "api_extra_body") or {})
    # vLLM 0.26 Responses has no min_p sampling field. Zero is the neutral
    # value in the Qwen presets; reject actual filtering instead of ignoring it.
    if "min_p" in body:
        if body.pop("min_p") not in (None, 0, 0.0):
            raise ValueError("vLLM Responses does not support min_p. Set min_p to 0 or use Chat Completions.")
    invalid = set(body) & {"messages", "input", "instructions", "model", "store", "previous_response_id",
                           "previous_input_messages", "stream", "background", "tools", "tool_choice",
                           "functions", "function_call", "parallel_tool_calls", "max_tool_calls",
                           "max_tokens", "max_completion_tokens", "response_format", "n", "reasoning_effort"}
    if invalid:
        raise ValueError("Unsupported vLLM Responses extra parameters: " + ", ".join(sorted(invalid))
                         + ". Use the API/agent settings or Responses-compatible fields.")
    if final:
        from ..runtime.final_answer import build_structured_output_extra_body
        constraint = build_structured_output_extra_body(config)
        if constraint:
            body.update(constraint)
            # text.format and structured_outputs are mutually exclusive.
            if isinstance(body.get("text"), dict):
                body["text"].pop("format", None)
                if not body["text"]:
                    del body["text"]
    return body or None


def validate_response(response, *, store: bool | None = None) -> None:
    value = to_plain_dict(response) or {}
    status = value.get("status")
    if value.get("error") or status in {"failed", "cancelled", "incomplete", "queued", "in_progress"}:
        detail = value.get("error") or value.get("incomplete_details") or status
        raise RuntimeError(f"vLLM Responses did not complete ({status}): {detail}")
    if store and value.get("store") is False:
        raise RuntimeError("vLLM response storage is disabled. Start the server with "
                           "VLLM_ENABLE_RESPONSES_API_STORE=1, or disable "
                           "responses_previous_response_id_enabled in the client.")
