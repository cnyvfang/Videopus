import math

import numpy as np

from ...config import config_bool
from ...media.frame_annotation import (
    annotate_frames_with_timestamps,
    draw_grid_dividers,
    format_timestamp,
)
from ...media.frame_grid import resize_grid_image as _resize_grid_image
from ...media.image import format_sampled_fps
from ...media.sampling import dedupe_frame_indices
from ...prompting import format_prompt_template


def _timestamp_group_text(
    config: dict,
    timestamp_grid: np.ndarray,
) -> str:
    return format_prompt_template(
        config,
        "TIMESTAMP_CONTENT.GROUP_RANGE_TEMPLATE",
        default="[{start}s - {end}s]\n",
        start=format_timestamp(timestamp_grid[0, 0]).removesuffix("s"),
        end=format_timestamp(timestamp_grid[-1, -1]).removesuffix("s"),
    )


def _visual_input_text(
    duration: float,
    grid_rows: int,
    grid_cols: int,
    sampled_fps: float,
) -> str:
    return (
        f"The video segment is located at {format_timestamp(0.0)} - {format_timestamp(duration)}. "
        "Each frame has its timestamp overlaid at the top center. "
        f"Sampling rate: {format_sampled_fps(sampled_fps)} FPS. "
        f"Each grid image uses {grid_rows} rows x {grid_cols} cols "
        f"({grid_rows * grid_cols} cells, row-major earliest to latest). "
        "Each overview grid image is introduced by an explicit group time range."
    )


def select_overview_grid(config: dict, vr) -> tuple[int, int, dict]:
    grid_rows = max(1, int(config.get("overview_grid_rows", 4)))
    grid_cols = max(1, int(config.get("overview_grid_cols", 2)))
    aspect_aware = config_bool(config.get("overview_grid_aspect_aware"), False)
    orientation_adaptive = config_bool(config.get("overview_grid_orientation_adaptive"), False)
    if not (aspect_aware or orientation_adaptive):
        return (
            grid_rows,
            grid_cols,
            {
                "adaptive": False,
                "grid_rows": grid_rows,
                "grid_cols": grid_cols,
                "cells_per_image": grid_rows * grid_cols,
            },
        )

    probe = vr.get_batch([0]).asnumpy()
    if probe.ndim != 4 or probe.shape[0] != 1:
        raise ValueError(
            "Expected one overview frame for grid selection, got "
            f"shape {getattr(probe, 'shape', None)}."
        )
    height, width = probe.shape[1:3]
    if aspect_aware:
        return _select_aspect_aware_grid(
            height,
            width,
            minimum_cells=int(config.get("overview_grid_adaptive_min_cells", 6)),
            maximum_cells=int(config.get("overview_grid_adaptive_max_cells", 15)),
            minimum_payload_utilization=float(
                config.get("overview_grid_adaptive_min_utilization", 0.90)
            ),
        )
    return _orient_fixed_grid_to_frame(height, width, grid_rows=grid_rows, grid_cols=grid_cols)


def render_overview_grid(
    frames: np.ndarray,
    timestamps: np.ndarray,
    *,
    max_long_side: int,
    max_short_side: int,
) -> np.ndarray:
    """Label each frame before resizing the grid, then draw the dividers."""
    rows, cols = timestamps.shape
    _, height, width, channels = frames.shape
    labeled = annotate_frames_with_timestamps(frames, timestamps.reshape(-1))
    grid = labeled.reshape(rows, cols, height, width, channels)
    grid = grid.transpose(0, 2, 1, 3, 4).reshape(rows * height, cols * width, channels)
    resized = _resize_grid_image(grid, max_long_side=max_long_side, max_short_side=max_short_side)
    return draw_grid_dividers(resized, rows, cols)


