from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Optional

from .config import (
    add_config_cli_arguments,
    apply_config_overrides,
    init_config,
    load_config_overrides,
    parse_config_cli_arguments,
    videopus_general_config,
    videopus_prompts_config,
)

from .agent import VideopusAgent
from .pathing import normalize_output_suffix
from .presentation import write_trajectory_html


general_config = videopus_general_config
_EVAL_ONLY_CONFIG_KEYS = frozenset({"prefetch_workers", "prefetch_buffer_size"})


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="videopus",
        usage="%(prog)s --video_path VIDEO --user_query QUESTION [options]",
        description="Ask a question about a video and save the answer and inspection trajectory.",
    )
    inputs = parser.add_argument_group("Required inputs")
    inputs.add_argument("--video_path", required=True, metavar="VIDEO", help="Local video file.")
    inputs.add_argument(
        "--user_query", required=True, metavar="QUESTION", help="Question about the video."
    )
    parser.add_argument("--subtitle_path", metavar="SRT", help="Optional UTF-8 SRT subtitle file.")
    parser.add_argument(
        "--disable_subtitles",
        action="store_true",
        help="Ignore the supplied subtitle file.",
    )
    parser.add_argument(
        "--output_dir", metavar="DIR", default="./output/videopus/",
        help=(
            "Save prediction.json, trajectory.json and trajectory.html "
            "in a run folder under DIR (default %(default)s)."
        ),
    )
    parser.add_argument(
        "--output_suffix", metavar="NAME", default="", help="Append a label to the run folder name."
    )
    parser.add_argument(
        "--config_path",
        metavar="FILE",
        help="Load a YAML profile by path or bundled filename. Explicit flags take precedence.",
    )
    parser.add_argument("--verbose", action="store_true", help="Print step-by-step logs.")
    add_config_cli_arguments(parser, {
        key: value for key, value in general_config.items()
        if key not in _EVAL_ONLY_CONFIG_KEYS
    })
    return parse_config_cli_arguments(parser, argv)


def build_agent_config(args: argparse.Namespace) -> dict:
    config = dict(general_config)
    config.update(videopus_prompts_config)
    if args.config_path:
        overrides = load_config_overrides(args.config_path)
        config = apply_config_overrides(
            config,
            overrides,
            source=str(args.config_path),
        )
    config = init_config(config, args)
    # Shared YAML profiles may include eval scheduling settings. They are not
    # part of a single-video run and must not enter its runtime configuration.
    for key in _EVAL_ONLY_CONFIG_KEYS:
        config.pop(key, None)
    return config


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    output_root = Path(args.output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    run_id = f"{Path(args.video_path).stem}_{int(time.time())}"
    suffix = normalize_output_suffix(args.output_suffix)
    if suffix:
        run_id = f"{run_id}_{suffix}"
    run_dir = output_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    subtitle_path = None if args.disable_subtitles else args.subtitle_path
    config = build_agent_config(args)
    config["run_dir"] = str(run_dir)
    agent = VideopusAgent(
        config=config,
        video_path=args.video_path,
        subtitle_path=subtitle_path,
        output_dir=str(run_dir),
        verbose=args.verbose,
    )
    trajectory = agent.run(args.user_query)
    payload = trajectory.to_dict()
    (run_dir / "trajectory.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (run_dir / "prediction.json").write_text(
        json.dumps(
            {
                "prediction": payload.get("final_answer", ""),
                "raw_prediction": payload.get("raw_final_answer", ""),
                "videopus_mode": (
                    "temp_native_subtitle" if subtitle_path else "normal"
                ),
                "subtitles_disabled": bool(args.disable_subtitles),
                "subtitle_input_present": bool(subtitle_path),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_trajectory_html(payload, run_dir / "trajectory.html", reader_config=config)
    print(f"Videopus mode: {'temp_native_subtitle' if subtitle_path else 'normal'}")
    print(f"Question: {args.user_query}")
    print(f"Results: {run_dir}")
    print(f"Prediction: {payload.get('final_answer', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
