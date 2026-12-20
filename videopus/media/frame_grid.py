from __future__ import annotations

import math

import numpy as np
from PIL import Image

from ..config import config_bool, normalize_optional_config
from ..inspection_modes import (
    COVERAGE_CONTRACT,
    COVERAGE_MODE,
    DETAIL_CONTRACT,
    DETAIL_MODE,
    prompt_terms,
)
from .frame_annotation import draw_grid_dividers


def normalize_inspect_mode(value: str | None, config: dict | None = None) -> str:
    """Translate the advertised names and accept existing internal profile keys."""
    terms = prompt_terms(config)
    mode = str(value or DETAIL_MODE).strip().lower()
    if mode in {"", DETAIL_MODE, terms["detail"]}:
        return DETAIL_MODE
    if mode in {COVERAGE_MODE, terms["coverage"]}:
        return COVERAGE_MODE
    raise ValueError(
        f"Unsupported inspect_video mode: {value!r}. "
        f"Expected {terms['coverage']!r} or {terms['detail']!r}."
    )


def build_frame_profile(config: dict, profile_name: str) -> dict:
    profile_name = normalize_inspect_mode(profile_name)
    coverage = profile_name == COVERAGE_MODE
    contract = COVERAGE_CONTRACT if coverage else DETAIL_CONTRACT
    settings = contract.settings(config)

    def setting(key: str, default):
        # Only coverage inherits the overview profile. Aspect awareness is opt-in.
        if coverage:
            default = config.get(f"overview_{key}", default)
        return settings.get(key, default)

    return {
        "label": profile_name,
        "min_frames": int(setting("min_frames", 3 if coverage else 4)),
        "num_frames": int(setting("num_frames", 64 if coverage else 12)),
        "max_fps": float(setting("max_fps", 1 if coverage else 4)),
        "grid_rows": int(setting("grid_rows", 4 if coverage else 2)),
        "grid_cols": int(setting("grid_cols", 2 if coverage else 1)),
        "grid_aspect_aware": config_bool(settings.get("grid_aspect_aware"), False),
        "grid_max_long_side": int(setting("grid_max_long_side", 512)),
        "grid_max_short_side": int(setting("grid_max_short_side", 512)),
        "vision_detail": normalize_optional_config(setting("vision_detail", "high")),
        "image_format": str(setting("image_format", "jpeg")),
        "jpeg_quality": int(setting("jpeg_quality", 98)),
    }


def _frame_orientation(height: int, width: int) -> str:
    if width > height:
        return "landscape"
    if height > width:
        return "portrait"
    return "square"


def resolve_grid_layout(
    frames: np.ndarray,
    profile: dict,
) -> tuple[int, int, dict]:
    configured_rows = max(1, int(profile["grid_rows"]))
    configured_cols = max(1, int(profile["grid_cols"]))
    rows = configured_rows
    cols = configured_cols

    frame_height = int(frames.shape[1])
    frame_width = int(frames.shape[2])
    frame_orientation = _frame_orientation(frame_height, frame_width)
    aspect_aware = bool(profile.get("grid_aspect_aware"))
    swapped = False
    if aspect_aware and rows != cols and frame_orientation != "square":
        grid_orientation = "landscape" if cols > rows else "portrait"
        if grid_orientation != frame_orientation:
            rows, cols = cols, rows
            swapped = True

    oriented_rows = rows
    oriented_cols = cols
    if len(frames) < rows * cols:
        rows = max(1, min(rows, len(frames)))
        cols = max(1, min(cols, int(math.ceil(len(frames) / rows))))

    return (
        rows,
        cols,
        {
            "aspect_aware": aspect_aware,
            "frame_orientation": frame_orientation,
            "frame_width": frame_width,
            "frame_height": frame_height,
            "configured_rows": configured_rows,
            "configured_cols": configured_cols,
            "oriented_rows": oriented_rows,
            "oriented_cols": oriented_cols,
            "actual_rows": rows,
            "actual_cols": cols,
            "swapped": swapped,
            "reduced_for_frame_count": (rows, cols) != (oriented_rows, oriented_cols),
        },
    )


def resize_grid_image(
    grid_image: np.ndarray,
    *,
    max_long_side: int,
    max_short_side: int,
) -> np.ndarray:
    grid_h, grid_w = grid_image.shape[:2]

    long_side = max(grid_h, grid_w)
    short_side = min(grid_h, grid_w)
    scale = 1.0
    if max_long_side > 0 and long_side > max_long_side:
        scale = max_long_side / long_side
    if max_short_side > 0 and short_side * scale > max_short_side:
        scale = min(scale, max_short_side / short_side)
    if scale >= 1.0:
        return grid_image
    target_width = max(1, int(round(grid_w * scale)))
    target_height = max(1, int(round(grid_h * scale)))
    return np.array(
        Image.fromarray(grid_image).resize(
            (target_width, target_height),
            Image.BICUBIC,
        )
    )


def make_grid_images(
    frames: np.ndarray,
    timestamps: np.ndarray,
    profile: dict,
) -> tuple[list[np.ndarray], np.ndarray, dict]:
    rows, cols, grid_layout = resolve_grid_layout(frames, profile)
    group_size = rows * cols
    frame_list = list(frames)
    timestamp_list = [float(timestamp) for timestamp in timestamps]
    while len(frame_list) % group_size != 0:
        frame_list.append(frame_list[-1])
        timestamp_list.append(timestamp_list[-1])
    frame_array = np.stack(frame_list, axis=0)
    timestamp_array = np.array(timestamp_list, dtype=np.float32)
    groups = len(frame_array) // group_size
    _, height, width, channels = frame_array.shape
    timestamp_grids = timestamp_array.reshape(groups, rows, cols)
    grids = frame_array.reshape(
        groups,
        rows,
        cols,
        height,
        width,
        channels,
    )
    grids = grids.transpose(0, 1, 3, 2, 4, 5).reshape(
        groups,
        rows * height,
        cols * width,
        channels,
    )
    max_long_side = int(profile.get("grid_max_long_side", 0) or 0)
    max_short_side = int(profile.get("grid_max_short_side", 0) or 0)
    output = []
    for grid in grids:
        resized = resize_grid_image(
            grid,
            max_long_side=max_long_side,
            max_short_side=max_short_side,
        )
        output.append(draw_grid_dividers(resized, rows, cols))
    return output, timestamp_grids, grid_layout
