"""Pixoo output: pushes artwork to a Divoom Pixoo over its local HTTP API.

PixooOutput (`outputs.pixoo`) is the Pixoo64; Pixoo16Output
(`outputs.pixoo16`) is the Pixoo 16×16 Pixel Art LED Frame.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime
import functools
import hashlib
import io
import threading
import math
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Hashable

import requests
from flask import Blueprint, Response
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.config import Pixoo16Config, PixooConfig
from mediainfo.display_schedule import DisplaySchedule, ScheduledDisplay
from mediainfo.display_modes import COVER, SYMBOL
from mediainfo.imaging import led_symbols, small_font, word_clock
from mediainfo.imaging.colors import dominant_colors
from mediainfo.imaging.led_render import LedSettings, render_led
from mediainfo.led_screens import PictureHolder, ShownPicture
from mediainfo.imaging.pixoo16 import MODES, load_pin
from mediainfo.models import Artwork, NowPlaying
from mediainfo.outputs.base import Output
from mediainfo.imaging.transforms import parse_pipeline

logger = logging.getLogger(__name__)

# Bump when mediainfo.imaging.led_render's pipeline logic changes in a way that
# should invalidate previously cached derivatives, even though none of the
# user-facing settings below changed.
_LED_PIPELINE_VERSION = 1

# The Pixoo channel that displays Draw/SendHttpGif pushes. Divoom's API
# accepts SendHttpGif (200, error_code 0) regardless of which channel the
# device is currently showing (Faces/Clock=0, Cloud=1, Visualizer=2), but the
# screen only actually renders it while on this one - otherwise the push is
# silently accepted and never displayed. A device can end up on a different
# channel at any time outside this app's control (its physical remote, the
# Divoom mobile app, or its own power-on default), so every draw checks the
# channel (Channel/GetIndex) and switches back if needed. Only if needed:
# re-selecting the channel it is already on makes it flash the channel's
# own stored picture before the new frame arrives.
_CUSTOM_CHANNEL_INDEX = 3

# Draw/SendHttpGif needs an increasing PicID, and the Pixoo stops taking
# pushes when it runs too high, so the id is reset (Draw/ResetHttpGifId)
# once every this many frames - not before every frame, since a reset also
# makes the screen flash its stored picture in between.
_PIC_ID_LIMIT = 32

# The Pixoo 16x16 can keep showing an old picture while it accepts every new
# frame. On a real one only leaving the custom channel and coming back right
# before a frame made that frame show every time, so that is done before each
# one, at the cost of a brief flash of the channel's stored picture. The
# device needs a moment for each switch.
_FACES_CHANNEL_INDEX = 0
_CHANNEL_SWITCH_SECONDS = 0.5

# outputs.pixoo.music_layout: "full" = the album art fills the screen;
# "split" = artist and title on top, the album art in the bottom left quarter,
# a round clock in the bottom right; "banner" = the album art fills the
# screen, with artist and title scrolling on a dark banner across the top;
# "caption" = a 48x48 album art centered on black, the artist (small grey
# letters) and title (white) underneath, scrolling when too long;
# "slides" = the album art full screen for 12 seconds, then the artist and
# title full screen for 4, in colors taken from the album art, looping;
# "info" = like "slides", but artist, title and album on a line each, and
# names too long for the screen scroll.
MUSIC_LAYOUTS = ("full", "split", "banner", "caption", "slides", "info")

# outputs.pixoo.{movie,episode}_layout: "full" = the picture fills the
# screen; "info" = the picture, then the film's title and year, or the
# series, episode title and s01e01.
VIDEO_LAYOUTS = ("full", "info")

# outputs.pixoo.music_text_case: artist and title in "upper" case, or as
# "written" (the names' own capitals).
MUSIC_TEXT_CASES = ("upper", "written")

# outputs.pixoo.music_text_font: artist and title in the word "clock"'s
# font when they fit (the Pixoo's own text only to scroll), or always in
# the "pixoo"'s own font.
MUSIC_TEXT_FONTS = ("clock", "pixoo")

# outputs.pixoo.playing_clock_alternate_media_types choices.
ALTERNATE_MEDIA_TYPES = ("music", "movie", "episode")

# outputs.pixoo.{music,movie,episode}_display choices.
DISPLAY_MODES = ("auto", "artwork", "alternate", "clock")

# Alternation's half length when a type is set to "alternate" but
# playing_clock_alternate_seconds is 0.
_DEFAULT_ALTERNATE_SECONDS = 60

# _art_drawn when the playing item's frame isn't on screen.
_NOT_DRAWN = object()

# Scrolling text drawn by the Pixoo itself (Draw/SendHttpText) on top of a
# frame: (text, y, (r, g, b)).
ScrollText = tuple[str, int, tuple[int, int, int]]
# An animation drawn by this app: (frames, milliseconds per frame).
Animation = tuple[list[Image.Image], int]
# A playing item's frame: (redraw stamp, image or animation, scrolling
# texts on top).
Frame = tuple[Hashable, "Image.Image | Animation", list[ScrollText]]

# Draw/SendHttpText settings, tried on a Pixoo64: font 2 fits two lines in
# the top half of the split layout, at y 2 and 16.
_SCROLL_FONT = 2
_SCROLL_SPEED = 60
_SCROLL_ROWS = (2, 16)
# music_layout "banner": the top rows behind the two lines of scrolling
# text, darkened to this share of their brightness so the text stays
# readable over any album art.
_BANNER_HEIGHT = 29
_BANNER_BRIGHTNESS = 0.25
# music_layout "caption" (64x64): album art 48x48 at the top, centered;
# the artist's 5-row letters 2 rows below it, the title's 7-row letters 2
# rows below that, touching the bottom edge.
_CAPTION_ART = 48
_CAPTION_ARTIST_Y = 50
_CAPTION_TITLE_Y = 57
_CAPTION_ARTIST_COLOR = (150, 150, 150)
_CAPTION_TITLE_COLOR = (255, 255, 255)
# Text too wide for the screen scrolls as an animation that loops: the
# text goes round once per loop, with this gap before it comes back.
# The Pixoo takes at most ~60 frames per animation, and each one is a
# separate request, so loops are kept to _CAPTION_MAX_FRAMES frames:
# long names take bigger steps instead, at _CAPTION_SCROLL_SPEED pixels
# per second.
_CAPTION_SCROLL_GAP = 16
_CAPTION_MAX_FRAMES = 40
_CAPTION_SCROLL_SPEED = 20
# music_layout "slides": seconds of album art, then of artist and title.
# Sent as one looping animation the Pixoo plays by itself - all frames
# last equally long, so the art is repeated to make up its share.
_SLIDES_ART_SECONDS = 12
_SLIDES_TEXT_SECONDS = 4
# Lines of text on the text slide, and at most how many the artist gets.
_SLIDES_LINES = 6
_SLIDES_MAX_GAP = 4
# Text colors from the album art are brightened to at least this much in
# their strongest channel, so they read well on black; grey art gives
# white and grey.
_SLIDES_MIN_BRIGHTNESS = 200
_SLIDES_FALLBACK = ((255, 255, 255), (150, 150, 150))
# The "info" layouts: the third line (album, s01e01) is always light grey.
# As a fetched GIF, long names stand still for _INFO_HOLD_SECONDS, go round
# once at one pixel per frame, and stand still again. The text slide is at
# most _INFO_MAX_SCROLL_FRAMES long; extreme names take bigger steps.
_INFO_THIRD_COLOR = (170, 170, 170)
_INFO_FRAME_MS = 50
_INFO_HOLD_SECONDS = 1.5
_INFO_MAX_SCROLL_FRAMES = 600
_INFO_GAP = 7
# Longest frame in a fetched GIF, and palette entries kept free for telling
# repeated frames apart - see _encode_gif.
_GIF_MAX_FRAME_MS = 1000
_GIF_SPARE_COLORS = 8
# The "S01E02 - Episode title" subtitle most sources give an episode.
_EPISODE_SUBTITLE_RE = re.compile(r"^S(\d+)E(\d+)(?:\s*-\s*(.*))?$", re.IGNORECASE)
# 1 = left, 2 = centered - tried on a Pixoo64: centered text that is too
# long still scrolls.
_SCROLL_ALIGN = 2


class PixooOutput(Output):
    name = "pixoo"
    prefer_source_cover = True
    clear_missing_artwork = True
    retry_delivery = True
    config_class: type | None = PixooConfig
    # The LED matrix is too small/low-fidelity to make an unrelated artist
    # bio photo (Wikipedia, Last.fm) worth showing — only show album art.
    music_album_art_only = True

    @classmethod
    def serves_http_with(cls, config: Any) -> bool:
        return bool(config.server_host) and config.size >= 64

    def __init__(self, config: PixooConfig, cache: ImageCache, http_port: int = 8090):
        self.config = config
        self.cache = cache
        if config.size == 16 and config.pixoo16_profile not in MODES:
            raise ValueError(f"Unknown pixoo16_profile: {config.pixoo16_profile}")
        self.http_port = http_port
        # Animations go to the Pixoo64 as a GIF it fetches from the shared
        # HTTP server - only with server_host set (see _play_gif).
        self.serves_http = self.serves_http_with(config)
        self._url_prefix = ""
        self._gifs: dict[str, bytes] = {}
        self._gifs_lock = threading.Lock()
        self._url = f"http://{config.ip}/post"
        self.transform_pipeline = parse_pipeline(config.transforms)
        self._scheduler = ScheduledDisplay(
            DisplaySchedule(config.screen_off_hours, config.brightness_schedule),
            set_power=self._set_power,
            set_brightness=self._set_brightness,
            label=f"Pixoo {config.ip}",
        )
        # clock_only: the word clock all the time, playing or not.
        self._clock_only = config.clock_only and config.size >= 64
        if config.clock_only and not self._clock_only:
            logger.warning(
                "outputs.pixoo clock_only needs a 64x64 Pixoo (size %d) - ignoring it",
                config.size,
            )
        # The 16x16 frame has no room for words: idle_clock shows digits there.
        self._digit_clock = config.size == 16
        self._clock_enabled = (config.idle_clock or self._clock_only) and (
            config.size >= 64 or self._digit_clock
        )
        # Seconds each of artwork / word clock while something plays; 0 = off.
        self._alternate_seconds = max(0, config.playing_clock_alternate_seconds)
        if self._alternate_seconds and config.size < 64:
            logger.warning(
                "outputs.pixoo playing_clock_alternate_seconds needs a 64x64 Pixoo"
                " (size %d) - ignoring it",
                config.size,
            )
            self._alternate_seconds = 0
        if config.idle_clock and not self._clock_enabled:
            logger.warning(
                "outputs.pixoo idle_clock needs a 64x64 or 16x16 Pixoo (size %d) - ignoring it",
                config.size,
            )
        self._alternate_types = set(config.playing_clock_alternate_media_types or [])
        unknown_types = self._alternate_types - set(ALTERNATE_MEDIA_TYPES)
        if unknown_types:
            logger.warning(
                "outputs.pixoo.playing_clock_alternate_media_types: ignoring %s (known: %s)",
                ", ".join(sorted(unknown_types)),
                ", ".join(ALTERNATE_MEDIA_TYPES),
            )
        # Resolved display mode per media type ("artwork"/"alternate"/
        # "clock"); other media types always show artwork.
        self._display_modes = {
            media_type: self._resolve_display_mode(
                media_type, getattr(config, f"{media_type}_display")
            )
            for media_type in ALTERNATE_MEDIA_TYPES
        }
        self._music_text_font = config.music_text_font
        if self._music_text_font not in MUSIC_TEXT_FONTS:
            logger.warning(
                "outputs.pixoo.music_text_font %r is not one of %s - using %r",
                self._music_text_font,
                ", ".join(MUSIC_TEXT_FONTS),
                MUSIC_TEXT_FONTS[0],
            )
            self._music_text_font = MUSIC_TEXT_FONTS[0]
        self._music_text_case = config.music_text_case
        if self._music_text_case not in MUSIC_TEXT_CASES:
            logger.warning(
                "outputs.pixoo.music_text_case %r is not one of %s - using %r",
                self._music_text_case,
                ", ".join(MUSIC_TEXT_CASES),
                MUSIC_TEXT_CASES[0],
            )
            self._music_text_case = MUSIC_TEXT_CASES[0]
        self._music_layout = config.music_layout
        if self._music_layout not in MUSIC_LAYOUTS:
            logger.warning(
                "outputs.pixoo.music_layout %r is not one of %s - using %r",
                self._music_layout,
                ", ".join(MUSIC_LAYOUTS),
                MUSIC_LAYOUTS[0],
            )
            self._music_layout = MUSIC_LAYOUTS[0]
        if self._music_layout != "full" and config.size < 64:
            logger.warning(
                "outputs.pixoo music_layout %s needs a 64x64 Pixoo (size %d) - ignoring it",
                self._music_layout,
                config.size,
            )
            self._music_layout = MUSIC_LAYOUTS[0]
        self._layouts = {
            "music": self._music_layout,
            "movie": self._checked_video_layout("movie_layout"),
            "episode": self._checked_video_layout("episode_layout"),
        }
        self._clock_phrase = config.idle_clock_phrase
        if self._clock_phrase not in word_clock.PHRASES:
            logger.warning(
                "outputs.pixoo.idle_clock_phrase %r is not one of %s - using %r",
                self._clock_phrase,
                ", ".join(word_clock.PHRASES),
                word_clock.PHRASES[0],
            )
            self._clock_phrase = word_clock.PHRASES[0]
        self._header_case = self._checked_case("idle_clock_header_case")
        self._time_case = self._checked_case("idle_clock_time_case")
        self._clock_theme = config.idle_clock_theme
        if self._clock_theme not in word_clock.THEMES:
            logger.warning(
                "outputs.%s.idle_clock_theme %r is not one of %s - using %r",
                self.name,
                self._clock_theme,
                ", ".join(word_clock.THEMES),
                word_clock.THEMES[0],
            )
            self._clock_theme = word_clock.THEMES[0]
        # Showing the word clock right now (idle), and what it last drew -
        # on_schedule_tick() redraws only when the reading changes.
        self._clock_showing = False
        self._clock_drawn: Hashable = None
        # For the config UI's preview of what is showing now.
        self.shown = PictureHolder()
        self.mode_role = SYMBOL if config.size == 16 else COVER
        self._clock_failing = False
        # The playing item's frame: a callable giving (stamp, image), where
        # the stamp changes when the frame should be redrawn (the minute,
        # for split music with its round clock; None for plain artwork).
        # None when nothing is playing. Plus which item it belongs to, the
        # stamp now on screen (_NOT_DRAWN if the art isn't showing), and
        # when the current half started (playing_clock_alternate_seconds).
        self._art: Callable[[], Frame] | None = None
        self._art_item: tuple | None = None
        # keep_first_image: what the picture now on screen is for (item and
        # role), its file, and the texts drawn with it. None until it has
        # been sent, so a failed delivery is tried again.
        self._kept: tuple[Hashable, Path, list[str]] | None = None
        # Whether the playing item alternates with the clock at all.
        self._art_alternates = False
        self._art_drawn: Hashable = _NOT_DRAWN
        self._phase_started = 0.0
        self._monotonic = time.monotonic  # replaced in tests
        self._now = datetime.datetime.now  # replaced in tests
        # PicID of the last frame sent; None = reset before the next one.
        self._pic_id: int | None = None
        # Whether scrolling text may be on screen, to be cleared before a
        # frame without it. True at start: a restart may have left some.
        self._texts_active = True

    def _checked_video_layout(self, field: str) -> str:
        layout = getattr(self.config, field)
        if layout not in VIDEO_LAYOUTS:
            logger.warning(
                "outputs.pixoo.%s %r is not one of %s - using %r",
                field,
                layout,
                ", ".join(VIDEO_LAYOUTS),
                VIDEO_LAYOUTS[0],
            )
            return VIDEO_LAYOUTS[0]
        if layout != "full" and self.config.size < 64:
            logger.warning(
                "outputs.pixoo %s %s needs a 64x64 Pixoo (size %d) - ignoring it",
                field,
                layout,
                self.config.size,
            )
            return VIDEO_LAYOUTS[0]
        return layout

    def _checked_case(self, field: str) -> str:
        case = getattr(self.config, field)
        if case not in word_clock.CASES:
            logger.warning(
                "outputs.pixoo.%s %r is not one of %s - using %r",
                field,
                case,
                ", ".join(word_clock.CASES),
                word_clock.CASES[0],
            )
            return word_clock.CASES[0]
        return case

    def _resolve_display_mode(self, media_type: str, mode: str) -> str:
        field = f"outputs.pixoo.{media_type}_display"
        if mode not in DISPLAY_MODES:
            logger.warning(
                "%s %r is not one of %s - using auto", field, mode, ", ".join(DISPLAY_MODES)
            )
            mode = "auto"
        if mode == "auto":
            alternates = self._alternate_seconds > 0 and media_type in self._alternate_types
            return "alternate" if alternates else "artwork"
        if self.config.size < 64:
            if mode != "artwork":
                logger.warning("%s %s needs a 64x64 Pixoo - showing artwork", field, mode)
            return "artwork"
        return mode

    def _half_seconds(self) -> int:
        return self._alternate_seconds or _DEFAULT_ALTERNATE_SECONDS

    def on_backoff_tick(self) -> None:
        """Keep power and brightness schedules active without replaying stale art."""
        self._scheduler.tick()
        self._art_item = None
        self._art = None
        self._art_drawn = _NOT_DRAWN
        self._clock_drawn = None

    def panel_off(self, now: datetime.time | None = None) -> bool:
        return self._scheduler.schedule.panel_off(now)

    def on_schedule_tick(self) -> None:
        self._scheduler.tick()
        if not self._clock_showing and self._art is None:
            return
        # Must not raise (see Output.on_schedule_tick) - a Pixoo that is
        # off the network just gets retried on the next tick.
        try:
            if self._art is not None:
                self._tick_playing()
            else:
                self._show_clock()
        except Exception as exc:
            if not self._clock_failing:
                logger.warning("Could not update the Pixoo %s word clock: %s", self.config.ip, exc)
            self._clock_failing = True
        else:
            self._clock_failing = False

    def _tick_playing(self) -> None:
        """While something plays: flip between artwork and word clock once
        the current half is over (if alternating), otherwise keep whichever
        is showing current."""
        due = self._monotonic() - self._phase_started >= self._half_seconds()
        if self._art_alternates and due:
            if self._clock_showing:
                self._show_art(force=True)
            else:
                self._clock_drawn = None
                self._show_clock()
            # Only after a successful draw - a failed flip is retried next tick.
            self._phase_started = self._monotonic()
        elif self._clock_showing:
            self._show_clock()
        else:
            self._show_art()

    def _show_art(self, force: bool = False) -> None:
        """Draw the playing item's frame - unless it's already on screen
        with the same stamp (force: draw anyway, e.g. a new image)."""
        assert self._art is not None
        stamp, image, texts = self._art()
        if not force and not self._clock_showing and stamp == self._art_drawn:
            return
        self._send_image(image, texts=texts)
        self._clock_showing = False
        self._clock_drawn = None
        self._art_drawn = stamp

    def _show_clock(self) -> None:
        """Draw the clock if its reading changed since the last draw."""
        self._clock_showing = True
        self._art_drawn = _NOT_DRAWN
        reading: Hashable
        if self._digit_clock:
            now = self._now()
            reading = datetime.time(now.hour, now.minute)
            image = word_clock.render_digits(
                reading, self._clock_theme, twelve_hour=self.config.idle_clock_12h
            )
        else:
            reading, image = word_clock.render_now(
                self._clock_phrase,
                self.config.size,
                theme=self._clock_theme,
                twelve_hour=self.config.idle_clock_12h,
                header_case=self._header_case,
                time_case=self._time_case,
            )
        if reading == self._clock_drawn:
            return
        self._send_image(image)
        self._clock_drawn = reading

    def _set_power(self, on: bool) -> None:
        self._post({"Command": "Channel/OnOffScreen", "OnOff": 1 if on else 0})

    def _set_brightness(self, level: int) -> None:
        self._post({"Command": "Channel/SetBrightness", "Brightness": level})

    def update(self, now_playing: NowPlaying, artwork: Artwork, image_path: Path) -> None:
        # Deliberately no try/except here - letting connection errors
        # propagate lets the orchestrator's _call_output() record them for
        # health/alerting (see orchestrator.py:_call_output). Swallowing
        # them here used to mean a Pixoo that dropped off the network was
        # silently reported as healthy.
        item = (now_playing.identity, now_playing.media_type, now_playing.season)
        texts = _info_texts(now_playing)
        if self.config.keep_first_image and self._art is not None and self._kept is not None:
            kept_for, kept_path, kept_texts = self._kept
            if kept_for == (item, self.role):
                if texts == kept_texts:
                    # Same item, already showing its first picture - keep it.
                    return
                if kept_path.exists():
                    # Lookups filled in e.g. the year: same picture, new text.
                    image_path = kept_path
        self._kept = None
        self.shown.set(
            None if now_playing.source == "idle" else ShownPicture(now_playing.identity, image_path)
        )
        mode = self._display_modes.get(now_playing.media_type, "artwork")
        layout = self._layouts.get(now_playing.media_type, "full")
        clock_only = self._clock_only
        if self.role == COVER:
            mode, layout, clock_only = "artwork", "full", False
        if now_playing.source != "idle" and mode == "clock" and not clock_only:
            # Only the word clock for this kind of media.
            self._art = self._art_item = None
            self._show_clock()
            return
        if now_playing.source == "idle" or clock_only:
            self._art = self._art_item = None
            if self._clock_enabled:
                # Idle wallpaper - the word clock is shown instead.
                self._show_clock()
                return
            # Idle wallpaper without the clock: just show it.
            self._send_image(self._led_image(image_path, self.config.size))
            self._clock_showing = False
            self._clock_drawn = None
            return
        art: Callable[[], Frame]
        if layout == "split" and now_playing.media_type == "music":

            def art() -> Frame:
                now = self._now()
                at = datetime.time(now.hour, now.minute)
                image, texts = self._split_music_frame(now_playing, image_path, at)
                return at, image, texts

        elif layout == "info":
            info = self._info_frames(now_playing, image_path)

            def art() -> Frame:
                return None, info, []

        elif layout == "slides" and now_playing.media_type == "music":
            slides = self._slides_music_frames(now_playing, image_path)

            def art() -> Frame:
                return None, slides, []

        elif layout == "caption" and now_playing.media_type == "music":
            caption = self._caption_music_frame(now_playing, image_path)

            def art() -> Frame:
                return None, caption, []

        elif layout == "banner" and now_playing.media_type == "music":
            banner, banner_texts = self._banner_music_frame(now_playing, image_path)

            def art() -> Frame:
                return None, banner, banner_texts

        else:
            image = self._led_image(image_path, self.config.size)

            def art() -> Frame:
                return None, image, []

        new_item = item != self._art_item
        self._art, self._art_item = art, item
        self._art_alternates = mode == "alternate"
        if new_item or not self._art_alternates:
            # Something new started: show its artwork right away and give
            # it a full artwork half before the clock takes over.
            self._show_art(force=True)
            self._phase_started = self._monotonic()
        elif not self._clock_showing:
            # Same item, new image (rotation/refresh) - swap it in without
            # restarting the artwork half. During the clock half it's just
            # stored and shown when the artwork half comes round.
            self._show_art(force=True)
        self._kept = ((item, self.role), image_path, texts)

    def frame_key(self, now_playing: NowPlaying) -> Hashable:
        return led_symbols.frame_key(now_playing)

    def show_item(self, now_playing: NowPlaying) -> None:
        self._kept = None
        key = led_symbols.frame_key(now_playing)
        image = led_symbols.render(*key)
        self.shown.set(None)
        # No item: its artwork counts as new when the mode ends.
        self._art, self._art_item = lambda: (key, image, []), None
        self._art_alternates = False
        self._show_art(force=True)

    def stop(self) -> None:
        self.shown.set(None)

    def on_idle(self) -> None:
        self.shown.set(None)
        self._art = self._art_item = None
        if self._clock_enabled:
            self._show_clock()
            return
        # A black image - there's no dedicated "clear" command in the
        # Pixoo HTTP API. This is what keeps the display from getting
        # stuck on stale artwork when e.g. every candidate image gets
        # filtered out for this output (see orchestrator_artwork.py's
        # show_image_for_output).
        size = self.config.size
        self._send_image(Image.new("RGB", (size, size)), preview=False)
        # Stop the tick from drawing an alternation clock over the black.
        self._clock_showing = False
        self._clock_drawn = None

    def _send_image(
        self,
        image: Image.Image | Animation,
        preview: bool = True,
        texts: list[ScrollText] | None = None,
    ) -> None:
        """Push one size x size RGB frame (or an animation of them) to the
        display, with the Pixoo's own scrolling texts on top (any earlier
        ones are cleared)."""
        frames, speed = image if isinstance(image, tuple) else ([image], 1000)
        size = self.config.size
        if any(frame.size != (size, size) for frame in frames):
            # Never send these: a 64x64 frame makes a 16x16 Pixoo hang and reboot.
            raise ValueError(f"Pixoo {self.config.ip} frames must be {size}x{size}")
        if preview and self.config.preview_path:
            _save_preview(frames[0], Path(self.config.preview_path))
        if len(frames) > 1 and self.serves_http:
            self._play_gif(frames, speed, texts)
            return
        try:
            self._select_custom_channel()
            if self._pic_id is None or self._pic_id >= _PIC_ID_LIMIT:
                self._post({"Command": "Draw/ResetHttpGifId"})
                self._pic_id = 0
            self._pic_id += 1
            # An animation is one request per frame, all with the same
            # PicID, each saying which frame (PicOffset) it is.
            for offset, frame in enumerate(frames):
                self._post(
                    {
                        "Command": "Draw/SendHttpGif",
                        "PicNum": len(frames),
                        "PicWidth": self.config.size,
                        "PicOffset": offset,
                        "PicID": self._pic_id,
                        "PicSpeed": speed,
                        "PicData": base64.b64encode(frame.tobytes()).decode("ascii"),
                    }
                )
            if texts or self._texts_active:
                self._post({"Command": "Draw/ClearHttpText"})
                self._texts_active = False
            for text_id, (text, y, (r, g, b)) in enumerate(texts or [], start=1):
                self._texts_active = True
                self._post(
                    {
                        "Command": "Draw/SendHttpText",
                        "TextId": text_id,
                        "x": 0,
                        "y": y,
                        "dir": 0,
                        "font": _SCROLL_FONT,
                        "TextWidth": self.config.size,
                        "speed": _SCROLL_SPEED,
                        "TextString": text,
                        "color": f"#{r:02X}{g:02X}{b:02X}",
                        "align": _SCROLL_ALIGN,
                    }
                )
        except Exception:
            # The device may have rebooted or dropped a request - start
            # over with a fresh id next time, and clear any text.
            self._pic_id = None
            self._texts_active = True
            raise

    def _select_custom_channel(self) -> None:
        """Make the device ready to show the next frame."""
        if self.config.size == 16:
            for index in (_FACES_CHANNEL_INDEX, _CUSTOM_CHANNEL_INDEX):
                self._post({"Command": "Channel/SetIndex", "SelectIndex": index})
                time.sleep(_CHANNEL_SWITCH_SECONDS)
            return
        # Back to the custom channel if the device left it - see
        # _CUSTOM_CHANNEL_INDEX for why this can't just be assumed.
        channel = (self._post({"Command": "Channel/GetIndex"}) or {}).get("SelectIndex")
        if channel != _CUSTOM_CHANNEL_INDEX:
            self._post({"Command": "Channel/SetIndex", "SelectIndex": _CUSTOM_CHANNEL_INDEX})

    def _play_gif(
        self, frames: list[Image.Image], speed: int, texts: list[ScrollText] | None
    ) -> None:
        """Have the Pixoo fetch and loop an animation as one GIF from the
        shared HTTP server (Device/PlayTFGif with a URL) - one request
        instead of one per frame, so it can have many more frames. The
        Pixoo's own texts can't go on top, so there must be none."""
        assert not texts, "Pixoo texts can't be drawn over a fetched GIF"
        data = _encode_gif(frames, speed)
        token = hashlib.sha1(data).hexdigest()[:16]
        with self._gifs_lock:
            # Keep the previous one too, in case the Pixoo is slow to fetch.
            self._gifs = {**dict(list(self._gifs.items())[-1:]), token: data}
        url = f"http://{self.config.server_host}:{self.http_port}{self._url_prefix}/gif/{token}.gif"
        try:
            if self._texts_active:
                self._post({"Command": "Draw/ClearHttpText"})
            self._post({"Command": "Device/PlayTFGif", "FileType": 2, "FileName": url})
        except Exception:
            # Start over cleanly next time: a fresh PicID, texts cleared.
            self._pic_id = None
            self._texts_active = True
            raise
        self._texts_active = False

    def build_http_blueprint(self, url_prefix: str, sock=None) -> Blueprint | None:
        self._url_prefix = url_prefix
        bp = Blueprint("pixoo", __name__)

        @bp.get("/gif/<token>.gif")
        def gif(token: str):
            with self._gifs_lock:
                data = self._gifs.get(token)
            if data is None:
                return "", 404
            return Response(data, mimetype="image/gif", headers={"Cache-Control": "no-store"})

        return bp

    def _led_image(self, image_path: Path, size: int) -> Image.Image:
        """The LED-prepared size x size derivative of image_path (cached)."""
        if size == self.config.size == 16:
            pin = load_pin(self.cache.cache_dir, self.config.ip, image_path.read_bytes())
            if pin is not None:
                return pin
        led_path = self.cache.get_derived_path(
            image_path,
            self._led_cache_key(size),
            functools.partial(self._build_led_image, size=size),
        )
        return Image.open(led_path).convert("RGB")

    def _split_music_frame(
        self, now_playing: NowPlaying, image_path: Path, at: datetime.time
    ) -> tuple[Image.Image, list[ScrollText]]:
        """music_layout "split": artist and title across the top half, the
        album art shrunk into the bottom left quarter and a round clock
        showing `at` in the bottom right. Artist and title are drawn in the
        word clock's font and theme when they fit (up to three lines);
        otherwise the top half is left empty and they are returned as two
        lines of the Pixoo's own scrolling text, in the theme's colors.
        With music_text_font "pixoo" they always use the Pixoo's text, which
        stands still when it fits and scrolls when it doesn't."""
        size = self.config.size
        quarter = size // 2
        artist = (now_playing.subtitle or now_playing.artist).strip()
        title = now_playing.title.strip()
        lines: list[tuple[str, bool]] = []
        texts: list[ScrollText] = []
        if self._music_text_font == "clock" and self._fits_unscrolled(artist, title):
            up = self._music_text_case == "upper"
            title_lines = word_clock.fit_text(title, 3, size, up)
            artist_lines = word_clock.fit_text(artist, 3 - min(len(title_lines), 2), size, up)
            title_lines = word_clock.fit_text(title, 3 - len(artist_lines), size, up)
            lines = [(t, True) for t in artist_lines] + [(t, False) for t in title_lines]
        else:
            dim, main = word_clock.theme_colors(self._clock_theme)
            if self._music_text_case == "upper":
                artist, title = artist.upper(), title.upper()
            if artist:
                texts.append((artist, _SCROLL_ROWS[0], dim))
                texts.append((title, _SCROLL_ROWS[1], main))
            else:
                texts.append((title, sum(_SCROLL_ROWS) // 2, main))
        img = word_clock.render_blocks(
            [(lines, (0, 0, size, quarter))] if lines else [],
            size,
            theme=self._clock_theme,
            max_gap=3,
            analog=((quarter, quarter, quarter, quarter), at),
        )
        img.paste(self._led_image(image_path, quarter), (0, quarter))
        return img, texts

    def _banner_music_frame(
        self, now_playing: NowPlaying, image_path: Path
    ) -> tuple[Image.Image, list[ScrollText]]:
        """music_layout "banner": the album art fills the screen, with the
        top rows darkened into a banner that the artist (top line) and
        title (second line) run across in the Pixoo's own text, in the
        word clock theme's colors. Names too long for the width scroll."""
        size = self.config.size
        img = self._led_image(image_path, size).copy()
        band = (0, 0, size, _BANNER_HEIGHT)
        img.paste(img.crop(band).point(lambda v: int(v * _BANNER_BRIGHTNESS)), band)
        artist = (now_playing.subtitle or now_playing.artist).strip()
        title = now_playing.title.strip()
        if self._music_text_case == "upper":
            artist, title = artist.upper(), title.upper()
        dim, main = word_clock.theme_colors(self._clock_theme)
        if artist:
            texts = [(artist, _SCROLL_ROWS[0], dim), (title, _SCROLL_ROWS[1], main)]
        else:
            texts = [(title, sum(_SCROLL_ROWS) // 2, main)]
        return img, texts

    def _caption_music_frame(
        self, now_playing: NowPlaying, image_path: Path
    ) -> Image.Image | Animation:
        """music_layout "caption": the album art 48x48 at the top, centered
        on black, with the artist in small grey letters and the title in
        larger white ones underneath, both in capitals. A name too wide
        for the screen scrolls: then this is an animation that loops."""
        size = self.config.size
        base = Image.new("RGB", (size, size))
        base.paste(self._led_image(image_path, _CAPTION_ART), ((size - _CAPTION_ART) // 2, 0))
        artist = small_font.normalize(now_playing.subtitle or now_playing.artist)
        title = word_clock.font_text(now_playing.title)
        # (text, width, top row, color, draw function); the 5x7 font's
        # glyphs have two rows for marks above the letter.
        lines = [
            (
                artist,
                small_font.text_width(artist),
                _CAPTION_ARTIST_Y,
                _CAPTION_ARTIST_COLOR,
                small_font.draw_text,
            ),
            (
                title,
                word_clock.text_width(title) if title else 0,
                _CAPTION_TITLE_Y - 2,
                _CAPTION_TITLE_COLOR,
                word_clock.draw_text,
            ),
        ]
        loops = [width + _CAPTION_SCROLL_GAP for _, width, *_ in lines if width > size]
        # As a fetched GIF (server_host set) the longest line can move one
        # pixel per frame; pushed frame by frame there's a frame limit.
        max_frames = max(loops, default=1) if self.serves_http else _CAPTION_MAX_FRAMES
        count = min(max_frames, max(loops)) if loops else 1
        frames = []
        for index in range(count):
            img = base.copy()
            for text, width, y, color, draw in lines:
                if not text:
                    continue
                if width <= size:
                    draw(img, text, (size - width) // 2, y, color)
                    continue
                # Each scrolling line goes round exactly once per loop.
                loop = width + _CAPTION_SCROLL_GAP
                x = -round(index * loop / count)
                draw(img, text, x, y, color)
                draw(img, text, x + loop, y, color)
            frames.append(img)
        if count == 1:
            return frames[0]
        step = max(loops) / count
        return frames, max(1, round(1000 * step / _CAPTION_SCROLL_SPEED))

    def _slides_music_frames(self, now_playing: NowPlaying, image_path: Path) -> Animation:
        """music_layout "slides": the album art full screen, then the
        artist and title full screen on black in two colors picked from
        the album art (title the most vivid), as one looping animation."""
        size = self.config.size
        cover = self._led_image(image_path, size)
        title_color, artist_color = _text_colors(cover)
        up = self._music_text_case == "upper"
        artist = (now_playing.subtitle or now_playing.artist).strip()
        title = now_playing.title.strip()
        # Share the lines: the title first gets what it needs (leaving
        # the artist at least two), then the artist, then the title again.
        title_lines = word_clock.fit_text(title, _SLIDES_LINES - 2, size, up) if title else []
        artist_lines = (
            word_clock.fit_text(artist, _SLIDES_LINES - max(1, len(title_lines)), size, up)
            if artist
            else []
        )
        title_lines = (
            word_clock.fit_text(title, _SLIDES_LINES - len(artist_lines), size, up) if title else []
        )
        lines = [(t, artist_color) for t in artist_lines] + [(t, title_color) for t in title_lines]
        text = _text_slide(lines, size, _SLIDES_MAX_GAP)
        unit = math.gcd(_SLIDES_ART_SECONDS, _SLIDES_TEXT_SECONDS)
        frames = [cover] * (_SLIDES_ART_SECONDS // unit) + [text] * (_SLIDES_TEXT_SECONDS // unit)
        return frames, unit * 1000

    def _info_frames(self, now_playing: NowPlaying, image_path: Path) -> Image.Image | Animation:
        """The "info" layouts: the picture full screen, then its details
        (see _info_texts) full screen on black, as one looping animation.
        Names too wide for the screen scroll when the Pixoo fetches the
        animation itself (server_host); pushed picture by picture there
        can't be enough frames for that, so they wrap instead."""
        size = self.config.size
        cover = self._led_image(image_path, size)
        first, second = _text_colors(cover)
        up = self._music_text_case == "upper"
        # The title - or the series' name - gets the most vivid color.
        colors = [first, second, _INFO_THIRD_COLOR]
        if now_playing.media_type == "music":
            colors[:2] = second, first
        lines = [
            (text, color)
            for raw, color in zip(_info_texts(now_playing), colors)
            if (text := word_clock.font_text(raw, up))
        ]
        if not lines:
            return cover
        if not self.serves_http:
            needed = [len(word_clock.fit_text(text, 99, size, up)) for text, _ in lines]
            given = [1] * len(lines)
            # Share out the screen's lines one at a time.
            while sum(given) < _SLIDES_LINES and given != needed:
                short = [i for i in range(len(lines)) if given[i] < needed[i]]
                given[min(short, key=lambda i: given[i])] += 1
            wrapped = [
                (part, color)
                for (text, color), count in zip(lines, given)
                for part in word_clock.fit_text(text, count, size, up)
            ]
            unit = math.gcd(_SLIDES_ART_SECONDS, _SLIDES_TEXT_SECONDS)
            return (
                [cover] * (_SLIDES_ART_SECONDS // unit)
                + [_text_slide(wrapped, size, _SLIDES_MAX_GAP)] * (_SLIDES_TEXT_SECONDS // unit)
            ), unit * 1000
        loops = [
            width + _CAPTION_SCROLL_GAP
            for text, _ in lines
            if (width := word_clock.text_width(text)) > size
        ]
        still = _text_slide(lines, size, _INFO_GAP)
        if not loops:
            return [cover] * _SLIDES_ART_SECONDS + [still] * _SLIDES_TEXT_SECONDS, 1000
        art = [cover] * (_SLIDES_ART_SECONDS * 1000 // _INFO_FRAME_MS)
        step = max(1.0, max(loops) / _INFO_MAX_SCROLL_FRAMES)
        scroll = [
            _text_slide(lines, size, _INFO_GAP, round(index * step))
            for index in range(1, math.ceil(max(loops) / step))
        ]
        hold = [still] * round(_INFO_HOLD_SECONDS * 1000 / _INFO_FRAME_MS)
        return art + hold + scroll + hold, _INFO_FRAME_MS

    def _fits_unscrolled(self, artist: str, title: str) -> bool:
        """Whether artist and title fit the top half's three lines of the
        clock font without being cut short."""
        size = self.config.size
        needed = len(word_clock.fit_text(artist, 99, size)) + len(
            word_clock.fit_text(title, 99, size)
        )
        # A word longer than a line gets broken mid-word - scroll it instead.
        per_line = word_clock.chars_per_line(size)
        too_long = any(
            len(word) > per_line for word in word_clock.font_text(f"{artist} {title}").split()
        )
        return needed <= 3 and not too_long

    def led_settings(self, size: int) -> LedSettings:
        settings = LedSettings.from_config(self.config)
        if not size == self.config.size == 16:
            # The profiles are for a whole 16x16 screen only.
            settings = dataclasses.replace(settings, pixoo16_profile="legacy")
        return settings

    def _build_led_image(self, img: Image.Image, size: int | None = None) -> tuple:
        """The get_derived_path build callback. Returns (image,
        decision-record) so the text-removal decision (if the stage ran) is
        persisted as a `{cache_key}.json` sidecar next to the cached
        derivative.
        """
        size = size or self.config.size
        rendered = render_led(img, size, self.led_settings(size))
        return rendered.final, rendered.text_decision

    def _led_cache_key(self, size: int | None = None) -> str:
        """Stable hash of every setting that affects _build_led_image's
        output, plus _LED_PIPELINE_VERSION - so changing a setting (or the
        pipeline's own logic) invalidates the cached derivative, and
        unrelated instances/settings never collide on the same file.
        """
        size = size or self.config.size
        spec = dataclasses.asdict(self.led_settings(size))
        if not size == self.config.size == 16:
            del spec["pixoo16_profile"]
        spec.update(version=_LED_PIPELINE_VERSION, size=size)
        return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]

    def _post(self, payload: dict) -> dict:
        """Send one command; returns the device's JSON reply ({} if none)."""
        response = requests.post(self._url, json=payload, timeout=5)
        response.raise_for_status()
        try:
            reply = response.json()
        except ValueError:
            return {}
        if not isinstance(reply, dict):
            return {}
        code = reply.get("error_code", 0)
        if code not in (0, "0"):
            raise OSError(f"Pixoo rejected {payload['Command']} (error_code={code})")
        return reply


class Pixoo16Output(PixooOutput):
    """The Pixoo 16x16: the same device protocol, but its own config section
    with only the settings that work on it."""

    name = "pixoo16"
    config_class = Pixoo16Config

    def __init__(self, config: Pixoo16Config, cache: ImageCache):
        settings = {f.name: getattr(config, f.name) for f in dataclasses.fields(config)}
        super().__init__(PixooConfig(size=16, **settings), cache)


def _info_texts(now_playing: NowPlaying) -> list[str]:
    """What the "info" layouts write, top to bottom ("" = unknown): artist,
    title and album; a film's title and year; or a series' name, the
    episode's title and s01e01."""
    title = now_playing.title
    if now_playing.media_type == "music":
        return [now_playing.subtitle or now_playing.artist, title, now_playing.album]
    if now_playing.media_type == "movie":
        return [title, str(now_playing.year or "")]
    subtitle = now_playing.subtitle.strip()
    match = _EPISODE_SUBTITLE_RE.match(subtitle)
    if not match:
        # Some sources don't know the numbers, only the episode's title.
        return [title, subtitle, ""]
    season, episode, name = match.groups()
    return [title, name or "", f"s{int(season):02d}e{int(episode):02d}"]


def _text_slide(
    lines: list[tuple[str, tuple[int, int, int]]], size: int, max_gap: int, scrolled: int = 0
) -> Image.Image:
    """Lines of (text, color) in the 5x7 font, centered on black. Lines too
    wide for the screen start at its left edge and are moved `scrolled`
    pixels to the left, going round at most once."""
    img = Image.new("RGB", (size, size))
    glyph_height = 9  # marks above the letter included
    gap = 0
    if len(lines) > 1:
        gap = min(max_gap, (size - len(lines) * glyph_height) // (len(lines) - 1))
    y = (size - len(lines) * glyph_height - (len(lines) - 1) * gap) // 2
    for text, color in lines:
        width = word_clock.text_width(text)
        if width <= size:
            word_clock.draw_text(img, text, (size - width) // 2, y, color)
        else:
            loop = width + _CAPTION_SCROLL_GAP
            x = -min(scrolled, loop)
            word_clock.draw_text(img, text, x, y, color)
            word_clock.draw_text(img, text, x + loop, y, color)
        y += glyph_height + gap
    return img


def _text_colors(cover: Image.Image) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Two text colors from the album art for a black background: (the
    most vivid, the one most different from it), both brightened
    to read well. Art without real color gives white and grey."""

    def vividness(color: tuple[int, int, int]) -> float:
        high, low = max(color), min(color)
        return (high - low) / 255 if high else 0.0

    def brightened(color: tuple[int, int, int]) -> tuple[int, int, int]:
        high = max(color)
        if high >= _SLIDES_MIN_BRIGHTNESS:
            return color
        scale = _SLIDES_MIN_BRIGHTNESS / max(1, high)
        return (
            min(255, round(color[0] * scale)),
            min(255, round(color[1] * scale)),
            min(255, round(color[2] * scale)),
        )

    colors = [c for c in dominant_colors(cover, 8) if vividness(c) >= 0.2 and max(c) >= 40]
    if not colors:
        return _SLIDES_FALLBACK
    colors.sort(key=vividness, reverse=True)
    first = brightened(colors[0])

    def distance(color: tuple[int, int, int]) -> int:
        return sum(abs(a - b) for a, b in zip(first, color))

    others = sorted((brightened(c) for c in colors[1:]), key=distance, reverse=True)
    if others and distance(others[0]) >= 120:
        return first, others[0]
    # Only one real color: the artist gets a dimmer shade of it.
    return first, (first[0] * 3 // 5, first[1] * 3 // 5, first[2] * 3 // 5)


def _encode_gif(frames: list[Image.Image], speed: int) -> bytes:
    """frames as a looping GIF, speed milliseconds each, with one palette
    for all of them (LED frames have few colors, so it's exact).

    A Pixoo64 showed frames of 12 s and 4 s for only about 3 s each, so all
    frames in the file are equally long and at most _GIF_MAX_FRAME_MS.
    Pillow would merge repeated frames into one long one; to stop that, the
    top left pixel of every other repeat is one step off in blue."""
    repeats = math.ceil(speed / _GIF_MAX_FRAME_MS)
    width, height = frames[0].size
    strip = Image.new("RGB", (width, height * len(frames)))
    for index, frame in enumerate(frames):
        strip.paste(frame, (0, index * height))
    palette = strip.quantize(
        colors=256 - _GIF_SPARE_COLORS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    # Only the colors in use: Pillow writes the whole list again for each frame.
    colors = (palette.getpalette() or [])[: 3 * (256 - _GIF_SPARE_COLORS)]
    spare: dict[int, int] = {}  # palette index -> index of the color one step off
    indexed: list[Image.Image] = []
    for i in range(len(frames)):
        image = palette.crop((0, i * height, width, (i + 1) * height))
        corner = image.getpixel((0, 0))
        assert isinstance(corner, int)
        if corner not in spare and len(spare) < _GIF_SPARE_COLORS:
            spare[corner] = len(colors) // 3
            red, green, blue = colors[3 * corner : 3 * corner + 3]
            colors += [red, green, blue ^ 1]
        for _ in range(repeats):
            shown = image
            if indexed and indexed[-1].tobytes() == image.tobytes() and corner in spare:
                shown = image.copy()
                shown.putpixel((0, 0), spare[corner])
            indexed.append(shown)
    for image in indexed:
        image.putpalette(colors)
    out = io.BytesIO()
    indexed[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=indexed[1:],
        duration=round(speed / repeats),
        loop=0,
        optimize=False,
        disposal=1,
    )
    return out.getvalue()


def _save_preview(image: Image.Image, path: Path) -> None:
    """Save a 512×512 nearest-neighbour upscale — shows exactly what the LED sees."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.resize((512, 512), Image.Resampling.NEAREST).save(path, format="PNG")
    except Exception:
        logger.warning("Could not save Pixoo preview to %s", path)
