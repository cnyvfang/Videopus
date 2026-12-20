"""Run independent range inspections and merge their results in time order."""

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ...api.account_region import resolve_blocked_account_regions
from ...api.client import (
    api_timing_fields,
    call_chat_completions_api,
    call_responses_api,
)
from ...api.usage import usage_counts
from ...api.vllm_responses import responses_extra_body
from ...config import (
    normalize_api_mode,
    normalize_optional_config,
    resolve_agent_api_version,
    resolve_agent_config_value,
    resolve_agent_model_name,
)
from ...content import (
    chat_content_to_responses_content,
    extract_chat_output_text,
    extract_chat_reasoning,
    extract_responses_output_text,
    extract_responses_reasoning_summary,
    to_plain_dict,
)
from ...inspection_modes import DETAIL_MODE, prompt_mode_name
from ...media.frame_annotation import format_timestamp
from ...media.frame_grid import normalize_inspect_mode
from ...media.image import sanitize_image_payloads
from ...media.video_reader import create_video_reader
from ...prompting import build_prompt_cache_key
from ...runtime.events import emit_event
from .clip import ClipContent, _build_clip_content
from .prompts import (
    build_inspect_video_base_guidance as build_inspect_video_base_guidance,
)
from .ranges import (
    _detail_min_duration,
    _format_mode_degradation,
    _format_range_limit_notice,
    _normalize_ranges,
)


class SubAgentRequestError(RuntimeError):
    """A sub-agent API request failed after the configured retry policy."""

    def __init__(
        self,
        *,
        range_index: int,
        start: float,
        end: float,
        cause: Exception,
    ) -> None:
        self.range_index = int(range_index)
        self.start = float(start)
        self.end = float(end)
        self.cause = cause
        super().__init__(
            "Sub-agent request ultimately failed for "
            f"range {self.range_index} "
            f"({format_timestamp(self.start)} - {format_timestamp(self.end)}): {cause}"
        )


class SubAgentOutputError(RuntimeError):
    """A sub-agent response did not satisfy the required output contract."""

    def __init__(
        self,
        *,
        range_index: int,
        start: float,
        end: float,
        reason: str,
    ) -> None:
        self.range_index = int(range_index)
        self.start = float(start)
        self.end = float(end)
        self.reason = str(reason)
        super().__init__(
            "Sub-agent output validation failed for "
            f"range {self.range_index} "
            f"({format_timestamp(self.start)} - {format_timestamp(self.end)}): "
            f"{self.reason}"
        )


def _format_visual_evidence_for_main_agent(text: str) -> str:
    text = str(text or "").strip()
    if not text:
        return "Evidence:\n\nConfidence:"

    heading = r"(?:Evidence|Key Evidence|Confidence)"
    evidence_match = re.search(
        rf"(?is)(?:^|\n)\s*(?:#+\s*)?(?:Evidence|Key Evidence)\s*:?\s*(.*?)(?=\n\s*(?:#+\s*)?{heading}\s*:?\s*|\Z)",
        text,
    )
    confidence_match = re.search(
        r"(?is)(?:^|\n)\s*(?:#+\s*)?Confidence\s*:?\s*(.*)\Z",
        text,
    )
    if evidence_match or confidence_match:
        evidence = evidence_match.group(1).strip() if evidence_match else ""
        confidence = confidence_match.group(1).strip() if confidence_match else ""
        return f"Evidence:\n{evidence}\n\nConfidence:\n{confidence}"

    return f"Evidence:\n{text}\n\nConfidence:"


def _has_required_evidence_marker(text: str) -> bool:
    """Require the word `Evidence` anywhere in the raw API response."""
    return bool(re.search(r"(?i)\bEvidence\b", str(text or "")))


