import math
from pathlib import Path

import numpy as np

from ...config import config_bool, normalize_optional_config
from ...content import chat_content_to_responses_content
from ...media.grid_input import GridImageEncoder
from ...media.image import format_sampled_fps
from ...media.sampling import sampled_fps as sampling_rate
from ...prompting import format_prompt_template
from .sampling import (
    _overview_frame_indices,
    _timestamp_group_text,
    _visual_input_text,
    overview_sample_size,
    render_overview_grid,
    select_overview_grid,
)


def _render_overview_grids(
    config: dict,
    vr,
    frame_index_grids: np.ndarray,
    timestamp_grids: np.ndarray,
) -> tuple[list[np.ndarray], tuple[int, int, int]]:
    """Decode one grid at a time to bound peak memory for long videos."""
    grid_rows, grid_cols = timestamp_grids.shape[1:]
    group_size = grid_rows * grid_cols
    sample_count = timestamp_grids.size
    max_long_side = int(config.get("overview_grid_max_long_side", 512))
    max_short_side = int(config.get("overview_grid_max_short_side", 0) or 0)
    resized_grid_images = []
    actual_n = 0
    frame_shape = None
    for group_indices, timestamp_grid in zip(frame_index_grids, timestamp_grids):
        group_frames = vr.get_batch(group_indices).asnumpy()
        if group_frames.ndim != 4 or int(group_frames.shape[0]) != group_size:
            raise ValueError(
                f"Expected {group_size} overview frames for one grid, got "
                f"shape {getattr(group_frames, 'shape', None)}."
            )
        shape = group_frames.shape[1:]
        if frame_shape is None:
            frame_shape = shape
        elif frame_shape != shape:
            raise ValueError(
                "Overview frame dimensions changed between sampled grids: "
                f"expected {frame_shape}, got {shape}."
            )
        resized_grid_images.append(
            render_overview_grid(
                group_frames,
                timestamp_grid,
                max_long_side=max_long_side,
                max_short_side=max_short_side,
            )
        )
        actual_n += group_size
    if actual_n != sample_count or frame_shape is None:
        raise ValueError(f"Expected {sample_count} overview frames, got {actual_n}.")

    return resized_grid_images, frame_shape


def build_overview_input_content(config: dict, parameters: dict) -> tuple[list[dict], dict]:
    """Build full-video overview content for the first main-agent user message."""
    vr = parameters["vr"]
    video_fps = float(vr.get_avg_fps())
    total_frames = len(vr)
    duration = round(total_frames / video_fps, 2)
    if total_frames <= 0:
        raise ValueError("Video has no decodable frames.")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Invalid overview duration: {duration}.")

    grid_rows, grid_cols, grid_selection = select_overview_grid(config, vr)
    sample_count, grid_rows, grid_cols = overview_sample_size(
        config, total_frames, duration, grid_rows, grid_cols
    )
    group_size = grid_rows * grid_cols
    sample_offset = float(parameters.get("sample_offset") or 0.0)
    frame_indices = _overview_frame_indices(total_frames, sample_count, sample_offset)
    sampled_timestamps = np.array(
        [frame_index / video_fps for frame_index in frame_indices],
        dtype=np.float64,
    )
    sampled_fps = sampling_rate(sample_count, duration)
    if sample_count % group_size != 0:
        raise ValueError(
            f"Overview sample count {sample_count} is not divisible by grid size {group_size}."
        )
    timestamp_grids = sampled_timestamps.reshape(-1, grid_rows, grid_cols)
    frame_index_grids = np.asarray(frame_indices, dtype=int).reshape(
        -1,
        group_size,
    )
    grid_images, (height, width, _) = _render_overview_grids(
        config, vr, frame_index_grids, timestamp_grids
    )

    visual_input = _visual_input_text(
        duration,
        grid_rows,
        grid_cols,
        sampled_fps,
    )
    query = str(parameters.get("query") or "").strip()
    question = str(parameters.get("question") or "").strip()
    prompt_subject = query or question or "No specific query provided."
    prompt_text = format_prompt_template(
        config,
        "MAIN_AGENT.OVERVIEW_DIRECT_ANALYSIS_PROMPT",
        agent_name="overview_input",
        query=prompt_subject,
        question=question,
        visual_input=visual_input,
    )

    content = [{"type": "text", "text": prompt_text}]
    image_previews = []
    run_dir = Path(str(config.get("run_dir") or "."))
    preview_dir = None
    if config_bool(config.get("image_previews_save_enabled"), False):
        preview_dir = Path(
            str(parameters.get("preview_dir") or (run_dir / "artifacts" / "overview"))
        )
    encoder = GridImageEncoder(
        image_format=str(config.get("overview_image_format", "jpeg")),
        jpeg_quality=int(config.get("overview_jpeg_quality", 98)),
        vision_detail=normalize_optional_config(config.get("overview_vision_detail", "high")),
        run_dir=run_dir,
        preview_dir=preview_dir,
        preview_prefix=str(parameters.get("preview_prefix") or "overview"),
    )
    for index, (grid, timestamps) in enumerate(zip(grid_images, timestamp_grids), start=1):
        image, preview = encoder.encode(index, grid, timestamps, sampled_fps)
        image_previews.append(preview)
        content.append({"type": "text", "text": _timestamp_group_text(config, timestamps)})
        content.append(image)

    metadata = {
        "source": "overview_input",
        "attached_frame_count": int(sample_count),
        "attached_image_count": len(grid_images),
        "sample_offset": sample_offset,
        "sample_start_seconds": 0.0,
        "sample_end_seconds": duration,
        "sampling_selection": {"adaptive": False},
        "sampled_fps": format_sampled_fps(sampled_fps),
        "grid_rows": int(grid_rows),
        "grid_cols": int(grid_cols),
        "grid_selection": grid_selection,
        "effective_frame_width": int(width),
        "effective_frame_height": int(height),
        "image_previews": image_previews,
    }
    return chat_content_to_responses_content(content), metadata
