"""Small, persistent history records independent of the server's live jobs."""
from __future__ import annotations

import json
import math
import re
import shutil
from pathlib import Path


def conversation_info(folder: Path) -> dict:
    try:
        source = json.loads((folder / "source.json").read_text())
        identifier = source.get("conversation_id")
        if isinstance(identifier, str) and re.fullmatch(r"[a-f0-9]{32}", identifier):
            return {"id": identifier, "title": source.get("conversation_title", "")}
    except (OSError, ValueError, AttributeError):
        pass
    return {"id": folder.name, "title": ""}


def conversation_folders(data_dir: Path, run_id: str, *, trashed=False) -> list[Path]:
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("Invalid run ID.")
    bucket = data_dir / ("trash" if trashed else "runs")
    if bucket.is_symlink():
        raise PermissionError("History folders cannot be symbolic links.")
    folder = bucket / run_id
    if folder.is_symlink() or not folder.is_dir():
        raise FileNotFoundError("Saved conversation not found.")
    identifier = conversation_info(folder)["id"]
    return [entry for entry in bucket.iterdir() if entry.is_dir() and not entry.is_symlink()
            and re.fullmatch(r"[a-f0-9]{32}", entry.name) and conversation_info(entry)["id"] == identifier]


def completed_conversation(data_dir: Path, run_id: str) -> list[Path]:
    return sorted(visible_completed_folders(conversation_folders(data_dir, run_id)),
                  key=lambda folder: ((folder / "result.json").stat().st_mtime_ns, folder.name))


def visible_completed_folders(folders) -> list[Path]:
    """Keep the last successful version of a turn; failed retries replace nothing."""
    completed = [folder for folder in folders if not folder.is_symlink()
                 and (folder / "result.json").is_file() and (folder / "trajectory.html").is_file()]
    replaced = set()
    for folder in completed:
        try:
            source = json.loads((folder / "source.json").read_text())
            replaced.add((conversation_info(folder)["id"], source.get("replaces_run_id")))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return [folder for folder in completed if (conversation_info(folder)["id"], folder.name) not in replaced]


def run_summary(trajectory: dict, completed_at: float) -> dict:
    usage = trajectory.get("token_usage", {}).get("total", {})
    return {
        "question": str(trajectory.get("question") or "Untitled analysis")[:20000],
        "answer": str(trajectory.get("final_answer") or "")[:400],
        "completed_at": completed_at,
        "tokens": usage.get("total_tokens"),
        "calls": trajectory.get("latency_metrics", {}).get("api_call_count", usage.get("requests")),
    }


def move_saved_run(data_dir: Path, run_id: str, *, restore: bool = False) -> None:
    """Move a saved conversation atomically between history and recoverable trash."""
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("Invalid run ID.")
    runs, trash = data_dir / "runs", data_dir / "trash"
    for bucket in (runs, trash):
        if bucket.is_symlink():
            raise PermissionError("History folders cannot be symbolic links.")
        bucket.mkdir(exist_ok=True)
    source, destination = (trash / run_id, runs / run_id) if restore else (runs / run_id, trash / run_id)
    if source.is_symlink() or not source.is_dir():
        raise FileNotFoundError("Saved analysis not found.")
    if not (source / "request.json").is_file() and not (
        (source / "result.json").is_file() and (source / "trajectory.html").is_file()
    ):
        raise FileNotFoundError("Saved analysis not found.")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("An analysis with this ID already exists at the destination.")
    members = conversation_folders(data_dir, run_id, trashed=restore)
    for member in members:
        target = destination.parent / member.name
        if target.exists() or target.is_symlink():
            raise FileExistsError("A conversation record already exists at the destination.")
    moved = []
    try:
        for member in members:
            target = destination.parent / member.name
            member.rename(target)
            moved.append((member, target))
    except OSError:
        for member, target in reversed(moved):
            target.rename(member)
        raise


