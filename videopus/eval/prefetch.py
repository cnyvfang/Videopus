"""Bounded, per-attempt preparation of evaluation inputs."""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
from typing import Any, Callable, Iterable

from ..agent import VideopusAgent


logger = logging.getLogger(__name__)
EvalTask = tuple[int, int, dict[str, Any]]


def close_agent_reader(agent: VideopusAgent) -> None:
    close = getattr(getattr(agent, "vr", None), "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            logger.warning("Failed to close evaluation video reader", exc_info=True)


@dataclass
class PreparedEvalInput:
    agent: VideopusAgent
    overview_input: tuple[list[dict], dict]
    prepare_seconds: float
    overview_seconds: float
    ready_at: float | None = None


def discard_prepared(future: Future[PreparedEvalInput]) -> None:
    """Release an unconsumed result; preparation failures are reported by tasks."""
    if future.cancel():
        return
    try:
        prepared = future.result()
    except Exception:
        return
    close_agent_reader(prepared.agent)


class EvalPrefetcher:
    """Only the scheduler touches this queue; each task owns its own reader.

    Preparation borrows idle eval capacity as well as the background workers.
    Running preparations plus active eval tasks are bounded by eval_workers +
    workers; all admitted samples (including ready results) by eval_workers +
    buffer_size. Once taken, a ready future belongs to its eval worker.
    """

    def __init__(
        self,
        workers: int,
        buffer_size: int,
        prepare: Callable[[EvalTask], PreparedEvalInput],
        *,
        eval_workers: int = 0,
    ):
        self.workers = workers
        self.buffer_size = buffer_size
        self.prepare = prepare
        self.eval_workers = eval_workers
        self.executor: ThreadPoolExecutor | None = None
        self.futures: dict[int, Future[PreparedEvalInput]] = {}

    def __enter__(self):
        if self.workers:
            self.executor = ThreadPoolExecutor(
                max_workers=self.eval_workers + min(self.workers, self.buffer_size),
                thread_name_prefix="eval-prefetch",
            )
        return self

    def fill(
        self, pending: Iterable[EvalTask], *, active_workers: int = 0,
    ) -> list[Future[PreparedEvalInput]]:
        """Admit bounded work and return completions the scheduler must watch."""
        if self.executor is None:
            return []
        capacity = self.eval_workers + self.buffer_size - active_workers
        preparing = [future for future in self.futures.values() if not future.done()]
        running = len(preparing)
        # Results may become ready between the scheduler's ready scan and
        # fill(). Reserve their next eval slots before starting more work.
        ready_slots = min(
            len(self.futures) - running, self.eval_workers - active_workers,
        )
        slots = self.eval_workers + self.workers - active_workers - running - ready_slots
        for task in islice(pending, max(0, capacity)):
            if len(self.futures) >= capacity or slots <= 0:
                break
            task_index = task[0]
            if task_index not in self.futures:
                future = self.executor.submit(self.prepare, task)
                self.futures[task_index] = future
                preparing.append(future)
                slots -= 1
        # A future finishing after this snapshot must still wake the scheduler
        # to refill. Rechecking done() at wait time could lose that wakeup.
        return preparing

    def next_ready(self, pending: Iterable[EvalTask]) -> EvalTask | None:
        # fill() admits a prefix of pending. Limit the scan to that bounded
        # window, and allow ready samples to pass an earlier slow preparation.
        for task in islice(pending, len(self.futures)):
            future = self.futures.get(task[0])
            if future is not None and future.done():
                return task
        return None

    def take(self, task: EvalTask) -> Future[PreparedEvalInput] | None:
        return self.futures.pop(task[0], None)

    def __exit__(self, exc_type, exc, tb):
        if self.executor is not None:
            for future in self.futures.values():
                future.cancel()
            self.executor.shutdown(wait=True, cancel_futures=True)
            for future in self.futures.values():
                discard_prepared(future)
            self.futures.clear()
        return False