def _read_clip(
    config: dict,
    parameters: dict,
    item: dict,
    idx: int,
    profile_name: str,
) -> ClipContent:
    # Each worker seeks independently, so it needs its own reader.
    with create_video_reader(parameters["video_path"], config) as vr:
        question = parameters["question"]
        run_dir = Path(config.get("run_dir", "."))
        call_dir = (
            run_dir
            / "artifacts"
            / "inspect_video"
            / f"call_{parameters.get('function_id', 'unknown')}"
        )
        prefix = f"range_{idx:02d}"
        fps = float(parameters.get("video_fps") or vr.get_avg_fps())
        video_duration = round(float(parameters.get("video_duration") or (len(vr) / fps)), 2)
        clipped_start = max(0.0, float(item["start"]))
        clipped_end = min(video_duration, float(item["end"]))
        mode = normalize_inspect_mode(item.get("mode", profile_name))
        mode_degradation = item.get("mode_degradation")
        return _build_clip_content(
            config,
            vr,
            question,
            clipped_start,
            clipped_end,
            str(item.get("query", "")).strip(),
            mode,
            mode_degradation=mode_degradation,
            preview_dir=call_dir / prefix,
            preview_prefix=prefix,
        )


def _request_range(config: dict, api_mode: str, clip: ClipContent, idx: int):
    """Keep the logged input in each protocol's original trajectory format."""
    reasoning_effort = normalize_optional_config(
        resolve_agent_config_value(
            config,
            "sub_agent",
            "reasoning_effort",
            "agent_reasoning_effort",
        )
    )
    model_name = resolve_agent_model_name(config, "sub_agent")
    api_version = resolve_agent_api_version(config, "sub_agent")
    connection = {
        "model_name": model_name,
        "client_type": config.get("api_client_type", "openai"),
        "api_base": resolve_agent_config_value(config, "sub_agent", "api_base_url"),
        "api_key": resolve_agent_config_value(config, "sub_agent", "api_key"),
        "api_version": api_version,
        "extra_headers": config.get("api_extra_headers") or {},
    }
    max_tokens = resolve_agent_config_value(
        config, "sub_agent", "max_output_tokens", "agent_max_output_tokens"
    )
    prompt_cache_key = build_prompt_cache_key(config, "sub_agent")
    prompt_cache_retention = normalize_optional_config(config.get("prompt_cache_retention"))
    try:
        limits = {
            "request_timeout": config.get("api_request_timeout_seconds"),
            "max_retries": config.get("api_max_retries", 3),
            "blocked_account_regions": resolve_blocked_account_regions(config),
        }
        if api_mode == "chat_completions":
            logged_input = [
                {"role": "system", "content": clip.instructions},
                {"role": "user", "content": clip.content},
            ]
            response = call_chat_completions_api(
                messages=logged_input,
                **connection,
                max_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
                extra_body=resolve_agent_config_value(config, "sub_agent", "api_extra_body")
                or None,
                **limits,
            )
        else:
            logged_input = chat_content_to_responses_content(clip.content)
            options = {}
            if config.get("api_client_type") == "vllm":
                options = {"extra_body": responses_extra_body(config, "sub_agent"), "store": False}
            response = call_responses_api(
                **options,
                input=[{"role": "user", "content": logged_input}],
                instructions=clip.instructions,
                **connection,
                max_output_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
                reasoning_summary=normalize_optional_config(
                    config.get("responses_reasoning_summary", "auto")
                ),
                parallel_tool_calls=None,
                prompt_cache_key=prompt_cache_key,
                prompt_cache_retention=prompt_cache_retention,
                **limits,
            )
    except Exception as exc:
        raise SubAgentRequestError(
            range_index=idx,
            start=clip.start_time,
            end=clip.end_time,
            cause=exc,
        ) from exc
    metadata = {
        "model_name": model_name,
        "api_version": api_version,
        "prompt_cache_key": prompt_cache_key,
    }
    return response, logged_input, metadata