def _source_upload(folder: Path) -> str | None:
    """Read only a managed upload basename; never trust an arbitrary stored path."""
    try:
        source = folder / "source.json"
        if source.is_file():
            name = json.loads(source.read_text(encoding="utf-8")).get("upload")
        else:
            # Compatibility with runs saved before source.json was introduced.
            name = json.loads((folder / "result.json").read_text(encoding="utf-8")).get("trajectory", {}).get("video_path")
        if isinstance(name, str) and re.fullmatch(r"[a-f0-9]{32}\.(mp4|mov|webm|mkv|avi|m4v)", name):
            return name
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def _upload_is_shared(data_dir: Path, folder: Path, name: str) -> bool:
    for bucket_name in ("runs", "trash"):
        bucket = data_dir / bucket_name
        if bucket.is_symlink():
            raise PermissionError("History folders cannot be symbolic links.")
        if not bucket.exists():
            continue
        for other in bucket.iterdir():
            if other != folder and other.is_dir() and not other.is_symlink() and _source_upload(other) == name:
                return True
    return False


def purge_saved_run(data_dir: Path, run_id: str) -> None:
    """Permanently delete every turn in a trashed conversation."""
    folder = data_dir / "trash" / run_id
    if folder.is_symlink():
        return _purge_one_run(data_dir, run_id)
    for member in conversation_folders(data_dir, run_id, trashed=True):
        _purge_one_run(data_dir, member.name)


