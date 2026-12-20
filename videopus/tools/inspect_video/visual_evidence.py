from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ...config import normalize_optional_config
from ...inspection_modes import (
    COVERAGE_CONTRACT,
    COVERAGE_MODE,
    DETAIL_CONTRACT,
    DETAIL_MODE,
)
from ...media.frame_annotation import (
    annotate_frames_with_timestamps,
)
from ...media.frame_grid import build_frame_profile, make_grid_images
from ...media.image import encode_image
from ...media.video_reader import create_video_reader

MAX_KEYFRAMES_PER_DETAIL_RANGE = 3
MAX_COVERAGE_COLLAGES_PER_RANGE = 3
COVERAGE_COLLAGE_FRAME_COUNT = 4
COVERAGE_COLLAGE_ROWS = 2
COVERAGE_COLLAGE_COLS = 2
_DEDUP_STATE_KEY = "_visual_handoff_returned_state"


def reset_returned_visual_state(config: dict[str, Any]) -> None:
    """Clear visual deduplication state at the start of an agent run."""
    config.pop(_DEDUP_STATE_KEY, None)


def _handoff_limit(config: dict, key: str, maximum: int) -> int:
    value = int(config.get(key, maximum))
    if not 1 <= value <= maximum:
        raise ValueError(f"{key} must be between 1 and {maximum}.")
    return value


def max_detail_keyframes(config: dict[str, Any]) -> int:
    return _handoff_limit(config, DETAIL_CONTRACT.handoff_limit_key, MAX_KEYFRAMES_PER_DETAIL_RANGE)


def max_coverage_collages(config: dict[str, Any]) -> int:
    return _handoff_limit(
        config, COVERAGE_CONTRACT.handoff_limit_key, MAX_COVERAGE_COLLAGES_PER_RANGE
    )


def prepare_detail_budget_frame(
    frame: np.ndarray,
    *,
    config: dict[str, Any],
) -> Image.Image:
    """Apply the Classical one-frame detail budget without an overlay."""

    profile = build_frame_profile(config, DETAIL_MODE)
    grids, _, _ = make_grid_images(
        np.expand_dims(frame, axis=0),
        np.array([0.0], dtype=np.float64),
        profile,
    )
    return Image.fromarray(grids[0]).convert("RGB")


def select_coverage_grid_groups(
    selection: dict[str, Any],
    *,
    max_collages: int,
) -> list[dict[str, Any]]:
    """Map selected coverage anchors back to distinct source 2x2 grids."""

    anchors = [
        dict(frame) for frame in selection.get("evidence_frames") or [] if isinstance(frame, dict)
    ]
    sampled_frames = [
        dict(frame) for frame in selection.get("sampled_frames") or [] if isinstance(frame, dict)
    ]
    if not anchors or not sampled_frames:
        return []

    frames_by_ref = {str(frame.get("frame_ref") or ""): frame for frame in sampled_frames}
    frames_by_grid: dict[int, list[dict[str, Any]]] = {}
    for frame in sampled_frames:
        grid_index = int(frame.get("grid_index", 0))
        frames_by_grid.setdefault(grid_index, []).append(frame)
    for frames in frames_by_grid.values():
        frames.sort(
            key=lambda frame: (
                float(frame["timestamp"]),
                int(frame["frame_index"]),
            )
        )

    groups: list[dict[str, Any]] = []
    used_grids: set[int] = set()
    for anchor in anchors:
        source = frames_by_ref.get(str(anchor.get("frame_ref") or ""))
        if source is None:
            continue
        grid_index = int(source.get("grid_index", 0))
        if grid_index in used_grids:
            continue
        group_frames = frames_by_grid.get(grid_index) or []
        if not group_frames:
            continue
        used_grids.add(grid_index)
        groups.append(
            {
                "anchor": anchor,
                "grid_index": grid_index,
                "frames": [dict(frame) for frame in group_frames],
            }
        )
        if len(groups) >= max(1, int(max_collages)):
            break
    groups.sort(key=lambda group: float(group["frames"][0]["timestamp"]))
    return groups


