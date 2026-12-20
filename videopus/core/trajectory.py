from typing import List, Dict, Any
from .action import Action
from .observation import Observation
from ..api.usage import usage_counts


class TrajectoryStep:
    """A single step in the agent trajectory."""

    def __init__(
        self,
        step_id: int,
        thought: str,
        action: Action,
        observation: Observation,
        reasoning_content: str = "",
        subagent_reasoning_content: str = "",
        subagent_usage: Dict[str, Any] | None = None,
        main_agent: Dict[str, Any] | None = None,
        sub_agent: Dict[str, Any] | None = None,
    ):
        self.step_id = step_id
        self.thought = thought
        self.action = action
        self.observation = observation
        self.reasoning_content = reasoning_content
        self.subagent_reasoning_content = subagent_reasoning_content
        self.subagent_usage = subagent_usage
        self.main_agent = main_agent or {}
        self.sub_agent = sub_agent or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "thought": self.thought,
            "action": self.action.to_dict(),
            "observation": self.observation.to_dict(),
            "main_agent": self.main_agent,
            "sub_agent": self.sub_agent,
            "reasoning_content": self.reasoning_content,
            "subagent_reasoning_content": self.subagent_reasoning_content,
            "subagent_usage": self.subagent_usage,
        }


class Trajectory:
    """Complete trajectory of an agent run."""
    def __init__(
        self,
        question: str,
        steps: List[TrajectoryStep],
        final_answer: str,
        raw_final_answer: str,
        finish_reason: str,
        video_path: str = "",
        reasoning_summaries: List[Dict[str, Any]] | None = None,
        main_response_history: List[Dict[str, Any]] | None = None,
        final_response_record: Dict[str, Any] | None = None,
        timing_records: List[Dict[str, Any]] | None = None,
    ):
        self.question = question
        self.steps = steps
        self.final_answer = final_answer
        self.raw_final_answer = raw_final_answer
        self.finish_reason = finish_reason
        self.video_path = video_path
        self.reasoning_summaries = reasoning_summaries or []
        self.main_response_history = main_response_history or []
        self.final_response_record = final_response_record or {}
        self.timing_records = timing_records or []

    def _empty_usage(self) -> Dict[str, int]:
        return {
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
            "reasoning_output_tokens": 0,
            "total_tokens": 0,
            "requests": 0,
        }

    def _add_usage(
        self,
        total: Dict[str, int],
        usage: Dict[str, Any] | None,
        api_mode: str | None = None,
    ) -> None:
        if not isinstance(usage, dict):
            return
        counts = usage_counts(usage, api_mode)
        total["requests"] += 1
        for key in counts:
            total[key] += counts[key]

    def token_usage_summary(self) -> Dict[str, Any]:
        main = self._empty_usage()
        subagent = self._empty_usage()
        for record in self.main_response_history:
            self._add_usage(main, record.get("usage"), record.get("api_mode"))
        for step in self.steps:
            subagent_response = (
                step.sub_agent.get("response")
                if isinstance(step.sub_agent, dict)
                else None
            )
            subagent_api_mode = (
                subagent_response.get("api_mode")
                if isinstance(subagent_response, dict)
                else None
            )
            self._add_usage(subagent, step.subagent_usage, subagent_api_mode)

        total = self._empty_usage()
        for key in total:
            total[key] = main[key] + subagent[key]
        return {
            "total": total,
            "main_agent": main,
            "sub_agent": subagent,
        }

    def main_context_summary(self) -> Dict[str, Any]:
        max_tokens = None
        max_step = None
        max_phase = None
        requests = 0
        for record in self.main_response_history:
            usage = record.get("usage") if isinstance(record, dict) else None
            if not isinstance(usage, dict):
                continue
            input_tokens = usage.get("input_tokens") or usage.get("prompt_tokens")
            try:
                input_tokens = int(input_tokens)
            except (TypeError, ValueError):
                continue
            requests += 1
            if max_tokens is None or input_tokens > max_tokens:
                max_tokens = input_tokens
                max_step = record.get("step_id")
                max_phase = record.get("phase")
        return {
            "max_main_context_tokens": max_tokens,
            "max_main_context_step": max_step,
            "max_main_context_phase": max_phase,
            "main_context_requests": requests,
        }

    def latency_metrics(self) -> Dict[str, Any]:
        run_wall_seconds = 0.0
        intervals = []
        for record in self.timing_records:
            if not isinstance(record, dict):
                continue
            if record.get("name") == "run_total":
                run_wall_seconds = max(
                    run_wall_seconds,
                    float(record.get("elapsed_seconds") or 0.0),
                )
            start = record.get("api_start_offset_seconds")
            end = record.get("api_end_offset_seconds")
            if start is None or end is None:
                continue
            start = float(start)
            end = float(end)
            if end > start:
                intervals.append((start, end))

        api_wall_seconds = 0.0
        current_start = None
        current_end = None
        for start, end in sorted(intervals):
            if current_start is None:
                current_start, current_end = start, end
                continue
            if start <= current_end:
                current_end = max(current_end, end)
            else:
                api_wall_seconds += current_end - current_start
                current_start, current_end = start, end
        if current_start is not None:
            api_wall_seconds += current_end - current_start

        local_wall_seconds = max(0.0, run_wall_seconds - api_wall_seconds)
        return {
            "run_wall_seconds": round(run_wall_seconds, 4),
            "api_wall_seconds": round(api_wall_seconds, 4),
            "local_wall_seconds": round(local_wall_seconds, 4),
            "api_call_count": len(intervals),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "question": self.question,
            "video_path": self.video_path,
            "steps": [s.to_dict() for s in self.steps],
            "total_rounds": max((s.step_id for s in self.steps), default=0),
            "total_actions": len(self.steps),
            "total_steps": max((s.step_id for s in self.steps), default=0),
            "final_answer": self.final_answer,
            "raw_final_answer": self.raw_final_answer,
            "finish_reason": self.finish_reason,
            "token_usage": self.token_usage_summary(),
            "main_context": self.main_context_summary(),
            "latency_metrics": self.latency_metrics(),
            "final_response_record": self.final_response_record,
            "reasoning_summaries": self.reasoning_summaries,
            "main_response_history": self.main_response_history,
            "timing_records": self.timing_records,
        }
