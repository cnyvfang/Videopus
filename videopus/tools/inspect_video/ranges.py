"""Resolve inspection requests into ordered, duration-bounded video ranges."""

from ...inspection_modes import (
    COVERAGE_CONTRACT,
    COVERAGE_MODE,
    DETAIL_CONTRACT,
    DETAIL_MODE,
    prompt_terms,
)
from ...media.frame_annotation import format_timestamp
from ...media.frame_grid import normalize_inspect_mode

DEFAULT_INSPECT_MIN_DURATION = 2.0
DEFAULT_MODE_DURATION_BOUNDARY = 16.0
DEFAULT_RANGE_QUERY = (
    "Purpose: independently resolve the remaining answer-critical uncertainty for this range. "
    "Check the visible objects, actions, relations, text, and timing cues in this range."
)


def _default_requested_mode(config: dict, item: dict) -> str:
    """Repair a missing mode using the requested times, before clipping or expansion."""
    terms = prompt_terms(config)
    try:
        boundary = float(
            config.get("inspect_mode_duration_threshold_seconds", DEFAULT_MODE_DURATION_BOUNDARY)
        )
        if boundary > 0 and float(item.get("end")) - float(item.get("start")) > boundary:
            return terms["coverage"]
    except (TypeError, ValueError):
        pass
    return terms["detail"]


def repair_range(config: dict, item: dict) -> dict:
    repaired = dict(item)
    if not str(repaired.get("query", "")).strip():
        repaired["query"] = DEFAULT_RANGE_QUERY
    if not str(repaired.get("mode", "")).strip():
        repaired["mode"] = _default_requested_mode(config, repaired)
    return repaired


def _detail_min_duration(config: dict | None = None) -> float:
    settings = DETAIL_CONTRACT.settings(config or {})
    return max(0.0, float(settings.get("min_duration_seconds", DEFAULT_INSPECT_MIN_DURATION)))


def _mode_min_duration(config: dict | None, mode: str) -> float:
    if mode != COVERAGE_MODE:
        return _detail_min_duration(config)
    config = config or {}
    minimum = DETAIL_CONTRACT.settings(config).get(
        "min_duration_seconds", DEFAULT_INSPECT_MIN_DURATION
    )
    return max(0.0, float(COVERAGE_CONTRACT.settings(config).get("min_duration_seconds", minimum)))


def _mode_duration_boundary(config: dict | None = None) -> float | None:
    config = config or {}
    value = config.get(
        "inspect_mode_duration_threshold_seconds",
        DEFAULT_MODE_DURATION_BOUNDARY,
    )
    if value is None or str(value).strip() == "":
        return None
    value = float(value)
    if value <= 0:
        return None
    return value


def _mode_for_duration(config: dict | None, duration: float) -> str:
    boundary = _mode_duration_boundary(config)
    if boundary is not None and duration > boundary + 1e-9:
        return COVERAGE_MODE
    return DETAIL_MODE


def _resolve_mode_for_duration(
    config: dict | None,
    requested_mode: str,
    start: float,
    end: float,
) -> tuple[str, dict | None]:
    boundary = _mode_duration_boundary(config)
    if boundary is None:
        return requested_mode, None
    duration = end - start
    if requested_mode != DETAIL_MODE or duration <= boundary + 1e-9:
        return requested_mode, None
    boundary_text = _format_limit_number(boundary)
    resolved_mode = COVERAGE_MODE
    notice = {
        "requested_mode": requested_mode,
        "applied_mode": resolved_mode,
        "range_duration": duration,
        "boundary_seconds": boundary,
        "reason": (
            "Requested mode `{detail}` was adjusted to `{coverage}` because "
            "the range duration is {duration}s; use `{coverage}` "
            "when a range is longer than {boundary}s."
        ).format(
            duration=_format_limit_number(duration),
            boundary=boundary_text,
            **prompt_terms(config),
        ),
    }
    return resolved_mode, notice


def _format_mode_degradation(degradation: dict | None) -> str:
    if not isinstance(degradation, dict):
        return ""
    return str(degradation.get("reason") or "").strip()