def prepare_coverage_collage(
    frames: np.ndarray,
    timestamps: list[float],
    *,
    config: dict[str, Any],
) -> Image.Image:
    """Rebuild a source coverage grid with timestamps instead of frame IDs."""

    values = np.asarray(frames)
    if (
        values.ndim != 4
        or values.shape[0] <= 0
        or values.shape[-1] < 3
        or len(values) != len(timestamps)
        or len(values) > COVERAGE_COLLAGE_FRAME_COUNT
    ):
        raise ValueError(
            f"Visual handoff {COVERAGE_MODE} collage expects one to four RGB frames with "
            "matching timestamps."
        )

    frame_list = list(values)
    timestamp_list = [float(value) for value in timestamps]
    while len(frame_list) < COVERAGE_COLLAGE_FRAME_COUNT:
        frame_list.append(frame_list[-1])
        timestamp_list.append(timestamp_list[-1])
    padded_frames = np.stack(frame_list, axis=0)
    padded_timestamps = np.asarray(timestamp_list, dtype=np.float64)
    annotated = annotate_frames_with_timestamps(
        padded_frames,
        padded_timestamps,
    )
    profile = {
        **build_frame_profile(config, COVERAGE_MODE),
        "grid_rows": COVERAGE_COLLAGE_ROWS,
        "grid_cols": COVERAGE_COLLAGE_COLS,
        "grid_aspect_aware": False,
    }
    grids, _, _ = make_grid_images(
        annotated,
        padded_timestamps,
        profile,
    )
    return Image.fromarray(grids[0]).convert("RGB")


def _select_image_groups(
    selections: list[dict],
    config: dict,
    diagnostics: list[dict],
) -> tuple[list[tuple[dict, list[dict]]], dict]:
    """Apply limits before deduplication. Each group produces exactly one image."""
    detail_limit = max_detail_keyframes(config)
    coverage_limit = max_coverage_collages(config)
    attach_coverage = bool(config.get(COVERAGE_CONTRACT.handoff_enabled_key, True))
    attach_detail = bool(config.get(DETAIL_CONTRACT.handoff_enabled_key, True))
    deduplicate = bool(config.get("visual_handoff_deduplication_enabled", True))
    state = config.setdefault(_DEDUP_STATE_KEY, {})
    if not isinstance(state, dict):
        state = config[_DEDUP_STATE_KEY] = {}
    coverage_state = state.setdefault(COVERAGE_CONTRACT.returned_indices_key, [])
    detail_state = state.setdefault(DETAIL_CONTRACT.returned_indices_key, [])
    pending_coverage = {
        tuple(int(value) for value in values)
        for values in coverage_state
        if isinstance(values, (list, tuple))
    }
    pending_detail = {int(value) for value in detail_state}
    selected_ranges = []
    for item in selections:
        mode = str(item.get("mode") or "").strip().lower()
        if mode == COVERAGE_MODE and attach_coverage:
            groups = select_coverage_grid_groups(item, max_collages=coverage_limit)
            if deduplicate:
                groups = _unique_coverage_groups(item, groups, pending_coverage, diagnostics)
        elif mode == DETAIL_MODE and attach_detail:
            frames = [
                dict(frame)
                for frame in item.get("evidence_frames") or []
                if isinstance(frame, dict)
            ]
            groups = []
            for frame in frames[:detail_limit]:
                group = {"frames": [frame]}
                if deduplicate:
                    key = int(frame["frame_index"])
                    if key in pending_detail:
                        diagnostics.append(
                            {
                                "range_index": int(item["range_index"]),
                                "mode": DETAIL_MODE,
                                "visual_type": DETAIL_CONTRACT.visual_type,
                                "frame_index": key,
                                "timestamp": round(float(frame["timestamp"]), 4),
                                "reason": "already_attached",
                            }
                        )
                        continue
                    pending_detail.add(key)
                    group["_dedup_key"] = key
                groups.append(group)
        else:
            continue
        if groups:
            selected_ranges.append((item, groups))
    return selected_ranges, state


def _unique_coverage_groups(
    item: dict,
    groups: list[dict],
    pending: set[tuple[int, ...]],
    diagnostics: list[dict],
) -> list[dict]:
    unique = []
    for group in groups:
        frames = group.get("frames") or []
        key = tuple(int(frame["frame_index"]) for frame in frames)
        if not key or key in pending:
            diagnostics.append(
                {
                    "range_index": int(item["range_index"]),
                    "mode": COVERAGE_MODE,
                    "visual_type": COVERAGE_CONTRACT.visual_type,
                    "frame_indices": list(key),
                    "timestamps": [round(float(frame["timestamp"]), 4) for frame in frames],
                    "reason": "already_attached",
                }
            )
            continue
        pending.add(key)
        unique.append({**group, "_dedup_key": list(key)})
    return unique


def _artifact_directory(config: dict) -> Path | None:
    if not config.get("visual_handoff_save_artifacts_enabled", False):
        return None
    namespace = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        str(config.get("visual_handoff_artifact_namespace", "videopus_visual_handoff")),
    ).strip("._-")
    path = (
        Path(config.get("run_dir", "."))
        / "artifacts"
        / (namespace or "videopus_visual_handoff")
        / "visuals"
    )
    path.mkdir(parents=True, exist_ok=True)
    return path