def _inspect_one_range(
    config: dict,
    parameters: dict,
    item: dict,
    idx: int,
    profile_name: str = DETAIL_MODE,
) -> dict:
    emit_event(
        config, "range_started", call_id=parameters.get("function_id"), index=idx, range=item
    )
    total_started = time.perf_counter()
    build_started = time.perf_counter()
    api_mode = normalize_api_mode(config.get("api_mode", "responses"))
    clip = _read_clip(config, parameters, item, idx, profile_name)
    emit_event(
        config,
        "range_inputs",
        call_id=parameters.get("function_id"),
        index=idx,
        image_previews=clip.image_previews,
    )
    build_elapsed = time.perf_counter() - build_started

    api_started = time.perf_counter()
    response, logged_input, model_info = _request_range(config, api_mode, clip, idx)
    api_finished = time.perf_counter()

    parse_started = time.perf_counter()
    start_time, end_time = clip.start_time, clip.end_time
    mode_degradation = item.get("mode_degradation")
    mode = clip.profile["label"]
    if api_mode == "chat_completions":
        visual_evidence = extract_chat_output_text(response)
        reasoning_content = extract_chat_reasoning(response)
    else:
        visual_evidence = extract_responses_output_text(response)
        reasoning_content = extract_responses_reasoning_summary(
            response, include_content=config.get("api_client_type") == "vllm"
        )
    if not _has_required_evidence_marker(visual_evidence):
        raise SubAgentOutputError(
            range_index=idx,
            start=start_time,
            end=end_time,
            reason="raw response is missing the required `Evidence` keyword",
        )
    mode_degradation_text = _format_mode_degradation(mode_degradation)
    mode_line = f"Mode adjustment: {mode_degradation_text}\n" if mode_degradation_text else ""
    output = (
        f"Range {idx} ({prompt_mode_name(mode, config)}): "
        f"{format_timestamp(start_time)} - {format_timestamp(end_time)}\n"
        f"{mode_line}"
        f"{_format_visual_evidence_for_main_agent(visual_evidence)}"
    )
    range_info = {
        "range": {"start": start_time, "end": end_time},
        "query": str(item.get("query", "")).strip(),
        "mode": mode,
        "mode_degradation": mode_degradation,
    }
    counts = {"frame_count": clip.frame_count, "image_count": clip.image_count}
    metadata = {
        "agent": "sub_agent",
        "tool": "inspect_video",
        **model_info,
        "profile": clip.profile,
        **range_info,
        **counts,
        "image_previews": clip.image_previews,
    }
    request_info = {
        **metadata,
        "range": range_info["range"].copy(),
        "instructions": clip.instructions,
        "input": sanitize_image_payloads(to_plain_dict(logged_input)),
    }
    response_info = {
        **metadata,
        "range": range_info["range"].copy(),
        "output_text": visual_evidence,
        "reasoning_content": reasoning_content,
    }
    timing_info = {
        "build_clip_content_seconds": round(build_elapsed, 4),
        "sub_agent_api_seconds": round(api_finished - api_started, 4),
        **model_info,
        "parse_response_seconds": round(time.perf_counter() - parse_started, 4),
        "total_seconds": round(time.perf_counter() - total_started, 4),
        **api_timing_fields(config, api_started, api_finished),
    }
    if api_mode == "chat_completions" or config.get("api_client_type") == "vllm":
        request_info["api_mode"] = api_mode
        response_info["api_mode"] = api_mode
        timing_info["api_mode"] = api_mode

    return {
        "index": idx,
        **range_info,
        "profile": clip.profile,
        **counts,
        "output": output,
        "reasoning_content": reasoning_content,
        "usage": to_plain_dict(getattr(response, "usage", None)),
        "request": request_info,
        "response": response_info,
        "timing": timing_info,
    }


def _merge_usage(usages: list[dict | None], api_mode: str = "responses") -> dict | None:
    total = {
        "input_tokens": 0,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 0,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 0,
    }
    seen = False
    for usage in usages:
        if not isinstance(usage, dict):
            continue
        seen = True
        counts = usage_counts(usage, api_mode)
        total["input_tokens"] += counts["input_tokens"]
        total["input_tokens_details"]["cached_tokens"] += counts["cached_input_tokens"]
        total["output_tokens"] += counts["output_tokens"]
        total["output_tokens_details"]["reasoning_tokens"] += counts["reasoning_output_tokens"]
        total["total_tokens"] += counts["total_tokens"]
    return total if seen else None


