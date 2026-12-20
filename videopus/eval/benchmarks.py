"""Dataset adapters used by the standalone Videopus evaluator.

Every adapter emits the canonical fields consumed by :mod:`videopus.eval.runner`:
``uid``, ``key``, ``video_path``, ``question``, ``answer``, and ``metric``.
"""

from __future__ import annotations

import ast
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .dataset_paths import configured_benchmarks, resolve_benchmark_root


@dataclass(frozen=True)
class BenchmarkData:
    name: str
    split: str
    root: Path
    items: list[dict[str, Any]]


def _read_parquet(path: Path) -> list[dict[str, Any]]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - environment-dependent
        raise ImportError(
            "Benchmark parquet loading requires pyarrow. "
            'Install Videopus with `pip install ".[eval]"`.'
        ) from exc
    if not path.exists():
        raise FileNotFoundError(path)
    return pq.ParquetFile(path).read().to_pylist()


def _read_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(path)
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _choice_question(question: Any, options: list[Any]) -> str:
    lines = [str(question).strip()]
    for index, option in enumerate(options):
        text = re.sub(
            r"^\s*[A-Z]\s*[.)]\s*",
            "",
            str(option).strip(),
            count=1,
        )
        lines.append(f"({chr(65 + index)}) {text}")
    return "\n".join(lines)


def _letter(index: Any) -> str:
    value = int(index)
    if value < 0 or value >= 26:
        return ""
    return chr(65 + value)


def _timestamp_seconds(value: Any) -> float:
    parts = str(value).strip().split(":")
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return float(str(value).strip())


def _longvideobench_subtitles(
    subtitle_json: Path,
    *,
    offset: float = 0.0,
    duration: float | None = None,
) -> list[dict[str, Any]]:
    """Load LongVideoBench JSON subtitles and make them clip-relative."""
    if not subtitle_json.is_file():
        return []
    offset = float(offset)
    clip_duration = max(0.0, float(duration)) if duration is not None else None
    entries = _read_json(subtitle_json)
    if not isinstance(entries, list):
        raise ValueError(f"Expected subtitle list in {subtitle_json}.")

    subtitles = []
    for entry in entries:
        if "timestamp" in entry:
            start_raw, end_raw = entry["timestamp"]
            text = str(entry.get("text") or "").strip()
        else:
            start_raw, end_raw = entry["start"], entry["end"]
            text = str(entry.get("line") or "").strip()
        if start_raw is None:
            continue
        try:
            source_start = _timestamp_seconds(start_raw)
        except (TypeError, ValueError):
            continue
        start = source_start - offset
        if end_raw is None:
            if clip_duration is None:
                continue
            end = clip_duration
        else:
            try:
                source_end = _timestamp_seconds(end_raw)
            except (TypeError, ValueError):
                continue
            if source_end <= source_start:
                source_end = source_start + 0.01
            end = source_end - offset
        if clip_duration is not None:
            if end <= 0.0 or start >= clip_duration:
                continue
            start = max(0.0, start)
            end = min(clip_duration, end)
        else:
            if end <= 0.0:
                continue
            start = max(0.0, start)
        if end <= start or not text:
            continue
        subtitles.append(
            {
                "start_time": round(start, 3),
                "end_time": round(end, 3),
                "subtitle": text,
            }
        )
    return subtitles


