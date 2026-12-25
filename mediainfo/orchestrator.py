"""Orchestrator: owns the poll loop's lifecycle and wires together the
collaborators that do the actual work - source polling
(orchestrator_polling), artwork/enrichment (orchestrator_artwork),
per-tick routing (orchestrator_routing), idle-wallpaper batching
(orchestrator_idle), and output health tracking (orchestrator_health).

_tick, _poll_sources, and the _groups property are thin wrappers around
those collaborators, kept because _run() and Orchestrator's own methods
(_refresh_artwork, _force_rotation, get_health) call them directly - not
merely for tests. Tests exercise the collaborators themselves
(_SourcePoller.poll, _RoutingEngine.tick, orchestrator_state.classify)
rather than reaching into Orchestrator's private single-group state.
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from functools import partial
from queue import SimpleQueue
from typing import List, Optional, Tuple

from mediainfo.alerting import AlertManager
from mediainfo.stores.artwork_overrides import ArtworkOverrideStore
from mediainfo.cache import ImageCache
from mediainfo.config import AlertConfig
from mediainfo.diagnostics import DELIVERED, HIDDEN_MUSIC, IDLE, delivery_state, selection_reason
from mediainfo.display_modes import DRAWN, WITHOUT_PICTURE, DisplayModes, ModeState, ScreenKey
from mediainfo.enrichers.base import ArtworkEnricher
from mediainfo.enrichers.text_base import TextEnricher
from mediainfo.stores.history import PlaybackHistory
from mediainfo.idle.base import IdleWallpaperSource
from mediainfo.led_screens import HIDDEN, READY, UNAVAILABLE, WAITING, ShownPicture
from mediainfo.models import NowPlaying
from mediainfo.orchestrator_artwork import _DEFAULT_ENRICHMENT_DEADLINE_SECONDS, _ArtworkPipeline
from mediainfo.orchestrator_health import _BackoffState, _HealthTracker
from mediainfo.orchestrator_idle import _IdleBatchManager
from mediainfo.orchestrator_polling import _SourcePoller
from mediainfo.orchestrator_routing import _RoutingEngine
from mediainfo.orchestrator_state import HitsterState, _RouteGroup, _strip_parenthetical
from mediainfo.outputs.base import Output
from mediainfo.playback_workers import (
    Action,
    Delivery,
    EnrichmentJobs,
    OutputWorker,
    delivery_outcome,
)
from mediainfo.quiz import Quiz
from mediainfo.stores.poster_store import PosterStore
from mediainfo.sources.base import MediaSource

logger = logging.getLogger(__name__)

_OUTPUT_DELAYS = (2, 5, 10, 30)

_CACHE_PURGE_INTERVAL_SECONDS = 24 * 60 * 60

# How often to check whether any output has been failing long enough to
# fire an alert - independent of (and much coarser-grained than) the poll
# loop itself, since this is just a periodic health check, not something
# that needs to react within a single poll interval.
_ALERT_CHECK_INTERVAL_SECONDS = 60

# How often the watchdog supervisor thread (see _supervise) checks whether
# the poll loop is still ticking. Deliberately its own thread rather than a
# check inside _tick() itself - a hung _tick() call never returns control
# to _run() to run any check of its own, so only a genuinely separate
# thread can notice a stuck/dead poll loop from the outside.
_WATCHDOG_CHECK_INTERVAL_SECONDS = 30

# Default for the nothing_playing_grace_seconds constructor param below
# (overridable via Config.nothing_playing_grace_seconds) - how long to
# tolerate a source reporting "nothing playing" before actually switching
# outputs to idle, while something was already playing. Some sources
# briefly report no active session for a single poll or two during normal
# playback (e.g. Kodi's active-player list can momentarily come back
# empty around a chapter/scene transition) - without this grace period,
# that one missed poll flashes every output to idle and back, including a
# full re-enrichment cycle, even though playback never actually stopped. A
# source that's cold (nothing has played yet this run) is unaffected -
# this only applies once something is already showing.
_DEFAULT_NOTHING_PLAYING_GRACE_SECONDS = 2


class Orchestrator:
    def __init__(
        self,
        sources: List[MediaSource],
        enrichers: List[ArtworkEnricher],
        outputs: List[Output],
        cache: ImageCache,
        poll_interval_seconds: float,
        rotation_interval_seconds: float,
        idle_source: Optional[IdleWallpaperSource] = None,
        backoff_initial_seconds: float = 30,
        backoff_max_seconds: float = 300,
        nothing_playing_grace_seconds: float = _DEFAULT_NOTHING_PLAYING_GRACE_SECONDS,
        alert_config: Optional[AlertConfig] = None,
        overrides: Optional[ArtworkOverrideStore] = None,
        poster_store: Optional[PosterStore] = None,
        history: Optional[PlaybackHistory] = None,
        text_enrichers: Optional[List[TextEnricher]] = None,
        enrichment_deadline_seconds: float = _DEFAULT_ENRICHMENT_DEADLINE_SECONDS,
        enrichment_budget_seconds: float = 45,
    ):
        self.sources = sources
        self.enrichers = enrichers
        self.text_enrichers = text_enrichers or []
        self.outputs = outputs
        self.cache = cache
        self.poll_interval_seconds = poll_interval_seconds
        self.rotation_interval_seconds = rotation_interval_seconds
        self.idle_source = idle_source
        self.backoff_initial_seconds = backoff_initial_seconds
        self.backoff_max_seconds = backoff_max_seconds
        self.nothing_playing_grace_seconds = nothing_playing_grace_seconds
        self._last_cache_purge: Optional[float] = None
        # "Hitster-safe" mode: while enabled, music now-playing (songs,
        # artists, albums) is treated as if nothing were playing on every
        # output - so the title/artist never leaks on screen during a game
        # of Hitster (or similar music-guessing games). Toggled cross-thread
        # via the web output's UI, so HitsterState has its own lock rather
        # than relying on the orchestrator thread being the only
        # reader/writer.
        self._hitster = HitsterState()
        # Set on every change, so the poll loop drops the songs it holds and
        # reads the sources again at once - see _on_hitster_changed().
        self._hitster_changed = threading.Event()
        self._hitster.listen(self._on_hitster_changed)
        # The music quiz (see quiz.py). share_hitster_safe() passes it on.
        self.quiz = Quiz(self.get_hitster_safe)
        self._poll_now = threading.Event()
        # Shared by every orchestrator a reload creates, like _hitster. The
        # poll loop applies a change in _handle_commands().
        self._modes = DisplayModes(outputs)
        self._mode_changed = threading.Event()
        # Set cross-thread (e.g. by an MQTT "refresh artwork" command) to
        # ask for whatever is currently playing to be re-enriched and
        # re-pushed - see request_artwork_refresh(). Checked and cleared on
        # the orchestrator's own thread in _handle_commands(), same reasoning as
        # hitster-safe above: route-group state (group.current,
        # rotation_state, ...) has no locking of its own because only the
        # orchestrator thread ever touches it, so acting on the request
        # must happen there too rather than immediately on the caller's
        # thread.
        self._refresh_artwork_requested = threading.Event()
        # Set cross-thread (e.g. by an MQTT "next image" command) to ask
        # for every output's rotation to advance immediately, without
        # waiting for rotation_interval_seconds to elapse - see
        # request_rotation_now(). Same cross-thread-flag-checked-on-the-
        # orchestrator's-own-thread reasoning as refresh-artwork above.
        self._rotate_now_requested = threading.Event()
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._owned_sources: list[MediaSource] = []
        self._jobs: Optional[EnrichmentJobs] = None
        self._workers: dict[int, OutputWorker] = {}
        self._delivered: SimpleQueue[Delivery] = SimpleQueue()
        self._retry_delay: dict[int, float] = {}
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._watchdog_thread = threading.Thread(target=self._supervise, daemon=True)
        # How old the last successful tick must get before the watchdog
        # logs a CRITICAL line - scaled off poll_interval_seconds (so a
        # fast-polling setup gets a tighter alarm) with a floor, so a very
        # short poll interval doesn't make the watchdog trigger-happy over
        # a single slow tick.
        self._watchdog_stale_seconds = max(poll_interval_seconds * 6, 60)
        # Only the poll thread touches these deadlines. The latest desired
        # frame already lives in the route group, never queue old frames.
        self._retries: dict[int, _BackoffState] = {}
        self._health = _HealthTracker()
        self._poller = _SourcePoller(
            health=self._health,
            get_hitster_safe=self.get_hitster_safe,
            backoff_initial_seconds=backoff_initial_seconds,
            backoff_max_seconds=backoff_max_seconds,
            quiz=self.quiz,
        )
        self._artwork = _ArtworkPipeline(
            enrichers=self.enrichers,
            cache=self.cache,
            rotation_interval_seconds=self.rotation_interval_seconds,
            call_output=self._call_output,
            safe_call=self._safe_call,
            poster_store=poster_store,
            overrides=overrides,
            text_enrichers=text_enrichers,
            enrichment_deadline_seconds=enrichment_deadline_seconds,
            enrichment_budget_seconds=enrichment_budget_seconds,
        )
        self._idle = _IdleBatchManager(
            outputs=self.outputs,
            cache=self.cache,
            rotation_interval_seconds=self.rotation_interval_seconds,
            call_output=self._call_output,
            build_rotation_states=self._artwork.build_rotation_states,
            idle_source=idle_source,
        )
        self._router = _RoutingEngine(
            outputs=self.outputs,
            cache=self.cache,
            artwork=self._artwork,
            idle=self._idle,
            call_output=self._call_output,
            rotation_interval_seconds=self.rotation_interval_seconds,
            nothing_playing_grace_seconds=self.nothing_playing_grace_seconds,
        )
        self._alerts = AlertManager(alert_config or AlertConfig())
        self._last_alert_check: Optional[float] = None
        # Note: reassignable after construction (see tests) - _tick reads
        # it fresh each call rather than handing it to _artwork once.
        self._history = history

    @property
    def _groups(self) -> List[_RouteGroup]:
        return self._router.groups

    def get_hitster_safe(self) -> bool:
        return self._hitster.enabled()

    def set_hitster_safe(self, enabled: bool) -> None:
        if not enabled and self.quiz.running():
            # Any screen would give the song away. End the quiz first.
            logger.warning("Hitster-safe mode stays enabled while a quiz is running")
            return
        logger.info("Hitster-safe mode %s", "enabled" if enabled else "disabled")
        self._hitster.set(enabled)

    def share_hitster_safe(self, previous: Orchestrator) -> None:
        """Take over the mode from the orchestrator this one replaces. Call
        before start(). Toggles sent to either one then apply to both."""
        self._hitster = previous._hitster
        # Not the quiz's round: it starts over hidden, or ends with its source.
        self.quiz = self._poller.quiz = previous.quiz
        watched = self.quiz.watched()
        if watched is not None:
            if watched[1] in self.source_names():
                self.quiz.start(watched[1])
            else:
                self.quiz.stop()

    def source_names(self) -> List[str]:
        names = [getattr(s, "name", type(s).__name__) for s in self.sources]
        return list(dict.fromkeys(names))

    def start_quiz(self, source: object) -> None:
        """Hide music everywhere, then start listening to `source`."""
        if not isinstance(source, str) or source not in self.source_names():
            raise ValueError("That source isn't running")
        self.set_hitster_safe(True)
        self.quiz.start(source)
        self._poll_now.set()
        self._wake.set()

    def get_display_mode(self) -> Tuple[ModeState, List[dict]]:
        """The display mode in use, and the screens that can take part."""
        return self._modes.state(), self._modes.screens()

    def set_display_mode(self, version: int, mode: str, members: List[ScreenKey]) -> None:
        """See DisplayModes.change(). Safe to call from any thread."""
        self._modes.change(version, mode, members)

    def share_display_mode(self, previous: Orchestrator) -> None:
        """Keep the mode through a reload. Call before start()."""
        self._modes = self._modes.carry_over(previous._modes)

    def _on_mode_changed(self) -> None:
        self._mode_changed.set()
        self._wake.set()

    def _on_hitster_changed(self, enabled: bool) -> None:
        """Runs on the caller's thread. The outputs' own workers clear music,
        so a slow source can't delay it. Only the poll thread touches the
        route groups (see _tick)."""
        self._hitster_changed.set()
        if enabled:
            for worker in list(self._workers.values()):
                worker.hide_music()
        self._wake.set()

    def request_artwork_refresh(self) -> None:
        """Ask the orchestrator to re-enrich and re-push artwork for
        whatever is currently playing right away, without waiting for a
        poll or a track change - e.g. for a "refresh artwork" button
        (see the mqtt output's Home Assistant discovery). Safe to call
        from any thread; the actual work happens on the orchestrator's
        own thread (see _handle_commands()).
        """
        self._refresh_artwork_requested.set()
        self._wake.set()

    def request_rotation_now(self) -> None:
        """Ask the orchestrator to immediately advance every output's
        image rotation right away, without waiting for a poll or for
        rotation_interval_seconds to elapse - e.g. for a "next image"
        button (see the mqtt output's Home Assistant discovery). Safe to
        call from any thread; the actual work happens on the
        orchestrator's own thread (see _handle_commands()). A no-op for any
        group with nothing currently playing - there's nothing to advance to.
        """
        self._rotate_now_requested.set()
        self._wake.set()

    def start(self, *, manage_sources: bool = True) -> None:
        try:
            if manage_sources:
                for source in self.sources:
                    if hasattr(source, "start"):
                        self._owned_sources.append(source)
                        source.start()
            self._start_workers()
        except Exception:
            self.stop()
            self.join()
            raise

    def _start_workers(self) -> None:
        self._jobs = EnrichmentJobs(self._artwork, self._wake)
        self._artwork.background = self._jobs.submit
        for i in range(len(self.outputs)):
            self._workers[i] = OutputWorker(
                i, self._delivered, self._wake, self._hitster, self.outputs[i].on_idle
            )
        self._artwork.is_current = self._idle.is_current = lambda i: self._workers[i].current()
        self._hitster.listen(self._on_hitster_changed)
        self._modes.listen(self._on_mode_changed)
        self._mode_changed.set()
        if self._hitster.enabled():
            # A reload may have stopped the old workers before they cleared.
            for worker in self._workers.values():
                worker.hide_music()
        self._thread.start()
        self._watchdog_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        for worker in self._workers.values():
            worker.stop()

    def join(self) -> None:
        # start() may have failed partway through allocating threads.
        for thread in (self._thread, self._watchdog_thread):
            if thread.ident is not None:
                thread.join()
        if self._jobs is not None:
            self._jobs.close()
        for worker in self._workers.values():
            worker.thread.join()
        while self._owned_sources:
            self._owned_sources.pop().stop()

    def _run(self) -> None:
        next_poll = 0.0
        self._health.record_loop_start(time.monotonic())
        while not self._stop_event.is_set():
            self._wake.clear()
            polling = False
            try:
                # A completion wakes the owner without polling the sources
                # again or resetting the poll interval.
                self._collect_deliveries()
                if (
                    self._hitster_changed.is_set()
                    or self._poll_now.is_set()
                    or time.monotonic() >= next_poll
                ):
                    self._poll_now.clear()
                    polling = True
                    self._tick()
                    self._flush()
                    self._health.record_tick(time.monotonic())
                    polling = False
                    next_poll = time.monotonic() + self._next_wait_seconds()
                elif self._handle_commands():
                    # Acts on what already plays: no extra poll, and the next
                    # one keeps its time.
                    self._router.rotate_due()
                    self._flush()
                self._publish_ready()
                if self._retries:
                    next_poll = min(next_poll, min(r.next_attempt for r in self._retries.values()))
            except Exception:
                # Do not let a partial batch from this poll leak into the next.
                for worker in self._workers.values():
                    worker.staged.clear()
                    worker.schedule = None
                self._router.frames.clear()
                logger.exception("Unexpected error in orchestrator loop")
                if polling:
                    self._health.record_failed_tick(time.monotonic())
                if polling or next_poll <= time.monotonic():
                    next_poll = time.monotonic() + self.poll_interval_seconds
            if not self._stop_event.is_set():
                self._wake.wait(max(0, next_poll - time.monotonic()))

    def _flush(self) -> None:
        for index, worker in self._workers.items():
            if worker.staged:
                self._health.record_output_started(index)
            worker.flush()

    def _collect_deliveries(self) -> None:
        while not self._delivered.empty():
            result = self._delivered.get()
            if self._workers[result.index].revision == result.revision:
                self._record_delivery(result.index, result.error, result.outcome)

    def _publish_ready(self) -> None:
        if self._jobs is None or self._stop_event.is_set():
            return
        active = [g.current for g in self._groups if g.current is not None]
        for source, result in self._jobs.collect(active):
            if source.media_type == "music" and self.get_hitster_safe():
                continue
            self._router.publish(source, result)
            if self._history is not None:
                self._history.update_metadata(result)
        self._flush()

    def _next_wait_seconds(self) -> float:
        """Wake for the next poll, end of stop grace, or device retry."""
        grace_left = self._router.seconds_until_grace_ends()
        wait = self.poll_interval_seconds
        if grace_left is not None:
            wait = min(wait, grace_left)
        if self._retries:
            due = min(state.next_attempt for state in self._retries.values())
            wait = min(wait, max(0.0, due - time.monotonic()))
        return wait

    def _supervise(self) -> None:
        """Runs on its own daemon thread for the orchestrator's whole
        lifetime, independent of _run() - see _WATCHDOG_CHECK_INTERVAL_SECONDS
        and _watchdog_stale_seconds. This is the "thread supervisor" from
        M7 in docs/architecture-usability-review-2026-07.md: nothing inside
        _run()/_tick() can notice its own thread being stuck or dead, so
        only a genuinely separate thread can.
        """
        check_interval = min(_WATCHDOG_CHECK_INTERVAL_SECONDS, self._watchdog_stale_seconds)
        while not self._stop_event.wait(check_interval):
            self._check_watchdog()

    def _check_watchdog(self) -> None:
        now = time.monotonic()
        # Before the first successful tick, count from when the loop started:
        # the very first poll can hang too.
        last_good = self._health.last_successful_tick_at
        if last_good is None:
            last_good = self._health.loop_started_at
        if last_good is None:
            return  # not started yet
        stale_for = now - last_good
        is_stale = stale_for >= self._watchdog_stale_seconds
        if is_stale:
            logger.critical(
                "Orchestrator poll loop hasn't completed a successful tick in %.0fs (expected "
                "every %.0fs, %d failed since) - it may be stuck or dead",
                stale_for,
                self.poll_interval_seconds,
                self._health.consecutive_tick_failures,
            )
        self._alerts.check_watchdog(last_good if is_stale else None, now)

    def _tick(self) -> None:
        self._maybe_purge_cache()
        self._maybe_check_alerts()

        if self._hitster_changed.is_set():
            self._hitster_changed.clear()
            self._router.forget_music()

        self._handle_commands()

        # Time-based device housekeeping (power/brightness schedules) runs
        # for every output every tick, filtered or not - via _safe_call
        # rather than _call_output, so a no-op here never clears (or a
        # schedule hiccup never sets) an output's update() health state.
        # getattr: tolerate duck-typed outputs (tests) that don't inherit
        # Output, same as the `config`/`last_poll_failed` accesses do.
        for index, output in enumerate(self.outputs):
            # Pixoo's schedule hook also redraws the previously rendered
            # frame. During an outage it must not bypass the retry deadline.
            tick = getattr(output, "on_schedule_tick", None)
            if index in self._retries:
                tick = getattr(output, "on_backoff_tick", tick)
            if tick is not None:
                if index in self._workers:
                    self._workers[index].schedule = tick
                else:
                    self._safe_call(tick)

        results = self._poll_sources()
        if self.get_hitster_safe():
            # The mode may have been switched on while a slow source was read.
            for group in self._groups:
                if any(r.media_type == "music" and group.signature.accepts(r) for r in results):
                    group.rejection = group.rejection or HIDDEN_MUSIC
            results = [r for r in results if r.media_type != "music"]
        if self._jobs is not None:
            results = copy.deepcopy(results)
        # Stripped here, once per poll result, rather than per group - so
        # groups sharing an item never double-process it.
        for item in results:
            item.capture_source()
            if item.media_type == "music":
                item.title = _strip_parenthetical(item.title)

        self._router.tick(results, self._history)
        self._retry_due_outputs()

    def _handle_commands(self) -> bool:
        """Act on "refresh artwork" and "next image", once per request however
        often it was repeated meanwhile. "Next image" only marks the rotations
        as due; the caller runs them. Returns whether there was anything."""
        mode = self._mode_changed.is_set()
        if mode:
            self._mode_changed.clear()
            state = self._modes.state()
            self._router.apply_mode(state.mode, self._modes.indices(state))
        refresh = self._refresh_artwork_requested.is_set()
        if refresh:
            self._refresh_artwork_requested.clear()
            self._refresh_artwork()
        rotate = self._rotate_now_requested.is_set()
        if rotate:
            self._rotate_now_requested.clear()
            self._force_rotation()
        return refresh or rotate or mode

    def _retry_due_outputs(self) -> None:
        """Resolve the latest state *after* polling and rotation. In particular,
        never replay B when the source has already advanced to C, or retain
        a temporary idle path that was deleted after the first attempt.
        """
        if not self._retries:
            return
        for group in self._groups:
            for index in group.output_indices:
                pending = self._retries.get(index)
                if pending is None or time.monotonic() < pending.next_attempt:
                    continue
                output = self.outputs[index]
                if index in group.filtered_outputs:
                    if getattr(getattr(output, "config", None), "idle_when_filtered", False):
                        self._call_output(index, output.on_idle)
                    else:
                        del self._retries[index]
                    continue
                current = group.current
                if (
                    current is not None
                    and current.media_type == "music"
                    and self.get_hitster_safe()
                ):
                    self._call_output(index, output.on_idle)
                elif current is not None and not output.receives_playing_images:
                    self._call_output(index, output.on_new_item, copy.copy(current), self.cache)
                elif self._router.show_current(group, index):
                    pass
                elif output.handles_images and index in self._idle.rotation_state:
                    self._idle.show_image_for_output(index, output)
                else:
                    self._call_output(index, output.on_idle)

    def _refresh_artwork(self) -> None:
        """Re-enrich and re-push each group's current item, if any - see
        request_artwork_refresh(). Deliberately doesn't call
        output.on_new_item() (the item itself hasn't changed, just its
        artwork), matching how _maybe_rotate's periodic re-push works.
        """
        refreshed: set[tuple] = set()
        for group in self._groups:
            if group.current is None:
                continue
            if self._jobs is not None:
                if group.current.identity not in refreshed:
                    self._jobs.submit(group.current, force=True)
                    refreshed.add(group.current.identity)
                continue
            self._artwork.enrich_item(group.current)
            if not group.current.images:
                continue
            group.rotation_state = self._artwork.build_rotation_states(
                len(group.current.images), group.output_indices
            )
            for index in group.output_indices:
                if index not in group.filtered_outputs:
                    self._router.show_current(group, index)

    def _force_rotation(self) -> None:
        """Reset every group's rotation clock so _router.tick()'s normal
        periodic-rotation check (_maybe_rotate: now - last_rotation vs.
        rotation_interval_seconds) treats every output as due right now,
        later in this same tick - see request_rotation_now(). Groups with
        nothing currently playing simply have no effect (_maybe_rotate
        returns immediately for those).
        """
        for group in self._groups:
            for state in group.rotation_state.values():
                # -inf, not 0.0: last_rotation is compared against
                # time.monotonic(), which counts from an arbitrary epoch
                # (often boot time) rather than the Unix epoch - on a
                # freshly booted machine it can be smaller than
                # rotation_interval_seconds, making `now - 0.0` read as
                # "not due yet" and silently swallowing the forced
                # rotation.
                state.last_rotation = float("-inf")

    def _maybe_purge_cache(self) -> None:
        now = time.monotonic()
        if (
            self._last_cache_purge is not None
            and now - self._last_cache_purge < _CACHE_PURGE_INTERVAL_SECONDS
        ):
            return

        self._last_cache_purge = now
        self._safe_call(self.cache.purge_expired)

    def _maybe_check_alerts(self) -> None:
        now = time.monotonic()
        if (
            self._last_alert_check is not None
            and now - self._last_alert_check < _ALERT_CHECK_INTERVAL_SECONDS
        ):
            return

        self._last_alert_check = now
        labels = {i: type(output).__name__ for i, output in enumerate(self.outputs)}
        self._alerts.check(
            labels,
            self._health.output_error_since,
            now,
            self._health.source_error_since,
        )

    def _poll_sources(self) -> List[NowPlaying]:
        """The route groups' view of this tick's active sources - a thin
        wrapper kept for tests that predate the polling extraction; see
        _SourcePoller.poll() for the actual logic."""
        return self._poller.poll(self.sources, self._groups)

    def _call_output(self, index: int, func, *args) -> None:
        """Only actual deliveries can clear failures. Repeated idle calls
        and rotation ticks share the same per-device retry deadline."""
        if getattr(func, "__func__", None) is Output.on_new_item:
            return
        pending = self._retries.get(index)
        if pending is not None and time.monotonic() < pending.next_attempt:
            return
        output = self.outputs[index]
        items = [a for a in args if isinstance(a, NowPlaying)]
        shows_idle = func == output.on_idle or any(a.source == "idle" for a in items)
        outcome = IDLE if shows_idle else DELIVERED
        self._router.frames.pop(index, None)
        if items and func == getattr(output, "show_item", None):
            self._router.frames[index] = output.frame_key(items[0])
        if isinstance(getattr(output, "mode_role", None), str):
            role = None if shows_idle or not items else self._router.role(index, items[0])
            run = partial(self._in_role, output, role, func, *args)
        else:
            run = partial(func, *args)
        if index in self._workers:
            self._retries.pop(index, None)
            self._workers[index].staged.append(
                Action(
                    run,
                    music=any(a.media_type == "music" for a in items),
                    # Metadata alone leaves the old picture on an image output.
                    replaces=func != output.on_new_item or not output.handles_images,
                    outcome=outcome,
                )
            )
            return
        try:
            result = run()
        except Exception as exc:
            logger.exception("Output error in %s", func)
            self._record_delivery(index, str(exc))
        else:
            self._record_delivery(index, None, delivery_outcome(outcome, result))

    @staticmethod
    def _in_role(output: Output, role: Optional[str], func, *args):
        """Set together with the call it is for, on the output's own thread,
        so a role never applies to another item."""
        output.role = role
        return func(*args)

    def _record_delivery(
        self, index: int, error: Optional[str], outcome: Optional[str] = None
    ) -> None:
        if error is None:
            self._retries.pop(index, None)
            self._retry_delay.pop(index, None)
            self._health.record_output_success(index, outcome, time.monotonic())
            return
        now = time.monotonic()
        self._router.frames.pop(index, None)
        self._health.record_output_error(index, error, now)
        if getattr(self.outputs[index], "retry_delivery", False) is True:
            previous = self._retry_delay.get(index, 0)
            delay = next((d for d in _OUTPUT_DELAYS if d > previous), _OUTPUT_DELAYS[-1])
            self._retry_delay[index] = delay
            self._retries[index] = _BackoffState(delay, now + delay)

    @staticmethod
    def _safe_call(func, *args) -> None:
        try:
            func(*args)
        except Exception:
            logger.exception("Output error in %s", func)

    def get_health(self) -> dict:
        """Return runtime health data for the /health endpoint."""
        now = time.monotonic()
        # The highest-priority bound item, for the payload's original
        # single now_playing field - with no filters configured (one
        # group) this is exactly the pre-routing global winner.
        hidden = self.get_hitster_safe()
        # Read each group once: the poll thread may change it meanwhile.
        current = [
            None
            if hidden and g.current is not None and g.current.media_type == "music"
            else g.current
            for g in self._groups
        ]
        np = next((item for item in current if item is not None), None)
        data = self._health.as_dict(now)
        data["poll_interval_seconds"] = self.poll_interval_seconds
        data["rotation_interval_seconds"] = self.rotation_interval_seconds
        data["now_playing"] = (
            {
                "source": np.source,
                "media_type": np.media_type,
                "title": np.title,
                "subtitle": np.subtitle,
                "images": [a.label or a.url for a in np.images],
            }
            if np
            else None
        )
        # What each output is currently bound to (per-output source
        # routing) - None while its group is idle or the output itself is
        # filtered (active_hours / idle_when_filtered).
        data["output_now_playing"] = {
            index: (
                None
                if item is None or index in group.filtered_outputs
                else {
                    "source": item.source,
                    "title": item.title,
                    "subtitle": item.subtitle,
                }
            )
            for group, item in zip(self._groups, current)
            for index in group.output_indices
        }
        data["output_diagnostics"] = {
            index: self._diagnose_output(index, group, item, hidden, now)
            for group, item in zip(self._groups, current)
            for index in group.output_indices
        }
        data["idle_wallpapers_loaded"] = len(self._idle.images)
        data["hitster_safe"] = hidden
        return data

    def picture_state(self, index: int) -> Tuple[str, Optional[ShownPicture]]:
        """Whether the config UI may show the picture that output `index`
        (a Pixoo) was given last, and that picture if so."""
        hidden = self.get_hitster_safe()
        group = next(g for g in self._groups if index in g.output_indices)
        item = group.current
        if item is None or index in group.filtered_outputs:
            return (HIDDEN if hidden and group.rejection == HIDDEN_MUSIC else UNAVAILABLE), None
        if hidden and item.media_type == "music":
            return HIDDEN, None
        if self._router.role(index, item) in DRAWN:
            return UNAVAILABLE, None
        picture, _ = self.outputs[index].shown.get()  # type: ignore[attr-defined]
        if picture is not None and picture.identity == item.identity:
            return READY, picture
        return (WAITING if item.images else UNAVAILABLE), None

    def _diagnose_output(
        self, index: int, group: _RouteGroup, item: Optional[NowPlaying], hidden: bool, now: float
    ) -> dict:
        """`item` is None for a hidden song, so nothing here can name it."""
        output = self.outputs[index]
        rejection = group.rejection
        if hidden and item is None and group.current is not None:
            rejection = HIDDEN_MUSIC  # switched on since the latest poll
        elif rejection == HIDDEN_MUSIC and not hidden:
            rejection = None
        reason = selection_reason(output, item, rejection)
        retry = self._retries.get(index)
        jobs = self._jobs.jobs if self._jobs is not None else {}
        shows_pictures = bool(
            getattr(output, "handles_images", True)
            and getattr(output, "receives_playing_images", True)
            and self._router.role(index, item) not in WITHOUT_PICTURE
        )
        return {
            "selection_reason": reason,
            "delivery_state": delivery_state(
                reason,
                failed=index in self._health.output_errors,
                retry_scheduled=retry is not None,
                pending=index in self._health.output_pending,
                lacks_picture=shows_pictures and item is not None and not item.images,
                enriching=item is not None and item.identity in jobs,
                outcome=self._health.output_outcome.get(index),
            ),
            "retry_in_seconds": (
                None if retry is None else round(max(retry.next_attempt - now, 0), 1)
            ),
            "last_success_ago_seconds": self._health.last_success_ago(index, now),
        }
