from pathlib import Path

from .config import (
    normalize_api_mode,
    normalize_optional_config,
    reject_removed_extra_body_keys,
    resolve_agent_api_version,
    resolve_agent_config_value,
    resolve_agent_model_name,
)
from .core import Trajectory
from .media.subtitles import load_subtitles
from .media.video_reader import create_video_reader
from .runtime.base import AgentRuntimeMixin
from .runtime.chat_runner import ChatRunnerMixin
from .runtime.responses_runner import ResponsesRunnerMixin
from .tools import DEFAULT_TOOL_REGISTRY


class VideopusAgent(AgentRuntimeMixin, ResponsesRunnerMixin, ChatRunnerMixin):
    def __init__(
        self,
        config: dict,
        video_path: str,
        subtitle_path: str | None = None,
        output_dir: str = ".",
        verbose: bool = False,
        subtitles: list[dict] | None = None,
    ):
        reject_removed_extra_body_keys(config)
        self.config = config
        self.video_path = str(Path(video_path).expanduser().resolve())
        self._open_video_reader()
        self.tool_registry = DEFAULT_TOOL_REGISTRY
        self.config["run_dir"] = output_dir
        self.verbose = verbose
        self.debug_timing = bool(config.get("timing_debug_enabled", False))

        self.fps = self.vr.get_avg_fps()
        self.duration = round(len(self.vr) / self.fps, 2)
        if subtitle_path is not None and subtitles is not None:
            raise ValueError("Provide either subtitle_path or parsed subtitles, not both.")
        self.subtitles = (
            [dict(entry) for entry in subtitles]
            if subtitles is not None
            else load_subtitles(subtitle_path)
        )
        tool_names = self._configured_tool_names()
        self.tools = self.tool_registry.resolve_tools(tool_names)

        self._configure_models()
        self._initialize_run_state()

    def _open_video_reader(self) -> None:
        config = self.config
        self.video_reader_backend = str(config.get("video_reader_backend", "decord"))
        self.pyav_hwaccel = config.get("pyav_hwaccel", "software")
        self.torchcodec_num_ffmpeg_threads = max(
            1,
            int(config.get("torchcodec_ffmpeg_threads", 1)),
        )
        self.torchcodec_seek_mode = str(config.get("torchcodec_seek_mode", "exact"))
        self.config["video_reader_backend"] = self.video_reader_backend
        self.config["pyav_hwaccel"] = self.pyav_hwaccel
        self.config["torchcodec_ffmpeg_threads"] = self.torchcodec_num_ffmpeg_threads
        self.config["torchcodec_seek_mode"] = self.torchcodec_seek_mode
        self.vr = create_video_reader(self.video_path, self.config)

    def _configure_models(self) -> None:
        config = self.config
        self.main_model_name = resolve_agent_model_name(config, "main_agent")
        self.sub_model_name = resolve_agent_model_name(config, "sub_agent")
        self.client_type = config.get("api_client_type", "openai")
        self.api_mode = normalize_api_mode(config.get("api_mode", "responses"))
        self.config["api_mode"] = self.api_mode
        self.api_base = resolve_agent_config_value(config, "main_agent", "api_base_url")
        self.api_key = resolve_agent_config_value(config, "main_agent", "api_key")
        self.main_api_version = resolve_agent_api_version(config, "main_agent")
        self.extra_headers_template = dict(config.get("api_extra_headers") or {})
        self.initial_session_id = str(config.get("api_session_id") or self._make_session_id())
        self._set_session_id(self.initial_session_id)
        self.use_previous_response_id = self.api_mode == "responses" and bool(
            config.get("responses_previous_response_id_enabled", True)
        )
        self.max_steps = config["main_agent_max_steps"]
        self.max_tokens = resolve_agent_config_value(
            config, "main_agent", "max_output_tokens", "agent_max_output_tokens"
        )
        self.max_tool_calls = config.get("main_agent_max_tool_calls")
        self.require_initial_tool = bool(config.get("main_agent_initial_tool_required", False))
        self.reasoning_effort = normalize_optional_config(
            resolve_agent_config_value(
                config,
                "main_agent",
                "reasoning_effort",
                "agent_reasoning_effort",
            )
        )
        self.reasoning_summary = normalize_optional_config(
            config.get("responses_reasoning_summary", "auto")
        )
        self.inspect_video_max_workers = max(1, int(config.get("inspect_video_max_workers", 4)))

        if self.client_type == "vllm":
            self.reasoning_summary = None

    def run(
        self,
        question: str,
        *,
        overview_input: tuple[list[dict], dict] | None = None,
    ) -> Trajectory:
        """Run with an optional overview prepared for this question and config."""
        self._prefetched_overview_input = overview_input
        try:
            if self.api_mode == "chat_completions":
                return self._run_chat_completions(question)
            return self._run_responses(question)
        finally:
            self._prefetched_overview_input = None


__all__ = ["VideopusAgent"]
