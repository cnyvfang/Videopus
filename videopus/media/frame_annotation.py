from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont


GRID_DIVIDER_COLORS = ((255, 36, 36), (57, 255, 20))
GRID_DIVIDER_WIDTH = 4
GRID_DIVIDER_DASH_LENGTH = 22
GRID_DIVIDER_DASH_GAP = 10


def _label_font_size(width: int, height: int) -> int:
    short_side = max(1, min(int(width), int(height)))
    return max(18, min(120, int(round(short_side * 0.075))))


@lru_cache(maxsize=32)
def _label_font(size: int):
    candidates = [
        "DejaVuSans-Bold.ttf",
        "DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/Library/Fonts/Arial.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def annotate_frame_with_label(frame: np.ndarray, label: str | int) -> np.ndarray:
    image = Image.fromarray(np.asarray(frame, dtype=np.uint8)).convert("RGB")
    width, height = image.size
    font_size = _label_font_size(width, height)
    stroke_width = max(2, int(round(font_size / 12)))
    padding = max(4, int(round(font_size * 0.25)))
    text = str(label)

    draw = ImageDraw.Draw(image)
    bbox = draw.textbbox(
        (0, 0),
        text,
        font=_label_font(font_size),
        stroke_width=stroke_width,
    )
    text_width = bbox[2] - bbox[0]
    x = max(padding, (width - text_width) / 2)
    draw.text(
        (x, padding),
        text,
        font=_label_font(font_size),
        fill=(255, 255, 255),
        stroke_width=stroke_width,
        stroke_fill=(0, 0, 0),
    )
    return np.array(image)


def format_timestamp(timestamp: float) -> str:
    return f"{float(timestamp):.2f}s"


def draw_grid_dividers(
    grid_image: np.ndarray,
    rows: int,
    cols: int,
    *,
    colors: tuple[tuple[int, int, int], ...] = GRID_DIVIDER_COLORS,
    line_width: int = GRID_DIVIDER_WIDTH,
    dash_length: int = GRID_DIVIDER_DASH_LENGTH,
    dash_gap: int = GRID_DIVIDER_DASH_GAP,
) -> np.ndarray:
    rows = max(1, int(rows))
    cols = max(1, int(cols))
    if rows <= 1 and cols <= 1:
        return grid_image

    image = np.array(grid_image, dtype=np.uint8, copy=True)
    height, width = image.shape[:2]
    line_width = max(1, int(line_width))
    dash_length = max(1, int(dash_length))
    dash_gap = max(0, int(dash_gap))
    color_values = [np.array(color, dtype=np.uint8) for color in colors]
    if not color_values:
        color_values = [np.array((57, 255, 20), dtype=np.uint8)]

    for row in range(1, rows):
        y = int(round(height * row / rows))
        start = max(0, min(height, y - line_width // 2))
        end = min(height, start + line_width)
        _draw_dashed_divider(
            image,
            start,
            end,
            0,
            width,
            axis="horizontal",
            colors=color_values,
            dash_length=dash_length,
            dash_gap=dash_gap,
        )
    for col in range(1, cols):
        x = int(round(width * col / cols))
        start = max(0, min(width, x - line_width // 2))
        end = min(width, start + line_width)
        _draw_dashed_divider(
            image,
            start,
            end,
            0,
            height,
            axis="vertical",
            colors=color_values,
            dash_length=dash_length,
            dash_gap=dash_gap,
        )
    return image


def _draw_dashed_divider(
    image: np.ndarray,
    line_start: int,
    line_end: int,
    span_start: int,
    span_end: int,
    *,
    axis: str,
    colors: list[np.ndarray],
    dash_length: int,
    dash_gap: int,
) -> None:
    position = span_start
    color_index = 0
    step = dash_length + dash_gap
    while position < span_end:
        dash_end = min(span_end, position + dash_length)
        if axis == "horizontal":
            image[line_start:line_end, position:dash_end, :] = colors[color_index % len(colors)]
        else:
            image[position:dash_end, line_start:line_end, :] = colors[color_index % len(colors)]
        position += step
        color_index += 1


def annotate_frames_with_labels(
    frames: np.ndarray,
    labels,
) -> np.ndarray:
    frame_list = list(frames)
    label_list = [str(label) for label in labels]
    if not frame_list:
        return np.asarray(frames)
    annotated = [
        annotate_frame_with_label(frame, label)
        for frame, label in zip(frame_list, label_list)
    ]
    return np.stack(annotated, axis=0)


def annotate_frames_with_timestamps(
    frames: np.ndarray,
    timestamps: np.ndarray,
) -> np.ndarray:
    return annotate_frames_with_labels(
        frames,
        [format_timestamp(float(timestamp)) for timestamp in timestamps],
    )
