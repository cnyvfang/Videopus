"""Video reader wrapper with selectable decord, PyAV, and TorchCodec backends.

The public API matches the subset of decord used by Videopus:
- len(vr)
- vr.get_avg_fps()
- vr.get_batch(frame_indices).asnumpy()

TorchCodec and decord fall back to PyAV if they fail to open or decode the
requested frames. Optional decoder libraries are imported lazily.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Iterable, Mapping

import numpy as np

logger = logging.getLogger(__name__)

_HWACCEL_PRIORITY = {
    "darwin": ("videotoolbox",),
    "win32": ("d3d11va", "dxva2", "cuda", "qsv"),
    "linux": ("cuda", "vaapi", "qsv", "vdpau", "vulkan"),
}


def normalize_video_reader_backend(backend: str | None) -> str:
    key = str(backend or "decord").strip().lower()
    if key not in {"decord", "pyav", "torchcodec"}:
        raise ValueError(
            f"Unsupported video_reader_backend: {backend!r}. "
            "Use 'decord', 'pyav', or 'torchcodec'."
        )
    return key


def create_video_reader(video_path: str, config: Mapping[str, Any]) -> "VideoReader":
    """Create a reader from the canonical video configuration fields."""
    return VideoReader(
        video_path,
        backend=config.get("video_reader_backend", "decord"),
        pyav_hwaccel=config.get("pyav_hwaccel", "software"),
        torchcodec_num_ffmpeg_threads=int(
            config.get("torchcodec_ffmpeg_threads", 1)
        ),
        torchcodec_seek_mode=config.get("torchcodec_seek_mode", "exact"),
    )


class VideoReader:
    """Select a decoder, falling back to PyAV when opening or decoding fails."""

    def __init__(
        self,
        video_path: str,
        backend: str | None = None,
        pyav_hwaccel: str | None = None,
        torchcodec_num_ffmpeg_threads: int = 1,
        torchcodec_seek_mode: str = "exact",
    ):
        self.video_path = video_path
        self.backend = normalize_video_reader_backend(backend)
        self.active_backend = self.backend
        self.pyav_hwaccel = pyav_hwaccel
        self.torchcodec_num_ffmpeg_threads = max(
            1,
            int(torchcodec_num_ffmpeg_threads),
        )
        self.torchcodec_seek_mode = str(torchcodec_seek_mode or "exact").strip().lower()
        if self.torchcodec_seek_mode not in {"exact", "approximate"}:
            raise ValueError(
                "torchcodec_seek_mode must be 'exact' or 'approximate'."
            )
        if self.backend == "decord":
            try:
                self._reader = _DecordVideoReader(video_path)
            except Exception as exc:
                try:
                    self._reader = _PyAVVideoReader(
                        video_path,
                        hwaccel=pyav_hwaccel,
                    )
                    self.active_backend = "pyav"
                    logger.debug(
                        "decord failed to open %s; PyAV fallback succeeded: %s",
                        video_path,
                        exc,
                    )
                except Exception as pyav_exc:
                    logger.warning(
                        "Both decord and PyAV failed to open %s. decord: %s; PyAV: %s",
                        video_path,
                        exc,
                        pyav_exc,
                    )
                    raise RuntimeError(
                        f"Failed to open video with decord or PyAV: {video_path}"
                    ) from pyav_exc
        elif self.backend == "pyav":
            self._reader = _PyAVVideoReader(
                video_path,
                hwaccel=pyav_hwaccel,
            )
        else:
            try:
                self._reader = _TorchCodecVideoReader(
                    video_path,
                    num_ffmpeg_threads=self.torchcodec_num_ffmpeg_threads,
                    seek_mode=self.torchcodec_seek_mode,
                )
            except Exception as exc:
                try:
                    self._reader = _PyAVVideoReader(
                        video_path,
                        hwaccel=pyav_hwaccel,
                    )
                    self.active_backend = "pyav"
                    logger.warning(
                        "TorchCodec failed to open %s; PyAV fallback succeeded: %s",
                        video_path,
                        exc,
                    )
                except Exception as pyav_exc:
                    raise RuntimeError(
                        "Failed to open video with both TorchCodec and PyAV: "
                        f"{video_path}"
                    ) from pyav_exc

    def __len__(self) -> int:
        return len(self._reader)

    def get_avg_fps(self) -> float:
        return self._reader.get_avg_fps()

    def get_batch(self, frame_indices: Iterable[int]):
        indices = [int(i) for i in frame_indices]
        if self.active_backend == "pyav":
            return self._reader.get_batch(indices)

        if self.active_backend == "torchcodec":
            try:
                return self._reader.get_batch(indices)
            except Exception as exc:
                try:
                    self._switch_to_pyav()
                    batch = self._reader.get_batch(indices)
                    logger.warning(
                        "TorchCodec failed to decode frames from %s; "
                        "PyAV fallback succeeded: %s",
                        self.video_path,
                        exc,
                    )
                    return batch
                except Exception as pyav_exc:
                    raise RuntimeError(
                        "Failed to decode video frames with both TorchCodec and "
                        f"PyAV: {self.video_path}"
                    ) from pyav_exc

        try:
            batch = self._reader.get_batch(indices)
            frames = batch.asnumpy()
            if len(indices) and frames.shape[0] != len(indices):
                raise ValueError(
                    f"decord returned {frames.shape[0]} frames for "
                    f"{len(indices)} requested indices"
                )
            return FrameBatch(frames)
        except Exception as exc:
            try:
                self._switch_to_pyav()
                batch = self._reader.get_batch(indices)
                logger.debug(
                    "decord failed to read frames from %s; PyAV fallback succeeded: %s",
                    self.video_path,
                    exc,
                )
                return batch
            except Exception as pyav_exc:
                logger.warning(
                    "Both decord and PyAV failed to read frames from %s. "
                    "decord: %s; PyAV: %s",
                    self.video_path,
                    exc,
                    pyav_exc,
                )
                raise RuntimeError(
                    f"Failed to read video frames with decord or PyAV: {self.video_path}"
                ) from pyav_exc

    def _switch_to_pyav(self) -> None:
        self.close()
        self._reader = _PyAVVideoReader(
            self.video_path,
            hwaccel=self.pyav_hwaccel,
        )
        self.active_backend = "pyav"

    def close(self) -> None:
        reader = getattr(self, "_reader", None)
        close = getattr(reader, "close", None)
        if callable(close):
            close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def __del__(self) -> None:
        try:
            self.close()
        except Exception as exc:
            logger.debug("Ignoring VideoReader close error during __del__: %s", exc)


class _DecordVideoReader:
    def __init__(self, video_path: str):
        try:
            from decord import VideoReader as DecordVideoReader
        except ImportError as exc:
            raise ImportError(
                "decord is required for video_reader_backend='decord'. "
                'Install it with `pip install ".[decord]"`.'
            ) from exc
        self._reader = DecordVideoReader(video_path)

    def __len__(self) -> int:
        return len(self._reader)

    def get_avg_fps(self) -> float:
        return float(self._reader.get_avg_fps())

    def get_batch(self, frame_indices: Iterable[int]):
        return self._reader.get_batch([int(i) for i in frame_indices])

    def close(self) -> None:
        self._reader = None


@dataclass
class FrameBatch:
    frames: np.ndarray

    def asnumpy(self) -> np.ndarray:
        return self.frames


class _TorchCodecVideoReader:
    """TorchCodec adapter for the small decord-compatible API used here."""

    def __init__(
        self,
        video_path: str,
        *,
        num_ffmpeg_threads: int = 1,
        seek_mode: str = "exact",
    ):
        try:
            import torch
            from torchcodec.decoders import VideoDecoder
        except ImportError as exc:
            raise ImportError(
                "TorchCodec is required for video_reader_backend='torchcodec'. "
                'Install it with `pip install ".[torchcodec]"`.'
            ) from exc

        self.video_path = video_path
        self.num_ffmpeg_threads = max(1, int(num_ffmpeg_threads))
        self.seek_mode = str(seek_mode or "exact").strip().lower()
        self._decoder = VideoDecoder(
            video_path,
            dimension_order="NHWC",
            num_ffmpeg_threads=self.num_ffmpeg_threads,
            device="cpu",
            seek_mode=self.seek_mode,
            output_dtype=torch.uint8,
        )
        self.frame_count = int(len(self._decoder))
        metadata = self._decoder.metadata
        self.width = int(metadata.width)
        self.height = int(metadata.height)
        fps = metadata.average_fps
        if fps is None:
            fps = metadata.average_fps_from_header
        if fps is None or float(fps) <= 0:
            raise ValueError(
                f"TorchCodec could not determine FPS for {video_path}."
            )
        self.fps = float(fps)

    def __len__(self) -> int:
        return self.frame_count

    def get_avg_fps(self) -> float:
        return self.fps

    def get_batch(self, frame_indices: Iterable[int]) -> FrameBatch:
        indices = [
            max(0, min(int(index), self.frame_count - 1))
            for index in frame_indices
        ]
        if not indices:
            return FrameBatch(
                np.empty((0, self.height, self.width, 3), dtype=np.uint8)
            )
        frame_batch = self._decoder.get_frames_at(indices)
        tensor = frame_batch.data
        if tensor.device.type != "cpu":
            tensor = tensor.cpu()
        frames = tensor.contiguous().numpy()
        if frames.ndim != 4 or frames.shape[0] != len(indices):
            raise ValueError(
                f"TorchCodec returned shape {frames.shape} for "
                f"{len(indices)} requested frames from {self.video_path}."
            )
        return FrameBatch(frames)

    def close(self) -> None:
        self._decoder = None


class _PyAVVideoReader:
    """PyAV replacement for the decord.VideoReader methods used here.

    Notes:
    - Not thread-safe; use one reader per thread/worker.
    - Assumes approximately constant frame rate for index<->time conversion.
    """

    SEEK_MARGIN_SECONDS = 0.5
    MAX_DECODE_WINDOW_SECONDS = 8.0
    DECODE_TAIL_SECONDS = 1.0

    def __init__(self, video_path: str, hwaccel: str | None = None):
        try:
            import av
        except ImportError as exc:
            raise ImportError(
                "PyAV is required for direct and fallback decoding. "
                'Install it with `pip install ".[torchcodec]"` or `pip install ".[decord]"`.'
            ) from exc
        self._av = av
        self.video_path = video_path
        self.hwaccel_preference = self._normalize_hwaccel_preference(hwaccel)
        self.hwaccel_name: str | None = None
        self.hwaccel_fallback_reason: str | None = None
        self.using_hwaccel = False
        self.container = None
        self.stream = None
        self._open_container(prefer_hardware=True)
        self.fps = self._get_fps()
        self.frame_count = self._get_frame_count()

    @staticmethod
    def _normalize_hwaccel_preference(value: str | None) -> str | None:
        if value is None:
            return None
        normalized = str(value).strip().lower()
        if normalized in {"", "none", "off", "false", "software"}:
            return None
        return normalized

    def _hardware_accel_candidates(self) -> list[str]:
        preference = self.hwaccel_preference
        if preference is None:
            return []
        try:
            from av.codec.hwaccel import hwdevices_available

            available = set(hwdevices_available())
        except Exception as exc:
            logger.debug(
                "PyAV hardware-device discovery failed for %s: %s",
                self.video_path,
                exc,
            )
            return []
        if preference != "auto":
            return [preference] if preference in available else []
        priority = _HWACCEL_PRIORITY.get(
            sys.platform,
            ("videotoolbox", "cuda", "d3d11va", "vaapi", "qsv", "dxva2"),
        )
        return [name for name in priority if name in available]

    @staticmethod
    def _new_hwaccel(name: str):
        from av.codec.hwaccel import HWAccel

        # Callers immediately convert frames to NumPy RGB arrays, so keep decoded
        # frames in system memory. Control fallback here instead of allowing PyAV
        # to switch silently, which also makes the active path observable.
        return HWAccel(
            name,
            allow_software_fallback=False,
            is_hw_owned=False,
        )

    def _open_container(self, *, prefer_hardware: bool) -> None:
        hardware_errors = []
        if prefer_hardware:
            for name in self._hardware_accel_candidates():
                container = None
                try:
                    container = self._av.open(
                        self.video_path,
                        hwaccel=self._new_hwaccel(name),
                    )
                    stream = container.streams.video[0]
                    if not bool(getattr(stream.codec_context, "is_hwaccel", False)):
                        raise RuntimeError(
                            "PyAV opened the stream without an active hardware codec context"
                        )
                    self.container = container
                    self.stream = stream
                    self.hwaccel_name = name
                    self.using_hwaccel = True
                    self.hwaccel_fallback_reason = None
                    logger.debug(
                        "Using PyAV %s hardware decoding for %s",
                        name,
                        self.video_path,
                    )
                    return
                except Exception as exc:
                    if container is not None:
                        container.close()
                    hardware_errors.append(f"{name}: {type(exc).__name__}: {exc}")

        container = None
        try:
            container = self._av.open(self.video_path)
            stream = container.streams.video[0]
        except Exception as software_exc:
            if container is not None:
                container.close()
            if hardware_errors:
                raise RuntimeError(
                    "PyAV hardware open failed and software fallback could not open "
                    f"{self.video_path}. Hardware errors: {'; '.join(hardware_errors)}"
                ) from software_exc
            raise
        self.container = container
        self.stream = stream
        self.hwaccel_name = None
        self.using_hwaccel = False
        if hardware_errors:
            self.hwaccel_fallback_reason = "; ".join(hardware_errors)
            logger.warning(
                "PyAV hardware decoding failed for %s; using software decoding: %s",
                self.video_path,
                self.hwaccel_fallback_reason,
            )
        elif prefer_hardware and self.hwaccel_preference is not None:
            self.hwaccel_fallback_reason = "no requested hardware device is available"
            logger.debug(
                "No compatible PyAV hardware decoder is available for %s; using software",
                self.video_path,
            )

    def __len__(self) -> int:
        return self.frame_count

    def get_avg_fps(self) -> float:
        return self.fps

    def get_batch(self, frame_indices: Iterable[int]) -> FrameBatch:
        indices = [max(0, min(int(i), self.frame_count - 1)) for i in frame_indices]
        if not indices:
            return FrameBatch(np.empty((0, 0, 0, 3), dtype=np.uint8))

        try:
            return self._decode_batch(indices)
        except Exception as hardware_exc:
            if not self.using_hwaccel:
                raise
            hardware_name = self.hwaccel_name or "unknown"
            logger.warning(
                "PyAV %s hardware decoding failed for %s; retrying the batch in software: %s",
                hardware_name,
                self.video_path,
                hardware_exc,
            )
            try:
                self._switch_to_software(hardware_exc)
                return self._decode_batch(indices)
            except Exception as software_exc:
                raise RuntimeError(
                    f"PyAV {hardware_name} hardware decoding failed for "
                    f"{self.video_path}, and the software retry also failed. "
                    f"Hardware error: {hardware_exc}"
                ) from software_exc

    def _decode_batch(self, indices: list[int]) -> FrameBatch:
        unique_sorted = sorted(set(indices))
        decoded = self._read_frames_at_sorted(unique_sorted)
        frames = [decoded[index] for index in indices]
        return FrameBatch(np.stack(frames, axis=0))

    def _switch_to_software(self, reason: Exception) -> None:
        hardware_name = self.hwaccel_name or "unknown"
        self.close()
        self._open_container(prefer_hardware=False)
        self.fps = self._get_fps()
        self.frame_count = self._get_frame_count()
        self.hwaccel_fallback_reason = (
            f"{hardware_name}: {type(reason).__name__}: {reason}"
        )

    def close(self) -> None:
        if getattr(self, "container", None) is not None:
            self.container.close()
            self.container = None

    def _get_fps(self) -> float:
        rate = self.stream.average_rate or self.stream.base_rate or self.stream.guessed_rate
        if isinstance(rate, Fraction):
            return float(rate)
        if rate:
            return float(rate)
        logger.warning("Could not determine FPS for %s; defaulting to 30 FPS", self.video_path)
        return 30.0

    def _get_duration_seconds(self) -> float | None:
        if self.stream.duration is not None and self.stream.time_base is not None:
            return float(self.stream.duration * self.stream.time_base)
        if self.container.duration is not None:
            return float(self.container.duration / self._av.time_base)
        return None

    def _get_frame_count(self) -> int:
        if self.stream.frames:
            return int(self.stream.frames)
        duration = self._get_duration_seconds()
        if duration is not None:
            return max(1, int(round(duration * self.fps)))
        logger.warning(
            "No frame count or duration metadata for %s; using a conservative estimate of 1 frame",
            self.video_path,
        )
        return 1

    def _frame_time(self, frame) -> float | None:
        frame_time = frame.time
        if frame_time is None and frame.pts is not None and self.stream.time_base is not None:
            frame_time = float(frame.pts * self.stream.time_base)
        return frame_time

    def _seek_to_time(self, target_time: float) -> bool:
        seek_time = max(0.0, target_time - self.SEEK_MARGIN_SECONDS)
        try:
            offset = int(seek_time / self.stream.time_base)
            self.container.seek(offset, backward=True, any_frame=False, stream=self.stream)
            return True
        except Exception as exc:
            logger.debug("Stream seek failed for %s at %.3fs: %s", self.video_path, target_time, exc)
            try:
                self.container.seek(int(seek_time * self._av.time_base), backward=True, any_frame=False)
                return True
            except Exception as exc2:
                logger.warning("Container seek failed for %s at %.3fs: %s", self.video_path, target_time, exc2)
                return False

    def _read_frames_at_sorted(self, sorted_indices: list[int]) -> dict[int, np.ndarray]:
        target_times = {index: index / self.fps for index in sorted_indices}
        if not sorted_indices:
            return {}
        decoded: dict[int, np.ndarray] = {}
        for group in self._group_sorted_indices(sorted_indices, target_times):
            decoded.update(self._read_seek_window(group, target_times))

        if len(decoded) != len(sorted_indices) and decoded:
            decoded_indices = sorted(decoded)
            for index in sorted_indices:
                if index not in decoded:
                    nearest = min(decoded_indices, key=lambda decoded_index: abs(decoded_index - index))
                    decoded[index] = decoded[nearest]

        if len(decoded) != len(sorted_indices):
            missing = [index for index in sorted_indices if index not in decoded]
            raise ValueError(
                f"PyAV could not decode requested frames for {self.video_path}; "
                f"missing indices: {missing[:10]}"
            )
        return decoded

    def _group_sorted_indices(
        self,
        sorted_indices: list[int],
        target_times: dict[int, float],
    ) -> list[list[int]]:
        groups: list[list[int]] = []
        current: list[int] = []
        group_start_time = 0.0

        for index in sorted_indices:
            target_time = target_times[index]
            if not current:
                current = [index]
                group_start_time = target_time
                continue
            if target_time - group_start_time <= self.MAX_DECODE_WINDOW_SECONDS:
                current.append(index)
                continue
            groups.append(current)
            current = [index]
            group_start_time = target_time

        if current:
            groups.append(current)
        return groups

    def _read_seek_window(
        self,
        target_indices: list[int],
        target_times: dict[int, float],
    ) -> dict[int, np.ndarray]:
        if not target_indices:
            return {}
        if not self._seek_to_time(target_times[target_indices[0]]):
            raise ValueError(f"PyAV seek failed for {self.video_path}")

        decoded: dict[int, np.ndarray] = {}
        best: dict[int, tuple[float, np.ndarray | None]] = {
            index: (float("inf"), None) for index in target_indices
        }
        remaining = set(target_indices)
        max_target_time = target_times[target_indices[-1]]
        stop_time = max_target_time + self.DECODE_TAIL_SECONDS

        for frame in self.container.decode(self.stream):
            frame_time = self._frame_time(frame)
            if frame_time is None:
                if remaining:
                    idx = min(remaining)
                    decoded[idx] = frame.to_ndarray(format="rgb24")
                    remaining.remove(idx)
                if not remaining:
                    break
                continue

            frame_arr = None
            for idx in list(remaining):
                diff = abs(frame_time - target_times[idx])
                if diff < best[idx][0]:
                    if frame_arr is None:
                        frame_arr = frame.to_ndarray(format="rgb24")
                    best[idx] = (diff, frame_arr)
                if frame_time >= target_times[idx] and diff >= best[idx][0]:
                    if best[idx][1] is not None:
                        decoded[idx] = best[idx][1]
                        remaining.remove(idx)

            if frame_time > stop_time:
                break
            if not remaining:
                break

        last_available = None
        for idx in target_indices:
            if idx not in decoded and best[idx][1] is not None:
                decoded[idx] = best[idx][1]
            if idx in decoded:
                last_available = decoded[idx]
            elif last_available is not None:
                decoded[idx] = last_available

        return decoded
