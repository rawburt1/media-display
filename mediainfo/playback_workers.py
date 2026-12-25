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

from mediainfo.diagnostics import DELIVERED, IDLE, NO_ARTWORK
from mediainfo.models import NowPlaying
from mediainfo.orchestrator_artwork import _ArtworkPipeline
from mediainfo.orchestrator_state import HitsterState

logger = logging.getLogger(__name__)


@dataclass
class Action:
    run: Callable[[], Optional[str]]
    # Shows a song, so Hitster-safe mode must be able to stop it.
    music: bool = False
    # Leaves nothing of the previous item on the output.
    replaces: bool = True
    # What the output shows afterwards, unless run() returns NO_ARTWORK.
    outcome: str = DELIVERED


def delivery_outcome(expected: str, result: object) -> str:
    return NO_ARTWORK if result == NO_ARTWORK else expected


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
    # What the output shows now (see diagnostics.delivery_state); None after
    # an error.
    outcome: Optional[str] = None


class OutputWorker:
    """One in-flight batch and at most one waiting frame.

    The owner stages metadata and image actions together before flushing.
    Schedule ticks are independent and cannot evict a waiting frame.

    hide_music() may be called from any thread. The clearing it asks for runs
    right after the call in flight, and no newer frame can evict it.
    """

    def __init__(
        self,
        index: int,
        done: SimpleQueue[Delivery],
        wake: threading.Event,
        hitster: HitsterState,
        clear: Callable[[], None],
    ):
        self.index = index
        self.done = done
        self.wake = wake
        self.staged: list[Action] = []
        self.schedule: Optional[Callable[[], None]] = None
        self._hitster = hitster
        self._clear = clear
        self._clear_music = False
        self._running_music = False
        self._condition = threading.Condition()
        self._pending: list[Action] = []
        self._tick: Optional[Callable[[], None]] = None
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
            return (
                not self._closed
                and self._running == self.revision
                and not (self._running_music and self._hitster.enabled())
            )

    def hide_music(self) -> None:
        with self._condition:
            self._clear_music = True
            self._pending = [action for action in self._pending if not action.music]
            if self._running_music:
                # Stays invalid even if the mode is switched off again.
                self.revision += 1
            self._condition.notify()

    def _run_clear(self) -> Optional[str]:
        """Clear the output if it (still) shows music."""
        if self.index not in self._hitster.showing_music:
            return None
        try:
            self._clear()
        except Exception as exc:
            logger.exception("Could not hide music on output %d", self.index)
            return str(exc) or type(exc).__name__
        self._hitster.showing_music.discard(self.index)
        return None

    def _run_action(self, action: Action) -> str:
        showing = self._hitster.showing_music
        if not action.music:
            result = action.run()
            # A superseded action may have returned without sending anything.
            if action.replaces and self.current():
                showing.discard(self.index)
            return delivery_outcome(action.outcome, result)
        with self._condition:
            # Checked under the lock hide_music() takes: either the action is
            # skipped here, or hide_music() sees it running and clears after it.
            if self._hitster.enabled() or self._running != self.revision:
                return IDLE
            self._running_music = True
            showing.add(self.index)
        try:
            result = action.run()
        finally:
            with self._condition:
                self._running_music = False
        return delivery_outcome(action.outcome, result)

    def stop(self) -> None:
        with self._condition:
            self._closed = True
            self._pending.clear()
            self._condition.notify()

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: (
                        self._closed
                        or self._clear_music
                        or self._tick is not None
                        or bool(self._pending)
                    )
                )
                if self._closed:
                    return
                tick, self._tick = self._tick, None
                actions, self._pending = self._pending, []
                clear, self._clear_music = self._clear_music, False
                self._running = self.revision
            error = self._run_clear() if clear else None
            if tick is not None:
                try:
                    tick()
                except Exception:
                    logger.exception("Schedule error on output %d", self.index)
            if not actions and error is None:
                continue
            outcome = None
            for action in actions:
                if error is not None or not self.current():
                    break
                try:
                    outcome = self._run_action(action)
                except Exception as exc:
                    logger.exception("Delivery error on output %d", self.index)
                    error = str(exc)
                    break
            self.done.put(Delivery(self.index, self._running, error, None if error else outcome))
            self.wake.set()