def load_lvbench(
    root: Path,
    split: str,
    *,
    dataset_path: Path | None = None,
    video_dir: Path | None = None,
) -> BenchmarkData:
    split = split or "train"
    dataset_path = dataset_path or root / "data" / "train-00000-of-00001.parquet"
    if dataset_path.suffix.lower() == ".parquet":
        rows = _read_parquet(dataset_path)
    elif dataset_path.suffix.lower() == ".json":
        rows = _read_json(dataset_path)
    elif dataset_path.suffix.lower() == ".jsonl":
        rows = _read_jsonl(dataset_path)
    else:
        raise ValueError(
            "LVBench dataset must be .parquet, .json, or .jsonl: "
            f"{dataset_path}"
        )
    if not isinstance(rows, list):
        raise ValueError(f"Expected list dataset in {dataset_path}.")

    video_dir = video_dir or root / "video_chunks"
    items = []
    for row in rows:
        item = dict(row)
        uid = str(item.get("uid") or item.get("id") or item.get("qid") or "")
        raw_video = str(item.get("video_path") or "").strip()
        raw_path = Path(raw_video) if raw_video else None
        key = str(item.get("key") or (raw_path.stem if raw_path else "")).strip()
        candidates: list[Path] = []
        if raw_path is not None:
            candidates.append(raw_path)
            candidates.append(video_dir / raw_path)
            candidates.append(video_dir / raw_path.name)
        if key:
            candidates.append(video_dir / key)
            candidates.append(video_dir / f"{key}.mp4")
        resolved_video = next(
            (candidate.resolve() for candidate in candidates if candidate.is_file()),
            (video_dir / f"{key}.mp4").resolve(),
        )
        item.update(
            {
                "uid": uid,
                "key": key,
                "video_path": str(resolved_video),
                "question": str(item.get("question") or ""),
                "answer": item.get("answer"),
                "metric": "multiple_choice",
            }
        )
        items.append(item)
    return BenchmarkData("lvbench", split, root, items)


def load_longvideobench(
    root: Path,
    split: str,
    *,
    include_subtitles: bool = True,
) -> BenchmarkData:
    split = split or "validation"
    if split != "validation":
        raise ValueError(
            "LongVideoBench local scoring requires --split validation; "
            "test labels are not public."
        )
    rows = _read_parquet(root / f"{split}-00000-of-00001.parquet")
    items = []
    for row in rows:
        options = [row.get(f"option{i}") for i in range(5)]
        answer = _letter(row.get("correct_choice", -1))
        if not answer:
            raise ValueError("LongVideoBench validation row is missing its label.")
        subtitles = []
        if include_subtitles and row.get("subtitle_path"):
            subtitles = _longvideobench_subtitles(
                root / "subtitles" / str(row.get("subtitle_path") or ""),
                offset=float(row.get("starting_timestamp_for_subtitles") or 0.0),
                duration=(
                    float(row["duration"])
                    if row.get("duration") is not None
                    else None
                ),
            )
        items.append(
            {
                "uid": str(row["id"]),
                "key": str(row["video_id"]),
                "video_path": str((root / "videos" / row["video_path"]).resolve()),
                "subtitles": subtitles,
                "question": _choice_question(row["question"], options),
                "answer": answer,
                "metric": "multiple_choice",
                "duration": row.get("duration"),
                "question_category": row.get("question_category"),
                "topic_category": row.get("topic_category"),
            }
        )
    return BenchmarkData("longvideobench", split, root, items)


def load_egoschema(root: Path, split: str) -> BenchmarkData:
    split = split or "subset"
    if split != "subset":
        raise ValueError(
            "The downloaded EgoSchema full test split has no public answers; "
            "use --split subset."
        )
    rows = _read_parquet(root / "Subset" / "test-00000-of-00001.parquet")
    items = []
    for row in rows:
        items.append(
            {
                "uid": str(row["question_idx"]),
                "key": str(row["video_idx"]),
                "video_path": str(
                    (root / "videos" / f"{row['video_idx']}.mp4").resolve()
                ),
                "question": _choice_question(
                    row["question"],
                    list(row.get("option") or []),
                ),
                "answer": _letter(row["answer"]),
                "metric": "multiple_choice",
            }
        )
    return BenchmarkData("egoschema", split, root, items)


def load_video_holmes(root: Path, split: str) -> BenchmarkData:
    split = split or "test"
    if split not in {"test", "train"}:
        raise ValueError("Video-Holmes --split must be test or train.")
    rows = _read_json(root / f"{split}_Video-Holmes.json")
    items = []
    for row in rows:
        options_dict = row.get("Options") or {}
        options = [options_dict[key] for key in sorted(options_dict)]
        items.append(
            {
                "uid": f"{row['video ID']}_{row['Question ID']}",
                "key": str(row["video ID"]),
                "video_path": str(
                    (root / "videos_cropped" / f"{row['video ID']}.mp4").resolve()
                ),
                "question": _choice_question(row["Question"], options),
                "answer": str(row["Answer"]).strip().upper(),
                "metric": "multiple_choice",
                "question_type": row.get("Question Type"),
                "explanation": row.get("Explanation"),
            }
        )
    return BenchmarkData("video_holmes", split, root, items)


