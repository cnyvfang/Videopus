import base64
import copy
import html
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

from ..inspection_modes import INSPECT_MODE_DISPLAY_NAMES
from .evidence_previews import build_evidence_previews
from .input_previews import build_input_previews, preview_key


def _json_for_script(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


_HTML_TEMPLATE = files("videopus.resources").joinpath("trajectory.html").read_text(
    encoding="utf-8"
)
_BRAND_LOGO_DATA_URI = "data:image/png;base64," + base64.b64encode(
    files("videopus.resources").joinpath("videopus-lockup.png").read_bytes()
).decode("ascii")
_FAVICON_DATA_URI = "data:image/png;base64," + base64.b64encode(
    files("videopus.resources").joinpath("videopus-logo.png").read_bytes()
).decode("ascii")


def write_trajectory_html(
    trajectory: dict,
    output_path: str | Path,
    *,
    turns: list[dict] | None = None,
    reader_config: dict | None = None,
) -> None:
    """Write a standalone pan/zoom canvas visualization for a trajectory."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if turns:
        records, evidence, inputs = [], {}, {}
        for index, envelope in enumerate(turns):
            prefix = f"question-{index + 1}/"
            record = copy.deepcopy(envelope["trajectory"])
            record["canvas_prefix"] = prefix
            def annotate(value):
                if isinstance(value, list):
                    for item in value: annotate(item)
                elif isinstance(value, dict):
                    if "timestamps" in value and "frame_grid" in value:
                        value["canvas_preview_key"] = prefix + preview_key(value)
                    for item in value.values(): annotate(item)
            annotate(record)
            records.append(record)
            evidence.update({prefix + key: value for key, value in envelope.get("evidence_previews", {}).items()})
            inputs.update({prefix + key: value for key, value in envelope.get("input_previews", {}).items()})
        trajectory = {**trajectory, "question": records[0]["question"], "conversation_turns": records}
    else:
        evidence = build_evidence_previews(trajectory, output_path.parent, reader_config=reader_config)
        inputs = build_input_previews(trajectory, output_path.parent, reader_config=reader_config)
    title = html.escape(str(trajectory.get("question", "Trajectory"))[:120])
    html_text = _HTML_TEMPLATE.replace("__FAVICON__", _FAVICON_DATA_URI).replace(
        "__BRAND_LOGO__", _BRAND_LOGO_DATA_URI
    ).replace(
        "__TITLE__", title
    ).replace(
        "__DATA__", _json_for_script(trajectory)
    ).replace(
        "__MODE_DISPLAY_NAMES__",
        _json_for_script(dict(INSPECT_MODE_DISPLAY_NAMES)),
    ).replace(
        "__EVIDENCE_PREVIEWS__",
        _json_for_script(evidence),
    ).replace(
        "__INPUT_PREVIEWS__",
        _json_for_script(inputs),
    )
    output_path.write_text(html_text, encoding="utf-8")
