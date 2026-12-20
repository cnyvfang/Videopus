"""Portable follow-up context and managed video reuse for workbench tasks."""
from __future__ import annotations

import json
import re
from pathlib import Path
from .history import completed_conversation, conversation_info

VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
MAX_CONTEXT_BYTES = 2 * 1024 ** 2


def load_session_id(folder: Path) -> str | None:
    """Read routing identity without requiring resumable conversation context."""
    for name in ("session-state.json", "source.json"):
        try:
            state = json.loads((folder / name).read_text())
            session_id = state.get("session_id")
            if isinstance(session_id, str) and session_id.strip():
                return session_id
        except (OSError, ValueError, AttributeError):
            pass
    return None


def load_session_state(folder: Path) -> dict:
    try:
        state = json.loads((folder / "session-state.json").read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("This saved conversation has no resumable API context. Choose Fresh Context.") from exc
    if state.get("api_mode") == "responses":
        replay = state.get("responses_history")
        if not state.get("previous_response_id") and not (isinstance(replay, list) and replay):
            raise ValueError("The API did not return a reusable response ID. Enable response persistence on your API service/account or choose Fresh Context.")
    elif state.get("api_mode") == "chat_completions":
        if not isinstance(state.get("messages"), list) or not state["messages"]:
            raise ValueError("The saved chat context is unavailable. Choose Fresh Context.")
    else:
        raise ValueError("The saved API context is unsupported. Choose Fresh Context.")
    return state


def saved_video(folder: Path) -> Path | None:
    if folder.is_symlink():
        return None
    videos = [file for file in folder.glob("video.*")
              if file.suffix in VIDEO_SUFFIXES and file.is_file() and not file.is_symlink()]
    return videos[0] if len(videos) == 1 else None


def video_metadata(folder: Path) -> dict | None:
    video = saved_video(folder)
    if video is None:
        return None
    name = "Current video"
    try:
        source = json.loads((folder / "source.json").read_text())
        name = source.get("video_name") or name
    except (OSError, ValueError, AttributeError):
        pass
    return {"name": name, "size": video.stat().st_size,
            "url": f"/api/runs/{folder.name}/{video.name}"}


def conversation_turn(trajectory: dict) -> dict:
    """Retain user-visible Q&A and observations, not credentials or API envelopes."""
    inspections = []
    for step in trajectory.get("steps", []):
        if step.get("action", {}).get("function") != "inspect_video":
            continue
        ranges = step.get("sub_agent", {}).get("response", {}).get("per_range", [])
        if ranges:
            for item in ranges:
                inspections.append({key: item[key] for key in
                                    ("range", "mode", "query", "output_text") if key in item})
        else:
            inspections.append({"ranges": step.get("action", {}).get("parameters", {}).get("ranges", []),
                                "output_text": step.get("observation", {}).get("outcome", "")})
    return {"question": trajectory["question"], "answer": trajectory.get("final_answer", ""),
            "inspections": inspections}


def resolve_run_input(data_dir: Path, body: dict) -> tuple[Path, dict, dict]:
    """Resolve exactly one video source and a fresh or inherited context snapshot."""
    mode = body.get("context_mode", "fresh")
    if mode not in {"fresh", "continue"}:
        raise ValueError("Choose Fresh context or Continue context.")
    upload_id, source_id = body.get("upload_id"), body.get("source_run_id")
    if bool(upload_id) == bool(source_id):
        raise ValueError("Choose one uploaded video or an existing task video.")
    context = {"mode": mode, "turns": []}
    if source_id:
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-f0-9]{32}", source_id):
            raise ValueError("Invalid source task.")
        folder = data_dir / "runs" / source_id
        video = saved_video(folder)
        if video is None:
            raise ValueError("The task video is unavailable. Attach a video to start again.")
        if mode == "continue":
            if not (folder / "result.json").is_file():
                raise ValueError("Continue Context requires a completed answer. Retry this question or choose Fresh Context.")
            # Reopening an older turn still continues the latest turn in that
            # conversation. Independent questions must explicitly start fresh.
            folder = completed_conversation(data_dir, source_id)[-1]
            source_id = folder.name
            video = saved_video(folder)
            if video is None:
                raise ValueError("The conversation video is unavailable. Attach a video to start again.")
        source = {"video_name": video_metadata(folder)["name"], "source_run_id": source_id}
        # Propagate the managed upload reference for shared-upload cleanup.
        source_file = folder / "source.json"
        if source_file.is_file():
            upload = json.loads(source_file.read_text()).get("upload")
            if isinstance(upload, str) and re.fullmatch(r"[a-f0-9]{32}\.(mp4|mov|webm|mkv|avi|m4v)", upload):
                source["upload"] = upload
        if mode == "continue":
            info = conversation_info(folder)
            summary = json.loads((folder / "history.json").read_text()) if (folder / "history.json").is_file() else {}
            source.update(conversation_id=info["id"], conversation_title=info["title"] or summary.get("question", ""))
            prior_file = folder / "context.json"
            previous = json.loads(prior_file.read_text()) if prior_file.is_file() else {}
            trajectory = json.loads((folder / "trajectory.json").read_text())
            context.update(source_run_id=source_id,
                           turns=[*previous.get("turns", []), conversation_turn(trajectory)])
            if len(json.dumps(context, ensure_ascii=False).encode("utf-8")) > MAX_CONTEXT_BYTES:
                raise ValueError("This conversation is too large to continue. Choose Fresh context.")
    else:
        if mode == "continue":
            raise ValueError("Continue context requires a completed task using the same video.")
        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise ValueError("Upload a video first.")
        videos = [file for file in (data_dir / "uploads").glob(upload_id + ".*")
                  if file.suffix in VIDEO_SUFFIXES and file.is_file() and not file.is_symlink()]
        if len(videos) != 1:
            raise ValueError("Video not found. Please upload it again.")
        video = videos[0]
        name = body.get("video_name") or "Current video"
        if not isinstance(name, str) or len(name) > 255:
            raise ValueError("Invalid video name.")
        source = {"upload": video.name, "video_name": Path(name).name}
    source["context_mode"] = mode
    return video, source, context
