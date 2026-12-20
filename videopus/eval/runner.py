"""Evaluate the standalone Videopus agent on supported video benchmarks."""

from __future__ import annotations

import argparse
import copy
import json
import threading
import time
import traceback
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from ..agent import VideopusAgent
from ..config import (
    apply_config_overrides,
    init_config,
    load_config_overrides,
    videopus_general_config,
    videopus_prompts_config,
)
from ..pathing import normalize_output_suffix, safe_path_component
from ..presentation import write_trajectory_html
from . import selection, snapshot
from .benchmarks import load_benchmark
from .prefetch import (
    EvalPrefetcher,
    PreparedEvalInput,
    close_agent_reader,
    discard_prepared,
)
from .reporting import (
    extract_trajectory_metrics,
    load_trajectory_metrics,
    write_reports,
)
from .scoring import build_question, has_answer_tag, score_prediction
from .selection import item_id, item_key


AGENT_NAME = "videopus"
GATEWAY_REQUEUE_ERROR_MARKERS = (
    "Exceeded maximum number of images",
    "maximum number of images (50)",
    "code': '-4003'",
    'code": "-4003"',
)
REFUSAL_REQUEUE_MARKERS = (
    "sorry, i can't help",
    "can't help with identifying",
    "can't assist with identifying",
    "i can't help with that",
)
ACTIVE_TASKS = 0
ACTIVE_TASKS_LOCK = threading.Lock()


def build_eval_config(args: argparse.Namespace) -> dict[str, Any]:
    config = copy.deepcopy(videopus_general_config)
    config.update(copy.deepcopy(videopus_prompts_config))
    # Preserve benchmark behavior while ordinary runs default to automatic tools.
    config["main_agent_initial_tool_required"] = True
    if args.config_path:
        config = apply_config_overrides(
            config,
            load_config_overrides(args.config_path),
            source=str(args.config_path),
        )
    config = init_config(config, args)
    return config


def task_run_dir(
    output_dir: Path,
    sample_index: int,
    item: dict[str, Any],
) -> Path:
    uid = safe_path_component(item_id(item), "unknown")
    key = safe_path_component(item_key(item), "video")
    return output_dir / AGENT_NAME / f"{sample_index:05d}_uid_{uid}_{key}"


def _subtitle_inputs(
    item: dict[str, Any],
    args: argparse.Namespace,
) -> tuple[str | None, list[dict] | None]:
    if args.disable_subtitles:
        return None, None
    subtitle_path = str(item.get("subtitle_path") or "").strip() or None
    subtitles = item.get("subtitles")
    if subtitles is not None and not isinstance(subtitles, list):
        raise TypeError("Parsed subtitles must be a list.")
    if subtitle_path is not None and subtitles is not None:
        raise ValueError(
            "Benchmark item cannot provide both subtitle_path and subtitles."
        )
    return subtitle_path, subtitles


def _create_eval_agent(
    item: dict[str, Any],
    args: argparse.Namespace,
    base_config: dict[str, Any],
    run_dir: Path,
) -> VideopusAgent:
    config = copy.deepcopy(base_config)
    video_path = str(Path(str(item.get("video_path") or "")).expanduser())
    if not Path(video_path).is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    subtitle_path, subtitles = _subtitle_inputs(item, args)
    run_dir.mkdir(parents=True, exist_ok=True)
    config["run_dir"] = str(run_dir)
    return VideopusAgent(
        config=config,
        video_path=video_path,
        subtitle_path=subtitle_path,
        subtitles=subtitles,
        output_dir=str(run_dir),
        verbose=args.verbose,
    )


def prepare_eval_input(
    item: dict[str, Any],
    args: argparse.Namespace,
    base_config: dict[str, Any],
    run_dir: Path,
) -> PreparedEvalInput:
    started = time.perf_counter()
    agent = _create_eval_agent(item, args, base_config, run_dir)
    try:
        overview_started = time.perf_counter()
        overview_input = agent._build_overview_input_content(build_question(item))
        finished = time.perf_counter()
        return PreparedEvalInput(
            agent=agent,
            overview_input=overview_input,
            prepare_seconds=finished - started,
            overview_seconds=finished - overview_started,
            ready_at=finished,
        )
    except BaseException:
        close_agent_reader(agent)
        raise


