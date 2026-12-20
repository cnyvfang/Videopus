from __future__ import annotations

import re
from pathlib import Path


_TIMESTAMP_PATTERN = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _to_seconds(parts: tuple[str, ...]) -> float:
    hours, minutes, seconds, milliseconds = map(int, parts)
    return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000.0


def load_subtitles(subtitle_path: str | None) -> list[dict]:
    """Parse an SRT file into timestamped, non-empty subtitle entries."""
    if subtitle_path is None:
        return []

    path = Path(subtitle_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"Subtitle file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Subtitle path is not a file: {path}")

    content = path.read_text(encoding="utf-8")
    content = content.replace("\r\n", "\n").replace("\r", "\n")

    result = []
    blocks = re.split(r"\n\n+", content.strip())
    for block in blocks:
        match = _TIMESTAMP_PATTERN.search(block)
        if match is None:
            continue

        text = " ".join(
            line
            for raw_line in block[match.end() :].strip().split("\n")
            if (line := raw_line.strip()) and not line.startswith("NOTE")
        )
        if not text:
            continue

        start = _to_seconds(match.groups()[:4])
        end = _to_seconds(match.groups()[4:])
        if end < start:
            raise ValueError(
                f"Subtitle entry ends before it starts in {path}: "
                f"{start:.3f}s -> {end:.3f}s"
            )
        result.append(
            {
                "start_time": round(start, 3),
                "end_time": round(end, 3),
                "subtitle": text,
            }
        )

    if not result:
        raise ValueError(f"Subtitle file contains no valid SRT entries: {path}")
    return result
