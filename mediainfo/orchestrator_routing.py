"""Per-tick routing: advances each route group given what was polled this
tick, applies per-output content filters, drives image rotation, and hands
outputs that ended the tick unbound (or artwork-less) off to idle-wallpaper
handling.

Split out of orchestrator.py - owns the route groups themselves (built
once, for the life of the process, same as before) plus all group-state
transitions. `history` is taken as an argument to tick() rather than
captured at construction, for the same reason _ArtworkPipeline.prepare_item
takes it as an argument: Orchestrator._history can be reassigned after
construction (see tests) and the very next tick must see the change.
"""

from __future__ import annotations

import copy
import logging
import time
from typing import Callable, Dict, Hashable, List, Optional

from mediainfo.cache import CacheTier, ImageCache
from mediainfo.display_modes import DRAWN, NORMAL, WITHOUT_PICTURE, role_for
from mediainfo.stores.history import PlaybackHistory
from mediainfo.models import NowPlaying
from mediainfo.orchestrator_artwork import _ArtworkPipeline
from mediainfo.orchestrator_idle import _IdleBatchManager
from mediainfo.orchestrator_state import (
    _RouteGroup,
    _Transition,
    build_groups,
    classify,
    route_item,
)
from mediainfo.output_filter import passes_filter
from mediainfo.outputs.base import Output

logger = logging.getLogger(__name__)


