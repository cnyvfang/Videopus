import copy
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..core import Action
from ..media.image import sanitize_image_payloads
from ..tools.inspect_video.ranges import repair_range


class ActionRuntimeMixin:
    @staticmethod
    def _parse_action_arguments(raw_arguments) -> dict:
        try:
            if isinstance(raw_arguments, str):
                return json.loads(raw_arguments)
            return dict(raw_arguments or {})
        except (TypeError, json.JSONDecodeError):
            return {"error": f"Invalid JSON arguments: {raw_arguments}"}

    def _actions_from_response_output(self, output_items: list[dict]) -> list[Action]:
        """
        Convert Responses API function_call output items into executable actions.
        """
        actions: list[Action] = []
        for item in output_items:
            if item.get("type") != "function_call":
                continue

            actions.append(
                Action(
                    function_name=item.get("name"),
                    parameters=self._parse_action_arguments(item.get("arguments", "{}")),
                    function_id=item.get("call_id"),
                )
            )

        # Every call_id needs its own result, including unexpected multiple calls
        # from a provider that did not honor parallel_tool_calls=False.
        return actions

    def _repair_action_parameters(self, action: Action) -> Action:
        if action.function_name != "inspect_video":
            return action
        ranges = (action.parameters or {}).get("ranges")
        if isinstance(ranges, list) and ranges:
            action.parameters = {"ranges": [repair_range(self.config, item) for item in ranges]}
        return action

    def _exec_action(self, action: Action) -> str | dict:
        function_name = getattr(action, "function_name", None)
        parameters = dict(getattr(action, "parameters", {}))
        if function_name != "inspect_video":
            return f"Tool execution failed: unsupported tool `{function_name}`."

        ranges = parameters.get("ranges")
        if not isinstance(ranges, list) or not ranges:
            return (
                f"Tool execution failed: {function_name} requires a `ranges` array "
                "with numeric start/end seconds. Please call inspect_video again "
                "using the required schema and the system instructions."
            )
        parameters.update(
            video_path=self.video_path,
            video_duration=self.duration,
            video_fps=self.fps,
            question=self.question,
            function_id=action.function_id,
        )
        if "error" in parameters:
            return f"Tool execution failed: {parameters['error']}"
        if not self.tool_registry.has_tool(function_name):
            raise ValueError(f"Invalid function name: {function_name}")
        execute = self.tool_registry.get_function(function_name)
        outcome = execute(config=self.config, parameters=parameters)
        return outcome if outcome is not None else "Tool execution failed."

    def _normalize_tool_result(self, result) -> tuple[str, str, dict | None]:
        """
        Split a tool result into model-visible output and diagnostics.
        """
        if isinstance(result, dict):
            output = result.get("output", "")
            reasoning_content = result.get("reasoning_content", "")
            usage = result.get("usage")
            return str(output), str(reasoning_content or ""), usage
        return str(result), "", None

    def _model_visible_action_parameters(self, action: Action) -> dict:
        return copy.deepcopy(action.parameters or {})

    def _tool_result_details(self, result) -> tuple[dict, dict]:
        if not isinstance(result, dict):
            return {}, {}
        request = sanitize_image_payloads(result.get("request") or {})
        response = sanitize_image_payloads(result.get("response") or {})
        return request, response

    def _tool_main_agent_input(self, result) -> list[dict]:
        if not isinstance(result, dict):
            return []
        main_agent_input = result.get("main_agent_input")
        if not isinstance(main_agent_input, list):
            return []
        return main_agent_input

    def _tool_function_call_output(self, result):
        if not isinstance(result, dict):
            return None
        output = result.get("function_call_output")
        if isinstance(output, str):
            return output
        if isinstance(output, list) and output:
            return output
        return None

    def _responses_tool_result_input(
        self,
        action: Action,
        result,
        outcome: str,
    ) -> list[dict]:
        function_call_output = self._tool_function_call_output(result)
        items = [
            {
                "type": "function_call_output",
                "call_id": action.function_id,
                "output": (function_call_output if function_call_output is not None else outcome),
            }
        ]
        if function_call_output is None:
            items.extend(self._tool_main_agent_input(result))
        return items

    def _record_tool_result_timing(self, step_id: int, action: Action, result) -> None:
        if action.function_name != "inspect_video" or not isinstance(result, dict):
            return
        timing = result.get("timing")
        if not isinstance(timing, dict) or not isinstance(timing.get("ranges"), list):
            return
        call = {"function": action.function_name, "call_id": action.function_id}
        probe = float(timing.get("probe_video_seconds") or 0.0)
        postprocess = float(timing.get("postprocess_seconds") or 0.0)
        if self.debug_timing:
            self._record_timing(step_id, "inspect_probe_video", probe, **call)
        for idx, item in enumerate(timing["ranges"], start=1):
            if not isinstance(item, dict):
                continue
            info = {**call, "range_index": idx}
            build = float(item.get("build_clip_content_seconds") or 0.0)
            api = float(item.get("sub_agent_api_seconds") or 0.0)
            parse = float(item.get("parse_response_seconds") or 0.0)
            total = float(item.get("total_seconds") or 0.0)
            if self.debug_timing:
                self._record_timing(step_id, "inspect_range_build_content", build, **info)
            self._record_timing(
                step_id,
                "inspect_range_sub_agent_api",
                api,
                **info,
                api_start_offset_seconds=item.get("api_start_offset_seconds"),
                api_end_offset_seconds=item.get("api_end_offset_seconds"),
            )
            if self.debug_timing:
                self._record_timing(step_id, "inspect_range_parse_response", parse, **info)
                other = max(0.0, total - build - api - parse)
                if other > 0:
                    self._record_timing(step_id, "inspect_range_other", other, **info)
        if self.debug_timing:
            self._record_timing(step_id, "inspect_postprocess", postprocess, **call)

    def _exec_actions_parallel(self, actions: list[Action]) -> list[str | dict]:
        """
        Execute independent tool calls concurrently.
        """
        can_parallelize = all(action.function_name == "inspect_video" for action in actions)
        if len(actions) <= 1 or self.inspect_video_max_workers <= 1 or not can_parallelize:
            outcomes = []
            for action in actions:
                try:
                    outcomes.append(self._exec_action(action))
                except Exception as e:
                    if action.function_name == "inspect_video":
                        raise
                    outcomes.append(f"Tool execution failed: {e}")
            return outcomes

        outcomes = [None] * len(actions)
        max_workers = min(self.inspect_video_max_workers, len(actions))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_index = {
                executor.submit(self._exec_action, action): idx
                for idx, action in enumerate(actions)
            }
            for future in as_completed(future_to_index):
                idx = future_to_index[future]
                try:
                    outcomes[idx] = future.result()
                except Exception:
                    # Only inspections reach the parallel branch.
                    for pending in future_to_index:
                        if pending is not future:
                            pending.cancel()
                    raise

        return outcomes


__all__ = ["ActionRuntimeMixin"]
