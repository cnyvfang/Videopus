"""Context at complete inspection boundaries, without connection settings or keys."""
from __future__ import annotations

import copy

from ..core import Action, Observation, TrajectoryStep


CHECKPOINT_FILE = "answer-checkpoint.json"
ANSWER_NOW_FILE = "answer-now.json"
STATE_FIELDS = (
    "question", "messages", "next_response_input", "previous_response_id",
    "responses_history", "responses_output_replay", "main_response_history",
    "reasoning_summaries", "overview_metadata", "timing_records", "tool_calls_used",
)


def capture_checkpoint(agent) -> dict:
    return {
        "state": {key: copy.deepcopy(getattr(agent, key)) for key in STATE_FIELDS},
        "steps": [step.to_dict() for step in agent.trajectory_steps],
        "completed_round": max((step.step_id for step in agent.trajectory_steps), default=0),
        "session_id": agent.session_id,
        "run_started_perf": agent.config["_run_started_perf"],
        "returned_visual_state": copy.deepcopy(agent.config.get("_visual_handoff_returned_state", {})),
    }


def restore_checkpoint(agent, checkpoint: dict) -> float:
    for key in STATE_FIELDS:
        value = copy.deepcopy(checkpoint["state"][key])
        if key == "main_response_history":
            value = [_restore_reasoning_fields(record) for record in value]
        setattr(agent, key, value)
    agent._set_session_id(checkpoint["session_id"])
    agent.config["_run_started_perf"] = checkpoint["run_started_perf"]
    agent.config["_visual_handoff_returned_state"] = copy.deepcopy(checkpoint["returned_visual_state"])
    agent.trajectory_steps = []
    for saved in checkpoint["steps"]:
        value = _restore_reasoning_fields(copy.deepcopy(saved))
        action = value.pop("action")
        action = Action(action["function"], action["parameters"], action["id"])
        observation = value.pop("observation")
        agent.trajectory_steps.append(TrajectoryStep(
            **value, action=action, observation=Observation(action, observation["outcome"]),
        ))
    return checkpoint["run_started_perf"]


def _restore_reasoning_fields(record: dict) -> dict:
    """Read legacy checkpoint diagnostics without rewriting raw API payloads."""
    for old, new in (("reasoning_summary", "reasoning_content"),
                     ("subagent_reasoning_summary", "subagent_reasoning_content")):
        if old in record:
            record.setdefault(new, record.pop(old))
    for key in ("main_agent", "sub_agent", "response"):
        if isinstance(record.get(key), dict):
            _restore_reasoning_fields(record[key])
    for item in record.get("per_range") or []:
        if isinstance(item, dict):
            _restore_reasoning_fields(item)
    return record
