"""Loopback workbench server: python -m videopus.web.server.

Upload bytes separately from the JSON run request to avoid multipart buffering.
Each run has an isolated process; stopping a run terminates its API requests.
"""
from __future__ import annotations

import argparse
import atexit
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .settings import WEB_KEYS, validate_settings
from .credentials import CredentialStore
from .configuration import configuration_label, saved_configuration_label
from .history import list_saved_runs, move_saved_run, purge_saved_run, purge_trash, conversation_folders, completed_conversation, conversation_info
from .conversation import resolve_run_input, video_metadata, load_session_id, load_session_state, saved_video
from .retry import request_details, resolve_retry_input
from .tool_mode import saved_tool_mode, validate_question, validate_tool_mode
from .checkpoint import ANSWER_NOW_FILE, CHECKPOINT_FILE

ROOT = Path(__file__).resolve().parents[2]
MAX_UPLOAD = 2 * 1024 ** 3
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}


class WorkbenchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, data_dir: Path, frontend_dir: Path):
        self.data_dir = data_dir.resolve()
        self.frontend_dir = frontend_dir.resolve()
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "runs").mkdir(exist_ok=True)
        self.jobs: dict[str, dict] = {}
        self.credentials = CredentialStore(self.data_dir)
        self.lock = threading.Lock()
        self.closing = False
        self._cleanup_enabled = False
        self._cleaned = False
        super().__init__(address, Handler)
        try:
            # Recover leftovers from an uncatchable exit, e.g. SIGKILL or power
            # loss, only after binding succeeds. A failed second launch must
            # never clean the running server's trash.
            purge_trash(self.data_dir)
        except Exception:
            super().server_close()
            raise
        self._cleanup_enabled = True

    def close_jobs(self):
        with self.lock:
            for job in self.jobs.values():
                stop_process(job["process"])

    def server_close(self):
        try:
            if self._cleanup_enabled:
                with self.lock:
                    self.closing = True
                    if not self._cleaned:
                        for job in self.jobs.values():
                            stop_process(job["process"])
                        purge_trash(self.data_dir)
                        self._cleaned = True
        finally:
            super().server_close()


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


