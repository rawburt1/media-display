"""Background work owned by one running orchestrator.

Only the poll thread schedules enrichment, accepts a revision, and changes
route/health state. Each output thread serializes its own device operations.
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from queue import SimpleQueue
from typing import Callable, Optional

from mediainfo.models import NowPlaying
from mediainfo.orchestrator_artwork import _ArtworkPipeline

logger = logging.getLogger(__name__)
Action = Callable[[], None]


@dataclass
class _Job:
    generation: int
    source: NowPlaying
    cancel: threading.Event
    future: Future
    force: bool


class EnrichmentJobs:
    """One current generation per active recording, shared across routes."""

    def __init__(self, pipeline: _ArtworkPipeline, wake: threading.Event):
        self.pipeline = pipeline
        self.wake = wake
        self.pool = ThreadPoolExecutor(2, thread_name_prefix="enrichment")
        self.jobs: dict[tuple, _Job] = {}
        self.generation = 0

    def submit(self, item: NowPlaying, *, force: bool = False) -> None:
        self.discard(item.identity)
        self.generation += 1
        cancel = threading.Event()
        deadline = time.monotonic() + self.pipeline.enrichment_budget_seconds
        candidate = copy.deepcopy(item)

        def prepare() -> NowPlaying:
            self.pipeline.enrich_item(candidate, cancel, deadline=deadline)
            return candidate

        future = self.pool.submit(prepare)
        self.jobs[item.identity] = _Job(self.generation, item, cancel, future, force)
        future.add_done_callback(lambda _: self.wake.set())

    def discard(self, key: tuple) -> None:
        job = self.jobs.pop(key, None)
        if job is not None:
            job.cancel.set()
            job.future.cancel()

    def collect(self, active: list[NowPlaying]) -> list[tuple[NowPlaying, NowPlaying]]:
        ready = []
        # Replacing a job removes the only publication path for the older
        # generation, even for A -> B -> A and refreshes of the same cover.
        for key, job in list(self.jobs.items()):
            if not any(item is job.source for item in active):
                self.discard(key)
            elif job.future.done():
                del self.jobs[key]
                try:
                    result = job.future.result()
                except Exception:
                    logger.exception("Enrichment generation %d failed", job.generation)
                    continue
                result.position_seconds = job.source.position_seconds
                result.duration_seconds = job.source.duration_seconds
                if job.force or result != job.source:
                    ready.append((job.source, result))
        return ready

    def close(self) -> None:
        for key in list(self.jobs):
            self.discard(key)
        self.pool.shutdown(wait=True, cancel_futures=True)


@dataclass
class Delivery:
    index: int
    revision: int
    error: Optional[str]


class OutputWorker:
    """One in-flight batch and at most one waiting frame.

    The owner stages metadata and image actions together before flushing.
    Schedule ticks are independent and cannot evict a waiting frame.
    """

    def __init__(self, index: int, done: SimpleQueue[Delivery], wake: threading.Event):
        self.index = index
        self.done = done
        self.wake = wake
        self.staged: list[Action] = []
        self.schedule: Optional[Action] = None
        self._condition = threading.Condition()
        self._pending: list[Action] = []
        self._tick: Optional[Action] = None
        self._closed = False
        self.revision = 0
        self._running = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"display-{index}")
        self.thread.start()

    def flush(self) -> None:
        with self._condition:
            if self.staged:
                self.revision += 1
                self._pending, self.staged = self.staged, []
            if self.schedule is not None:
                self._tick, self.schedule = self.schedule, None
            self._condition.notify()

    def current(self) -> bool:
        with self._condition:
            return not self._closed and self._running == self.revision

    def stop(self) -> None:
        with self._condition:
            self._closed = True
            self._pending.clear()
            self._condition.notify()

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._closed or self._tick is not None or bool(self._pending)
                )
                if self._closed:
                    return
                tick, self._tick = self._tick, None
                actions, self._pending = self._pending, []
                self._running = self.revision
            if tick is not None:
                try:
                    tick()
                except Exception:
                    logger.exception("Schedule error on output %d", self.index)
            if not actions:
                continue
            error = None
            for action in actions:
                if not self.current():
                    break
                try:
                    action()
                except Exception as exc:
                    logger.exception("Delivery error on output %d", self.index)
                    error = str(exc)
                    break
            self.done.put(Delivery(self.index, self._running, error))
            self.wake.set()
