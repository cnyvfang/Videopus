from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, Literal, Mapping, TypeAlias


InspectMode: TypeAlias = Literal["skim", "focus"]

# Stable internal values used by sampling, configuration, and diagnostics.
COVERAGE_MODE: Final[InspectMode] = "skim"
DETAIL_MODE: Final[InspectMode] = "focus"
INSPECT_MODE_VALUES: Final[tuple[InspectMode, ...]] = (
    COVERAGE_MODE,
    DETAIL_MODE,
)


_LATEST_TERMS = MappingProxyType({
    "coverage": "coverage",
    "detail": "detail",
    "Detail": "Detail",
    "Executor": "Executor",
    "Orchestrator": "Orchestrator",
})
_LEGACY_TERMS = MappingProxyType({
    "coverage": COVERAGE_MODE,
    "detail": DETAIL_MODE,
    "Detail": "Focus",
    "Executor": "sub-agent",
    "Orchestrator": "Main Agent",
})


def prompt_terms(config: Mapping[str, Any] | None = None) -> Mapping[str, str]:
    """Resolve model-facing vocabulary independently for each run."""
    mode = (config or {}).get("prompt_mode", "legacy")
    if mode == "legacy":
        return _LEGACY_TERMS
    if mode == "latest":
        return _LATEST_TERMS
    raise ValueError(f"Invalid prompt_mode {mode!r}. Expected 'legacy' or 'latest'.")


def prompt_mode_name(mode: InspectMode, config: Mapping[str, Any] | None) -> str:
    terms = prompt_terms(config)
    return terms["coverage" if mode == COVERAGE_MODE else "detail"]


@dataclass(frozen=True)
class ModeWireContract:
    """Internal names shared by configuration and serialized diagnostics."""

    value: InspectMode
    visual_type: str
    handoff_enabled_key: str
    handoff_limit_key: str
    returned_indices_key: str
    attached_images_key: str
    selected_evidence_key: str

    def config_key(self, field: str) -> str:
        return f"{self.value}_{field}"

    def settings(self, config: Mapping[str, Any]) -> dict[str, Any]:
        """Read existing mode-prefixed settings without changing their values."""
        prefix = f"{self.value}_"
        return {
            key[len(prefix):]: value
            for key, value in config.items()
            if isinstance(key, str) and key.startswith(prefix)
        }

    def prompt_arguments(self, **values: Any) -> dict[str, Any]:
        """Keep the placeholders accepted by existing prompt overrides."""
        return {self.config_key(key): value for key, value in values.items()}

    @property
    def duration_rule_template(self) -> str:
        return f"TOOL_GUIDANCE.INSPECT_VIDEO.{self.value.upper()}_DURATION_RULE"


COVERAGE_CONTRACT: Final = ModeWireContract(
    value=COVERAGE_MODE,
    visual_type="skim_collage",
    handoff_enabled_key="visual_handoff_skim_collages_enabled",
    handoff_limit_key="visual_handoff_max_skim_collages_per_range",
    returned_indices_key="skim_frame_indices",
    attached_images_key="attached_skim_collages",
    selected_evidence_key="selected_skim_grid_refs",
)
DETAIL_CONTRACT: Final = ModeWireContract(
    value=DETAIL_MODE,
    visual_type="focus_frame",
    handoff_enabled_key="visual_handoff_focus_images_enabled",
    handoff_limit_key="visual_handoff_max_focus_frames_per_range",
    returned_indices_key="focus_frame_indices",
    attached_images_key="attached_focus_images",
    selected_evidence_key="selected_focus_frame_count",
)

# Product-facing names. Keep these out of model-visible protocol payloads.
INSPECT_MODE_DISPLAY_NAMES: Final[Mapping[str, str]] = MappingProxyType(
    {
        COVERAGE_MODE: "Coverage",
        DETAIL_MODE: "Detail",
    }
)


def inspect_mode_display_name(value: object | None) -> str:
    """Return a product-facing name without changing the wire value."""
    raw_value = str(value or "").strip()
    return INSPECT_MODE_DISPLAY_NAMES.get(raw_value.lower(), raw_value)


__all__ = [
    "COVERAGE_CONTRACT",
    "COVERAGE_MODE",
    "DETAIL_CONTRACT",
    "DETAIL_MODE",
    "INSPECT_MODE_DISPLAY_NAMES",
    "INSPECT_MODE_VALUES",
    "InspectMode",
    "ModeWireContract",
    "inspect_mode_display_name",
    "prompt_mode_name",
    "prompt_terms",
]
