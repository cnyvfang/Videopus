"""Retry a question from its original video and successful context boundary."""
from __future__ import annotations

import json
from pathlib import Path

from .conversation import saved_video, video_metadata
from .history import completed_conversation
from .tool_mode import saved_tool_mode


def request_details(folder: Path) -> dict:
    question = None
    for name in ("request.json", "history.json"):
        if (folder / name).is_file():
            question = json.loads((folder / name).read_text()).get("question")
            if question:
                break
    if not question and (folder / "events.ndjson").is_file():
        with (folder / "events.ndjson").open() as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "run_started":
                    question = event.get("question")
                    break
    if not question and (folder / "trajectory.json").is_file():
        question = json.loads((folder / "trajectory.json").read_text()).get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("The original question is unavailable. Start a new task.")
    context_file = folder / "context.json"
    context = json.loads(context_file.read_text()) if context_file.is_file() else {"mode": "fresh", "turns": []}
    return {"question": question, "tool_mode": saved_tool_mode(folder), "context_mode": context["mode"],
            "source_run_id": context.get("source_run_id")}


def resolve_retry_input(data_dir: Path, run_id: str):
    folder = data_dir / "runs" / run_id
    video = saved_video(folder)
    if video is None:
        raise ValueError("The original video is unavailable. Attach a video to start again.")
    request = request_details(folder)
    source_file, context_file = folder / "source.json", folder / "context.json"
    source = json.loads(source_file.read_text()) if source_file.is_file() else {}
    context = json.loads(context_file.read_text()) if context_file.is_file() else {"mode": "fresh", "turns": []}
    source.update(video_name=video_metadata(folder)["name"], context_mode=context["mode"], retry_of=run_id)
    # A successful regeneration supersedes this turn. A failed regeneration
    # retains the same target on every retry, leaving the old answer intact.
    replaces = run_id if (folder / "result.json").is_file() else source.get("replaces_run_id")
    previous = []
    if replaces or context["mode"] == "continue":
        try:
            completed = completed_conversation(data_dir, run_id)
        except FileNotFoundError:
            completed = []
        expected_latest = replaces or context.get("source_run_id")
        if not completed or completed[-1].name != expected_latest:
            raise ValueError("This conversation has changed. Open its latest answer before retrying.")
        previous = completed[:-1] if replaces else completed
        if context["mode"] == "continue" and (not previous or previous[-1].name != context.get("source_run_id")):
            raise ValueError("The original conversation context is unavailable. Choose Fresh Context.")
    if replaces:
        source["replaces_run_id"] = replaces
        source.setdefault("conversation_id", run_id)
    else:
        source.pop("replaces_run_id", None)
        if context["mode"] == "fresh":
            if completed_conversation(data_dir, run_id):
                raise ValueError("This question already has a successful retry. Open its latest answer before retrying.")
            # Keep failed fresh attempts in the same deletion/cleanup group.
            source.setdefault("conversation_id", run_id)
    return request["question"], video, source, context, previous