def _purge_one_run(data_dir: Path, run_id: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("Invalid run ID.")
    trash = data_dir / "trash"
    if trash.is_symlink():
        raise PermissionError("Trash cannot be a symbolic link.")
    folder = trash / run_id
    if folder.is_symlink():
        # Remove the link itself, never anything it points to.
        folder.unlink()
        return
    if not folder.is_dir():
        raise FileNotFoundError("Deleted analysis not found in Trash.")
    name = _source_upload(folder)
    if name and not _upload_is_shared(data_dir, folder, name):
        uploads = data_dir / "uploads"
        if uploads.is_symlink():
            raise PermissionError("Uploads cannot be a symbolic link.")
        # Remove this first so a failed cleanup can still be retried using the
        # run's metadata. The run retains its own video copy until rmtree.
        (uploads / name).unlink(missing_ok=True)
    shutil.rmtree(folder)


def purge_trash(data_dir: Path) -> None:
    """Empty the dedicated trash directory, including incomplete/corrupt entries."""
    trash = data_dir / "trash"
    if trash.is_symlink():
        raise PermissionError("Trash cannot be a symbolic link.")
    if not trash.exists():
        return
    failures = []
    for entry in list(trash.iterdir()):
        try:
            if not entry.exists() and not entry.is_symlink():
                continue  # An earlier conversation purge also removed this turn.
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            elif re.fullmatch(r"[a-f0-9]{32}", entry.name):
                purge_saved_run(data_dir, entry.name)
            else:
                shutil.rmtree(entry)
        except OSError as exc:
            failures.append(str(exc))
    if failures:
        raise OSError(f"Could not fully empty Trash ({len(failures)} entries): " + "; ".join(failures))


def list_saved_runs(data_dir: Path, *, trashed: bool = False, jobs: dict | None = None) -> list[dict]:
    records = []
    bucket = data_dir / ("trash" if trashed else "runs")
    if not bucket.is_dir() or bucket.is_symlink():
        return records
    folders = [folder for folder in bucket.iterdir() if re.fullmatch(r"[a-f0-9]{32}", folder.name)
               and folder.is_dir() and not folder.is_symlink()]
    completed = set(visible_completed_folders(folders))
    sources = {}
    for folder in folders:
        try:
            source = json.loads((folder / "source.json").read_text())
            sources[folder.name] = source if isinstance(source, dict) else {}
        except (OSError, ValueError):
            sources[folder.name] = {}
    for folder in folders:
        result, canvas = folder / "result.json", folder / "trajectory.html"
        # Superseded successful attempts stay on disk but do not count twice.
        if result.is_file() and canvas.is_file() and folder not in completed:
            continue
        try:
            request_file = folder / "request.json"
            request = json.loads(request_file.read_text()) if request_file.is_file() else {}
            started_at = float(request.get("started_at", request_file.stat().st_mtime)) if request_file.is_file() else None
            summary_file = folder / "history.json"
            if folder not in completed:
                summary = {"question": request["question"], "answer": "", "completed_at": None}
                job = (jobs or {}).get(folder.name)
                if (folder / "cancelled.json").is_file() or (job and job.get("cancelled")):
                    status = "cancelled"
                elif (folder / "error.json").is_file():
                    status = "failed"
                elif job:
                    status = "running" if job["process"].poll() is None else "failed"
                else:
                    status = "cancelled"  # Interrupted by a server restart.
            elif summary_file.is_file():
                summary = json.loads(summary_file.read_text(encoding="utf-8"))
            else:
                # Older runs already have a native trajectory, without the large
                # image payloads in result.json. They remain visible after upgrade.
                trajectory = json.loads((folder / "trajectory.json").read_text(encoding="utf-8"))
                summary = run_summary(trajectory, result.stat().st_mtime)
            if not isinstance(summary.get("question"), str) or not isinstance(summary.get("answer", ""), str):
                continue
            completed_at = float(summary["completed_at"]) if folder in completed else None
            if folder in completed:
                status = "completed"
            started_at = started_at if started_at is not None else completed_at
            updated_at = completed_at if completed_at is not None else started_at
            if any(value is None or not math.isfinite(value) or not 0 <= value <= 253402300799
                   for value in (started_at, updated_at)):
                continue
            record = {"question": summary["question"][:20000], "answer": summary.get("answer", "")[:400]}
            record.update({key: summary.get(key) if type(summary.get(key)) is int else None
                           for key in ("tokens", "calls")})
            record.update(id=folder.name, completed_at=completed_at, started_at=started_at,
                          updated_at=updated_at, status=status,
                          canvas_url=f"/api/runs/{folder.name}/trajectory.html" if folder in completed else "",
                          run_url=f"/?run={folder.name}")
            conversation = conversation_info(folder)
            record.update(conversation_id=conversation["id"], conversation_title=conversation["title"])
            records.append(record)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # One missing or damaged artifact must not hide the other runs.
            continue
    groups = {}
    turns = {}
    for record in sorted(records, key=lambda record: (record["updated_at"], record["id"])):
        previous = groups.get(record["conversation_id"])
        title = record.pop("conversation_title")
        record["question"] = title or (previous["question"] if previous else record["question"])
        # All retries represent the same question, including failed attempts.
        turn_id, seen = record["id"], set()
        while turn_id not in seen:
            seen.add(turn_id)
            source = sources.get(turn_id, {})
            parent = source.get("replaces_run_id") or source.get("retry_of")
            if not isinstance(parent, str) or parent not in sources:
                break
            if conversation_info(bucket / parent)["id"] != record["conversation_id"]:
                break
            turn_id = parent
        turns.setdefault(record["conversation_id"], set()).add(turn_id)
        record["turn_count"] = len(turns[record["conversation_id"]])
        if previous:
            record["started_at"] = min(previous["started_at"], record["started_at"])
            record["answer"] = record["answer"] or previous["answer"]
            record["canvas_url"] = record["canvas_url"] or previous["canvas_url"]
            for key in ("tokens", "calls"):
                values = [value for value in (previous.get(key), record.get(key)) if isinstance(value, int)]
                record[key] = sum(values) if values else None
        if record["canvas_url"]:
            record["canvas_url"] = f"/api/runs/{record['conversation_id']}/trajectory.html"
        groups[record["conversation_id"]] = record
    return sorted(groups.values(), key=lambda record: (record["updated_at"], record["id"]), reverse=True)