def _render_group(
    mode: str,
    group: dict,
    decoded: np.ndarray,
    indices: list[int],
    config: dict,
) -> tuple[Image.Image, dict, str]:
    frames = group["frames"]
    start = float(frames[0]["timestamp"])
    if mode == COVERAGE_MODE:
        timestamps = [round(float(frame["timestamp"]), 4) for frame in frames]
        image = prepare_coverage_collage(decoded, timestamps, config=config)
        anchor = group.get("anchor") or {}
        metadata = {
            "visual_type": COVERAGE_CONTRACT.visual_type,
            "anchor_timestamp": round(float(anchor.get("timestamp", timestamps[0])), 4),
            "timestamps": timestamps,
            "frame_indices": indices,
        }
        return image, metadata, f"{start:.3f}s-{float(frames[-1]['timestamp']):.3f}s"

    image = prepare_detail_budget_frame(decoded[0], config=config)
    metadata = {
        "visual_type": DETAIL_CONTRACT.visual_type,
        "frame_ref": str(frames[0].get("frame_ref") or ""),
        "timestamp": round(start, 4),
        "frame_index": indices[0],
    }
    return image, metadata, f"{start:.3f}s"


def build_range_images(
    selections: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    parameters: dict[str, Any],
    dedup_diagnostics: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build selected source grids for coverage and exact frames for detail."""

    diagnostics = dedup_diagnostics if dedup_diagnostics is not None else []
    selected_ranges, state = _select_image_groups(selections, config, diagnostics)
    if not selected_ranges:
        return []

    profiles = {
        DETAIL_MODE: build_frame_profile(config, DETAIL_MODE),
        COVERAGE_MODE: build_frame_profile(config, COVERAGE_MODE),
    }
    for contract in (DETAIL_CONTRACT, COVERAGE_CONTRACT):
        image_format = str(profiles[contract.value].get("image_format") or "jpeg").strip().lower()
        if image_format not in {"jpg", "jpeg"}:
            raise ValueError(
                f"Visual handoff requires {contract.config_key('image_format')}='jpeg'."
            )

    video_path = str(parameters.get("video_path") or "")
    if not video_path:
        raise ValueError("video_path is required for visual handoff images.")

    # Decode once in selection order. A detail image consumes one frame,
    # while a coverage collage consumes the entire selected source grid.
    frame_indices = [
        max(0, int(frame["frame_index"]))
        for _, groups in selected_ranges
        for group in groups
        for frame in group["frames"]
    ]
    with create_video_reader(video_path, config) as reader:
        decoded = reader.get_batch(frame_indices).asnumpy()

    artifact_dir = _artifact_directory(config)
    ranges = []
    offset = 0
    for selection, groups in selected_ranges:
        images = []
        range_index = int(selection["range_index"])
        mode = str(selection["mode"]).strip().lower()
        contract = COVERAGE_CONTRACT if mode == COVERAGE_MODE else DETAIL_CONTRACT
        returned = state[contract.returned_indices_key]
        profile = profiles[mode]
        quality = max(1, min(100, int(profile.get("jpeg_quality") or 95)))
        for number, group in enumerate(groups, start=1):
            end = offset + len(group["frames"])
            image, metadata, label = _render_group(
                mode, group, decoded[offset:end], frame_indices[offset:end], config
            )
            offset = end
            jpeg_bytes, _, _ = encode_image(image, "jpeg", quality)
            metadata.update(
                width=image.width,
                height=image.height,
                detail=normalize_optional_config(profile.get("vision_detail")),
                jpeg_bytes=jpeg_bytes,
            )
            if artifact_dir is not None:
                path = artifact_dir / f"range_{range_index:02d}_{mode}_{number:02d}_{label}.jpg"
                path.write_bytes(jpeg_bytes)
                metadata["image_rel_path"] = str(path.relative_to(Path(config.get("run_dir", "."))))

            # Retain only successful deliveries across calls and checkpoints.
            key = group.get("_dedup_key")
            if key is not None and key not in returned:
                returned.append(key)
            images.append(metadata)
        ranges.append(
            {
                "range_index": range_index,
                "interval": dict(selection.get("interval") or {}),
                "mode": mode,
                "images": images,
            }
        )
    return ranges


__all__ = [
    "MAX_KEYFRAMES_PER_DETAIL_RANGE",
    "MAX_COVERAGE_COLLAGES_PER_RANGE",
    "COVERAGE_COLLAGE_COLS",
    "COVERAGE_COLLAGE_FRAME_COUNT",
    "COVERAGE_COLLAGE_ROWS",
    "build_range_images",
    "max_detail_keyframes",
    "max_coverage_collages",
    "prepare_detail_budget_frame",
    "prepare_coverage_collage",
    "select_coverage_grid_groups",
]
