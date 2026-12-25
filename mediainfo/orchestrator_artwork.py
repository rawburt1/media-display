"""Artwork/enrichment pipeline: turns a routed source result into an
enriched item ready to push to outputs, and resolves + pushes the
cache-backed image each output should currently show.

Split out of orchestrator.py. `history` is taken as an argument to
prepare_item() rather than captured at construction, because
Orchestrator._history can be reassigned after construction (see tests)
and the very next call must see the change immediately.
"""

from __future__ import annotations

import concurrent.futures
import copy
import logging
import random
import time
import threading
from typing import Any, Callable, Dict, List, Optional

from mediainfo.stores.artwork_overrides import ArtworkOverrideStore
from mediainfo.cache import CacheTier, ImageCache
from mediainfo.diagnostics import NO_ARTWORK
from mediainfo.display_modes import WITHOUT_PICTURE
from mediainfo.enrichers.base import ArtworkEnricher
from mediainfo.enrichers.text_base import TextEnricher
from mediainfo.stores.history import PlaybackHistory
from mediainfo.models import NowPlaying
from mediainfo.orchestrator_state import _RotationState, _RouteGroup
from mediainfo.outputs.base import Output
from mediainfo.stores.poster_store import PosterStore
from mediainfo.stores.musiclibrary import MusicLibrary

logger = logging.getLogger(__name__)

# Separate pools prevent a slow lookup from occupying every image worker.
# Process-wide limits also apply while a configuration reload retires old jobs.
_LOOKUPS = concurrent.futures.ThreadPoolExecutor(4, thread_name_prefix="lookup")
_IMAGES = concurrent.futures.ThreadPoolExecutor(4, thread_name_prefix="artwork")
_DEFAULT_ENRICHMENT_DEADLINE_SECONDS = 30.0
_ARTWORK_PREFETCH_DEADLINE_SECONDS = 20.0


def _enricher_deadline(enricher: Any, default: float) -> float:
    """An enricher's own `config.timeout_seconds`, if it has one, takes
    priority over the shared default - e.g. ai_artwork/ollama_text already
    expose a deliberately generous timeout for slow-but-bounded local
    inference, subject to the remaining per-recording budget.
    """
    configured = getattr(getattr(enricher, "config", None), "timeout_seconds", None)
    if isinstance(configured, (int, float)) and not isinstance(configured, bool):
        return float(configured)
    return default


