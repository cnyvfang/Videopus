"""Scoring helpers shared by Videopus benchmark evaluations."""

from __future__ import annotations

import re
from typing import Any

from .benchmarks import parse_temporal_interval, temporal_iou


EXPLICIT_CHOICE_PATTERNS = (
    re.compile(r"^<answer>\s*([A-F])\s*</answer>$", re.I | re.S),
    re.compile(r"^([A-F])\s*[.)]?$", re.I),
    re.compile(r"^\(([A-F])\)(?:\s+.*)?$", re.I | re.S),
    re.compile(r"^([A-F])[.:)]\s+.+$", re.I | re.S),
    re.compile(
        r"^(?:the\s+)?(?:answer|option|choice)\s*(?::|is|-)?\s*"
        r"\(?([A-F])\)?\s*[.)]?(?:\s+.*)?$",
        re.I | re.S,
    ),
)
DIRECT_ANSWER_INSTRUCTION_RE = re.compile(
    r"\s*Please directly answer with the best option's letter "
    r"from the given choices directly\.?\s*",
    re.I,
)
ANSWER_TAG_RE = re.compile(r"<answer>.*?</answer>", re.I | re.S)


def has_answer_tag(text: Any) -> bool:
    """Return whether the raw model output contains a complete answer tag."""
    return ANSWER_TAG_RE.search(str(text or "")) is not None


def normalize_answer(text: Any) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    for pattern in EXPLICIT_CHOICE_PATTERNS:
        match = pattern.fullmatch(raw)
        if match:
            return match.group(1).upper()
    return raw.upper()


def build_question(item: dict[str, Any]) -> str:
    question = str(item.get("question", "")).strip()
    return DIRECT_ANSWER_INSTRUCTION_RE.sub("", question).strip()


def score_prediction(
    item: dict[str, Any],
    prediction: Any,
) -> dict[str, Any]:
    metric = str(item.get("metric") or "multiple_choice")
    if metric == "temporal_iou":
        expected_interval = parse_temporal_interval(item.get("answer"))
        predicted_interval = parse_temporal_interval(prediction)
        iou = (
            temporal_iou(predicted_interval, expected_interval)
            if predicted_interval is not None and expected_interval is not None
            else 0.0
        )
        return {
            "metric": metric,
            "normalized_prediction": (
                list(predicted_interval) if predicted_interval else ""
            ),
            "normalized_answer": (
                list(expected_interval) if expected_interval else ""
            ),
            "score_available": expected_interval is not None,
            "temporal_iou": round(iou, 6),
            "r1_iou_03": iou >= 0.3,
            "r1_iou_05": iou >= 0.5,
            "r1_iou_07": iou >= 0.7,
            "correct": iou >= 0.5,
        }

    expected = normalize_answer(item.get("answer"))
    normalized_prediction = normalize_answer(prediction)
    return {
        "metric": "multiple_choice",
        "normalized_prediction": normalized_prediction,
        "normalized_answer": expected,
        "score_available": bool(expected),
        "correct": bool(expected) and normalized_prediction == expected,
    }


__all__ = [
    "build_question",
    "has_answer_tag",
    "normalize_answer",
    "score_prediction",
]
