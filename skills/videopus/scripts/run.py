# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = [
#     "videopus @ git+https://github.com/cnyvfang/Videopus.git@d6124c52ec3d2e1cf01b9f8ca4248b13fb85d9d5",
#     "av",
# ]
# ///
"""Expose Videopus visual inputs to an image-capable agent, or run the full CLI."""

import argparse
import json
import math
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from videopus.config import videopus_general_config, videopus_prompts_config
from videopus.inspection_modes import prompt_mode_name
from videopus.media.video_reader import create_video_reader
from videopus.tools.inspect_video.clip import _build_clip_content
from videopus.tools.inspect_video.ranges import _normalize_ranges
from videopus.tools.overview import build_overview_input_content


def view(mode, start, end, previews):
    # Keep the frame-to-time mapping without passing base64 images through stdout.
    fields = ("timestamps", "grid_ref", "frame_refs")
    images = [
        {"file": p["image_rel_path"], **{key: p[key] for key in fields if key in p}}
        for p in previews
    ]
    return {"mode": mode, "start": start, "end": end, "images": images}


def normalize_ranges(config, duration, requests):
    ranges = []
    for mode, start, end in requests:
        start, end = float(start), float(end)
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError("Use finite times in seconds with 0 <= start < end.")
        ranges.append({"mode": mode, "start": start, "end": end})
    return _normalize_ranges({"ranges": ranges}, duration=duration, config=config)


def inspect_ranges(config, video, ranges):
    def inspect(indexed_range):
        index, item = indexed_range
        # Each concurrent seek needs its own reader.
        with create_video_reader(video, config) as reader:
            clip = _build_clip_content(
                config, reader,
                question="",
                start_time=item["start"],
                end_time=item["end"],
                profile_name=item["mode"],
                preview_dir=config["run_dir"],
                preview_prefix=f"range_{index:02d}",
            )
        mode = prompt_mode_name(item["mode"], config)
        return view(mode, clip.start_time, clip.end_time, clip.image_previews)

    # Bound memory when decoding several high-resolution clips on a laptop.
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(inspect, enumerate(ranges, start=1)))


def sample(args):
    video = args.video_path.expanduser().resolve()
    if not video.is_file():
        raise ValueError(f"Expected a local video file: {video}")
    config = {
        **videopus_general_config,
        **videopus_prompts_config,
        "prompt_mode": "latest",
        "video_reader_backend": "pyav",
        "image_previews_save_enabled": True,
    }
    with create_video_reader(str(video), config) as reader:
        duration = round(len(reader) / reader.get_avg_fps(), 2)
        ranges = None
        if args.command == "inspect":
            ranges = normalize_ranges(config, duration, args.ranges)
        elif args.frames is not None:
            if args.frames <= 0:
                raise ValueError("--frames must be positive.")
            config["overview_num_frames"] = args.frames

        parent = args.output_dir
        if parent:
            parent = parent.expanduser().resolve()
            parent.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="videopus-", dir=parent)).resolve()
        config["run_dir"] = str(directory)
        if ranges is None:
            _, meta = build_overview_input_content(
                config, {"vr": reader, "preview_dir": directory}
            )
            views = [view("overview", 0, duration, meta["image_previews"])]
    if ranges is not None:
        views = inspect_ranges(config, str(video), ranges)

    result = {"directory": str(directory), "duration_seconds": duration, "views": views}
    manifest = json.dumps(result, ensure_ascii=False, indent=2)
    (directory / "manifest.json").write_text(manifest + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


def main(argv):
    if argv[:1] == ["ask"]:
        from videopus.cli import main as ask

        return ask(argv[1:])

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    overview = commands.add_parser("overview", help="Sample timestamped full-video grids.")
    overview.add_argument("--frames", type=int, help="Override the overview frame budget.")
    inspect = commands.add_parser("inspect", help="Sample one or more intervals.")
    inspect.add_argument(
        "--range", dest="ranges", action="append", nargs=3, required=True,
        metavar=("MODE", "START", "END"), help="Repeat for coverage or detail, in seconds.",
    )
    for command in (overview, inspect):
        command.add_argument("--video_path", type=Path, required=True)
        command.add_argument("--output_dir", type=Path, help="Parent directory (default: temp).")
    commands.add_parser("ask", help="Run Videopus with a model endpoint. See ask --help.")
    args = parser.parse_args(argv)
    try:
        sample(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