class _ArtworkPipeline:
    def __init__(
        self,
        enrichers: List[ArtworkEnricher],
        cache: ImageCache,
        rotation_interval_seconds: float,
        call_output: Callable[..., None],
        safe_call: Callable[..., None],
        poster_store: Optional[PosterStore] = None,
        overrides: Optional[ArtworkOverrideStore] = None,
        text_enrichers: Optional[List[TextEnricher]] = None,
        enrichment_deadline_seconds: float = _DEFAULT_ENRICHMENT_DEADLINE_SECONDS,
        artwork_prefetch_deadline_seconds: float = _ARTWORK_PREFETCH_DEADLINE_SECONDS,
        enrichment_budget_seconds: float = 45,
    ):
        self.is_current: Callable[[int], bool] = lambda _: True
        self.enrichment_budget_seconds = enrichment_budget_seconds
        self.background: Optional[Callable[[NowPlaying], None]] = None
        self.enrichers = enrichers
        self.text_enrichers = text_enrichers or []
        self.cache = cache
        self.rotation_interval_seconds = rotation_interval_seconds
        self._call_output = call_output
        self._safe_call = safe_call
        self._poster_store = poster_store
        self._overrides = overrides
        self.enrichment_deadline_seconds = enrichment_deadline_seconds
        self.artwork_prefetch_deadline_seconds = artwork_prefetch_deadline_seconds

    def prepare_item(
        self,
        groups: List[_RouteGroup],
        group: _RouteGroup,
        item: Optional[NowPlaying],
        prepared: Dict[tuple, NowPlaying],
        history: Optional[PlaybackHistory],
        identity_displays: Optional[Dict[tuple, List[str]]] = None,
    ) -> Optional[NowPlaying]:
        """Return the item the caller should route to `group`, enriching a
        genuinely new item exactly once per tick even when several groups
        pick it.

        Compare source images before enrichment. A new cover for a known
        recording should rebuild its pool once, without another history row.
        """
        if item is None:
            return None
        if item.identity in prepared:
            return prepared[item.identity]
        if (
            group.current is not None
            and group.current.identity == item.identity
            and not item.has_new_artwork(group.current)
        ):
            return item
        donor = next(
            (
                g.current
                for g in groups
                if g.current is not None and g.current.identity == item.identity
            ),
            None,
        )
        if donor is not None and item.has_new_artwork(donor):
            self._prepare(item)
            prepared[item.identity] = item
            return item
        if donor is not None:
            # Keep the donor's enrichment; carry over the fresh poll's
            # playback position (the donor group's own SAME_ITEM refresh
            # would do this anyway, but group order isn't guaranteed).
            donor.position_seconds = item.position_seconds
            donor.duration_seconds = item.duration_seconds
            prepared[item.identity] = donor
            return donor
        self._prepare(item)
        # Record promptly even if a quick skip cancels all remaining lookups.
        if history is not None:
            history.record(item, (identity_displays or {}).get(item.identity, []))
        prepared[item.identity] = item
        return item

    def _prepare(self, item: NowPlaying) -> None:
        if self.background is None:
            self.enrich_item(item)
        else:
            self.background(item)

    def enrich_item(
        self,
        now_playing: NowPlaying,
        cancel: Optional[threading.Event] = None,
        *,
        deadline: Optional[float] = None,
    ) -> None:
        """Only commit completed lookups, in configured order, to this private item."""
        cancel = cancel or threading.Event()
        if deadline is None:
            deadline = time.monotonic() + self.enrichment_budget_seconds
        for stage in (self.enrichers, self.text_enrichers):
            for enricher in stage:
                if cancel.is_set() or time.monotonic() >= deadline:
                    break
                self._run_enricher_with_deadline(enricher, now_playing, deadline, cancel)
            if cancel.is_set():
                return
            if stage is self.enrichers:
                self.apply_poster_store(now_playing)
                self.apply_artwork_override(now_playing)
        self.prefetch_images(now_playing, deadline, cancel)

    def _run_enricher_with_deadline(
        self, enricher: Any, item: NowPlaying, deadline: float, cancel: threading.Event
    ) -> None:
        # A timed-out Python call may still be running. Never let it retain a
        # reference to the next enricher's input or to a published snapshot.
        candidate = copy.deepcopy(item)
        end = min(
            deadline,
            time.monotonic() + _enricher_deadline(enricher, self.enrichment_deadline_seconds),
        )
        future = _LOOKUPS.submit(enricher.enrich, candidate)
        library = getattr(enricher, "library", None)
        if isinstance(library, MusicLibrary):
            library.track_lookup(future)
        while not cancel.is_set() and (left := end - time.monotonic()) > 0:
            done, _ = concurrent.futures.wait([future], timeout=min(left, 0.1))
            if done:
                try:
                    future.result()
                except Exception:
                    logger.exception("Enrichment failed in %s", type(enricher).__name__)
                else:
                    if not cancel.is_set() and time.monotonic() <= end:
                        vars(item).update(copy.deepcopy(vars(candidate)))
                return
        future.cancel()
        if not cancel.is_set():
            logger.warning("%s exceeded enrichment deadline", type(enricher).__name__)

    def prefetch_images(
        self,
        now_playing: NowPlaying,
        deadline: Optional[float] = None,
        cancel: Optional[threading.Event] = None,
    ) -> None:
        """Keep at most four pending downloads per job. Collapse duplicate URLs."""
        end = time.monotonic() + self.artwork_prefetch_deadline_seconds
        if deadline is not None:
            end = min(end, deadline)
        tier: CacheTier = "music" if now_playing.media_type == "music" else "default"
        images = iter({image.url: image for image in now_playing.images}.values())
        pending: set[concurrent.futures.Future] = set()
        try:
            while time.monotonic() < end and not (cancel and cancel.is_set()):
                while len(pending) < 4:
                    image = next(images, None)
                    if image is None:
                        break
                    pending.add(_IMAGES.submit(self.cache.get_path, image, tier=tier))
                if not pending:
                    return
                done, pending = concurrent.futures.wait(
                    pending,
                    timeout=min(0.1, max(0, end - time.monotonic())),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for future in done:
                    self._safe_call(future.result)
        finally:
            for future in pending:
                future.cancel()

    def apply_poster_store(self, now_playing: NowPlaying) -> None:
        """If a static poster is configured for this title (and optionally
        source), replace enriched artwork with it. Artwork overrides (see
        apply_artwork_override) run after this and therefore win.
        """
        if self._poster_store is None:
            return
        try:
            poster = self._poster_store.get(now_playing)
        except Exception:
            logger.exception("Error checking poster store for %s", now_playing.title)
            return
        if poster is not None:
            logger.debug("Using stored poster for %s", now_playing.title)
            now_playing.images = [poster]

    def apply_artwork_override(self, now_playing: NowPlaying) -> None:
        """If a manual override is pinned for this title/subtitle (see
        artwork_overrides.py), replace whatever enrichment found with just
        that one image - a deliberate user choice overrides automatic
        enrichment entirely, rather than just joining the rotation pool.
        """
        if self._overrides is None:
            return
        try:
            override = self._overrides.get(now_playing.title, now_playing.subtitle)
        except Exception:
            logger.exception("Error checking artwork overrides for %s", now_playing.title)
            return
        if override is not None:
            now_playing.images = [override]

    def build_rotation_states(
        self, num_images: int, output_indices: List[int]
    ) -> Dict[int, _RotationState]:
        """Build one _RotationState per output in `output_indices`, sharing
        a single shuffled order but starting each output at a different
        position in it - so outputs never start on the same picture (as
        long as there are at least as many images as outputs) instead of
        leaving that to chance via independent per-output shuffles, which
        can (and visibly does, with a modest-sized image pool)
        coincidentally collide.

        Each output's rotation clock is also given its own random phase
        within the interval, so they don't all advance to their next image
        at the same instant either - otherwise every output would become
        "due" to rotate on the exact same tick forever after.
        """
        order = list(range(num_images))
        random.shuffle(order)
        now = time.monotonic()
        states = {}
        for offset, index in enumerate(output_indices):
            jitter = random.uniform(0, self.rotation_interval_seconds)
            states[index] = _RotationState(
                order=order, position=offset % num_images, last_rotation=now - jitter
            )
        return states

    def show_image_for_output(self, group: _RouteGroup, index: int, output: Output) -> None:
        """Resolve and push the output's current rotation pick - falling
        through the rest of the pool (in rotation order) if that pick fails
        to fetch (e.g. rejected by the cache's minimum-size filter, or a
        download error), rather than leaving the output showing nothing
        until its next scheduled rotation, up to rotation_interval_seconds
        later.
        """
        assert group.current is not None  # only called while something is playing
        if getattr(output, "receives_playing_images", True) is False:
            return
        state = group.rotation_state[index]
        # Capture the rotation and item before handing image I/O to the device.
        item = copy.copy(group.current)
        self._call_output(index, self._deliver, index, output, item, state.order, state.position)

    def _deliver(
        self, index: int, output: Output, item: NowPlaying, order: list[int], position: int
    ) -> Optional[str]:
        """Returns NO_ARTWORK if there was nothing to show, else None."""
        images = item.images
        tier: CacheTier = "music" if item.media_type == "music" else "default"
        for attempt in range(len(order)):
            if not self.is_current(index):
                return None
            artwork = images[order[(position + attempt) % len(order)]]
            if (
                output.music_album_art_only
                and item.media_type == "music"
                and artwork.is_artist_photo
            ):
                continue
            if not output.show_wordclouds and artwork.is_wordcloud:
                continue
            try:
                path = self.cache.get_path(artwork, tier=tier)
                if path is None:
                    continue
                path = self.cache.get_transformed_path(path, output.transform_pipeline)
            except Exception:
                logger.exception("Failed to fetch artwork %s", artwork.url)
                continue
            if self.is_current(index):
                output.update(item, artwork, path)
            return None
        if getattr(output, "role", None) in WITHOUT_PICTURE:
            return None  # It shows the item's text all the same.
        logger.warning(
            "No fetchable artwork for %s (%d candidate(s) all failed) - clearing output to idle",
            item.title,
            len(images),
        )
        if self.is_current(index):
            output.on_idle()
        return NO_ARTWORK
