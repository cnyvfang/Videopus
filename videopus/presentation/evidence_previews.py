"""Build display-only previews of the visual evidence attached to tool results."""

import base64
import io
import json
import logging
import math
from pathlib import Path
from typing import Any

from ..config import videopus_general_config
from ..inspection_modes import COVERAGE_CONTRACT, DETAIL_CONTRACT

logger = logging.getLogger(__name__)


def _flat(values: Any) -> list:
    if isinstance(values, list):
        return [item for value in values for item in _flat(value)]
    return [] if values is None else [values]


def _image_urls(value: Any) -> list[str]:
    if isinstance(value, list):
        return [url for item in value for url in _image_urls(item)]
    if not isinstance(value, dict):
        return []
    if value.get("type") in {"input_image", "image_url"}:
        url = value.get("image_url", "")
        return [url.get("url", "") if isinstance(url, dict) else url]
    return _image_urls(value.get("content", []))


def build_evidence_previews(
    trajectory: dict, output_dir: Path, *, reader_config: dict | None = None
) -> dict:
    """Keep derived image data separate from the recorded/model-visible payload.

    Prefer recorded image bytes. When historical logs omit them, reconstruct only
    the attached frames from the local video. A missing video never blocks export.
    """
    delivered = {}
    records = [step.get("main_agent", {}) for step in trajectory.get("steps", [])]
    records.append(trajectory.get("final_response_record") or {})
    for record in records:
        request = record.get("request", [])
        if not isinstance(request, list):
            continue
        for item in request:
            if not isinstance(item, dict) or item.get("type") != "function_call_output":
                continue
            value = item.get("output", [])
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    continue
            delivered[item.get("call_id", "")] = _image_urls(value)

    result = {}
    reader = None
    video_path = Path(trajectory.get("video_path") or "")
    if not video_path.is_absolute():
        video_path = output_dir / video_path
    can_decode = video_path.is_file()
    try:
        for step_index, step in enumerate(trajectory.get("steps", [])):
            key = str(step.get("action", {}).get("id") or f"step-{step_index}")
            response = step.get("sub_agent", {}).get("response") or {}
            groups = [
                (group, kind)
                for contract, kind in ((COVERAGE_CONTRACT, "grid"), (DETAIL_CONTRACT, "frame"))
                for group in response.get(contract.attached_images_key, [])
            ]
            groups.sort(key=lambda entry: entry[0].get("range_index", 0))
            previews = []
            for group, kind in groups:
                range_index = group.get("range_index", 1)
                per_range = response.get("per_range", [])
                range_response = per_range[range_index - 1] if 0 < range_index <= len(per_range) else {}
                sources = range_response.get("image_previews", [])
                for image in group.get("images", []):
                    if image.get("attached") is False:
                        continue
                    times = (image.get("timestamps", []) if kind == "grid"
                             else [image.get("timestamp")])
                    times = [float(t) for t in _flat(times) if math.isfinite(float(t))]
                    source = next((p for p in sources if times and
                                   [round(float(t), 4) for t in _flat(p.get("timestamps"))]
                                   == [round(t, 4) for t in times]), {})
                    frame_refs = _flat(source.get("frame_refs"))
                    preview = {
                        "kind": kind, "range_index": range_index,
                        "reference": image.get("grid_ref") or image.get("frame_ref")
                        or (source.get("grid_ref", "") if kind == "grid"
                            else frame_refs[0] if len(frame_refs) == 1 else ""),
                        "timestamps": times, "frame_grid": "2x2" if kind == "grid" else "1x1",
                        "reconstructed": False,
                    }
                    urls = delivered.get(key, [])
                    url = urls[len(previews)] if len(previews) < len(urls) else ""
                    if isinstance(url, str) and url and "[omitted]" not in url:
                        preview["image_url"] = url
                    else:
                        saved = image.get("image_path") or image.get("image_rel_path")
                        if saved:
                            path = Path(saved)
                            if not path.is_absolute():
                                path = output_dir / path
                            if path.is_file():
                                mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
                                preview["image_url"] = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
                    if not preview.get("image_url") and times and can_decode:
                        try:
                            from ..media.video_reader import create_video_reader
                            from ..tools.inspect_video.visual_evidence import (
                                prepare_coverage_collage,
                                prepare_detail_budget_frame,
                            )

                            if reader is None:
                                reader = create_video_reader(str(video_path), reader_config or videopus_general_config)
                            recorded_indices = _flat(image.get("frame_indices") or source.get("frame_indices"))
                            if kind == "frame" and image.get("frame_index") is not None:
                                recorded_indices = [image["frame_index"]]
                            indices = (recorded_indices if len(recorded_indices) == len(times)
                                       else [round(t * reader.get_avg_fps()) for t in times])
                            if any(index < 0 or index >= len(reader) for index in indices):
                                raise ValueError("Recorded evidence is outside the source video")
                            frames = reader.get_batch(indices).asnumpy()
                            contract = COVERAGE_CONTRACT if kind == "grid" else DETAIL_CONTRACT
                            profile = range_response.get("profile", {})
                            config = {contract.config_key(name): value for name, value in profile.items()}
                            if kind == "grid":
                                raster = prepare_coverage_collage(frames, times, config=config)
                            else:
                                raster = prepare_detail_budget_frame(frames[0], config=config)
                            buffer = io.BytesIO()
                            raster.save(buffer, format="JPEG", quality=int(profile.get("jpeg_quality", 98)))
                            preview["image_url"] = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
                            preview["width"], preview["height"] = raster.size
                            preview["reconstructed"] = True
                        except Exception as exc:
                            can_decode = False
                            logger.warning("Evidence preview unavailable for %s: %s", video_path, exc)
                    previews.append(preview)
            if previews:
                result[key] = previews
    finally:
        if reader is not None:
            reader.close()
    return result