def overview_sample_size(
    config: dict,
    total_frames: int,
    duration: float,
    grid_rows: int,
    grid_cols: int,
) -> tuple[int, int, int]:
    """Apply the frame budget and fit short videos to complete grids."""
    requested_frames = int(config.get("overview_num_frames", 64))
    overview_max_fps = float(config.get("overview_max_fps", 1))
    group_size = grid_rows * grid_cols
    fps_limited_frames = max(
        1,
        int(math.ceil(duration * max(overview_max_fps, 1e-6))),
    )
    sample_count = min(requested_frames, fps_limited_frames, total_frames)
    sample_count = max(sample_count, min(3, requested_frames, total_frames))
    sample_count = max(1, sample_count)
    if sample_count >= group_size and sample_count % group_size != 0:
        sample_count = int(np.ceil(sample_count / group_size) * group_size)
        sample_count = min(sample_count, total_frames, requested_frames)
        if sample_count >= group_size and sample_count % group_size != 0:
            sample_count = int(sample_count // group_size * group_size)
    if sample_count < group_size:
        grid_rows = max(1, min(grid_rows, sample_count))
        grid_cols = max(
            1,
            min(grid_cols, int(np.ceil(sample_count / grid_rows))),
        )
        group_size = grid_rows * grid_cols
        if sample_count % group_size != 0:
            sample_count = int(np.ceil(sample_count / group_size) * group_size)

    return sample_count, grid_rows, grid_cols


def _select_aspect_aware_grid(
    frame_height: int,
    frame_width: int,
    *,
    minimum_cells: int = 6,
    maximum_cells: int = 15,
    minimum_payload_utilization: float = 0.90,
) -> tuple[int, int, dict]:
    """Choose a compact grid that fills a square vision tile efficiently."""
    frame_height = max(1, int(frame_height))
    frame_width = max(1, int(frame_width))
    minimum_cells = max(4, int(minimum_cells))
    maximum_cells = max(minimum_cells, int(maximum_cells))
    minimum_payload_utilization = min(
        1.0,
        max(0.0, float(minimum_payload_utilization)),
    )
    frame_aspect = frame_width / frame_height
    maximum_axis = max(2, int(math.ceil(maximum_cells / 2)))
    candidates = []
    for rows in range(2, maximum_axis + 1):
        for cols in range(2, maximum_axis + 1):
            cells = rows * cols
            if cells < minimum_cells or cells > maximum_cells:
                continue
            payload_aspect = cols * frame_aspect / rows
            utilization = min(payload_aspect, 1.0 / payload_aspect)
            candidates.append(
                {
                    "rows": rows,
                    "cols": cols,
                    "cells": cells,
                    "payload_aspect": payload_aspect,
                    "payload_utilization": utilization,
                }
            )
    if not candidates:
        raise ValueError("No valid aspect-aware overview grid candidates.")

    efficient = [
        item
        for item in candidates
        if item["payload_utilization"] + 1e-12 >= minimum_payload_utilization
    ]
    if efficient:
        selected = max(
            efficient,
            key=lambda item: (
                item["cells"],
                item["payload_utilization"],
                -abs(item["rows"] - item["cols"]),
            ),
        )
    else:
        selected = max(
            candidates,
            key=lambda item: (
                item["payload_utilization"],
                item["cells"],
                -abs(item["rows"] - item["cols"]),
            ),
        )
    metadata = {
        "adaptive": True,
        "effective_frame_aspect_ratio": round(float(frame_aspect), 6),
        "grid_rows": int(selected["rows"]),
        "grid_cols": int(selected["cols"]),
        "cells_per_image": int(selected["cells"]),
        "payload_aspect_ratio": round(float(selected["payload_aspect"]), 6),
        "payload_utilization": round(
            float(selected["payload_utilization"]),
            6,
        ),
        "minimum_payload_utilization": float(minimum_payload_utilization),
        "candidate_count": int(len(candidates)),
    }
    return int(selected["rows"]), int(selected["cols"]), metadata


def _orient_fixed_grid_to_frame(
    frame_height: int,
    frame_width: int,
    *,
    grid_rows: int,
    grid_cols: int,
) -> tuple[int, int, dict]:
    """Keep a fixed grid shape but rotate it with the effective frame."""
    frame_height = max(1, int(frame_height))
    frame_width = max(1, int(frame_width))
    rows = max(1, int(grid_rows))
    cols = max(1, int(grid_cols))
    swapped = False
    if rows != cols and frame_height != frame_width:
        frame_is_landscape = frame_width > frame_height
        grid_is_landscape = cols > rows
        if frame_is_landscape != grid_is_landscape:
            rows, cols = cols, rows
            swapped = True
    return (
        rows,
        cols,
        {
            "adaptive": True,
            "strategy": "fixed_cells_orientation_adaptive",
            "effective_frame_aspect_ratio": round(frame_width / frame_height, 6),
            "grid_rows": int(rows),
            "grid_cols": int(cols),
            "cells_per_image": int(rows * cols),
            "orientation_swapped": bool(swapped),
        },
    )


def _overview_frame_indices(
    total_frames: int,
    sample_count: int,
    sample_offset: float = 0.0,
) -> np.ndarray:
    if sample_count <= 0:
        return np.array([], dtype=int)
    if total_frames <= 1:
        return np.zeros(sample_count, dtype=int)

    if sample_count == 1:
        return np.array([int(round((total_frames - 1) / 2))], dtype=int)

    offset = float(sample_offset or 0.0) % 1.0
    if offset == 0.0:
        indices = np.linspace(0, total_frames - 1, sample_count).astype(int)
        return _pin_overview_anchor_frames(indices, total_frames)

    positions = (np.arange(sample_count, dtype=np.float64) + offset) * (
        (total_frames - 1) / sample_count
    )
    indices = _pin_overview_anchor_frames(
        np.clip(np.rint(positions), 0, total_frames - 1).astype(int),
        total_frames,
    )
    first_pass = set(np.linspace(0, total_frames - 1, sample_count).astype(int).tolist())
    if total_frames <= sample_count:
        return indices

    anchors = _overview_anchor_set(total_frames, sample_count)
    adjusted = []
    used = set()
    max_delta = max(2, int(math.ceil(total_frames / sample_count)) + 2)
    for index in indices.tolist():
        if index in anchors:
            adjusted.append(index)
            used.add(index)
            continue
        candidates = [index]
        for delta in range(1, max_delta + 1):
            candidates.extend([index - delta, index + delta])
        chosen = None
        for candidate in candidates:
            if (
                0 <= candidate < total_frames
                and candidate not in first_pass
                and candidate not in used
            ):
                chosen = candidate
                break
        if chosen is None:
            for candidate in candidates:
                if 0 <= candidate < total_frames and candidate not in used:
                    chosen = candidate
                    break
        if chosen is None:
            chosen = index
        adjusted.append(chosen)
        used.add(chosen)
    return dedupe_frame_indices(np.array(adjusted, dtype=int), 0, total_frames - 1)


def _overview_anchor_set(total_frames: int, sample_count: int) -> set[int]:
    if sample_count <= 0 or total_frames <= 0:
        return set()
    middle = int(round((total_frames - 1) / 2))
    if sample_count == 1:
        return {middle}
    if sample_count == 2:
        return {0, total_frames - 1}
    return {0, middle, total_frames - 1}


def _pin_overview_anchor_frames(indices: np.ndarray, total_frames: int) -> np.ndarray:
    indices = np.array(indices, dtype=int, copy=True)
    sample_count = len(indices)
    if sample_count <= 0 or total_frames <= 0:
        return indices
    middle = int(round((total_frames - 1) / 2))
    if sample_count == 1:
        indices[0] = middle
    else:
        indices[0] = 0
        indices[-1] = total_frames - 1
        if sample_count >= 3:
            indices[sample_count // 2] = middle
    indices = np.clip(indices, 0, total_frames - 1)
    if total_frames >= sample_count:
        indices = dedupe_frame_indices(indices, 0, total_frames - 1)
    return indices
