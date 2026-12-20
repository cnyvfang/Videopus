"""Build the independent visual input for one inspection range."""

import math
from pathlib import Path
from typing import NamedTuple

import numpy as np

from ...config import config_bool, normalize_optional_config
from ...inspection_modes import COVERAGE_MODE, DETAIL_MODE
from ...media.frame_annotation import annotate_frames_with_labels, format_timestamp
from ...media.frame_grid import (
    build_frame_profile,
    make_grid_images,
    normalize_inspect_mode,
)
from ...media.grid_input import GridImageEncoder
from ...media.sampling import sampled_fps as sampling_rate
from ...media.sampling import uniform_clip_frame_indices
from .prompts import build_clip_prompts


class ClipContent(NamedTuple):
    start_time: float
    end_time: float
    instructions: str
    content: list[dict]
    profile: dict
    image_previews: list[dict]
    frame_count: int
    image_count: int


def _padded_grid_matrix(
    values,
    *,
    shape: tuple[int, int, int],
    dtype,
) -> np.ndarray:
    flat = list(values)
    if not flat:
        raise ValueError("Cannot build frame-reference metadata without frames.")
    required = int(np.prod(shape))
    while len(flat) < required:
        flat.append(flat[-1])
    return np.array(flat[:required], dtype=dtype).reshape(shape)


def _frame_reference_header_text(
    timestamp_grid: np.ndarray,
    frame_ref_grid: np.ndarray,
    *,
    grid_ref: str | None = None,
) -> str:
    grid_header = f"Grid: {grid_ref}\n" if grid_ref else ""
    if int(timestamp_grid.size) == 1:
        return (
            f"{grid_header}Frame: {frame_ref_grid.reshape(-1)[0]} | "
            f"Timestamp: {format_timestamp(timestamp_grid.reshape(-1)[0])}"
        )
    rows = []
    for refs, timestamps in zip(frame_ref_grid.tolist(), timestamp_grid.tolist()):
        rows.append(
            " | ".join(
                f"{frame_ref} @ {format_timestamp(float(timestamp))}"
                for frame_ref, timestamp in zip(refs, timestamps)
            )
        )
    return grid_header + "Frame references with timestamps (grid row-major):\n" + "\n".join(rows)


def _build_clip_content(
    config: dict,
    vr,
    question: str,
    start_time: float,
    end_time: float,
    range_query: str = "",
    profile_name: str = DETAIL_MODE,
    mode_degradation: dict | None = None,
    preview_dir: str | Path | None = None,
    preview_prefix: str = "range",
) -> ClipContent:
    profile = build_frame_profile(config, profile_name)
    mode = normalize_inspect_mode(profile["label"])
    fps = vr.get_avg_fps()
    duration = round(len(vr) / fps, 2)
    start_time = max(0.0, float(start_time))
    end_time = min(duration, float(end_time))
    if end_time <= start_time:
        raise ValueError(
            f"Invalid inspect_video range: start={format_timestamp(start_time)}, end={format_timestamp(end_time)}."
        )

    start_frame = max(0, min(int(start_time * fps), len(vr) - 1))
    end_frame = max(start_frame, min(int(end_time * fps), len(vr) - 1))
    clip_frame_count = end_frame - start_frame + 1
    target_frames = max(1, int(profile["num_frames"]))
    max_fps = max(float(profile["max_fps"]), 1e-6)
    fps_limited_frames = max(1, int(math.ceil((end_time - start_time) * max_fps)))
    num_frames = min(target_frames, fps_limited_frames, clip_frame_count)
    num_frames = max(num_frames, min(3, target_frames, clip_frame_count))
    num_frames = max(
        1, min(max(int(profile["min_frames"]), num_frames), target_frames, clip_frame_count)
    )
    frame_indices = uniform_clip_frame_indices(start_frame, end_frame, num_frames)
    cur_timestamps = np.array(
        [frame_index / fps for frame_index in frame_indices],
        dtype=np.float64,
    )
    sampled_fps = sampling_rate(len(frame_indices), end_time - start_time)
    frames = vr.get_batch(frame_indices).asnumpy()
    frame_refs = [f"F{index + 1:03d}" for index in range(len(frame_indices))]
    if mode == COVERAGE_MODE:
        frames = annotate_frames_with_labels(frames, frame_refs)
    grid_images, timestamp_grids, grid_layout = make_grid_images(
        frames,
        cur_timestamps,
        profile,
    )
    grid_shape = timestamp_grids.shape
    frame_ref_grids = _padded_grid_matrix(frame_refs, shape=grid_shape, dtype=object)
    frame_index_grids = _padded_grid_matrix(frame_indices, shape=grid_shape, dtype=np.int64)
    profile = {
        **profile,
        "configured_grid_rows": int(grid_layout["configured_rows"]),
        "configured_grid_cols": int(grid_layout["configured_cols"]),
        "grid_rows": int(grid_layout["actual_rows"]),
        "grid_cols": int(grid_layout["actual_cols"]),
        "grid_layout": grid_layout,
        "effective_frame_width": int(frames.shape[2]),
        "effective_frame_height": int(frames.shape[1]),
    }

    instructions, instruct_prompt = build_clip_prompts(
        config,
        question,
        range_query,
        profile,
        start_time,
        end_time,
        sampled_fps,
        mode_degradation,
    )
    content = [{"type": "text", "text": instruct_prompt}]
    save_previews = preview_dir and config_bool(config.get("image_previews_save_enabled"), False)
    encoder = GridImageEncoder(
        image_format=str(profile.get("image_format", "jpeg")),
        jpeg_quality=int(profile.get("jpeg_quality", 98)),
        vision_detail=normalize_optional_config(profile.get("vision_detail")),
        run_dir=Path(config.get("run_dir", ".")) if save_previews else Path("."),
        preview_dir=Path(preview_dir) if save_previews else None,
        preview_prefix=preview_prefix,
    )
    layout = {
        "grid_layout": grid_layout,
        "effective_frame_width": profile["effective_frame_width"],
        "effective_frame_height": profile["effective_frame_height"],
    }
    image_previews = []
    grids = zip(grid_images, timestamp_grids, frame_ref_grids, frame_index_grids)
    for index, (grid, timestamps, refs, indices) in enumerate(grids, start=1):
        references = {"frame_refs": refs.tolist(), "frame_indices": indices.tolist()}
        if mode == COVERAGE_MODE:
            references["grid_ref"] = f"G{index:03d}"
        image, preview = encoder.encode(
            index,
            grid,
            timestamps,
            sampled_fps,
            layout=layout,
            references=references,
        )
        image_previews.append(preview)
        header = _frame_reference_header_text(timestamps, refs, grid_ref=preview.get("grid_ref"))
        content.append({"type": "text", "text": header})
        content.append(image)

    return ClipContent(
        start_time,
        end_time,
        instructions,
        content,
        profile,
        image_previews,
        len(frames),
        len(grid_images),
    )
