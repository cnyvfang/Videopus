"""Validate web settings before starting a model process."""
from __future__ import annotations

from urllib.parse import urlsplit

from ..config import normalize_config, videopus_general_config

RESOLUTION_KEYS = {
    f"{mode}_grid_max_{side}_side"
    for mode in ("overview", "skim", "focus") for side in ("long", "short")
}
VISION_DETAIL_KEYS = {f"{mode}_vision_detail" for mode in ("overview", "skim", "focus")}

# The browser exposes a subset of canonical CLI keys; it cannot inject
# runtime paths, prompts or arbitrary configuration files.
WEB_KEYS = {
    "api_client_type", "api_mode", "api_base_url", "api_key", "api_version",
    "agent_model_name", "agent_reasoning_effort", "prompt_mode",
    "responses_reasoning_summary",
    "agent_max_output_tokens", "api_request_timeout_seconds", "api_max_retries",
    "main_agent_max_steps", "main_agent_max_tool_calls", "inspect_video_max_workers",
    "inspect_video_max_ranges", "overview_num_frames",
    "focus_num_frames", "skim_num_frames", "video_reader_backend",
    "api_extra_body",
    "main_agent_api_extra_body", "sub_agent_api_extra_body",
    "vllm_final_answer_format_constraint_enabled", "vllm_responses_replay_output_items_enabled",
    "api_extra_headers",
    "responses_tool_strict_enabled",
    "responses_previous_response_id_enabled",
    "prompt_cache_key_enabled", "prompt_cache_retention",
} | RESOLUTION_KEYS | VISION_DETAIL_KEYS | {
    f"{agent}_{key}" for agent in ("main_agent", "sub_agent")
    for key in ("model_name", "api_base_url", "api_key", "api_version",
                "reasoning_effort", "max_output_tokens")
}

LIMITS = {
    "main_agent_max_steps": (1, 64), "main_agent_max_tool_calls": (1, 256),
    "inspect_video_max_ranges": (1, 64),
    "overview_num_frames": (1, 2048), "focus_num_frames": (2, 256),
    "skim_num_frames": (12, 512), "api_request_timeout_seconds": (1, 7200),
    "api_max_retries": (0, 20),
    **{key: (64, 8192) for key in RESOLUTION_KEYS},
}

def validate_settings(settings: object) -> dict:
    if not isinstance(settings, dict):
        raise ValueError("API settings must be a JSON object.")
    settings = normalize_config(settings)
    unknown = set(settings) - WEB_KEYS
    if unknown:
        raise ValueError("Unsupported settings: " + ", ".join(sorted(unknown)))
    for key, value in settings.items():
        if key.endswith("max_output_tokens") and value is not None:
            bounds = (1, 262144)
        else:
            bounds = LIMITS.get(key)
        if bounds:
            if type(value) is not int or not bounds[0] <= value <= bounds[1]:
                raise ValueError(f"{key} must be an integer between {bounds[0]} and {bounds[1]}.")
        elif key == "inspect_video_max_workers":
            if type(value) is not int or value < 1:
                raise ValueError(f"{key} must be a positive integer.")
        elif key.endswith("extra_body") or key == "api_extra_headers":
            if value is not None and not isinstance(value, dict):
                raise ValueError(f"{key} must be a JSON object.")
        elif isinstance(videopus_general_config.get(key), bool):
            if type(value) is not bool:
                raise ValueError(f"{key} must be a boolean.")
        elif value is not None and not isinstance(value, str):
            raise ValueError(f"{key} must be a string or null.")
        if key.endswith("api_base_url") and value:
            url = urlsplit(value)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError(f"{key} must be a valid HTTP(S) URL without credentials, query parameters, or fragments.")
        if key.endswith("reasoning_effort") and value not in (None, "none", "minimal", "low", "medium", "high", "xhigh"):
            raise ValueError(f"{key} has an invalid reasoning effort.")
        if key == "responses_reasoning_summary" and value not in (None, "auto", "concise", "detailed"):
            raise ValueError("responses_reasoning_summary must be auto, concise, detailed, or null.")
    for mode in ("overview", "skim", "focus"):
        long_key, short_key = f"{mode}_grid_max_long_side", f"{mode}_grid_max_short_side"
        if settings.get(short_key, videopus_general_config[short_key]) > settings.get(long_key, videopus_general_config[long_key]):
            raise ValueError(f"{short_key} cannot exceed {long_key}.")
    if settings.get("api_client_type") not in {"openai", "vllm", "azure_openai"}:
        raise ValueError("Select an API provider.")
    if settings.get("api_mode") not in {"responses", "chat_completions"}:
        raise ValueError("Select an API protocol.")
    if not str(settings.get("agent_model_name") or "").strip():
        raise ValueError("Enter a model name.")
    if not settings.get("api_base_url"):
        raise ValueError("Enter a Base URL.")
    if settings.get("video_reader_backend", videopus_general_config["video_reader_backend"]) not in {"pyav", "torchcodec", "decord"}:
        raise ValueError("Invalid video decoder.")
    return dict(settings)
