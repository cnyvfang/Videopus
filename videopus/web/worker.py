"""Isolated, cancellable run. Credentials arrive on stdin, never argv/disk."""
from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import sys
import threading
import time
from pathlib import Path

from .history import run_summary
from .tool_mode import validate_question, validate_tool_mode
from .checkpoint import ANSWER_NOW_FILE, CHECKPOINT_FILE, capture_checkpoint, restore_checkpoint


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def main_reasoning_content(record: dict) -> str:
    """Use only reasoning explicitly returned in this Orchestrator response."""
    message = record.get("message") or {}
    for value in (record.get("reasoning_content"), record.get("reasoning_summary"),
                  message.get("reasoning_content"), message.get("reasoning")):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def build_runtime_config(settings: dict, folder: Path, tool_mode: str | None = None) -> dict:
    """Build worker settings with per-question tool selection and transport defaults."""
    from ..config import init_config, normalize_config, videopus_general_config, videopus_prompts_config

    settings = normalize_config(settings)
    config = {**videopus_general_config, **videopus_prompts_config, **settings}
    # Preserve locally configured headers when the browser sends an empty mapping.
    config["api_extra_headers"] = {
        **(videopus_general_config.get("api_extra_headers") or {}),
        **(settings.get("api_extra_headers") or {}),
    }
    # The composer owns tool selection for every question, including fresh runs.
    tool_mode = validate_tool_mode(tool_mode)
    config.update(inspect_video_enabled=tool_mode != "disabled",
                  main_agent_initial_tool_required=tool_mode == "forced")
    if tool_mode == "disabled":
        config["main_agent_max_tool_calls"] = 0
    # Provider overrides must not contradict this request's tool selection.
    for key in ("api_extra_body", "main_agent_api_extra_body"):
        if isinstance(config.get(key), dict):
            config[key] = {name: value for name, value in config[key].items()
                           if name not in {"tools", "tool_choice", "functions", "function_call", "parallel_tool_calls"}}
    # Keep the saved preference, but only request summaries where the UI enables it.
    if config.get("api_client_type") == "vllm" or config.get("api_mode") != "responses":
        config["responses_reasoning_summary"] = None
    config.update(run_dir=str(folder), image_previews_save_enabled=True,
                  visual_handoff_save_artifacts_enabled=True)
    if not config.get("api_key"):
        config["api_key"] = "OPENAI_API_KEY"
    return init_config(config, argparse.Namespace())


