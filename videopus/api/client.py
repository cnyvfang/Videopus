from __future__ import annotations

import logging
import random
import time
from functools import wraps
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)

from .account_region import (
    DEFAULT_BLOCKED_ACCOUNT_REGIONS,
    BlockedAccountRegionError,
    parse_response_with_account_region_guard as _parse_response_with_account_region_guard,
)
from ..config import normalize_optional_config
from .vision import image_detail_for_provider

logger = logging.getLogger(__name__)


def api_timing_fields(config: dict, start_time: float, end_time: float) -> dict:
    baseline = config.get("_run_started_perf")
    if not isinstance(baseline, (int, float)):
        return {}
    return {
        "api_start_offset_seconds": round(float(start_time - baseline), 4),
        "api_end_offset_seconds": round(float(end_time - baseline), 4),
    }


def retry_with_exponential_backoff(
    func,
    initial_delay: float = 1,
    exponential_base: float = 2,
    jitter: bool = True,
):
    """Retry using the request's explicit budget, independent of its thread."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        effective_max_retries = max(0, int(kwargs.get("max_retries", 3)))
        # Initialize variables
        num_retries = 0
        delay = initial_delay

        # Loop until a successful response or max_retries is hit or an exception is raised
        while True:
            try:
                return func(*args, **kwargs)
            except Exception as e:
                message = str(e).lower()
                retryable = isinstance(
                    e,
                    (
                        RateLimitError,
                        APITimeoutError,
                        APIConnectionError,
                        InternalServerError,
                        BlockedAccountRegionError,
                    ),
                ) or getattr(e, "status_code", None) in {408, 409} or any(
                    marker in message
                    for marker in [
                        "rate limit",
                        "timed out",
                        "timeout",
                        "too many requests",
                        "forbidden for url",
                        "the maximum usage",
                        "server had an error",
                        "internal server error",
                    ]
                )
                if retryable:
                    # Increment retries
                    num_retries += 1

                    # Check if max retries has been reached
                    if num_retries > effective_max_retries:
                        logger.error("Max retries reached. Exiting.")
                        raise

                    if isinstance(e, BlockedAccountRegionError):
                        logger.warning(
                            "Retrying immediately after discarding %s.",
                            str(e),
                        )
                        continue

                    # Increment the delay
                    delay *= exponential_base * (1 + jitter * random.random())
                    logger.warning(
                        "Retrying in %.2f seconds for %s...",
                        delay,
                        str(e),
                    )
                    # Sleep for the delay
                    time.sleep(delay)
                else:
                    logger.exception(
                        "Non-retryable error in %s.",
                        getattr(func, "__name__", "call"),
                    )
                    raise

    return wrapper


def _create_openai_client(
    *,
    api_base: str | None,
    api_key: str | None,
    api_version: str | None,
    client_type: str,
    request_timeout: float | None,
    api_mode: str = "chat_completions",
):
    from openai import AzureOpenAI, OpenAI

    normalized_client_type = str(client_type or "openai").strip().lower()
    supported_client_types = {"azure_openai", "openai", "vllm"}
    if normalized_client_type not in supported_client_types:
        raise ValueError(
            f"Unsupported api_client_type: {client_type!r}. Expected one of: "
            f"{', '.join(sorted(supported_client_types))}."
        )

    # The outer retry policy also handles account-region rejection. Disable
    # SDK retries so one budget bounds all HTTP attempts, including executors.
    client_kwargs = {"max_retries": 0}
    if api_key:
        client_kwargs["api_key"] = api_key
    elif normalized_client_type == "vllm":
        client_kwargs["api_key"] = "dummy"
    if request_timeout is not None:
        client_kwargs["timeout"] = float(request_timeout)

    if normalized_client_type == "azure_openai":
        if api_base:
            client_kwargs["azure_endpoint"] = api_base
        if api_mode == "responses":
            # Azure SDK requires a version at construction. Use an inert value
            # and remove its query parameter while preserving Azure auth/routing.
            client_kwargs["api_version"] = ""
            return AzureOpenAI(**client_kwargs).copy(set_default_query={})
        if api_version:
            client_kwargs["api_version"] = api_version
        return AzureOpenAI(**client_kwargs)
    if normalized_client_type == "vllm" and not api_base:
        raise ValueError("api_base_url is required when api_client_type is 'vllm'.")
    if api_base:
        client_kwargs["base_url"] = api_base
    return OpenAI(**client_kwargs)


@retry_with_exponential_backoff
def call_responses_api(
    model_name: str,
    input: list | str,
    instructions: str,
    api_base: str,
    api_key: str = None,
    api_version: str = None,
    client_type: str = "openai",
    max_output_tokens: int = 32768,
    reasoning_effort: str = "medium",
    reasoning_summary: str = "auto",
    tools: list = None,
    tool_choice: str = None,
    max_tool_calls: int = None,
    parallel_tool_calls: bool = True,
    previous_response_id: str = None,
    prompt_cache_key: str = None,
    prompt_cache_retention: str = None,
    store: bool = None,
    extra_headers: dict = None,
    request_timeout: float | None = None,
    blocked_account_regions: list[str] | tuple[str, ...] | set[str] | str | None = (
        DEFAULT_BLOCKED_ACCOUNT_REGIONS
    ),
    extra_body: dict | None = None,
    *,
    max_retries: int = 3,
) -> dict:
    client = _create_openai_client(
        api_base=api_base,
        api_key=api_key,
        api_version=api_version,
        client_type=client_type,
        request_timeout=request_timeout,
        api_mode="responses",
    )

    request = {
        "model": model_name,
        "input": image_detail_for_provider(input, client_type, api_mode="responses"),
        "instructions": instructions,
        "max_output_tokens": max_output_tokens,
    }
    reasoning = {}
    reasoning_effort = normalize_optional_config(reasoning_effort)
    reasoning_summary = normalize_optional_config(reasoning_summary)
    if reasoning_effort is not None:
        reasoning["effort"] = reasoning_effort
    if reasoning_summary is not None and client_type != "vllm":
        reasoning["summary"] = reasoning_summary
    if reasoning:
        request["reasoning"] = reasoning
    if tools is not None:
        request["tools"] = tools
    if tool_choice:
        request["tool_choice"] = tool_choice
    if max_tool_calls is not None:
        request["max_tool_calls"] = max_tool_calls
    if parallel_tool_calls is not None:
        request["parallel_tool_calls"] = parallel_tool_calls
    if previous_response_id:
        request["previous_response_id"] = previous_response_id
    prompt_cache_key = normalize_optional_config(prompt_cache_key)
    if prompt_cache_key is not None:
        request["prompt_cache_key"] = str(prompt_cache_key)
    prompt_cache_retention = normalize_optional_config(prompt_cache_retention)
    if prompt_cache_retention is not None and client_type != "vllm":
        request["prompt_cache_retention"] = str(prompt_cache_retention)
    if store is not None:
        request["store"] = store
    if extra_headers:
        request["extra_headers"] = extra_headers
    if extra_body:
        request["extra_body"] = dict(extra_body)

    try:
        raw_response = client.responses.with_raw_response.create(**request)
    except Exception as exc:
        if client_type == "vllm" and previous_response_id and getattr(exc, "status_code", None) == 404:
            raise RuntimeError("vLLM could not find previous_response_id. Enable VLLM_ENABLE_RESPONSES_API_STORE=1 "
                               "and route this conversation to the same server process. After a server restart, "
                               "choose Fresh Context.") from exc
        raise
    response = _parse_response_with_account_region_guard(raw_response, blocked_account_regions)
    if client_type == "vllm":
        from .vllm_responses import validate_response
        validate_response(response, store=store)
    return response


@retry_with_exponential_backoff
def call_chat_completions_api(
    model_name: str,
    messages: list,
    api_base: str | None,
    api_key: str = None,
    api_version: str = None,
    client_type: str = "openai",
    max_tokens: int = 32768,
    reasoning_effort: str | None = None,
    tools: list = None,
    tool_choice: str | dict = None,
    parallel_tool_calls: bool | None = None,
    extra_headers: dict = None,
    extra_body: dict | None = None,
    request_timeout: float | None = None,
    blocked_account_regions: list[str] | tuple[str, ...] | set[str] | str | None = (
        DEFAULT_BLOCKED_ACCOUNT_REGIONS
    ),
    *,
    max_retries: int = 3,
) -> dict:
    client = _create_openai_client(
        api_base=api_base,
        api_key=api_key,
        api_version=api_version,
        client_type=client_type,
        request_timeout=request_timeout,
    )

    request: dict[str, Any] = {
        "model": model_name,
        "messages": image_detail_for_provider(messages, client_type, api_mode="chat_completions"),
        "max_completion_tokens": int(max_tokens),
    }
    reasoning_effort = normalize_optional_config(reasoning_effort)
    if reasoning_effort is not None:
        request["reasoning_effort"] = str(reasoning_effort)
    if tools:
        request["tools"] = tools
    if tool_choice:
        request["tool_choice"] = tool_choice
    if parallel_tool_calls is not None:
        request["parallel_tool_calls"] = parallel_tool_calls
    if extra_headers:
        request["extra_headers"] = extra_headers
    if extra_body:
        request["extra_body"] = dict(extra_body)

    raw_response = client.chat.completions.with_raw_response.create(**request)
    return _parse_response_with_account_region_guard(
        raw_response,
        blocked_account_regions,
    )
