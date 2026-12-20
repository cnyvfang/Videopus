from __future__ import annotations

import base64
import copy
import re
from typing import Any

from ...inspection_modes import (
    COVERAGE_CONTRACT,
    COVERAGE_MODE,
    DETAIL_CONTRACT,
    DETAIL_MODE,
    INSPECT_MODE_VALUES,
    prompt_mode_name,
    prompt_terms,
)
from ...media.frame_annotation import format_timestamp
from .pipeline import (
    _format_mode_degradation,
    _format_visual_evidence_for_main_agent,
    execute_inspect_video as _execute_classical_inspect_video,
)
from .visual_evidence import (
    build_range_images,
    max_coverage_collages,
    max_detail_keyframes,
)


_SECTION_RE = re.compile(
    r"(?im)^\s*(?:#+\s*)?"
    r"(Evidence|Key Evidence|Confidence|Evidence Frames)\s*:\s*"
)
_FRAME_REF_RE = re.compile(r"(?i)\bF\d{1,4}\b")
_GRID_REF_RE = re.compile(r"(?i)\bG\d{1,4}\b")
_GRID_FRAME_PAIR_RE = re.compile(
    r"(?i)\b(G\d{1,4})\s*/\s*(F\d{1,4})\b"
)
_INTERNAL_REF_RE = re.compile(r"(?i)\b[FG]\d{1,4}\b")


def _hide_internal_frame_refs(text: str) -> str:
    return _INTERNAL_REF_RE.sub(
        "sampled visual",
        str(text or ""),
    ).strip()


def _parse_sections(text: str) -> dict[str, str]:
    raw = str(text or "")
    matches = list(_SECTION_RE.finditer(raw))
    if not matches:
        return {"evidence": raw.strip()}
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = (
            matches[index + 1].start()
            if index + 1 < len(matches)
            else len(raw)
        )
        key = match.group(1).strip().lower().replace(" ", "_")
        if key == "key_evidence":
            key = "evidence"
        sections[key] = raw[match.end() : end].strip()
    return sections