def run(spec: dict) -> int:
    from ..agent import VideopusAgent
    from ..presentation.evidence_previews import build_evidence_previews
    from ..presentation.input_previews import build_input_previews
    from ..presentation import write_trajectory_html

    folder = Path(spec["folder"])
    answer_checkpoint = json.loads((folder / ANSWER_NOW_FILE).read_text()) if spec.get("answer_now") else None
    tool_mode = validate_tool_mode(spec.get("tool_mode"))
    question = validate_question(spec.get("question"))
    config = build_runtime_config(spec["settings"], folder, tool_mode)
    tools_disabled = tool_mode == "disabled"
    continuing = spec.get("context", {}).get("mode") == "continue"
    resume = (spec.get("resume_state") or {}) if continuing else {}
    session_id = (answer_checkpoint or {}).get("session_id") or resume.get("session_id") or spec.get("session_id")
    if session_id:
        config["api_session_id"] = session_id
    # Fresh contexts always sample; continued questions reuse the API context.
    sample_overview = not continuing
    if continuing:
        # This starts a new question within an existing API conversation.
        if config.get("api_mode") == "responses":
            config["responses_previous_response_id_enabled"] = not bool(resume.get("responses_history"))
    sampling_reused = continuing and not sample_overview
    secrets = [v for k, v in config.items() if "key" in k and isinstance(v, str) and v]
    secrets.extend(v for k, v in os.environ.items() if "API_KEY" in k and v)
    event_lock = threading.Lock()
    sequence = 0
    if spec.get("answer_now"):
        # Preserve SSE IDs across the worker replacement. A killed writer can
        # leave one incomplete line, which SSE readers have not consumed yet.
        events = folder / "events.ndjson"
        if events.exists():
            with events.open("r+b") as stream:
                boundary = 0
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    sequence = json.loads(line)["sequence"]
                    boundary += len(line)
                stream.truncate(boundary)

    def with_images(value):
        if isinstance(value, list):
            return [with_images(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {key: with_images(item) for key, item in value.items()
                  if key not in {"instructions", "input", "request", "image_path", "image_rel_path"}}
        saved = value.get("image_path") or value.get("image_rel_path")
        if saved:
            file = Path(saved)
            file = file if file.is_absolute() else folder / file
            if file.resolve().is_relative_to(folder.resolve()) and file.is_file():
                mime = "image/png" if file.suffix == ".png" else "image/jpeg"
                result["image_url"] = f"data:{mime};base64," + base64.b64encode(file.read_bytes()).decode("ascii")
        return result

    def publish(event, payload):
        nonlocal sequence
        record = {"type": event, **with_images(payload)}
        # Executors finish independently on different threads. Keep complete
        # NDJSON records ordered and atomically visible to the SSE reader.
        with event_lock:
            sequence += 1
            record["sequence"] = sequence
            with (folder / "events.ndjson").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    config["_event_callback"] = publish
    config["_final_answer_requested"] = (folder / "finish-requested.json").is_file

    def save_checkpoint(agent):
        write_json(folder / CHECKPOINT_FILE, capture_checkpoint(agent))
        publish("answer_checkpoint", {"completed_round": max((step.step_id for step in agent.trajectory_steps), default=0)})

    config["_save_answer_checkpoint"] = save_checkpoint

    class StreamingAgent(VideopusAgent):
        def _configured_tool_names(self):
            return [] if tools_disabled else super()._configured_tool_names()

        def reset(self):
            super().reset()
            if continuing:
                if self.api_mode == "responses":
                    if resume.get("responses_history"):
                        self.responses_history = copy.deepcopy(resume["responses_history"])
                    else:
                        self.previous_response_id = resume["previous_response_id"]
                        if self.client_type == "vllm":
                            self.responses_output_replay = copy.deepcopy(resume.get("responses_output_replay", []))
                else:
                    self.messages = copy.deepcopy(resume["messages"])
                self.config["_visual_handoff_returned_state"] = copy.deepcopy(resume.get("returned_visual_state", {}))

        def _build_initial_input_content(self, question, subtitles_str):
            if continuing:
                return [{"type": "input_text", "text": question}]
            return super()._build_initial_input_content(question, subtitles_str)

        def _turn_guidance_text(self, *, final_answer_required=False):
            if self._final_answer_requested():
                return (("The user stopped the current inspection round. Its incomplete results were discarded. "
                         "Answer using only the initial video context and previously completed inspection rounds.\n\n"
                         if spec.get("answer_now") else "")
                        + "The user requested an early final answer. Aggregate the evidence already available, "
                        "do not start more inspections, and state any uncertainty caused by incomplete evidence.\n\n"
                        + super()._turn_guidance_text(final_answer_required=True))
            # A user-selected no-tools mode is not an exhausted inspection run.
            # Tool schemas/budget and the execution guard enforce it without
            # adding a persistent forced-answer user message to the conversation.
            if tools_disabled:
                return ""
            return super()._turn_guidance_text(final_answer_required=final_answer_required)

        def _build_overview_input_content(self, question):
            if sampling_reused:
                return [], {}
            publish("overview_started", {})
            content, metadata = super()._build_overview_input_content(question)
            publish("overview_completed", {"overview": metadata})
            return content, metadata

        def _exec_action(self, action):
            if tools_disabled:
                raise ValueError("Tool calls are disabled for this request.")
            main_response = self.main_response_history[-1] if self.main_response_history else {}
            round_id = main_response.get("step_id", 1)
            reasoning = main_reasoning_content(main_response)
            publish("action_started", {"round": round_id, "action": action.to_dict(), "reasoning_content": reasoning})
            result = super()._exec_action(action)
            request, response = self._tool_result_details(result)
            step = {"step_id": round_id, "action": action.to_dict(),
                    "main_agent": {"reasoning_content": reasoning},
                    "sub_agent": {"request": request, "response": response},
                    "observation": {"outcome": self._normalize_tool_result(result)[0]}}
            evidence = build_evidence_previews({"steps": [step]}, folder)
            publish("action_completed", {"step": step, "evidence_previews": evidence})
            return result

    try:
        write_json(folder / "context.json", spec.get("context", {"mode": "fresh", "turns": []}))
        if not spec.get("answer_now"):
            publish("run_started", {"question": question, "tool_mode": tool_mode, "global_sampling_reused": sampling_reused})
        agent = StreamingAgent(config=config, video_path=spec["video_path"],
                             output_dir=str(folder), verbose=False)
        # Keep routing identity available for retries even if the API call fails.
        source_file = folder / "source.json"
        source = json.loads(source_file.read_text()) if source_file.is_file() else {}
        write_json(source_file, {**source, "session_id": agent.session_id})
        identity = {"api_mode": agent.api_mode, "provider": agent.client_type,
                    "base_url": agent.api_base, "model": agent.main_model_name,
                    "api_version": agent.main_api_version if agent.client_type == "azure_openai" else None}
        previous_identity = dict(resume.get("identity") or {})
        if previous_identity and (previous_identity.get("provider") != "azure_openai"
                                  or previous_identity.get("api_mode") == "responses"):
            previous_identity["api_version"] = None
        if continuing and previous_identity != identity:
            raise ValueError("Continue Context requires the original provider, protocol, endpoint, and model. Select the original API configuration or choose Fresh Context.")
        if spec.get("answer_now"):
            run_started = restore_checkpoint(agent, answer_checkpoint)
            publish("answer_now_started", {"completed_round": answer_checkpoint["completed_round"]})
            finalize = agent._finalize_responses if agent.api_mode == "responses" else agent._finalize_chat_completions
            trajectory = finalize(question, run_started).to_dict()
            trajectory["final_response_record"]["overview"] = agent._overview_record()
            trajectory["finish_mode"] = "answer-now"
        else:
            trajectory = agent.run(question).to_dict()
        trajectory["tool_mode"] = tool_mode
        trajectory["conversation"] = spec.get("context", {"mode": "fresh", "turns": []})
        trajectory["global_sampling_reused"] = sampling_reused
        state = {"api_mode": agent.api_mode, "identity": identity, "session_id": agent.session_id,
                 "returned_visual_state": config.get("_visual_handoff_returned_state", {}),
                 "has_global_overview": bool(sample_overview or resume.get("has_global_overview", False))}
        if agent.api_mode == "responses":
            state["previous_response_id"] = agent.previous_response_id
            if not agent.use_previous_response_id:
                state["responses_history"] = agent.responses_history
            elif agent.client_type == "vllm":
                state["responses_output_replay"] = agent.responses_output_replay
        else:
            messages = copy.deepcopy(agent.messages)
            if not messages or messages[-1].get("role") != "assistant" or agent._chat_message_text(messages[-1]) != trajectory["raw_final_answer"]:
                messages.append({"role": "assistant", "content": trajectory["raw_final_answer"]})
            state["messages"] = messages
        write_json(folder / "session-state.json", state)
        publish("answer", {"answer": trajectory.get("final_answer", ""),
                           "reasoning_content": main_reasoning_content(trajectory.get("final_response_record") or {}),
                           "finish_reason": trajectory.get("finish_reason", "")})
        write_json(folder / "phase.json", {"phase": "preparing_evidence"})
        result = {"trajectory": trajectory,
                  "evidence_previews": build_evidence_previews(trajectory, folder, reader_config=config),
                  "input_previews": build_input_previews(trajectory, folder, reader_config=config)}
        # Keep a real source video alongside the portable canvas so its relative
        # video URL works both from this server and after opening the folder.
        video_file = folder / ("video" + Path(spec["video_path"]).suffix)
        if Path(spec["video_path"]).resolve() != video_file.resolve():
            try:
                os.link(spec["video_path"], video_file)
            except OSError:
                import shutil
                shutil.copy2(spec["video_path"], video_file)
        canvas_trajectory = {**trajectory, "video_path": video_file.name}
        prior_results = [json.loads((Path(path) / "result.json").read_text()) for path in spec.get("previous_folders", [])]
        write_trajectory_html(canvas_trajectory, folder / "trajectory.html", reader_config=config,
                              turns=[*prior_results, result] if prior_results else None)
        write_json(folder / "trajectory.json", canvas_trajectory)
        # Portable display exports do not disclose the server's local video path.
        trajectory["video_path"] = Path(spec["video_path"]).name
        write_json(folder / "history.json", run_summary(trajectory, time.time()))
        write_json(folder / "result.json", result)
        return 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        lowered = message.lower()
        if continuing and config.get("api_mode") == "responses" and ("previous_response" in lowered or ("response" in lowered and any(word in lowered for word in ("expired", "not found", "not_found", "persist", "store")))):
            message = "This conversation has expired, or response persistence is not enabled for your API service/account. Choose Fresh Context to start again.\n" + message
        for secret in secrets:
            message = message.replace(secret, "[redacted]")
        write_json(folder / "error.json", {"error": message[:2500]})
        return 1


if __name__ == "__main__":
    specification = json.load(sys.stdin)
    raise SystemExit(run(specification))