def load_mlvu(root: Path, split: str) -> BenchmarkData:
    split = split or "mcq"
    if split not in {"mcq", "dev_mcq"}:
        raise ValueError(
            "MLVU local evaluation supports --split mcq and --split dev_mcq; "
            "generation tasks require a judge model."
        )
    if split == "mcq":
        sources = [
            (
                "",
                _read_json(root / "test-ground-truth" / "test_mcq_gt.json"),
                root / "MLVU_Test" / "video",
            )
        ]
    else:
        dev_tasks = (
            ("1_plotQA", "1_plotQA.json"),
            ("2_needle", "2_needle.json"),
            ("3_ego", "3_ego.json"),
            ("4_count", "4_count.json"),
            ("5_order", "5_order.json"),
            ("6_anomaly_reco", "6_anomaly_reco.json"),
            ("7_topic_reasoning", "7_topic_reasoning.json"),
        )
        sources = [
            (
                task_dir,
                _read_json(root / "json" / annotation_name),
                root / "video" / task_dir,
            )
            for task_dir, annotation_name in dev_tasks
        ]

    items = []
    for task_dir, rows, video_dir in sources:
        for task_index, row in enumerate(rows):
            candidates = list(row.get("candidates") or [])
            try:
                answer_index = candidates.index(row.get("answer"))
            except ValueError as exc:
                identity = row.get("question_id") or f"{task_dir}:{task_index}"
                raise ValueError(
                    f"MLVU answer is not one of the candidates for {identity}"
                ) from exc
            uid = (
                str(row["question_id"])
                if row.get("question_id") is not None
                else f"{task_dir}_{task_index}"
            )
            video_stem = Path(str(row["video"])).stem
            items.append(
                {
                    "uid": uid,
                    "key": f"{task_dir}_{video_stem}" if task_dir else video_stem,
                    "video_path": str((video_dir / row["video"]).resolve()),
                    "question": _choice_question(row["question"], candidates),
                    "answer": _letter(answer_index),
                    "metric": "multiple_choice",
                    "duration": row.get("duration"),
                    "question_type": row.get("question_type"),
                }
            )
    return BenchmarkData("mlvu", split, root, items)


def load_charades_sta(root: Path, split: str) -> BenchmarkData:
    split = split or "test"
    if split != "test":
        raise ValueError("Charades-STA --split must be test.")
    rows = _read_parquet(root / "data" / "test-00000-of-00001.parquet")
    items = []
    for index, row in enumerate(rows):
        interval = [float(value) for value in row["timestamp"]]
        caption = str(row["caption"]).strip()
        items.append(
            {
                "uid": f"{Path(row['video']).stem}_{index}",
                "key": Path(row["video"]).stem,
                "video_path": str(
                    (root / "Charades_v1_480" / row["video"]).resolve()
                ),
                "question": (
                    "Temporally locate the video moment described by this sentence:\n"
                    f"{caption}\n"
                    "Return only the start and end time in seconds as [start, end]."
                ),
                "answer": interval,
                "metric": "temporal_iou",
                "caption": caption,
            }
        )
    return BenchmarkData("charades_sta", split, root, items)