class Handler(BaseHTTPRequestHandler):
    server: WorkbenchServer
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def json(self, value, status=200):
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def guard(self, mutation=False):
        host = urlsplit("http://" + self.headers.get("Host", "")).hostname
        origin = self.headers.get("Origin")
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise PermissionError("Only loopback access is allowed.")
        allowed = {f"http://{name}:{port}" for name in ("127.0.0.1", "localhost")
                   for port in (self.server.server_port, 5173)}
        if origin and origin not in allowed:
            raise PermissionError("This origin is not allowed to access the local server.")
        if mutation and self.headers.get("X-Videopus-Client") != "workbench":
            raise PermissionError("Missing workbench request header.")

    def body_length(self, maximum):
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("Uploads require Content-Length.")
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > maximum:
            raise ValueError(f"Empty body or upload exceeds the limit ({maximum // 1024 ** 2} MB).")
        return length

    def read_json(self):
        value = json.loads(self.rfile.read(self.body_length(1024 ** 2)))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def do_POST(self):
        try:
            self.guard(mutation=True)
            if self.path == "/api/uploads":
                return self.upload()
            if self.path == "/api/runs":
                return self.start_run()
            if self.path == "/api/credentials":
                body = self.read_json()
                return self.json({"credentials": self.server.credentials.save(body.get("profiles"))})
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/retry", self.path):
                return self.start_run(retry_id=self.path.split("/")[3])
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/cancel", self.path):
                return self.cancel(self.path.split("/")[3])
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/finish", self.path):
                return self.request_finish(self.path.split("/")[3])
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/answer-now", self.path):
                return self.request_answer_now(self.path.split("/")[3])
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/restore", self.path):
                return self.change_saved_run(self.path.split("/")[3], restore=True)
            self.json({"error": "Endpoint not found."}, 404)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            self.close_connection = True
            self.json({"error": str(exc)}, 400)
        except PermissionError as exc:
            self.close_connection = True
            self.json({"error": str(exc)}, 403)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            self.close_connection = True
            self.json({"error": "The local server could not process the request. Check its terminal."}, 500)

    def do_DELETE(self):
        try:
            self.guard(mutation=True)
            if self.path == "/api/credentials":
                self.server.credentials.delete(self.read_json().get("references"))
                return self.json({"status": "deleted"})
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}", self.path):
                return self.change_saved_run(self.path.split("/")[3])
            if re.fullmatch(r"/api/trash/[a-f0-9]{32}", self.path):
                return self.purge_run(self.path.split("/")[3])
            self.json({"error": "Endpoint not found."}, 404)
        except PermissionError as exc:
            self.json({"error": str(exc)}, 403)
        except (ValueError, TypeError) as exc:
            self.close_connection = True
            self.json({"error": str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            self.json({"error": "Could not delete the saved item. Please retry."}, 500)

    def change_saved_run(self, run_id, *, restore=False):
        with self.server.lock:
            if self.server.closing:
                return self.json({"error": "The server is shutting down."}, 503)
            try:
                members = conversation_folders(self.server.data_dir, run_id, trashed=restore)
                if any(self.server.jobs.get(member.name) and self.server.jobs[member.name]["process"].poll() is None for member in members):
                    return self.json({"error": "This conversation is still running. Wait for it to finish."}, 409)
                move_saved_run(self.server.data_dir, run_id, restore=restore)
            except FileNotFoundError as exc:
                return self.json({"error": str(exc)}, 404)
            except FileExistsError as exc:
                return self.json({"error": str(exc)}, 409)
            # A deleted completed run must no longer be returned from live jobs.
            for member in members:
                self.server.jobs.pop(member.name, None)
        self.json({"id": run_id, "status": "restored" if restore else "deleted"})

    def purge_run(self, run_id):
        with self.server.lock:
            if self.server.closing:
                return self.json({"error": "The server is shutting down."}, 503)
            job = self.server.jobs.get(run_id)
            if job and job["process"].poll() is None:
                return self.json({"error": "This analysis is still running."}, 409)
            try:
                purge_saved_run(self.server.data_dir, run_id)
            except FileNotFoundError as exc:
                return self.json({"error": str(exc)}, 404)
            self.server.jobs.pop(run_id, None)
        self.json({"id": run_id, "status": "purged"})

    def upload(self):
        size = self.body_length(MAX_UPLOAD)
        name = Path(unquote(self.headers.get("X-Filename", "video.mp4"))).name
        suffix = Path(name).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise ValueError("Choose an MP4, MOV, WebM, MKV, AVI, or M4V video.")
        upload_id = uuid.uuid4().hex
        destination = self.server.data_dir / "uploads" / (upload_id + suffix)
        remaining = size
        try:
            with destination.open("xb") as output:
                while remaining:
                    chunk = self.rfile.read(min(1024 ** 2, remaining))
                    if not chunk:
                        raise ValueError("Video upload was interrupted. Please retry.")
                    output.write(chunk)
                    remaining -= len(chunk)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        self.json({"upload_id": upload_id, "name": name, "size": size}, 201)

    def start_run(self, retry_id=None):
        body = self.read_json()
        with self.server.lock:
            if self.server.closing:
                return self.json({"error": "The server is shutting down."}, 503)
            if sum(j["process"].poll() is None for j in self.server.jobs.values()) >= 2:
                return self.json({"error": "Two runs are already active. Wait for one to finish or stop a run."}, 409)
            if retry_id:
                original = self.server.jobs.get(retry_id)
                if original and original["process"].poll() is None:
                    return self.json({"error": "This question is still running."}, 409)
                for job in self.server.jobs.values():
                    if job["process"].poll() is None:
                        running_source = json.loads((job["folder"] / "source.json").read_text())
                        if running_source.get("retry_of") == retry_id:
                            return self.json({"error": "A retry is already running for this question."}, 409)
                question, video, source, context, previous_folders = resolve_retry_input(self.server.data_dir, retry_id)
                tool_mode = saved_tool_mode(self.server.data_dir / "runs" / retry_id)
            else:
                tool_mode = validate_tool_mode(body.get("tool_mode"))
                question = body.get("question")
                video, source, context = resolve_run_input(self.server.data_dir, body)
                previous_folders = completed_conversation(self.server.data_dir, source["source_run_id"]) if context["mode"] == "continue" else []
            parent_id = retry_id or source.get("source_run_id")
            configuration = self.server.credentials.load_run_configuration(self.server.data_dir / "runs" / parent_id) if parent_id else None
            if configuration is None:
                settings = validate_settings(body.get("settings"))
                settings = self.server.credentials.resolve(settings, body.get("credential_refs"))
                configuration = {"label": configuration_label(body.get("configuration")), "settings": settings}
            else:
                # Follow-ups, Fresh Context, and retries all retain the original
                # configuration, even after its editable profile changes or is deleted.
                settings = validate_settings(configuration["settings"])
                configuration = {**configuration, "settings": settings}
            question = validate_question(question)
            if source.get("conversation_id"):
                if any(job["process"].poll() is None and conversation_info(job["folder"])["id"] == source["conversation_id"] for job in self.server.jobs.values()):
                    return self.json({"error": "This conversation already has a running question."}, 409)
            resume_state = load_session_state(previous_folders[-1]) if previous_folders else None
            session_id = (resume_state or {}).get("session_id")
            if not session_id and (retry_id or source.get("source_run_id")):
                session_id = load_session_id(video.parent)
            run_id = uuid.uuid4().hex
            folder = self.server.data_dir / "runs" / run_id
            folder.mkdir()
            self.server.credentials.save_run_configuration(folder, configuration)
            source.setdefault("conversation_id", run_id)
            source["conversation_title"] = source.get("conversation_title") or question.strip()
            if session_id:
                source["session_id"] = session_id
            (folder / "source.json").write_text(json.dumps(source), encoding="utf-8")
            (folder / "context.json").write_text(json.dumps(context, ensure_ascii=False), encoding="utf-8")
            # Persist only the input needed to retry, never API credentials.
            started_at = time.time()
            (folder / "request.json").write_text(json.dumps({"question": question.strip(), "tool_mode": tool_mode, "started_at": started_at, "configuration": configuration["label"]}, ensure_ascii=False), encoding="utf-8")
            # Snapshot the video before releasing the lock: deleting the parent
            # task must not interrupt this run or its eventual portable canvas.
            local_video = folder / ("video" + video.suffix)
            try:
                os.link(video, local_video)
            except OSError:
                shutil.copy2(video, local_video)
            spec = {"folder": str(folder), "video_path": str(local_video),
                    "question": question.strip(), "tool_mode": tool_mode, "settings": settings, "context": context,
                    "session_id": session_id, "resume_state": resume_state,
                    "previous_folders": [str(path) for path in previous_folders]}
            process = subprocess.Popen(
                [sys.executable, "-m", "videopus.web.worker"], cwd=ROOT,
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self.server.jobs[run_id] = {"process": process, "folder": folder,
                                        "started": started_at, "cancelled": False, "spec": spec}
            try:
                process.stdin.write(json.dumps(spec).encode("utf-8"))
                process.stdin.close()
            except Exception:
                stop_process(process)
                raise
        self.json({"id": run_id, "status": "running", "tool_mode": tool_mode, "video": video_metadata(folder), "configuration": configuration["label"]}, 202)

    def request_finish(self, run_id):
        with self.server.lock:
            job = self.server.jobs.get(run_id)
            if not job:
                return self.json({"error": "Run not found."}, 404)
            folder = job["folder"]
            if job["cancelled"] or job["process"].poll() is not None or any(
                (folder / name).exists() for name in ("result.json", "error.json")
            ):
                return self.json({"id": run_id, "status": "finished"})
            # Each worker observes only its own marker at orchestration boundaries.
            # Repeating the request is harmless; immediate cancellation still works.
            (folder / "finish-requested.json").touch(exist_ok=True)
        self.json({"id": run_id, "status": "running", "finish_requested": True}, 202)

    def request_answer_now(self, run_id):
        with self.server.lock:
            job = self.server.jobs.get(run_id)
            if not job:
                return self.json({"error": "Run not found."}, 404)
            folder = job["folder"]
            if job["cancelled"] or job["process"].poll() is not None or any(
                (folder / name).exists() for name in ("result.json", "error.json")
            ):
                return self.json({"id": run_id, "status": "finished"})
            if not (folder / ANSWER_NOW_FILE).exists():
                checkpoint = folder / CHECKPOINT_FILE
                if not checkpoint.is_file():
                    return self.json({"error": "The initial video context is still being prepared. Try again once it is ready."}, 409)
                # Freeze the last complete boundary before terminating all of
                # this worker's inspection threads and open model connections.
                frozen = checkpoint.read_bytes()
                json.loads(frozen)  # Do not stop a healthy run for a corrupt checkpoint.
                job["restarting"] = True
                try:
                    stop_process(job["process"])
                    if (folder / "result.json").exists() or (folder / "error.json").exists():
                        return self.json({"id": run_id, "status": "finished"})
                    (folder / ANSWER_NOW_FILE).write_bytes(frozen)
                    (folder / "finish-requested.json").touch(exist_ok=True)
                    spec = {**job["spec"], "answer_now": True}
                    process = subprocess.Popen(
                        [sys.executable, "-m", "videopus.web.worker"], cwd=ROOT,
                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    job["process"] = process
                    try:
                        process.stdin.write(json.dumps(spec).encode("utf-8"))
                        process.stdin.close()
                    except Exception:
                        stop_process(process)
                        raise
                finally:
                    job["restarting"] = False
        self.json({"id": run_id, "status": "running", "finish_requested": True, "answer_now_requested": True}, 202)

    def cancel(self, run_id):
        with self.server.lock:
            job = self.server.jobs.get(run_id)
            if not job:
                return self.json({"error": "Run not found."}, 404)
            if job["process"].poll() is None:
                job["cancelled"] = True
                stop_process(job["process"])
                (job["folder"] / "cancelled.json").write_text(json.dumps({"elapsed": round(time.time() - job["started"], 1)}))
        self.json({"id": run_id, "status": "cancelled" if job["cancelled"] else "finished"})

    def do_GET(self):
        try:
            self.guard()
            path = urlsplit(self.path).path
            if path == "/api/health":
                return self.json({"status": "ok", "max_upload_bytes": MAX_UPLOAD})
            if path == "/api/presets":
                return self.presets()
            if path == "/api/runs":
                with self.server.lock:
                    records = list_saved_runs(self.server.data_dir, jobs=self.server.jobs)
                return self.json({"runs": records})
            if path == "/api/trash":
                return self.json({"runs": list_saved_runs(self.server.data_dir, trashed=True)})
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/events", path):
                return self.events(path.split("/")[3])
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}/(trajectory\.html|trajectory\.json|video\.(mp4|mov|webm|mkv|avi|m4v))", path):
                return self.run_artifact(path)
            if re.fullmatch(r"/api/runs/[a-f0-9]{32}", path):
                return self.job_status(path.split("/")[-1])
            if path.startswith("/api/"):
                return self.json({"error": "Endpoint not found."}, 404)
            self.static_file(path)
        except PermissionError as exc:
            self.json({"error": str(exc)}, 403)
        except FileNotFoundError:
            self.json({"error": "The saved analysis no longer exists here."}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def presets(self):
        from ..config import load_config_overrides
        profiles = []
        for path in sorted((ROOT / "videopus/resources/configs").glob("*.yaml")):
            config = load_config_overrides(path)
            # Never return key values, even for future profiles containing secrets.
            config = {k: v for k, v in config.items() if k in WEB_KEYS and not k.endswith("api_key") and k != "api_extra_headers"}
            profiles.append({"id": path.name, "name": path.stem.removeprefix("vllm_").replace("_", " "), "settings": config})
        self.json({"presets": profiles})

    def job_status(self, run_id):
        with self.server.lock:
            job = self.server.jobs.get(run_id)
        if not job:
            folder = self.server.data_dir / "runs" / run_id
            if (folder / "result.json").is_file():
                return self.json(self.completed_response(run_id))
            if saved_video(folder) is not None:
                error = folder / "error.json"
                cancelled = folder / "cancelled.json"
                response = {"id": run_id, "status": "failed" if error.is_file() else "cancelled",
                            "video": video_metadata(folder), "elapsed": 0}
                if error.is_file():
                    response.update(json.loads(error.read_text()))
                elif cancelled.is_file():
                    response.update(json.loads(cancelled.read_text()))
                else:
                    response["error"] = "The run was interrupted when the server stopped. Retry to start it again."
                response.update(self.retry_response(folder))
                return self.json(response)
            return self.json({"error": "Run not found. The server may have restarted."}, 404)
        folder = job["folder"]
        result = folder / "result.json"
        error = folder / "error.json"
        status = "running"
        if job["cancelled"]:
            status = "cancelled"
        elif result.exists():
            status = "completed"
        elif error.exists() or (not job.get("restarting") and job["process"].poll() is not None):
            status = "failed"
        if status != "running" and "finished" not in job:
            job["finished"] = time.time()
        response = {"id": run_id, "status": status, "video": video_metadata(folder),
                    "elapsed": round(job.get("finished", time.time()) - job["started"], 1)}
        if status == "completed":
            response.update(self.completed_response(run_id))
        elif status == "failed":
            response.update(json.loads(error.read_text()) if error.exists() else {"error": "The run process exited unexpectedly. Check the video decoder and runtime environment."})
        elif status == "running":
            response["finish_requested"] = (folder / "finish-requested.json").is_file()
            response["answer_now_requested"] = (folder / ANSWER_NOW_FILE).is_file()
            response["can_answer_now"] = (folder / CHECKPOINT_FILE).is_file() and not response["answer_now_requested"]
            if (folder / "phase.json").exists():
                response.update(json.loads((folder / "phase.json").read_text()))
        if status in {"running", "failed", "cancelled"}:
            response.update(self.retry_response(folder))
        self.json(response)

    def retry_response(self, folder):
        try:
            question, _video, _source, _context, previous = resolve_retry_input(self.server.data_dir, folder.name)
            return {"can_retry": True, "configuration": saved_configuration_label(folder), "request": {**request_details(folder), "question": question},
                    "previous_runs": [{"id": path.name, "result": json.loads((path / "result.json").read_text())} for path in previous]}
        except (OSError, ValueError, TypeError, KeyError):
            return {"can_retry": False, "configuration": saved_configuration_label(folder)}

    def completed_response(self, run_id):
        folders = completed_conversation(self.server.data_dir, run_id)
        current = folders[-1]
        canvas_id = conversation_info(current)["id"]
        return {"id": current.name, "status": "completed", "video": video_metadata(current),
                "tool_mode": saved_tool_mode(current),
                "configuration": saved_configuration_label(current),
                "can_retry": saved_video(current) is not None,
                "result": json.loads((current / "result.json").read_text()),
                "canvas_url": f"/api/runs/{canvas_id}/trajectory.html",
                "previous_runs": [{"id": folder.name, "result": json.loads((folder / "result.json").read_text()),
                                   } for folder in folders[:-1]]}

    def run_artifact(self, path):
        parts = path.split("/")
        file = self.server.data_dir / "runs" / parts[3] / parts[4]
        if parts[4] == "trajectory.html" and file.parent.is_dir():
            completed = completed_conversation(self.server.data_dir, parts[3])
            if completed:
                file = completed[-1] / "trajectory.html"
        if not file.is_file():
            return self.json({"error": "The trajectory artifact is not ready or no longer exists."}, 404)
        size = file.stat().st_size
        start, end = 0, size - 1
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            if not match or int(match[1]) >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start = int(match[1]); end = min(int(match[2]) if match[2] else size - 1, size - 1)
            if end < start:
                return self.json({"error": "Invalid video byte range."}, 416)
        self.send_response(206 if range_header else 200)
        self.send_header("Content-Type", mimetypes.guess_type(file)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if range_header:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if file.suffix == ".html":
            self.send_header("Content-Security-Policy", "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        with file.open("rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = stream.read(min(1024 ** 2, remaining))
                if not chunk: break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def events(self, run_id):
        job = self.server.jobs.get(run_id)
        folder = job["folder"] if job else self.server.data_dir / "runs" / run_id
        if not job and not (folder / "result.json").is_file() and saved_video(folder) is None:
            return self.json({"error": "Run not found."}, 404)
        try:
            last_id = max(0, int(self.headers.get("Last-Event-ID", "0")))
        except ValueError:
            last_id = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        offset = 0
        heartbeat = time.monotonic()
        while True:
            file = folder / "events.ndjson"
            if file.exists():
                with file.open("r", encoding="utf-8") as stream:
                    stream.seek(offset)
                    for line in iter(stream.readline, ""):
                        if not line.endswith("\n"):
                            break
                        offset += len(line.encode("utf-8"))
                        record = json.loads(line)
                        if record["sequence"] > last_id:
                            last_id = record["sequence"]
                            self.wfile.write(f"id: {last_id}\nevent: update\ndata: {line.strip()}\n\n".encode("utf-8"))
                            self.wfile.flush()
            terminal = not job or job["cancelled"] or (folder / "result.json").exists() or (folder / "error.json").exists() or (not job.get("restarting") and job["process"].poll() is not None)
            if terminal:
                self.wfile.write(b"event: done\ndata: {}\n\n")
                self.wfile.flush()
                return
            if time.monotonic() - heartbeat > 10:
                self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                heartbeat = time.monotonic()
            time.sleep(0.15)

    def static_file(self, path):
        root = self.server.frontend_dir
        file = (root / unquote(path).lstrip("/")).resolve()
        if not file.is_relative_to(root) or file.is_relative_to(self.server.credentials.directory.resolve()) or file.name == "configuration.enc":
            return self.json({"error": "Path is not accessible."}, 403)
        if file.is_dir():
            file /= "index.html"
        if not file.is_file():
            return self.json({"error": "Page not found. Run cd frontend && npm run build first."}, 404)
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(file)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(file.stat().st_size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        with file.open("rb") as stream:
            shutil.copyfileobj(stream, self.wfile)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Videopus local workbench")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "output/web")
    parser.add_argument("--frontend-dir", type=Path, default=ROOT / "frontend/dist")
    args = parser.parse_args(argv)
    server = WorkbenchServer(("127.0.0.1", args.port), args.data_dir, args.frontend_dir)
    atexit.register(server.server_close)
    stop_signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        stop_signals.append(signal.SIGHUP)
    def request_stop(_signum, _frame):
        raise SystemExit(0)
    previous_handlers = {sig: signal.signal(sig, request_stop) for sig in stop_signals}
    print(f"Videopus Workspace: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # A second Ctrl+C must not interrupt an in-progress permanent cleanup.
        for sig in stop_signals:
            signal.signal(sig, signal.SIG_IGN)
        try:
            server.server_close()
            atexit.unregister(server.server_close)
        finally:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)


if __name__ == "__main__":
    main()
