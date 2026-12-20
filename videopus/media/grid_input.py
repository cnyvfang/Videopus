"""Encode model inputs and their matching trajectory previews."""

import base64
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .frame_annotation import format_timestamp
from .image import encode_image, format_sampled_fps


@dataclass(frozen=True)
class GridImageEncoder:
    image_format: str
    jpeg_quality: int
    vision_detail: str | None
    run_dir: Path
    preview_dir: Path | None
    preview_prefix: str

    def encode(
        self,
        index: int,
        grid: np.ndarray,
        timestamps: np.ndarray,
        sampled_fps: float,
        *,
        layout: dict | None = None,
        references: dict | None = None,
    ) -> tuple[dict, dict]:
        """Return a Chat image part and a preview of the same encoded bytes."""
        data, mime_type, extension = encode_image(
            Image.fromarray(grid).convert("RGB"), self.image_format, self.jpeg_quality
        )
        encoded = base64.b64encode(data).decode("ascii")
        image_url = {"url": f"data:{mime_type};base64,{encoded}"}
        if self.vision_detail is not None:
            image_url["detail"] = self.vision_detail

        rows = timestamps.tolist()
        preview = {
            "start": format_timestamp(timestamps[0, 0]).removesuffix("s"),
            "end": format_timestamp(timestamps[-1, -1]).removesuffix("s"),
            "frame_grid": f"{timestamps.shape[0]}x{timestamps.shape[1]}",
            "frame_cells": int(timestamps.size),
            **(layout or {}),
            "timestamps": [[round(float(t), 4) for t in row] for row in rows],
            "timestamp_matrix": "\n".join(
                "  ".join(format_timestamp(float(t)) for t in row) for row in rows
            ),
            "sampled_fps": format_sampled_fps(sampled_fps),
            **(references or {}),
        }
        if self.preview_dir is not None:
            path = self.preview_dir / f"{self.preview_prefix}_grid_{index:02d}.{extension}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            preview["image_path"] = str(path)
            try:
                preview["image_rel_path"] = str(path.relative_to(self.run_dir))
            except ValueError:
                preview["image_rel_path"] = str(path)
        return {"type": "image_url", "image_url": image_url}, preview
