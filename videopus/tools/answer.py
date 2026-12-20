from ..prompting import format_prompt_template


def build_force_answer_guidance(config: dict) -> str:
    return format_prompt_template(
        config,
        "MAIN_AGENT.FORCE_ANSWER_GUIDANCE",
    ).strip()


def build_answer_base_guidance(config: dict | None = None) -> str:
    """Return final-answer formatting rules for the main-agent base prompt."""
    return format_prompt_template(config or {}, "TOOL_GUIDANCE.FINAL_ANSWER.BASE").strip()
