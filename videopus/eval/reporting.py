"""Trajectory metric extraction and durable evaluation reports."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ratio(
    numerator: int | float | None,
    denominator: int | float | None,
) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return round(float(numerator) / float(denominator), 6)


def extract_trajectory_metrics(traj: dict[str, Any]) -> dict[str, Any]:
    usage = traj.get("token_usage") or {}
    total = usage.get("total") if isinstance(usage, dict) else {}
    total = total if isinstance(total, dict) else {}

    def usage_fields(role: str, prefix: str) -> dict[str, Any]:
        role_usage = usage.get(role) if isinstance(usage, dict) else {}
        role_usage = role_usage if isinstance(role_usage, dict) else {}
        input_tokens = _int_or_none(role_usage.get("input_tokens"))
        cached_tokens = _int_or_none(role_usage.get("cached_input_tokens"))
        return {
            f"{prefix}_total_tokens": _int_or_none(role_usage.get("total_tokens")),
            f"{prefix}_input_tokens": input_tokens,
            f"{prefix}_cached_input_tokens": cached_tokens,
            f"{prefix}_output_tokens": _int_or_none(role_usage.get("output_tokens")),
            f"{prefix}_reasoning_output_tokens": _int_or_none(
                role_usage.get("reasoning_output_tokens")
            ),
            f"{prefix}_token_requests": _int_or_none(role_usage.get("requests")),
            f"{prefix}_cache_hit_ratio": _ratio(cached_tokens, input_tokens),
        }

    input_tokens = _int_or_none(total.get("input_tokens"))
    cached_tokens = _int_or_none(total.get("cached_input_tokens"))
    latency = traj.get("latency_metrics") or {}
    context = traj.get("main_context") or {}
    frame_usage = traj.get("frame_usage") or {}
    image_usage = traj.get("image_usage") or {}
    return {
        "finish_reason": traj.get("finish_reason", ""),
        "total_tokens": _int_or_none(total.get("total_tokens")),
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        **usage_fields("main_agent", "main"),
        **usage_fields("sub_agent", "sub_agent"),
        "output_tokens": _int_or_none(total.get("output_tokens")),
        "reasoning_output_tokens": _int_or_none(
            total.get("reasoning_output_tokens")
        ),
        "token_requests": _int_or_none(total.get("requests")),
        "cache_hit_ratio": _ratio(cached_tokens, input_tokens),
        "max_main_context_tokens": _int_or_none(
            context.get("max_main_context_tokens")
        ),
        "max_main_context_step": _int_or_none(
            context.get("max_main_context_step")
        ),
        "max_main_context_phase": context.get("max_main_context_phase"),
        "main_context_requests": _int_or_none(
            context.get("main_context_requests")
        ),
        "total_frames": _int_or_none(frame_usage.get("total_frames")),
        "total_images": _int_or_none(image_usage.get("total_images")),
        "run_wall_seconds": latency.get("run_wall_seconds"),
        "api_wall_seconds": latency.get("api_wall_seconds"),
        "local_wall_seconds": latency.get("local_wall_seconds"),
        "api_call_count": latency.get("api_call_count"),
    }


def load_trajectory_metrics(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        trajectory = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return extract_trajectory_metrics(trajectory)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def build_summary(
    rows: list[dict[str, Any]],
    *,
    total_tasks: int | None = None,
) -> dict[str, Any]:
    finished = len(rows)
    total = finished if total_tasks is None else total_tasks
    # Final errors count as misses, but have no completed-run usage or timing.
    completed = [row for row in rows if not row.get("error")]
    scored = [row for row in rows if row.get("score_available", True)]
    temporal_rows = [
        row
        for row in scored
        if row.get("metric") == "temporal_iou"
    ]
    correct = sum(bool(row.get("correct")) for row in scored if not row.get("error"))

    def values(field: str) -> list[float]:
        result = []
        for row in completed:
            value = row.get(field)
            if value in (None, "") or isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                result.append(number)
        return result

    def average(field: str) -> float | None:
        found = values(field)
        return round(sum(found) / len(found), 4) if found else None

    def sum_int(field: str) -> int | None:
        found = values(field)
        return int(sum(found)) if found else None

    total_input = sum_int("input_tokens")
    total_cached = sum_int("cached_input_tokens")
    main_input = sum_int("main_input_tokens")
    main_cached = sum_int("main_cached_input_tokens")
    sub_input = sum_int("sub_agent_input_tokens")
    sub_cached = sum_int("sub_agent_cached_input_tokens")
    contexts = values("max_main_context_tokens")
    temporal_metrics = {}
    if temporal_rows:
        temporal_metrics = {
            "mean_temporal_iou": sum(
                float(row.get("temporal_iou") or 0.0) for row in temporal_rows
            ) / len(temporal_rows),
            "recall_at_iou_03": sum(
                bool(row.get("r1_iou_03")) for row in temporal_rows
            ) / len(temporal_rows),
            "recall_at_iou_05": sum(
                bool(row.get("r1_iou_05")) for row in temporal_rows
            ) / len(temporal_rows),
            "recall_at_iou_07": sum(
                bool(row.get("r1_iou_07")) for row in temporal_rows
            ) / len(temporal_rows),
        }

    return {
        "total": total,
        "finished": finished,
        "completed": len(completed),
        "errors": finished - len(completed),
        "pending": max(0, total - finished),
        "resumed": sum(bool(row.get("resumed")) for row in completed),
        "scored": len(scored),
        "correct": correct,
        "accuracy": correct / len(scored) if scored else None,
        **temporal_metrics,
        "avg_latency_seconds": average("latency_seconds"),
        "avg_run_wall_seconds": average("run_wall_seconds"),
        "avg_api_wall_seconds": average("api_wall_seconds"),
        "avg_local_wall_seconds": average("local_wall_seconds"),
        "avg_api_call_count": average("api_call_count"),
        "avg_total_tokens": average("total_tokens"),
        "avg_input_tokens": average("input_tokens"),
        "avg_cached_input_tokens": average("cached_input_tokens"),
        "avg_main_total_tokens": average("main_total_tokens"),
        "avg_main_input_tokens": average("main_input_tokens"),
        "avg_main_cached_input_tokens": average(
            "main_cached_input_tokens"
        ),
        "avg_main_output_tokens": average("main_output_tokens"),
        "avg_main_reasoning_output_tokens": average(
            "main_reasoning_output_tokens"
        ),
        "avg_main_token_requests": average("main_token_requests"),
        "main_cache_hit_ratio": _ratio(main_cached, main_input),
        "avg_sub_agent_total_tokens": average("sub_agent_total_tokens"),
        "avg_sub_agent_input_tokens": average("sub_agent_input_tokens"),
        "avg_sub_agent_cached_input_tokens": average(
            "sub_agent_cached_input_tokens"
        ),
        "avg_sub_agent_output_tokens": average("sub_agent_output_tokens"),
        "avg_sub_agent_reasoning_output_tokens": average(
            "sub_agent_reasoning_output_tokens"
        ),
        "avg_sub_agent_token_requests": average("sub_agent_token_requests"),
        "sub_agent_cache_hit_ratio": _ratio(sub_cached, sub_input),
        "avg_output_tokens": average("output_tokens"),
        "avg_reasoning_output_tokens": average("reasoning_output_tokens"),
        "avg_token_requests": average("token_requests"),
        "cache_hit_ratio": _ratio(total_cached, total_input),
        "avg_total_frames": average("total_frames"),
        "avg_total_images": average("total_images"),
        "avg_max_main_context_tokens": (
            round(sum(contexts) / len(contexts), 4) if contexts else None
        ),
        "p50_max_main_context_tokens": _percentile(contexts, 0.50),
        "p90_max_main_context_tokens": _percentile(contexts, 0.90),
        "p95_max_main_context_tokens": _percentile(contexts, 0.95),
        "max_main_context_tokens": max(contexts) if contexts else None,
    }


PREFERRED_RESULT_FIELDS = [
    "task_index",
    "sample_index",
    "uid",
    "key",
    "agent",
    "benchmark",
    "benchmark_split",
    "metric",
    "prediction",
    "answer",
    "normalized_prediction",
    "normalized_answer",
    "answer_tag_present",
    "score_available",
    "correct",
    "temporal_iou",
    "r1_iou_03",
    "r1_iou_05",
    "r1_iou_07",
    "finish_reason",
    "latency_seconds",
    "run_wall_seconds",
    "api_wall_seconds",
    "local_wall_seconds",
    "api_call_count",
    "total_tokens",
    "input_tokens",
    "cached_input_tokens",
    "main_total_tokens",
    "main_input_tokens",
    "main_cached_input_tokens",
    "main_output_tokens",
    "main_reasoning_output_tokens",
    "main_token_requests",
    "main_cache_hit_ratio",
    "sub_agent_total_tokens",
    "sub_agent_input_tokens",
    "sub_agent_cached_input_tokens",
    "sub_agent_output_tokens",
    "sub_agent_reasoning_output_tokens",
    "sub_agent_token_requests",
    "sub_agent_cache_hit_ratio",
    "output_tokens",
    "reasoning_output_tokens",
    "token_requests",
    "cache_hit_ratio",
    "max_main_context_tokens",
    "max_main_context_step",
    "max_main_context_phase",
    "main_context_requests",
    "total_frames",
    "total_images",
    "subtitles_disabled",
    "subtitle_input_present",
    "resumed",
    "gateway_requeue_attempts",
    "refusal_requeue_attempts",
    "error",
    "question",
    "video_path",
    "run_dir",
]


def write_reports(
    output_dir: Path,
    rows: list[dict[str, Any]],
    *,
    total_tasks: int | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ordered_rows = sorted(
        rows,
        key=lambda row: (
            int(row.get("task_index") or 0),
            int(row.get("sample_index") or 0),
        ),
    )
    summary = build_summary(ordered_rows, total_tasks=total_tasks)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    results_path = output_dir / "results.csv"
    if ordered_rows:
        all_fields = {key for row in ordered_rows for key in row}
        fields = [field for field in PREFERRED_RESULT_FIELDS if field in all_fields]
        fields.extend(sorted(all_fields - set(fields)))
        with results_path.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(ordered_rows)
    elif results_path.exists():
        results_path.unlink()
    return summary


__all__ = [
    "build_summary",
    "extract_trajectory_metrics",
    "load_trajectory_metrics",
    "write_reports",
]