def execute_inspect_video(config: dict, parameters: dict) -> dict:
    total_started = time.perf_counter()
    probe_started = time.perf_counter()
    provided_duration = parameters.get("video_duration")
    if provided_duration is not None:
        video_duration = round(float(provided_duration), 2)
    else:
        with create_video_reader(parameters["video_path"], config) as probe_vr:
            video_duration = round(len(probe_vr) / probe_vr.get_avg_fps(), 2)
    probe_elapsed = time.perf_counter() - probe_started
    normalized_ranges = _normalize_ranges(
        parameters,
        duration=video_duration,
        min_duration=_detail_min_duration(config),
        config=config,
    )
    requested_range_count = len(normalized_ranges)
    max_ranges = int(config.get("inspect_video_max_ranges") or requested_range_count)
    applied_max_ranges = max(1, max_ranges)
    ranges = normalized_ranges[:applied_max_ranges]
    dropped_ranges = normalized_ranges[applied_max_ranges:]
    range_limit_notice = _format_range_limit_notice(
        requested_range_count,
        len(ranges),
        applied_max_ranges,
        dropped_ranges,
    )
    max_workers = min(int(config.get("inspect_video_max_workers", 4)), len(ranges))

    results = [None] * len(ranges)
    emit_event(
        config,
        "inspection_started",
        call_id=parameters.get("function_id"),
        ranges=ranges,
        notice=range_limit_notice,
    )
    ranges_started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_index = {
            executor.submit(
                _inspect_one_range,
                config,
                parameters,
                item,
                idx + 1,
                DETAIL_MODE,
            ): idx
            for idx, item in enumerate(ranges)
        }
        for future in as_completed(future_to_index):
            idx = future_to_index[future]
            try:
                results[idx] = future.result()
                emit_event(
                    config,
                    "range_completed",
                    call_id=parameters.get("function_id"),
                    index=idx + 1,
                    response=results[idx]["response"],
                )
            except Exception:
                for pending in future_to_index:
                    if pending is not future:
                        pending.cancel()
                raise

    ranges_elapsed = time.perf_counter() - ranges_started
    postprocess_started = time.perf_counter()
    output = "\n\n---\n\n".join(result["output"] for result in results)
    if range_limit_notice:
        output = f"{range_limit_notice}\n\n---\n\n{output}"
    reasoning_content = "\n\n".join(
        result["reasoning_content"] for result in results if result.get("reasoning_content")
    ).strip()
    inspection_info = {
        "agent": "sub_agent",
        "tool": "inspect_video",
        "requested_range_count": requested_range_count,
        "inspected_range_count": len(ranges),
        "dropped_range_count": len(dropped_ranges),
        "dropped_ranges": dropped_ranges,
    }
    summary = {
        "ranges": [result.get("range") for result in results],
        "modes": [result.get("mode") for result in results],
        "mode_degradations": [
            result.get("mode_degradation") for result in results if result.get("mode_degradation")
        ],
        "frame_count": sum(int(result.get("frame_count") or 0) for result in results),
        "image_count": sum(int(result.get("image_count") or 0) for result in results),
    }
    request_info = {
        **inspection_info,
        **summary,
        "per_range": [result.get("request") for result in results],
    }
    response_info = {
        **inspection_info,
        "range_limit_notice": range_limit_notice,
        **{
            key: value.copy() if isinstance(value, list) else value
            for key, value in summary.items()
        },
        "per_range": [result.get("response") for result in results],
        "reasoning_content": reasoning_content,
    }
    return {
        "output": output,
        "reasoning_content": reasoning_content,
        "usage": _merge_usage(
            [result.get("usage") for result in results],
            normalize_api_mode(config.get("api_mode", "responses")),
        ),
        "request": request_info,
        "response": response_info,
        "timing": {
            "probe_video_seconds": round(probe_elapsed, 4),
            "ranges_parallel_seconds": round(ranges_elapsed, 4),
            "postprocess_seconds": round(time.perf_counter() - postprocess_started, 4),
            "total_seconds": round(time.perf_counter() - total_started, 4),
            "ranges": [result.get("timing") for result in results],
        },
    }
