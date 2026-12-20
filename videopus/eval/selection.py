"""Benchmark item identity, filtering, and sampling."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any


def item_id(item: dict[str, Any]) -> str:
    return str(item.get("uid") or item.get("id") or item.get("qid") or "")


def item_key(item: dict[str, Any]) -> str:
    return str(
        item.get("key") or Path(str(item.get("video_path") or "")).stem
    )


def select_items(
    data: list[dict[str, Any]],
    args: argparse.Namespace,
) -> list[dict[str, Any]]:
    items = data
    if args.sample_file:
        items = select_items_from_sample_file(items, args.sample_file)
    if args.uids:
        wanted = {value.strip() for value in args.uids.split(",") if value.strip()}
        items = [item for item in items if item_id(item) in wanted]
    if args.keys:
        wanted = {value.strip() for value in args.keys.split(",") if value.strip()}
        items = [item for item in items if item_key(item) in wanted]
    if args.start:
        items = items[args.start :]
    if args.limit is not None:
        items = (
            uniform_sample(items, args.limit)
            if args.sample_strategy == "uniform"
            else items[: args.limit]
        )
    return items


def select_items_from_sample_file(
    data: list[dict[str, Any]],
    sample_file: Path,
) -> list[dict[str, Any]]:
    with sample_file.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    by_uid = {item_id(item): item for item in data if item_id(item)}
    by_identity = {
        (item_id(item), item_key(item)): item
        for item in data
        if item_id(item)
    }
    selected = []
    missing = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        uid = str(row.get("uid") or "").strip()
        key = str(
            row.get("key")
            or row.get("video_key")
            or row.get("video_id")
            or ""
        ).strip()
        item = by_identity.get((uid, key)) if key else None
        if item is None and uid:
            item = by_uid.get(uid)
        if item is None:
            missing.append((uid, key))
            continue
        identity = (item_id(item), item_key(item))
        if identity in seen:
            continue
        seen.add(identity)
        selected.append(item)
    if missing:
        examples = ", ".join(
            f"uid={uid} key={key}" for uid, key in missing[:5]
        )
        raise ValueError(
            f"{sample_file} contains {len(missing)} rows not found in the "
            f"selected benchmark. Examples: {examples}"
        )
    return selected


def uniform_sample(
    items: list[dict[str, Any]],
    count: int,
) -> list[dict[str, Any]]:
    if count <= 0:
        return []
    if count >= len(items):
        return items
    if count == 1:
        return items[:1]
    last_index = len(items) - 1
    indices = [round(index * last_index / (count - 1)) for index in range(count)]
    return [items[index] for index in indices]


__all__ = ["item_id", "item_key", "select_items"]
