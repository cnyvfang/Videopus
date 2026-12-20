"""Model-visible wording for each inspection mode."""

from ...inspection_modes import (
    COVERAGE_CONTRACT,
    COVERAGE_MODE,
    DETAIL_CONTRACT,
    DETAIL_MODE,
    prompt_terms,
)
from ...media.frame_annotation import format_timestamp
from ...media.frame_grid import build_frame_profile, normalize_inspect_mode
from ...media.image import format_sampled_fps
from ...prompting import format_prompt_template
from .ranges import (
    _format_limit_number,
    _format_mode_degradation,
    _mode_duration_boundary,
    _mode_min_duration,
)


def build_inspect_video_base_guidance(
    config: dict | None = None,
) -> str:
    """Return inspect_video-specific rules for the main-agent base prompt."""
    config = config or {}
    boundary = _mode_duration_boundary(config)
    detail_min = _format_limit_number(_mode_min_duration(config, DETAIL_MODE))
    coverage_min = _format_limit_number(_mode_min_duration(config, COVERAGE_MODE))
    coverage_profile = build_frame_profile(config, COVERAGE_MODE)
    detail_profile = build_frame_profile(config, DETAIL_MODE)
    detail_duration_rule = ""
    if boundary is not None:
        detail_duration_rule = format_prompt_template(
            config,
            DETAIL_CONTRACT.duration_rule_template,
            duration_boundary=_format_limit_number(boundary),
        )
    return format_prompt_template(
        config,
        "TOOL_GUIDANCE.INSPECT_VIDEO.BASE",
        **COVERAGE_CONTRACT.prompt_arguments(
            min_duration=coverage_min,
            num_frames=int(coverage_profile["num_frames"]),
            max_fps=_format_limit_number(coverage_profile["max_fps"]),
        ),
        **DETAIL_CONTRACT.prompt_arguments(
            min_duration=detail_min,
            duration_rule=detail_duration_rule.rstrip(),
            num_frames=int(detail_profile["num_frames"]),
            max_fps=_format_limit_number(detail_profile["max_fps"]),
        ),
    ).strip()


def _visual_input_text(
    start_time: float,
    end_time: float,
    grid_rows: int,
    grid_cols: int,
    sampled_fps: float,
    mode: str,
    config: dict | None = None,
) -> str:
    mode = normalize_inspect_mode(mode)
    base = f"The video segment is located at {format_timestamp(start_time)} - {format_timestamp(end_time)}. "
    if mode == COVERAGE_MODE:
        timing_rule = "Each frame has its local frame reference overlaid at the top center. "
        header_rule = (
            "Each {coverage} grid image is introduced by a row-major frame-reference "
            "and timestamp matrix."
        )
    else:
        timing_rule = "Frames are not timestamp-overlaid; use the exact timestamp text before each {detail} image. "
        header_rule = (
            "Each {detail} image is introduced by its local frame reference and exact timestamp."
        )
    return (
        base
        + timing_rule
        + f"Sampling rate: {format_sampled_fps(sampled_fps)} FPS. "
        + f"Each grid image uses {grid_rows} rows x {grid_cols} cols "
        f"({grid_rows * grid_cols} cells, row-major earliest to latest). " + header_rule
    ).format_map(prompt_terms(config))


def _adapt_timestamp_instruction(
    instructions: str,
    mode: str,
    config: dict | None = None,
) -> str:
    mode = normalize_inspect_mode(mode)
    if mode == COVERAGE_MODE:
        new = (
            "Use only the inspected range, the {coverage} grid's frame-reference-to-timestamp "
            "mapping, visible frame-reference overlays, and sampled FPS as timing metadata. "
            "Copy only provided frame references and do not invent precise timestamps."
        )
    else:
        new = (
            "Use only the inspected range, {detail} image frame-reference and timestamp headers, "
            "and sampled FPS as timing metadata. {Detail} frames have no overlay. Copy only "
            "provided frame references and do not invent precise timestamps."
        )
    new = new.format_map(prompt_terms(config))
    if new in instructions:
        return instructions
    return instructions.rstrip() + "\n\nTiming rule: " + new


def _append_output_requirements_to_instructions(instructions: str, output_requirements: str) -> str:
    output_requirements = (output_requirements or "").strip()
    if not output_requirements:
        return instructions
    return f"{instructions.rstrip()}\n\nOutput Requirements:\n{output_requirements}"


def build_clip_prompts(
    config: dict,
    question: str,
    range_query: str,
    profile: dict,
    start_time: float,
    end_time: float,
    sampled_fps: float,
    mode_degradation: dict | None,
) -> tuple[str, str]:
    """Build the system instructions and the user text preceding a clip."""
    mode = profile["label"]
    visual_input = _visual_input_text(
        start_time,
        end_time,
        profile["grid_rows"],
        profile["grid_cols"],
        sampled_fps,
        mode,
        config=config,
    )
    visual_input += (
        " Every sampled frame has a local `F###` reference in the text "
        "immediately before its image or grid. Use those exact references "
        "when selecting evidence frames."
    )
    if mode == COVERAGE_MODE:
        visual_input += format_prompt_template(
            config,
            "SUB_AGENT.GRID_REFERENCE_GUIDANCE",
        )
    task = "Inspect the sampled frames for visual evidence relevant to the question."
    if range_query:
        task += f"\nRange-specific evidence target: {range_query}"
    degradation_text = _format_mode_degradation(mode_degradation)
    if degradation_text:
        task += f"\nMode adjustment: {degradation_text}"
    output_requirements = format_prompt_template(
        config,
        "SUB_AGENT.OUTPUT_REQUIREMENTS",
        agent_name="inspect_video",
    )
    instructions = format_prompt_template(
        config,
        "SUB_AGENT.SYSTEM_PROMPT",
        agent_name="inspect_video",
    )
    instructions = _adapt_timestamp_instruction(
        instructions,
        mode,
        config=config,
    )
    instructions = _append_output_requirements_to_instructions(
        instructions,
        output_requirements,
    )
    instruct_prompt = format_prompt_template(
        config,
        "SUB_AGENT.INSTRUCT_PROMPT_TEMPLATE",
        agent_name="inspect_video",
        task=task,
        question=question,
        visual_input=visual_input,
        output_requirements=output_requirements,
    )

    return instructions, instruct_prompt