def load_videomme(
    root: Path,
    split: str,
    *,
    include_subtitles: bool = False,
) -> BenchmarkData:
    split = split or "test"
    if split != "test":
        raise ValueError("Video-MME --split must be test.")
    rows = _read_parquet(root / "videomme" / "test-00000-of-00001.parquet")
    items = []
    subtitle_paths_by_video: dict[str, str | None] = {}
    for row in rows:
        options = row.get("options") or []
        if isinstance(options, str):
            options = ast.literal_eval(options)
        answer_match = re.search(r"[A-F]", str(row.get("answer") or "").upper())
        video_id = str(row.get("videoID") or "")
        if video_id not in subtitle_paths_by_video:
            subtitle_path = root / "subtitle" / f"{video_id}.srt"
            subtitle_paths_by_video[video_id] = (
                str(subtitle_path.resolve())
                if include_subtitles and subtitle_path.is_file()
                else None
            )
        items.append(
            {
                "uid": str(row.get("question_id") or ""),
                "key": video_id,
                "video_path": str((root / "data" / f"{video_id}.mp4").resolve()),
                "subtitle_path": subtitle_paths_by_video[video_id],
                "question": _choice_question(row.get("question"), options),
                "answer": answer_match.group(0) if answer_match else "",
                "metric": "multiple_choice",
                "duration": row.get("duration"),
                "domain": row.get("domain"),
                "task_type": row.get("task_type"),
            }
        )
    return BenchmarkData("videomme", split, root, items)


LOADERS: dict[str, Callable[[Path, str], BenchmarkData]] = {
    "longvideobench": load_longvideobench,
    "egoschema": load_egoschema,
    "video_holmes": load_video_holmes,
    "mlvu": load_mlvu,
    "charades_sta": load_charades_sta,
    "videomme": load_videomme,
}
BENCHMARK_CHOICES = configured_benchmarks()
IMPLEMENTED_BENCHMARKS = {"lvbench", *LOADERS}
if set(BENCHMARK_CHOICES) != IMPLEMENTED_BENCHMARKS:
    raise ValueError(
        "datasets.yaml benchmarks must match the implemented benchmark loaders."
    )


def load_benchmark(
    name: str,
    *,
    root: Path | None = None,
    split: str = "",
    include_subtitles: bool | None = None,
    dataset_path: Path | None = None,
    video_dir: Path | None = None,
    validate_videos: bool = True,
) -> BenchmarkData:
    if name not in BENCHMARK_CHOICES:
        raise ValueError(f"Unsupported benchmark: {name}")
    if include_subtitles is None:
        include_subtitles = name != "videomme"
    resolved_root = (root or resolve_benchmark_root(name)).expanduser().resolve()
    if name == "lvbench":
        data = load_lvbench(
            resolved_root,
            split,
            dataset_path=dataset_path,
            video_dir=video_dir,
        )
    elif name == "longvideobench":
        data = load_longvideobench(
            resolved_root,
            split,
            include_subtitles=include_subtitles,
        )
    elif name == "videomme":
        data = load_videomme(
            resolved_root,
            split,
            include_subtitles=include_subtitles,
        )
    else:
        data = LOADERS[name](resolved_root, split)

    if validate_videos:
        missing = [
            item["video_path"]
            for item in data.items
            if not Path(item["video_path"]).is_file()
        ]
        if missing:
            raise FileNotFoundError(
                f"{name} is missing {len(missing)} referenced videos; "
                f"first missing path: {missing[0]}"
            )
    for item in data.items:
        item["benchmark"] = data.name
        item["benchmark_split"] = data.split
    return data


TEMPORAL_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)")


def parse_temporal_interval(value: Any) -> tuple[float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        numbers = [float(value[0]), float(value[1])]
    else:
        numbers = [
            float(match)
            for match in TEMPORAL_NUMBER_RE.findall(str(value))[:2]
        ]
    if len(numbers) < 2 or not all(math.isfinite(number) for number in numbers):
        return None
    start, end = numbers
    if start < 0 or end <= start:
        return None
    return start, end


def temporal_iou(
    predicted: tuple[float, float],
    expected: tuple[float, float],
) -> float:
    intersection = max(
        0.0,
        min(predicted[1], expected[1]) - max(predicted[0], expected[0]),
    )
    union = max(predicted[1], expected[1]) - min(predicted[0], expected[0])
    return intersection / union if union > 0 else 0.0


__all__ = [
    "BENCHMARK_CHOICES",
    "BenchmarkData",
    "load_benchmark",
    "parse_temporal_interval",
    "temporal_iou",
]
