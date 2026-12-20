"""Frame indices and sampling rates shared by overview and clip inputs."""

import numpy as np


def sampled_fps(sample_count: int, duration: float) -> float:
    duration = max(0.0, float(duration))
    if duration <= 0:
        return float(max(1, sample_count))
    return float(max(1, sample_count)) / duration


def dedupe_frame_indices(
    indices: np.ndarray,
    start_frame: int,
    end_frame: int,
) -> np.ndarray:
    """Preserve endpoint and middle anchors, preferring the earlier frame on ties."""
    result = [int(index) for index in indices.tolist()]
    if not result:
        return np.array([], dtype=int)
    protected_positions = {0, len(result) - 1, len(result) // 2}
    used = {result[pos] for pos in protected_positions}

    max_delta = max(1, end_frame - start_frame + 1)
    for pos, value in enumerate(result):
        if pos in protected_positions:
            continue
        if value not in used:
            used.add(value)
            continue
        chosen = value
        for delta in range(1, max_delta + 1):
            candidates = (value - delta, value + delta)
            for candidate in candidates:
                if start_frame <= candidate <= end_frame and candidate not in used:
                    chosen = candidate
                    break
            if chosen != value:
                break
        result[pos] = chosen
        used.add(chosen)
    return np.array(result, dtype=int)


def uniform_clip_frame_indices(start_frame: int, end_frame: int, sample_count: int) -> np.ndarray:
    sample_count = max(1, int(sample_count))
    start_frame = int(start_frame)
    end_frame = max(start_frame, int(end_frame))
    available = end_frame - start_frame + 1
    sample_count = min(sample_count, available)
    if sample_count == 1:
        return np.array([int(round((start_frame + end_frame) / 2))], dtype=int)
    indices = np.linspace(start_frame, end_frame, sample_count).astype(int)
    indices[0] = start_frame
    indices[-1] = end_frame
    if sample_count >= 3:
        indices[sample_count // 2] = int(round((start_frame + end_frame) / 2))
    return dedupe_frame_indices(indices, start_frame, end_frame)