def _expand_to_min_duration(
    start: float,
    end: float,
    *,
    video_duration: float | None,
    min_duration: float,
) -> tuple[float, float]:
    if min_duration <= 0 or end - start >= min_duration:
        return start, end

    if video_duration is not None and video_duration <= min_duration:
        return 0.0, max(0.0, float(video_duration))

    center = (start + end) / 2.0
    expanded_start = center - min_duration / 2.0
    expanded_end = center + min_duration / 2.0

    if expanded_start < 0.0:
        expanded_end -= expanded_start
        expanded_start = 0.0
    if video_duration is not None and expanded_end > video_duration:
        overflow = expanded_end - video_duration
        expanded_start = max(0.0, expanded_start - overflow)
        expanded_end = float(video_duration)

    expanded_start = max(0.0, expanded_start)
    expanded_end = max(0.0, expanded_end)
    if video_duration is not None:
        video_duration = max(0.0, float(video_duration))
        expanded_start = min(expanded_start, video_duration)
        expanded_end = min(expanded_end, video_duration)

    return expanded_start, expanded_end


def _normalize_ranges(
    parameters: dict,
    duration: float | None = None,
    *,
    min_duration: float = DEFAULT_INSPECT_MIN_DURATION,
    config: dict | None = None,
) -> list[dict]:
    ranges = parameters.get("ranges")
    if not isinstance(ranges, list) or not ranges:
        raise KeyError("ranges")
    normalized = [dict(item) for item in ranges]
    for item in normalized:
        raw_mode = item.get("mode")
        start = max(0.0, float(item["start"]))
        end = float(item["end"])
        if duration is not None:
            end = min(float(duration), end)
        if end <= start:
            raise ValueError(
                f"Invalid inspect_video range after clipping: start={format_timestamp(start)}, end={format_timestamp(end)}."
            )
        if raw_mode is None or not str(raw_mode).strip():
            mode = _mode_for_duration(config, end - start) if config is not None else DETAIL_MODE
        else:
            mode = normalize_inspect_mode(raw_mode, config)
        start, end = _expand_to_min_duration(
            start,
            end,
            video_duration=duration,
            min_duration=_mode_min_duration(config, mode) if config is not None else min_duration,
        )
        start = max(0.0, start)
        end = max(0.0, end)
        if duration is not None:
            start = min(start, float(duration))
            end = min(end, float(duration))
        if end <= start:
            raise ValueError(
                f"Invalid inspect_video range after expansion: start={format_timestamp(start)}, end={format_timestamp(end)}."
            )
        mode, mode_degradation = _resolve_mode_for_duration(config, mode, start, end)
        item["start"] = start
        item["end"] = end
        if "query" not in item or not str(item.get("query", "")).strip():
            item["query"] = DEFAULT_RANGE_QUERY
        item["mode"] = mode
        if mode_degradation:
            item["mode_degradation"] = mode_degradation
        else:
            item.pop("mode_degradation", None)
    return sorted(normalized, key=lambda item: item["start"])


def _format_limit_number(value: int | float) -> str:
    return f"{float(value):g}"


def _format_range_limit_notice(
    requested_count: int,
    inspected_count: int,
    inspect_max_ranges: int,
    dropped_ranges: list[dict],
) -> str:
    if not dropped_ranges:
        return ""
    shown = []
    for idx, item in enumerate(dropped_ranges[:6], start=inspected_count + 1):
        shown.append(
            f"#{idx} {format_timestamp(float(item.get('start', 0.0)))}-"
            f"{format_timestamp(float(item.get('end', 0.0)))}"
        )
    if len(dropped_ranges) > len(shown):
        shown.append(f"+{len(dropped_ranges) - len(shown)} more")
    return (
        "Notice: inspect_video truncated ranges: "
        f"requested {requested_count}, inspected {inspected_count}, "
        f"dropped {len(dropped_ranges)} because "
        f"inspect_max_ranges={inspect_max_ranges}. "
        "Dropped after range-start sorting: " + "; ".join(shown) + "."
    )