def run_one(
    item: dict[str, Any],
    args: argparse.Namespace,
    base_config: dict[str, Any],
    run_dir: Path,
    prefetched: Future[PreparedEvalInput] | None = None,
) -> dict[str, Any]:
    question = build_question(item)
    video_path = str(Path(str(item.get("video_path") or "")).expanduser())
    subtitle_path, subtitles = _subtitle_inputs(item, args)
    subtitle_input_present = bool(subtitle_path or subtitles)
    started = time.perf_counter()
    prefetch_metrics = {}
    if prefetched is None:
        agent = _create_eval_agent(item, args, base_config, run_dir)
        prepared = None
    else:
        prepared = prefetched.result()
        agent = prepared.agent
        prefetch_metrics = {
            "prefetch_prepare_seconds": round(prepared.prepare_seconds, 4),
            "prefetch_overview_seconds": round(prepared.overview_seconds, 4),
            "prefetch_wait_seconds": round(time.perf_counter() - started, 4),
            "prefetch_ready_seconds": round(
                max(0.0, started - prepared.ready_at)
                if prepared.ready_at is not None else 0.0,
                4,
            ),
        }
    run_started = time.perf_counter()
    try:
        trajectory = (
            agent.run(question)
            if prepared is None
            else agent.run(question, overview_input=prepared.overview_input)
        )
    finally:
        close_agent_reader(agent)
    finished = time.perf_counter()
    # Preserve per-sample work latency, including preparation even when hidden
    # behind another sample's inference. Queue waiting is recorded separately.
    elapsed = (
        finished - started
        if prepared is None
        else prepared.prepare_seconds + finished - run_started
    )
    if prepared is not None:
        prefetch_metrics["eval_worker_seconds"] = round(finished - started, 4)
    trajectory_payload = trajectory.to_dict()
    if prefetch_metrics:
        trajectory_payload["eval_prefetch"] = prefetch_metrics
    prediction = trajectory_payload.get("final_answer", "")
    raw_prediction = trajectory_payload.get("raw_final_answer", "")
    score = score_prediction(item, prediction)
    latency_metrics = trajectory_payload.get("latency_metrics") or {}
    prediction_payload = {
        "uid": item_id(item),
        "key": item_key(item),
        "agent": AGENT_NAME,
        "benchmark": item.get("benchmark", args.benchmark),
        "benchmark_split": item.get("benchmark_split", args.split),
        "prediction": prediction,
        "raw_prediction": raw_prediction,
        "answer_tag_present": has_answer_tag(raw_prediction),
        "answer": item.get("answer"),
        **score,
        "latency_seconds": round(elapsed, 4),
        **prefetch_metrics,
        "run_wall_seconds": latency_metrics.get("run_wall_seconds"),
        "api_wall_seconds": latency_metrics.get("api_wall_seconds"),
        "local_wall_seconds": latency_metrics.get("local_wall_seconds"),
        "api_call_count": latency_metrics.get("api_call_count"),
        "subtitles_disabled": bool(args.disable_subtitles),
        "subtitle_input_present": subtitle_input_present,
    }
    (run_dir / "prediction.json").write_text(
        json.dumps(prediction_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (run_dir / "trajectory.json").write_text(
        json.dumps(trajectory_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    error_path = run_dir / "error.txt"
    if error_path.exists():
        error_path.unlink()
    if not args.no_html:
        write_trajectory_html(trajectory_payload, run_dir / "trajectory.html", reader_config=base_config)
    return {
        **prediction_payload,
        **extract_trajectory_metrics(trajectory_payload),
        "question": item.get("question", ""),
        "video_path": video_path,
        "run_dir": str(run_dir),
    }


def make_error_row(
    item: dict[str, Any],
    args: argparse.Namespace,
    run_dir: Path,
    exc: BaseException,
) -> dict[str, Any]:
    return {
        "uid": item_id(item),
        "key": item_key(item),
        "agent": AGENT_NAME,
        "benchmark": item.get("benchmark", args.benchmark),
        "benchmark_split": item.get("benchmark_split", args.split),
        "answer": item.get("answer"),
        "prediction": "",
        **score_prediction(item, ""),
        "error": str(exc) or type(exc).__name__,
        "traceback": traceback.format_exc(),
        "run_dir": str(run_dir),
    }


def _refusal_attempt_path(run_dir: Path) -> Path:
    return run_dir / "refusal_requeue_attempts.txt"


def _read_refusal_attempts(run_dir: Path) -> int:
    path = _refusal_attempt_path(run_dir)
    if not path.exists():
        return 0
    try:
        return max(0, int(path.read_text(encoding="utf-8").strip() or "0"))
    except (OSError, ValueError):
        return 0


def _write_refusal_attempts(run_dir: Path, count: int) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    _refusal_attempt_path(run_dir).write_text(
        str(max(0, int(count))),
        encoding="utf-8",
    )


def row_has_refusal_text(row: dict[str, Any] | None) -> bool:
    if not isinstance(row, dict) or row.get("error"):
        return False
    text = (
        "\n".join(
            str(row.get(key) or "")
            for key in (
                "prediction",
                "raw_prediction",
                "final_answer",
                "normalized_prediction",
            )
        )
        .lower()
        .translate(str.maketrans({"’": "'", "‘": "'"}))
    )
    return any(marker in text for marker in REFUSAL_REQUEUE_MARKERS)


def row_requires_answer_retry(row: dict[str, Any] | None) -> bool:
    if not isinstance(row, dict) or row.get("error"):
        return False
    return row_has_refusal_text(row) or row.get("answer_tag_present") is False


def make_resume_row(
    task_index: int,
    sample_index: int,
    item: dict[str, Any],
    args: argparse.Namespace,
    output_dir: Path,
) -> dict[str, Any] | None:
    if not args.resume:
        return None
    run_dir = task_run_dir(output_dir, sample_index, item)
    prediction_path = run_dir / "prediction.json"
    trajectory_path = run_dir / "trajectory.json"
    if not prediction_path.is_file() or not trajectory_path.is_file():
        return None
    try:
        payload = json.loads(prediction_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"resume ignored corrupt prediction sample={sample_index}: {exc}")
        return None
    subtitle_path, subtitles = _subtitle_inputs(item, args)
    expected_subtitle = bool(subtitle_path or subtitles)
    if payload.get("subtitle_input_present") is not expected_subtitle:
        print(
            f"resume ignored sample={sample_index}: subtitle mode does not match"
        )
        return None
    if args.disable_subtitles and payload.get("subtitles_disabled") is not True:
        print(
            f"resume ignored sample={sample_index}: existing run did not record "
            "--disable_subtitles"
        )
        return None
    prediction = payload.get("prediction", payload.get("final_answer", ""))
    raw_prediction = payload.get("raw_prediction", "")
    score = score_prediction(item, prediction)
    row = {
        **payload,
        **load_trajectory_metrics(trajectory_path),
        "uid": item_id(item),
        "key": item_key(item),
        "agent": AGENT_NAME,
        "benchmark": item.get("benchmark", args.benchmark),
        "benchmark_split": item.get("benchmark_split", args.split),
        "prediction": prediction,
        "raw_prediction": raw_prediction,
        "answer": item.get("answer"),
        **score,
        "answer_tag_present": has_answer_tag(raw_prediction),
        "question": item.get("question", ""),
        "video_path": item.get("video_path", ""),
        "run_dir": str(run_dir),
        "resumed": True,
        "task_index": task_index,
        "sample_index": sample_index,
    }
    row.pop("error", None)
    attempts = _read_refusal_attempts(run_dir)
    maximum = max(0, int(args.refusal_requeue_attempts or 0))
    requires_retry = row_requires_answer_retry(row)
    if requires_retry and attempts < maximum:
        return None
    row["refusal_requeue_attempts"] = attempts
    if requires_retry:
        row["refusal_retry_exhausted"] = attempts >= maximum > 0
    error_path = run_dir / "error.txt"
    if error_path.exists():
        error_path.unlink()
    return row


def run_eval_task(
    task_index: int,
    sample_index: int,
    item: dict[str, Any],
    args: argparse.Namespace,
    base_config: dict[str, Any],
    output_dir: Path,
    prefetched: Future[PreparedEvalInput] | None = None,
) -> dict[str, Any]:
    global ACTIVE_TASKS
    run_dir = task_run_dir(output_dir, sample_index, item)
    started = time.perf_counter()
    if args.debug_concurrency:
        with ACTIVE_TASKS_LOCK:
            ACTIVE_TASKS += 1
            active = ACTIVE_TASKS
        print(
            f"[{AGENT_NAME}] START sample={sample_index} uid={item_id(item)} "
            f"active={active}",
            flush=True,
        )
    try:
        resumed = make_resume_row(
            task_index,
            sample_index,
            item,
            args,
            output_dir,
        )
        if resumed is not None:
            if prefetched is not None:
                discard_prepared(prefetched)
            return resumed
        try:
            row = run_one(item, args, base_config, run_dir, prefetched)
        except Exception as exc:
            row = make_error_row(item, args, run_dir, exc)
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "error.txt").write_text(
                row["traceback"],
                encoding="utf-8",
            )
        row["task_index"] = task_index
        row["sample_index"] = sample_index
        return row
    finally:
        if args.debug_concurrency:
            elapsed = time.perf_counter() - started
            with ACTIVE_TASKS_LOCK:
                ACTIVE_TASKS -= 1
                active = ACTIVE_TASKS
            print(
                f"[{AGENT_NAME}] END sample={sample_index} "
                f"elapsed={elapsed:.2f}s active={active}",
                flush=True,
            )


def _is_gateway_error(row: dict[str, Any]) -> bool:
    if not row.get("error"):
        return False
    text = f"{row.get('error') or ''}\n{row.get('traceback') or ''}"
    return any(marker in text for marker in GATEWAY_REQUEUE_ERROR_MARKERS)


def _task_identity(task: tuple[int, int, dict[str, Any]]) -> tuple[int, str, str]:
    _task_index, sample_index, item = task
    return sample_index, item_id(item), item_key(item)


def _log_result(
    completed: int,
    total: int,
    item: dict[str, Any],
    row: dict[str, Any],
) -> None:
    prefix = f"[{AGENT_NAME}] {completed}/{total} uid={item_id(item)}"
    if row.get("resumed"):
        print(f"{prefix} resumed")
    elif row.get("error"):
        print(f"{prefix} ERROR: {row['error']}")
    else:
        print(f"{prefix} done correct={row.get('correct')}")


def _looks_like_run_dir(path: Path) -> bool:
    return path.is_dir() and (
        (path / "summary.json").exists()
        or (path / "results.csv").exists()
        or (path / AGENT_NAME).is_dir()
    )


def resolve_output_dir(args: argparse.Namespace) -> Path:
    suffix = normalize_output_suffix(args.output_suffix)
    base = args.output_dir.expanduser().resolve()
    if args.resume:
        if _looks_like_run_dir(base):
            print(f"Resuming existing output_dir: {base}")
            return base
        prefix = f"{AGENT_NAME}_{args.benchmark}_"
        candidates = []
        if base.is_dir():
            candidates = sorted(
                path
                for path in base.iterdir()
                if path.is_dir()
                and path.name.startswith(prefix)
                and (not suffix or path.name.endswith(f"_{suffix}"))
                and _looks_like_run_dir(path)
            )
        if candidates:
            print(f"Resuming latest output_dir: {candidates[-1]}")
            return candidates[-1]
        raise FileNotFoundError(f"No resumable evaluation run found under {base}")
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    name = f"{AGENT_NAME}_{args.benchmark}_{timestamp}"
    if suffix:
        name += f"_{suffix}"
    return base / name


def run_evaluation(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    if args.workers < 1:
        raise ValueError("--workers must be >= 1")
    base_config = build_eval_config(args)
    prefetch_workers = base_config["prefetch_workers"]
    if type(prefetch_workers) is not int or prefetch_workers < 0:
        raise ValueError("--prefetch_workers must be an integer >= 0")
    prefetch_buffer_size = base_config["prefetch_buffer_size"]
    if prefetch_buffer_size is None:
        prefetch_buffer_size = args.workers
    if type(prefetch_buffer_size) is not int or prefetch_buffer_size < 1:
        raise ValueError("--prefetch_buffer_size must be an integer >= 1 or null")
    output_dir = resolve_output_dir(args)
    output_dir.mkdir(parents=True, exist_ok=True)
    benchmark = load_benchmark(
        args.benchmark,
        root=args.benchmark_root,
        split=args.split,
        include_subtitles=not args.disable_subtitles,
        dataset_path=args.dataset,
        video_dir=args.video_dir,
        validate_videos=not args.skip_video_validation,
    )
    # LVBench's upstream split name does not describe a training partition.
    split_label = "" if benchmark.name == "lvbench" else f" split={benchmark.split}"
    print(
        f"Loaded benchmark={benchmark.name}{split_label} "
        f"samples={len(benchmark.items)} root={benchmark.root}"
    )
    selected = selection.select_items(benchmark.items, args)
    signature = snapshot.build_run_signature(
        benchmark,
        selected,
        base_config,
        subtitles_disabled=args.disable_subtitles,
    )
    if args.resume:
        snapshot.validate_resume_signature(output_dir, signature)
    else:
        snapshot.save_eval_setup_snapshot(
            output_dir,
            args,
            base_config,
            signature,
        )
    tasks = [
        (index, index, item)
        for index, item in enumerate(selected, start=1)
    ]
    total_tasks = len(tasks)
    rows: list[dict[str, Any]] = []
    pending: deque[tuple[int, int, dict[str, Any]]] = deque()
    if args.resume:
        for task in tasks:
            row = make_resume_row(*task, args, output_dir)
            if row is None:
                pending.append(task)
            else:
                rows.append(row)
        if rows:
            print(f"Resumed {len(rows)}/{total_tasks} tasks from {output_dir}")
    else:
        pending.extend(tasks)
    write_reports(output_dir, rows, total_tasks=total_tasks)
    if not pending:
        summary = write_reports(output_dir, rows, total_tasks=total_tasks)
        return output_dir, summary

    worker_count = min(args.workers, len(pending))
    gateway_max = max(0, int(args.gateway_error_requeue_attempts or 0))
    refusal_max = max(0, int(args.refusal_requeue_attempts or 0))
    gateway_attempts: dict[tuple[int, str, str], int] = {}
    refusal_attempts: dict[tuple[int, str, str], int] = {}

    def prepare_task(task):
        _task_index, sample_index, item = task
        return prepare_eval_input(
            item, args, base_config, task_run_dir(output_dir, sample_index, item)
        )

    if prefetch_workers:
        print(
            f"[{AGENT_NAME}] global sampling prefetch workers={prefetch_workers} "
            f"buffer={prefetch_buffer_size} borrowing_idle_eval_workers={worker_count}"
        )
    # The eval pool exits first, so all taken preparations have been consumed
    # before the prefetcher releases any remaining buffered readers.
    with (
        EvalPrefetcher(
            prefetch_workers, prefetch_buffer_size, prepare_task,
            eval_workers=worker_count,
        ) as prefetcher,
        ThreadPoolExecutor(max_workers=worker_count) as executor,
    ):
        futures = {}

        def submit_task(task) -> None:
            task_index, sample_index, item = task
            identity = _task_identity(task)
            print(
                f"[{AGENT_NAME}] queued sample={sample_index}/{len(selected)} "
                f"uid={item_id(item)} "
                f"gateway_retry={gateway_attempts.get(identity, 0)}/{gateway_max} "
                f"refusal_retry={refusal_attempts.get(identity, 0)}/{refusal_max}"
            )
            future = executor.submit(
                run_eval_task,
                task_index,
                sample_index,
                item,
                args,
                base_config,
                output_dir,
                prefetcher.take(task),
            )
            futures[future] = task

        while pending or futures:
            while pending and len(futures) < worker_count:
                if prefetch_workers:
                    task = prefetcher.next_ready(pending)
                    if task is None:
                        break
                    pending.remove(task)
                else:
                    task = pending.popleft()
                submit_task(task)

            preparing = prefetcher.fill(pending, active_workers=len(futures))
            # Preparation completion can both feed an idle eval worker and
            # free background capacity to replenish the buffer. Ignore ready
            # inputs while eval is full so they do not cause a busy wait.
            wait_for = list(futures)
            wait_for.extend(
                prefetcher.futures.values() if len(futures) < worker_count else preparing
            )
            completed_futures, _ = wait(wait_for, return_when=FIRST_COMPLETED)
            for future in completed_futures:
                if future not in futures:
                    continue
                task = futures.pop(future)
                task_index, sample_index, item = task
                identity = _task_identity(task)
                try:
                    row = future.result()
                except Exception as exc:  # defensive executor boundary
                    run_dir = task_run_dir(output_dir, sample_index, item)
                    row = make_error_row(item, args, run_dir, exc)
                    row.update(
                        {"task_index": task_index, "sample_index": sample_index}
                    )

                if (
                    _is_gateway_error(row)
                    and gateway_attempts.get(identity, 0) < gateway_max
                ):
                    gateway_attempts[identity] = gateway_attempts.get(identity, 0) + 1
                    pending.append(task)
                    print(
                        f"[{AGENT_NAME}] sample={sample_index} gateway error "
                        f"requeued attempt={gateway_attempts[identity]}/{gateway_max}"
                    )
                    continue

                run_dir = task_run_dir(output_dir, sample_index, item)
                used_refusals = max(
                    refusal_attempts.get(identity, 0),
                    _read_refusal_attempts(run_dir),
                )
                requires_retry = row_requires_answer_retry(row)
                if requires_retry and used_refusals < refusal_max:
                    used_refusals += 1
                    refusal_attempts[identity] = used_refusals
                    _write_refusal_attempts(run_dir, used_refusals)
                    pending.append(task)
                    print(
                        f"[{AGENT_NAME}] sample={sample_index} refusal requeued "
                        f"attempt={used_refusals}/{refusal_max}"
                    )
                    continue
                row["refusal_requeue_attempts"] = used_refusals
                if requires_retry:
                    row["refusal_retry_exhausted"] = used_refusals >= refusal_max > 0
                row["gateway_requeue_attempts"] = gateway_attempts.get(identity, 0)
                rows.append(row)
                _log_result(len(rows), total_tasks, item, row)
                write_reports(output_dir, rows, total_tasks=total_tasks)

    summary = write_reports(output_dir, rows, total_tasks=total_tasks)
    return output_dir, summary