def _sampled_frames(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    seen: set[str] = set()
    for grid_index, preview in enumerate(
        metadata.get("image_previews") or []
    ):
        if not isinstance(preview, dict):
            continue
        refs_rows = preview.get("frame_refs") or []
        index_rows = preview.get("frame_indices") or []
        timestamp_rows = preview.get("timestamps") or []
        grid_ref = str(
            preview.get("grid_ref") or f"G{grid_index + 1:03d}"
        ).strip().upper()
        if not _GRID_REF_RE.fullmatch(grid_ref):
            grid_ref = f"G{grid_index + 1:03d}"
        for refs, indices, timestamps in zip(
            refs_rows,
            index_rows,
            timestamp_rows,
        ):
            if not all(
                isinstance(row, list)
                for row in (refs, indices, timestamps)
            ):
                continue
            for frame_ref, frame_index, timestamp in zip(
                refs,
                indices,
                timestamps,
            ):
                normalized_ref = str(frame_ref or "").strip().upper()
                if (
                    not _FRAME_REF_RE.fullmatch(normalized_ref)
                    or normalized_ref in seen
                ):
                    continue
                try:
                    normalized_index = int(frame_index)
                    normalized_timestamp = round(float(timestamp), 4)
                except (TypeError, ValueError):
                    continue
                seen.add(normalized_ref)
                frames.append(
                    {
                        "frame_ref": normalized_ref,
                        "frame_index": normalized_index,
                        "timestamp": normalized_timestamp,
                        "grid_index": grid_index,
                        "grid_ref": grid_ref,
                    }
                )
    return frames


def _select_grid_anchor_pairs(
    selection_text: str,
    sampled_frames: list[dict[str, Any]],
    *,
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    raw = str(selection_text or "")
    if re.search(r"(?i)\bnone\b", raw):
        return [], []

    frames_by_ref = {
        str(frame.get("frame_ref") or "").upper(): frame
        for frame in sampled_frames
    }
    valid_grid_refs = {
        str(frame.get("grid_ref") or "").upper()
        for frame in sampled_frames
    }
    selected: list[dict[str, Any]] = []
    invalid: list[str] = []
    seen_grids: set[str] = set()
    seen_pairs: set[str] = set()
    for grid_token, frame_token in _GRID_FRAME_PAIR_RE.findall(raw):
        grid_ref = grid_token.upper()
        frame_ref = frame_token.upper()
        pair = f"{grid_ref}/{frame_ref}"
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        frame = frames_by_ref.get(frame_ref)
        if (
            grid_ref not in valid_grid_refs
            or frame is None
            or str(frame.get("grid_ref") or "").upper() != grid_ref
        ):
            invalid.append(pair)
            continue
        if grid_ref in seen_grids:
            continue
        if len(selected) >= max(0, int(limit)):
            continue
        selected_frame = copy.deepcopy(frame)
        selected_frame["grid_ref"] = grid_ref
        selected.append(selected_frame)
        seen_grids.add(grid_ref)
    selected.sort(
        key=lambda frame: (
            float(frame["timestamp"]),
            int(frame["frame_index"]),
        )
    )
    if not selected and not invalid and raw.strip():
        invalid.extend(
            token.upper()
            for token in (
                _GRID_REF_RE.findall(raw) + _FRAME_REF_RE.findall(raw)
            )
        )
    return selected, invalid


def _select_frames(
    frame_text: str,
    sampled_frames: list[dict[str, Any]],
    *,
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    frame_text = str(frame_text or "")
    if re.search(r"(?i)\bnone\b", frame_text):
        return [], []
    available = {
        str(frame.get("frame_ref") or "").upper(): frame
        for frame in sampled_frames
    }
    selected: list[dict[str, Any]] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for token in _FRAME_REF_RE.findall(frame_text):
        frame_ref = token.upper()
        if frame_ref in seen:
            continue
        seen.add(frame_ref)
        frame = available.get(frame_ref)
        if frame is None:
            invalid.append(frame_ref)
        elif len(selected) < max(0, int(limit)):
            selected.append(copy.deepcopy(frame))
    selected.sort(
        key=lambda frame: (
            float(frame["timestamp"]),
            int(frame["frame_index"]),
        )
    )
    return selected, invalid


def _classical_blocks_and_selections(
    result: dict[str, Any],
    *,
    config: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    request_ranges = (result.get("request") or {}).get("per_range") or []
    response_ranges = (result.get("response") or {}).get("per_range") or []
    blocks: list[str] = []
    selections: list[dict[str, Any]] = []
    max_detail_frames = max_detail_keyframes(config)
    max_coverage_grids = max_coverage_collages(config)
    for index, (request, response) in enumerate(
        zip(request_ranges, response_ranges),
        start=1,
    ):
        request = request if isinstance(request, dict) else {}
        response = response if isinstance(response, dict) else {}
        metadata = response or request
        sections = _parse_sections(str(response.get("output_text") or ""))
        mode = str(
            response.get("mode")
            or request.get("mode")
            or DETAIL_MODE
        ).strip().lower()
        if mode not in INSPECT_MODE_VALUES:
            mode = DETAIL_MODE
        sampled_frames = _sampled_frames(metadata)
        if mode == COVERAGE_MODE:
            selected, invalid = _select_grid_anchor_pairs(
                sections.get("evidence_frames", ""),
                sampled_frames,
                limit=max_coverage_grids,
            )
        else:
            selected, invalid = _select_frames(
                sections.get("evidence_frames", ""),
                sampled_frames,
                limit=max_detail_frames,
            )
        interval = response.get("range") or request.get("range") or {}
        start = float(interval.get("start") or 0.0)
        end = float(interval.get("end") or start)
        mode_degradation = (
            response.get("mode_degradation")
            or request.get("mode_degradation")
        )
        mode_adjustment = _format_mode_degradation(mode_degradation)
        mode_line = (
            f"Mode adjustment: {mode_adjustment}\n"
            if mode_adjustment
            else ""
        )
        evidence_text = _format_visual_evidence_for_main_agent(
            "Evidence:\n"
            f"{_hide_internal_frame_refs(sections.get('evidence', ''))}\n\n"
            "Confidence:\n"
            f"{_hide_internal_frame_refs(sections.get('confidence', ''))}"
        )
        candidate_line = ""
        if mode == COVERAGE_MODE and selected:
            candidate_line = (
                "\nCandidate timestamps: "
                + ", ".join(
                    f"{float(frame['timestamp']):.2f}s"
                    for frame in selected
                )
            )
        blocks.append(
            f"Range {index} ({prompt_mode_name(mode, config)}): "
            f"{format_timestamp(start)} - {format_timestamp(end)}\n"
            f"{mode_line}"
            f"{evidence_text}"
            f"{candidate_line}"
        )
        selections.append(
            {
                "range_index": index,
                "interval": {
                    "start": round(start, 4),
                    "end": round(end, 4),
                },
                "mode": mode,
                "evidence_frames": selected,
                "sampled_frames": sampled_frames,
                "invalid_evidence_frame_refs": invalid,
            }
        )
    return blocks, selections


def _diagnostic_selection_metadata(
    selections: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "range_index": int(item["range_index"]),
            "interval": dict(item.get("interval") or {}),
            "mode": str(item.get("mode") or ""),
            "candidate_timestamp": (
                round(float(item["evidence_frames"][0]["timestamp"]), 4)
                if item.get("mode") == COVERAGE_MODE
                and item.get("evidence_frames")
                else None
            ),
            "candidate_timestamps": (
                [
                    round(float(frame["timestamp"]), 4)
                    for frame in item.get("evidence_frames") or []
                ]
                if item.get("mode") == COVERAGE_MODE
                else []
            ),
            DETAIL_CONTRACT.selected_evidence_key: (
                len(item.get("evidence_frames") or [])
                if item.get("mode") == DETAIL_MODE
                else 0
            ),
            COVERAGE_CONTRACT.selected_evidence_key: (
                [
                    str(frame.get("grid_ref") or "")
                    for frame in item.get("evidence_frames") or []
                ]
                if item.get("mode") == COVERAGE_MODE
                else []
            ),
            "invalid_evidence_frame_refs": list(
                item.get("invalid_evidence_frame_refs") or []
            ),
        }
        for item in selections
    ]


def _attached_image_metadata(
    ranges: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    metadata: list[dict[str, Any]] = []
    for item in ranges:
        mode = str(item.get("mode") or "")
        images: list[dict[str, Any]] = []
        for image in item.get("images") or []:
            if image.get("visual_type") == COVERAGE_CONTRACT.visual_type:
                images.append(
                    {
                        "visual_type": COVERAGE_CONTRACT.visual_type,
                        "anchor_timestamp": image["anchor_timestamp"],
                        "timestamps": list(image.get("timestamps") or []),
                        "detail": image["detail"],
                        "attached": True,
                    }
                )
            else:
                images.append(
                    {
                        "visual_type": DETAIL_CONTRACT.visual_type,
                        "timestamp": image["timestamp"],
                        "detail": image["detail"],
                        "attached": True,
                    }
                )
            # Keep the saved handoff image reachable before the next model
            # response exists. Live previews and final exports use these exact
            # bytes instead of waiting to reconstruct them from the video.
            if image.get("image_rel_path"):
                images[-1]["image_rel_path"] = image["image_rel_path"]
        metadata.append(
            {
                "range_index": int(item["range_index"]),
                "interval": dict(item.get("interval") or {}),
                "mode": mode,
                "images": images,
            }
        )
    return metadata


def _visible_image_label(
    range_index: int,
    image: dict[str, Any],
    config: dict | None = None,
) -> str:
    if image.get("visual_type") == COVERAGE_CONTRACT.visual_type:
        return "Range {index} {coverage} evidence collage".format(
            index=range_index, **prompt_terms(config)
        )
    return (
        f"Range {range_index} evidence image | "
        f"timestamp={float(image['timestamp']):.2f}s"
    )


def _interleaved_output(
    blocks: list[str],
    ranges: list[dict[str, Any]],
    *,
    range_limit_notice: str,
    include_image_payloads: bool,
    config: dict | None = None,
) -> tuple[list[dict[str, Any]], str]:
    images_by_range = {
        int(item["range_index"]): list(item.get("images") or [])
        for item in ranges
    }
    content: list[dict[str, Any]] = []
    rendered_blocks: list[str] = []
    if range_limit_notice:
        if include_image_payloads:
            content.append(
                {"type": "input_text", "text": range_limit_notice}
            )
        rendered_blocks.append(range_limit_notice)
    for index, block in enumerate(blocks, start=1):
        if include_image_payloads:
            if content:
                content.append({"type": "input_text", "text": "---"})
            content.append({"type": "input_text", "text": block})
        rendered = [block]
        for image in images_by_range.get(index) or []:
            label = _visible_image_label(index, image, config)
            if include_image_payloads:
                content.extend(
                    [
                        {"type": "input_text", "text": label},
                        {
                            "type": "input_image",
                            "image_url": (
                                "data:image/jpeg;base64,"
                                + base64.b64encode(
                                    image["jpeg_bytes"]
                                ).decode("ascii")
                            ),
                            "detail": image["detail"],
                        },
                    ]
                )
            rendered.append(
                f"{label}\n"
                f"[actual image attached; detail={image['detail']}]"
            )
        rendered_blocks.append("\n\n".join(rendered))
    return content, "\n\n---\n\n".join(rendered_blocks)


def _main_agent_image_input(
    ranges: list[dict[str, Any]],
    config: dict | None = None,
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    for item in ranges:
        index = int(item["range_index"])
        for image in item.get("images") or []:
            content.extend(
                [
                    {
                        "type": "input_text",
                        "text": _visible_image_label(index, image, config),
                    },
                    {
                        "type": "input_image",
                        "image_url": (
                            "data:image/jpeg;base64,"
                            + base64.b64encode(
                                image["jpeg_bytes"]
                            ).decode("ascii")
                        ),
                        "detail": image["detail"],
                    },
                ]
            )
    return [{"role": "user", "content": content}] if content else []


def _uses_function_call_output(config: dict[str, Any]) -> bool:
    api_mode = str(config.get("api_mode") or "responses").strip().lower()
    return api_mode != "chat_completions"


def execute_inspect_video(config: dict, parameters: dict) -> dict:
    parameters = dict(parameters)
    parameters.pop("subtitles", None)
    result = _execute_classical_inspect_video(
        config=config,
        parameters=parameters,
    )
    blocks, selections = _classical_blocks_and_selections(
        result,
        config=config,
    )
    ranges: list[dict[str, Any]] = []
    deduplicated_visuals: list[dict[str, Any]] = []
    visual_error = ""
    if bool(config.get(COVERAGE_CONTRACT.handoff_enabled_key, True)) or bool(
        config.get(DETAIL_CONTRACT.handoff_enabled_key, True)
    ):
        try:
            ranges = build_range_images(
                selections,
                config=config,
                parameters=parameters,
                dedup_diagnostics=deduplicated_visuals,
            )
        except Exception as exc:
            visual_error = f"{type(exc).__name__}: {exc}"

    response = result.setdefault("response", {})
    range_limit_notice = str(
        response.get("range_limit_notice") or ""
    ).strip()
    use_function_call_output = _uses_function_call_output(config)
    function_output, rendered_output = _interleaved_output(
        blocks,
        ranges,
        range_limit_notice=range_limit_notice,
        include_image_payloads=use_function_call_output,
        config=config,
    )
    result["output"] = rendered_output
    response["frame_selection"] = _diagnostic_selection_metadata(
        selections
    )
    attached_metadata = _attached_image_metadata(ranges)
    response[COVERAGE_CONTRACT.attached_images_key] = [
        item for item in attached_metadata if item["mode"] == COVERAGE_MODE
    ]
    response[DETAIL_CONTRACT.attached_images_key] = [
        item for item in attached_metadata if item["mode"] == DETAIL_MODE
    ]
    response["deduplicated_visuals"] = deduplicated_visuals
    response["visual_delivery"] = (
        "function_call_output"
        if ranges and use_function_call_output
        else "main_agent_input"
        if ranges
        else "text_only"
    )
    if visual_error:
        response["visual_handoff_error"] = visual_error
    if ranges:
        if use_function_call_output:
            result["function_call_output"] = function_output
        else:
            result["main_agent_input"] = _main_agent_image_input(ranges, config)
    return result


__all__ = ["execute_inspect_video"]