class _RoutingEngine:
    def __init__(
        self,
        outputs: List[Output],
        cache: ImageCache,
        artwork: _ArtworkPipeline,
        idle: _IdleBatchManager,
        call_output: Callable[..., None],
        rotation_interval_seconds: float,
        nothing_playing_grace_seconds: float,
    ):
        self.outputs = outputs
        self.cache = cache
        self._artwork = artwork
        self._idle = idle
        self._call_output = call_output
        self.rotation_interval_seconds = rotation_interval_seconds
        self.nothing_playing_grace_seconds = nothing_playing_grace_seconds
        # Route groups (see _RouteGroup): every output lives in exactly one
        # group; a group's outputs share the item they show.
        self.groups: List[_RouteGroup] = build_groups(outputs)
        # Display mode (see display_modes.py) and the outputs it is for.
        self._mode = NORMAL
        self._mode_indices: frozenset = frozenset()
        # Frame last given to an output through show_item(), by index.
        # The orchestrator keeps it up to date - see its _call_output().
        self.frames: Dict[int, Hashable] = {}

    def role(self, index: int, item: Optional[NowPlaying]) -> Optional[str]:
        """How output `index` shows `item` in the current display mode; None
        for as usual."""
        if item is None or index not in self._mode_indices:
            return None
        return role_for(
            getattr(self.outputs[index], "mode_role", None), self._mode, item.media_type
        )

    def apply_mode(self, mode: str, indices: frozenset) -> None:
        """Switch display mode and redraw what now looks different, from what
        is already playing."""
        before = [
            (group, index, self.role(index, group.current))
            for group in self.groups
            for index in group.output_indices
            if group.current is not None and index not in group.filtered_outputs
        ]
        self._mode, self._mode_indices = mode, indices
        changed = [
            (group, index)
            for group, index, role in before
            if self.role(index, group.current) != role
        ]
        for group, index in changed:
            output = self.outputs[index]
            self._call_output(index, output.on_new_item, copy.copy(group.current), self.cache)
            self._show(group, index, force=True)
        if changed:
            # One without a picture may need, or no longer need, a wallpaper.
            self._idle.forget_pushed([index for _, index in changed])
            self._show_idle()

    def _show(self, group: _RouteGroup, index: int, *, force: bool = False) -> None:
        """Give an output the group's item, as artwork or drawn from the item
        itself. The latter only if it looks different now, or with `force`."""
        assert group.current is not None
        output = self.outputs[index]
        if self.role(index, group.current) in DRAWN:
            if force or self.frames.get(index) != output.frame_key(group.current):
                self._call_output(index, output.show_item, copy.copy(group.current))
        elif group.current.images:
            self._artwork.show_image_for_output(group, index, output)

    def show_current(self, group: _RouteGroup, index: int) -> bool:
        """Send the group's item again. False if this output can't show it."""
        if group.current is None:
            return False
        if self.role(index, group.current) not in DRAWN and not group.current.images:
            return False
        self._show(group, index, force=True)
        return True

    def _update_drawn(self, group: _RouteGroup) -> None:
        """Playback moved on, or the item's genres became known."""
        for index in group.output_indices:
            if index not in group.filtered_outputs and self.role(index, group.current) in DRAWN:
                self._show(group, index)

    def tick(self, results: List[NowPlaying], history: Optional[PlaybackHistory]) -> None:
        # Route: each group gets the highest-priority result it accepts.
        # Computed as its own pass (rather than inline in the loop below,
        # as before) so identity_displays can see every group routed to a
        # given identity this tick, not just whichever group happens to be
        # first to enrich (and therefore log) it - see
        # _ArtworkPipeline.prepare_item.
        routed_by_group = [route_item(group.signature, results)[0] for group in self.groups]
        # Only worth computing when there's a store to record into -
        # history=None (see HistoryConfig.enabled) means it's pure
        # overhead every tick otherwise.
        identity_displays: Dict[tuple, List[str]] = {}
        if history is not None:
            for group, routed in zip(self.groups, routed_by_group):
                if routed is not None:
                    identity_displays.setdefault(routed.identity, []).extend(
                        self._display_names(group)
                    )

        # Live playback publishes source snapshots immediately. In single-step
        # mode prepare_item runs inline, so keep its early preview hook.
        if self._artwork.background is None:
            self._show_early_artwork(routed_by_group)

        # `prepared` deduplicates enrichment when several groups pick the
        # same item this tick (see _ArtworkPipeline.prepare_item).
        prepared: Dict[tuple, NowPlaying] = {}
        for group, routed in zip(self.groups, routed_by_group):
            item = self._artwork.prepare_item(
                self.groups, group, routed, prepared, history, identity_displays
            )
            self._tick_group(group, item)

        # Idle wallpapers go to whichever outputs ended this tick unbound
        # (or bound to an artwork-less item) - decided after every group
        # has settled, so one group going idle never touches another
        # group's outputs.
        self._show_idle()
        self._maybe_clear_stale_idle_state()

    def publish(self, source: NowPlaying, result: NowPlaying) -> None:
        """Only the owner thread may replace a group's playback snapshot."""
        for group in self.groups:
            if group.current is source:
                self._handle_new_item(group, result, artwork_only=True)
        self._maybe_clear_stale_idle_state()

    def _show_early_artwork(self, routed_by_group: List[Optional[NowPlaying]]) -> None:
        """Push a genuinely new item's own source artwork (e.g. Sonos'
        album art) to outputs that opted in via Output.early_artwork,
        before enrichment - which can take many seconds of external
        lookups - runs for it. The normal enriched update follows later
        this same tick via _handle_new_item, unchanged.

        Skipped when another group already has the item as its current
        one (its enrichment is reused instantly, see prepare_item), and
        for outputs whose content filter rejects the item.
        """
        for group, item in zip(self.groups, routed_by_group):
            if item is None or not item.images:
                continue
            if any(
                g.current is not None and g.current.identity == item.identity for g in self.groups
            ):
                continue
            targets = [
                index
                for index in group.output_indices
                if getattr(self.outputs[index], "early_artwork", False) is True
                and passes_filter(item, getattr(self.outputs[index], "config", None))
                and self.role(index, item) not in DRAWN
            ]
            if not targets:
                continue
            artwork = next(
                (img for img in item.images if not img.is_artist_photo and not img.is_wordcloud),
                None,
            )
            if artwork is None:
                continue
            tier: CacheTier = "music" if item.media_type == "music" else "default"
            try:
                image_path = self.cache.get_path(artwork, tier=tier)
            except Exception:
                logger.exception("Failed to fetch early artwork %s", artwork.url)
                continue
            if image_path is None:
                continue
            logger.info(
                "Early artwork: [%s] %s - %s to %d output(s) before enrichment",
                item.source,
                item.title,
                item.subtitle,
                len(targets),
            )
            for index in targets:
                output = self.outputs[index]
                try:
                    path = self.cache.get_transformed_path(image_path, output.transform_pipeline)
                except Exception:
                    logger.exception("Failed to transform early artwork %s", artwork.url)
                    continue
                # Own copy with its own images list: enrichment mutates
                # `item` (and its images list) in place right after this.
                snapshot = copy.copy(item)
                snapshot.images = list(item.images)
                self._call_output(index, output.update, snapshot, artwork, path)

    def _display_names(self, group: _RouteGroup) -> List[str]:
        return [self._display_name(self.outputs[i], i) for i in group.output_indices]

    def _display_name(self, output: Output, index: int) -> str:
        """A human-readable name for one output instance, for playback
        history entries (see PlaybackHistory) - the output's own cosmetic
        `label` config field when set, otherwise its registry name (e.g.
        "pixoo"), disambiguated with an ordinal when several unlabeled
        instances of the same type exist. Mirrors the fallback the config
        UI itself already uses for unlabeled instances (components.js:
        `inst.label || ('Instance #' + (i + 1))`)."""
        label = getattr(getattr(output, "config", None), "label", "") or ""
        if label.strip():
            return label.strip()
        same_type = [o for o in self.outputs if o.name == output.name]
        if len(same_type) <= 1:
            return output.name or f"output #{index + 1}"
        return f"{output.name} #{same_type.index(output) + 1}"

    def _tick_group(self, group: _RouteGroup, now_playing: Optional[NowPlaying]) -> None:
        """Advance one route group given the item routed to it this tick
        (None when nothing it accepts is playing)."""
        if now_playing is None:
            self._handle_nothing_playing(group)
            return

        group.nothing_playing_since = None

        if (
            group.current is not None
            and now_playing.identity == group.current.identity
            and now_playing.has_new_artwork(group.current)
        ):
            self._handle_new_item(group, now_playing, artwork_only=True)
            return
        transition = classify(group, now_playing)
        if transition is _Transition.SAME_ITEM_ROTATE:
            self._refresh_position(group, now_playing)
            self._maybe_rotate(group)
            self._update_drawn(group)
        elif transition is _Transition.SAME_ITEM_NO_ARTWORK:
            self._refresh_position(group, now_playing)
            self._recheck_filters(group)
            self._update_drawn(group)
            # Same no-artwork item: the group's image outputs stay in the
            # idle-wallpaper set computed at the end of tick(), without
            # text-only outputs being notified to go idle.
        else:
            self._handle_new_item(group, now_playing)

    def _refresh_position(self, group: _RouteGroup, now_playing: NowPlaying) -> None:
        """Keep the group's current item's playback position/duration fresh
        from every poll, not just frozen at whatever it was when the item
        started - _maybe_rotate periodically re-pushes the current item to
        outputs (see its docstring).
        """
        assert group.current is not None  # only called for SAME_ITEM transitions
        group.current.position_seconds = now_playing.position_seconds
        group.current.duration_seconds = now_playing.duration_seconds

    def _maybe_clear_stale_idle_state(self) -> None:
        """Drop the idle batch only once *every* group is showing real
        artwork again - clearing while any group is still idle (or showing
        wallpapers for an artwork-less item) would blank its outputs.
        """
        if all(g.current is not None and g.current.images for g in self.groups):
            self._idle.clear_if_stale()

    def seconds_until_grace_ends(self) -> Optional[float]:
        """Seconds until the earliest nothing-playing grace window ends
        (0 if one already has), or None when no group is inside one - so
        the orchestrator can poll again right when the grace is over
        instead of a whole poll interval later."""
        now = time.monotonic()
        remaining = [
            group.nothing_playing_since + self.nothing_playing_grace_seconds - now
            for group in self.groups
            if group.current is not None and group.nothing_playing_since is not None
        ]
        return max(0.0, min(remaining)) if remaining else None

    def forget_music(self) -> None:
        """Let go of current songs at once, without the nothing-playing grace
        period, after Hitster-safe mode was switched. Groups showing something
        else are left alone. If the song may be shown, it returns as new."""
        for group in self.groups:
            if group.current is not None and group.current.media_type == "music":
                self._reset(group)
                self._idle.forget_pushed(group.output_indices)

    @staticmethod
    def _reset(group: _RouteGroup) -> None:
        group.current = None
        group.rotation_state = {}
        group.filtered_outputs = set()
        group.nothing_playing_since = None

    def _handle_nothing_playing(self, group: _RouteGroup) -> None:
        if group.current is not None:
            now = time.monotonic()
            if group.nothing_playing_since is None:
                group.nothing_playing_since = now
            if now - group.nothing_playing_since < self.nothing_playing_grace_seconds:
                # Tolerate a brief gap without touching outputs at all - see
                # nothing_playing_grace_seconds above.
                return
            logger.info("Nothing playing; switching outputs to idle")
            self._reset(group)
        # Idle wallpapers themselves are pushed at the end of tick() (see
        # _show_idle), once every group has settled.

    def _handle_new_item(
        self, group: _RouteGroup, now_playing: NowPlaying, *, artwork_only: bool = False
    ) -> None:
        # The source snapshot and its enriched replacement share this path.
        logger.info(
            "Now playing changed: [%s] %s - %s (%d image(s))",
            now_playing.source,
            now_playing.title,
            now_playing.subtitle,
            len(now_playing.images),
        )

        previously_filtered = group.filtered_outputs
        group.current = now_playing
        group.filtered_outputs = self._compute_filtered(group, now_playing)

        for index in group.output_indices:
            output = self.outputs[index]
            if index in group.filtered_outputs:
                if getattr(getattr(output, "config", None), "idle_when_filtered", False):
                    self._call_output(index, output.on_idle)
            elif (
                artwork_only
                and index not in previously_filtered
                and getattr(output, "receives_playing_images", True) is False
                and not output.handles_images
                and getattr(output, "refresh_metadata", False) is not True
            ):
                # A late cover is not a second track-start event for text
                # displays or MQTT automations.
                continue
            else:
                # A copy, not now_playing/group.current itself - see the
                # matching comment on _ArtworkPipeline.show_image_for_output
                # for why outputs must never hold a reference to the object
                # the orchestrator thread keeps mutating in place.
                self._call_output(index, output.on_new_item, copy.copy(now_playing), self.cache)

        for index in group.output_indices:
            if index not in group.filtered_outputs and self.role(index, now_playing) in DRAWN:
                self._show(group, index, force=not artwork_only)

        if not now_playing.images:
            logger.warning("No artwork available for %s", now_playing.title)
            group.rotation_state = {}
            # The group's image outputs join the idle-wallpaper set at the
            # end of this same tick (see _idle_targets).
            return

        group.rotation_state = self._artwork.build_rotation_states(
            len(now_playing.images), group.output_indices
        )
        for index in group.output_indices:
            if index not in group.filtered_outputs and self.role(index, now_playing) not in DRAWN:
                output = self.outputs[index]
                if (
                    self._artwork.background is not None
                    and not artwork_only
                    and (
                        getattr(output, "early_artwork", False) is True
                        or getattr(output, "prefer_source_cover", False) is True
                    )
                ):
                    # Prefer the source's first cover to a shuffled fanart pick.
                    state = group.rotation_state[index]
                    state.position = state.order.index(0)
                self._artwork.show_image_for_output(group, index, output)

    def _compute_filtered(self, group: _RouteGroup, now_playing: NowPlaying) -> set:
        """Return the group output indices that should be blocked for
        *now_playing*."""
        filtered = set()
        for index in group.output_indices:
            output = self.outputs[index]
            config = getattr(output, "config", None)
            if not passes_filter(now_playing, config):
                logger.debug(
                    "Output %d (%s) filtered for [%s/%s]",
                    index,
                    type(output).__name__,
                    now_playing.source,
                    now_playing.media_type,
                )
                filtered.add(index)
        return filtered

    def _recheck_filters(self, group: _RouteGroup) -> None:
        """Re-evaluate filters for the group's outputs against its current
        item.

        Called on every rotation tick so that active_hours transitions
        (e.g. an output becoming active at 08:00 while the same item keeps
        playing) are applied without waiting for the next track change.
        """
        if group.current is None:
            return
        for index in group.output_indices:
            output = self.outputs[index]
            config = getattr(output, "config", None)
            was_filtered = index in group.filtered_outputs
            is_filtered = not passes_filter(group.current, config)
            if is_filtered == was_filtered:
                continue
            if is_filtered:
                group.filtered_outputs.add(index)
                logger.debug(
                    "Output %d (%s) became filtered mid-play",
                    index,
                    type(output).__name__,
                )
                if getattr(config, "idle_when_filtered", False):
                    self._call_output(index, output.on_idle)
            else:
                group.filtered_outputs.discard(index)
                logger.debug(
                    "Output %d (%s) became unfiltered mid-play",
                    index,
                    type(output).__name__,
                )
                self._call_output(index, output.on_new_item, copy.copy(group.current), self.cache)
                self._show(group, index, force=True)

    def _maybe_rotate(self, group: _RouteGroup) -> None:
        """Advance (or, for a single-image item, simply re-push) each
        group output's current pick once its rotation_interval_seconds
        elapses.

        Single-image items still go through this on schedule rather than
        being skipped entirely - a push that failed once (e.g. a physical
        display like a Pixoo64 being transiently unreachable) would
        otherwise never be retried for as long as that one item keeps
        playing, leaving the output frozen on whatever it last received
        (which could be a *previous*, unrelated item's artwork) until the
        next genuinely different item starts.
        """
        if group.current is None:
            return

        self._recheck_filters(group)

        now = time.monotonic()
        multi_image = len(group.current.images) > 1
        for index in group.output_indices:
            if index in group.filtered_outputs or self.role(index, group.current) in DRAWN:
                continue
            state = group.rotation_state.get(index)
            if state is None or now - state.last_rotation < self.rotation_interval_seconds:
                continue

            if multi_image:
                state.position = (state.position + 1) % len(state.order)
            state.last_rotation = now
            self._artwork.show_image_for_output(group, index, self.outputs[index])

    def rotate_due(self) -> None:
        """Rotate between polls, for groups whose item is still playing. One
        inside the nothing-playing grace period is left as it is."""
        for group in self.groups:
            if group.nothing_playing_since is None:
                self._maybe_rotate(group)

    def _idle_targets(self) -> "tuple[set, set]":
        """Which outputs idle handling may touch this tick.

        Returns (notify_indices, wallpaper_indices): outputs of fully idle
        groups get both on_idle() notifications and wallpapers; outputs of
        groups whose current item has no artwork get wallpapers only, so
        e.g. a text output keeps showing the item's title. Outputs of a
        group inside its nothing-playing grace window (current still set)
        are in neither - they keep their display untouched, exactly the
        pre-routing grace behavior.
        """
        notify: set = set()
        wallpaper: set = set()
        for group in self.groups:
            if group.current is None:
                notify.update(group.output_indices)
                wallpaper.update(i for i in group.output_indices if self.outputs[i].handles_images)
            elif not group.current.images:
                for index in group.output_indices:
                    output = self.outputs[index]
                    if index in group.filtered_outputs or not output.handles_images:
                        continue
                    if self.role(index, group.current) in WITHOUT_PICTURE:
                        continue
                    wallpaper.add(index)
                    # These devices have no metadata view to replace the
                    # previous frame if no usable wallpaper can be found.
                    if getattr(output, "clear_missing_artwork", False) is True:
                        notify.add(index)
        return notify, wallpaper

    def _show_idle(self) -> None:
        notify, wallpaper = self._idle_targets()
        if notify or wallpaper:
            self._idle.show(time.monotonic(), notify, wallpaper)
