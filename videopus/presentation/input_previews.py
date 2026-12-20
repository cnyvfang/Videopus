"""Portable images for the overview and inspected-frame preview buttons."""

import base64
import io
import logging
from pathlib import Path

from ..config import videopus_general_config
from .evidence_previews import _flat, _image_urls

logger = logging.getLogger(__name__)


def preview_key(preview: dict) -> str:
    times = ",".join(f"{float(t):.4f}" for t in _flat(preview.get("timestamps")))
    refs = ",".join(str(ref) for ref in _flat(preview.get("frame_refs")))
    return f"{preview.get('frame_grid', '')}|{times}|{refs}"


def build_input_previews(
    trajectory: dict, output_dir: Path, *, reader_config: dict | None = None
) -> dict:
    """Embed saved images or local reconstructions; never rely on file:// canvas reads."""
    sources = []
    for step in trajectory.get("steps", []):
        main = step.get("main_agent", {})
        overview = main.get("overview") or {}
        sources.append((overview.get("image_previews", []), {}, _image_urls(main.get("request", []))))
        sub = step.get("sub_agent", {})
        requests = (sub.get("request") or {}).get("per_range", [])
        responses = (sub.get("response") or {}).get("per_range", [])
        for index, response in enumerate(responses or requests):
            request = requests[index] if index < len(requests) else {}
            sources.append((response.get("image_previews") or request.get("image_previews", []),
                            response.get("profile") or request.get("profile", {}),
                            _image_urls(request.get("input", []))))

    # A follow-up may be answered directly, with no tool steps. Its global
    # sampling is recorded on the final response and still needs portable images.
    final = trajectory.get("final_response_record") or {}
    sources.append(((final.get("overview") or {}).get("image_previews", []), {},
                    _image_urls(final.get("request", []))))

    result = {}
    reader = None
    video_path = Path(trajectory.get("video_path") or "")
    if not video_path.is_absolute():
        video_path = output_dir / video_path
    can_decode = video_path.is_file()
    try:
        for previews, profile, urls in sources:
            for index, preview in enumerate(previews):
                key = preview_key(preview)
                if key in result:
                    continue
                entry = {"reconstructed": False}
                url = urls[index] if index < len(urls) else ""
                if isinstance(url, str) and url and "[omitted]" not in url:
                    entry["image_url"] = url
                else:
                    saved = preview.get("image_path") or preview.get("image_rel_path")
                    if saved:
                        path = Path(saved)
                        if not path.is_absolute():
                            path = output_dir / path
                        if path.is_file():
                            mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
                            entry["image_url"] = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
                times = [float(t) for t in _flat(preview.get("timestamps"))]
                if not entry.get("image_url") and times and can_decode:
                    try:
                        from PIL import Image
                        import numpy as np
                        from ..media.frame_annotation import annotate_frames_with_labels, annotate_frames_with_timestamps
                        from ..media.frame_grid import make_grid_images
                        from ..media.video_reader import create_video_reader

                        if reader is None:
                            reader = create_video_reader(str(video_path), reader_config or videopus_general_config)
                        indices = _flat(preview.get("frame_indices"))
                        if len(indices) != len(times):
                            indices = [round(t * reader.get_avg_fps()) for t in times]
                        if any(i < 0 or i >= len(reader) for i in indices):
                            raise ValueError("Recorded preview is outside the source video")
                        frames = reader.get_batch(indices).asnumpy()
                        refs = _flat(preview.get("frame_refs"))
                        frames = (annotate_frames_with_labels(frames, refs) if len(refs) == len(times)
                                  else annotate_frames_with_timestamps(frames, np.array(times)))
                        rows, cols = [int(v) for v in preview.get("frame_grid", "1x1").lower().split("x")]
                        grids, _, _ = make_grid_images(frames, np.array(times), {
                            **profile, "grid_rows": rows, "grid_cols": cols, "grid_aspect_aware": False,
                            "grid_max_long_side": profile.get("grid_max_long_side", 1280),
                            "grid_max_short_side": profile.get("grid_max_short_side", 768),
                        })
                        buffer = io.BytesIO()
                        Image.fromarray(grids[0]).save(buffer, format="JPEG", quality=int(profile.get("jpeg_quality", 98)))
                        entry["image_url"] = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
                        entry["reconstructed"] = True
                    except Exception as exc:
                        can_decode = False
                        logger.warning("Input preview unavailable for %s: %s", video_path, exc)
                result[key] = entry
    finally:
        if reader is not None:
            reader.close()
    return result
