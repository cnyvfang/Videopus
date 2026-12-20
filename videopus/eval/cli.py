"""Command-line interface for benchmark evaluation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..config import (
    add_config_cli_arguments,
    parse_cli_config_value,
    parse_config_cli_arguments,
    videopus_general_config,
)
from .benchmarks import BENCHMARK_CHOICES
from .runner import build_eval_config, run_evaluation


DEFAULT_REFUSAL_REQUEUE_ATTEMPTS = 3


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="videopus-eval",
        usage="%(prog)s [--benchmark NAME] [--benchmark_root DIR] [options]",
        description="Evaluate Videopus on supported video benchmarks.",
    )
    parser.add_argument(
        "--benchmark",
        choices=BENCHMARK_CHOICES,
        default="lvbench",
        help="Benchmark to evaluate (default %(default)s).",
    )
    parser.add_argument("--benchmark_root", type=Path, metavar="DIR", help="Dataset directory.")
    parser.add_argument("--split", default="", help="Override the benchmark's default split.")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="LVBench dataset override (.parquet, .json, or .jsonl).",
    )
    parser.add_argument(
        "--video_dir",
        type=Path,
        default=None,
        help="LVBench video directory override.",
    )
    parser.add_argument(
        "--output_dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Save results.csv and summary.json in a run folder under DIR "
            "(default ./eval/<benchmark>/). With --resume, DIR may be an existing run."
        ),
    )
    parser.add_argument(
        "--output_suffix", default="", metavar="NAME", help="Append a label to the run folder name."
    )
    parser.add_argument(
        "--sample_file", type=Path, metavar="CSV", help="Select samples by uid and optional key."
    )
    parser.add_argument("--limit", type=int, metavar="N", help="Evaluate at most N questions.")
    parser.add_argument(
        "--sample_strategy",
        choices=("first", "uniform"),
        default="first",
        help="Take the first N or evenly spaced samples when using --limit.",
    )
    parser.add_argument("--start", type=int, default=0, metavar="N", help="Skip the first N samples.")
    parser.add_argument(
        "--workers", type=int, default=1, metavar="N", help="Concurrent questions (default %(default)s)."
    )
    parser.add_argument(
        "--prefetch_workers",
        type=int,
        default=None,
        help="Extra background preparation workers; also uses idle eval capacity (0 disables).",
    )
    parser.add_argument(
        "--prefetch_buffer_size",
        type=parse_cli_config_value,
        default=None,
        help="Maximum additional prepared/preparing samples (null uses --workers).",
    )
    parser.add_argument("--uids", default="", help="Comma-separated question IDs.")
    parser.add_argument("--keys", default="", help="Comma-separated video keys.")
    parser.add_argument(
        "--resume", action="store_true", help="Reuse completed samples from a matching run."
    )
    parser.add_argument("--verbose", action="store_true", help="Print step-by-step logs.")
    subtitles = parser.add_mutually_exclusive_group()
    subtitles.add_argument(
        "--disable_subtitles",
        action="store_true",
        default=None,
        help="Disable subtitles (the default for Video-MME).",
    )
    subtitles.add_argument(
        "--enable_subtitles",
        action="store_false",
        dest="disable_subtitles",
        default=None,
        help="Load available subtitles (opt in for Video-MME).",
    )
    parser.add_argument(
        "--debug_concurrency", action="store_true", help="Log active workers as questions start and finish."
    )
    parser.add_argument(
        "--gateway_error_requeue_attempts", type=int, default=3, metavar="N",
        help="Retries per question for recognized gateway errors (default %(default)s).",
    )
    parser.add_argument(
        "--refusal_requeue_attempts", type=int, default=DEFAULT_REFUSAL_REQUEUE_ATTEMPTS,
        metavar="N", help="Retries for refusals or missing answer tags (default %(default)s).",
    )
    parser.add_argument("--no_html", action="store_true", help="Skip trajectory HTML files.")
    parser.add_argument(
        "--skip_video_validation", action="store_true", help="Skip the initial full-split video check."
    )
    parser.add_argument(
        "--config_path",
        metavar="FILE",
        help="Load a YAML profile by path or bundled filename. Explicit flags take precedence.",
    )
    add_config_cli_arguments(parser, videopus_general_config)
    args = parse_config_cli_arguments(parser, argv)
    if args.disable_subtitles is None:
        args.disable_subtitles = args.benchmark == "videomme"
    config = build_eval_config(args)
    args.prefetch_workers = config["prefetch_workers"]
    args.prefetch_buffer_size = (
        args.workers
        if config["prefetch_buffer_size"] is None
        else config["prefetch_buffer_size"]
    )
    if args.output_dir is None:
        args.output_dir = Path.cwd() / "eval" / args.benchmark
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    output_dir, summary = run_evaluation(args)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Results: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
