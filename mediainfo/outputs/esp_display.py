"""ESP32 display output: serves the current artwork pre-sized for a small
microcontroller screen (e.g. the Waveshare ESP32-S3-Touch-LCD-4, 480x480),
for ESPHome's `online_image` component (or any other firmware) to fetch.

Microcontroller JPEG decoders (JPEGDEC / TJpgDec, which ESPHome uses) can't
decode progressive JPEGs, and resizing a 1500x1500 cover on the device is
slow and memory-hungry - so every image is resized here, server-side, and
re-encoded as a baseline JPEG at exactly the panel's resolution.

Pull-based, so a sleeping/rebooting device never blocks or breaks
orchestration - the device polls a tiny state endpoint and only downloads
the image when the version token changes.

Endpoints served under this output's mount path (/esp_display by default):

  /state       - text/plain: "idle", or a short version token that changes
                 whenever the image does
  /api/state   - JSON: {"state", "version", "title", "artist", "album",
                 "source", "media_type"}; state is "playing", "idle", or
                 "clock" while the idle word clock is showing
  /image.jpg   - the current image (baseline JPEG, width x height); 404
                 while idle
  /            - a small status page with a preview and the URLs above
"""

from __future__ import annotations

import datetime
import hashlib
import io
import logging
import threading
from pathlib import Path
from typing import Hashable, Optional

from flask import Blueprint, Response, jsonify, render_template, request
from PIL import Image, ImageOps

from mediainfo.config import EspDisplayConfig
from mediainfo.display_modes import TEXT
from mediainfo.imaging import text_panel, word_clock
from mediainfo.models import Artwork, NowPlaying
from mediainfo.imaging.transforms import parse_pipeline
from mediainfo.output_filter import outside_active_hours
from mediainfo.outputs.base import Output

logger = logging.getLogger(__name__)

IDLE_STATE = "idle"

# The word clock is drawn for a 64x64 LED matrix, so it is drawn about that
# small here too and enlarged by a whole factor to keep its pixels even.
_CLOCK_MIN_SIZE = 64


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def render_clock(
    reading: word_clock.Reading,
    width: int,
    height: int,
    theme: str,
    header_case: str,
    time_case: str,
) -> Image.Image:
    """The word clock as large as fits, centered on a width x height panel."""
    side = min(width, height)
    scale = max(1, side // _CLOCK_MIN_SIZE)
    small = max(_CLOCK_MIN_SIZE, side // scale)
    clock = word_clock.render(reading, small, theme, header_case, time_case)
    if small > side:
        clock = clock.resize((side, side), Image.Resampling.LANCZOS)
    else:
        clock = clock.resize((small * scale, small * scale), Image.Resampling.NEAREST)
    panel = Image.new("RGB", (width, height))
    panel.paste(clock, ((width - clock.width) // 2, (height - clock.height) // 2))
    return panel


def render_for_panel(image_path: Path, width: int, height: int, fit: str, quality: int) -> bytes:
    """Resize image_path to exactly width x height and return it as a
    baseline (non-progressive) RGB JPEG.

    fit="cover" fills the panel and crops what overflows (centered);
    anything else ("contain") letterboxes onto black so nothing is cut off.
    """
    with Image.open(image_path) as src:
        img = ImageOps.exif_transpose(src).convert("RGB")
    size = (width, height)
    if fit == "cover":
        img = ImageOps.fit(img, size, Image.Resampling.LANCZOS)
    else:
        img = ImageOps.contain(img, size, Image.Resampling.LANCZOS)
        if img.size != size:
            canvas = Image.new("RGB", size, (0, 0, 0))
            canvas.paste(img, ((width - img.width) // 2, (height - img.height) // 2))
            img = canvas
    return _baseline_jpeg(img, quality)


def _baseline_jpeg(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    # progressive=False and no subsampling quirks: plain baseline JPEG is
    # what JPEGDEC on the ESP32 decodes reliably.
    img.save(buf, format="JPEG", quality=quality, progressive=False, optimize=False)
    return buf.getvalue()


def _version_of(jpeg: bytes) -> str:
    return hashlib.sha1(jpeg).hexdigest()[:12]


class EspDisplayOutput(Output):
    name = "esp_display"
    clear_missing_artwork = True
    config_class = EspDisplayConfig
    # Only real album art for music - never a rotated artist photo.
    music_album_art_only = True
    # Show the source's own cover (e.g. Sonos) right away, instead of
    # waiting for enrichment - see Output.early_artwork.
    early_artwork = True
    mode_role = TEXT

    def __init__(self, config: EspDisplayConfig):
        self.config = config
        self.transform_pipeline = parse_pipeline(config.transforms)
        self._lock = threading.Lock()
        self._jpeg: Optional[bytes] = None
        self._version: str = IDLE_STATE
        self._now_playing: Optional[NowPlaying] = None
        # Whether _jpeg is show_item()'s text rather than artwork.
        self._shows_text = False
        self._url_prefix = ""
        self._clock_theme = self._checked("idle_clock_theme", word_clock.THEMES)
        self._clock_phrase = self._checked("idle_clock_phrase", word_clock.PHRASES)
        self._header_case = self._checked("idle_clock_header_case", word_clock.CASES)
        self._time_case = self._checked("idle_clock_time_case", word_clock.CASES)
        # The last drawn clock: what it reads, its version and its JPEG.
        self._clock: Optional[tuple[word_clock.Reading, str, bytes]] = None

    def _checked(self, field: str, choices: tuple[str, ...]) -> str:
        value = getattr(self.config, field)
        if value in choices:
            return value
        logger.warning(
            "outputs.esp_display.%s %r is not one of %s - using %r",
            field,
            value,
            ", ".join(choices),
            choices[0],
        )
        return choices[0]

    # -- orchestrator hooks -----------------------------------------------

    def update(self, now_playing: NowPlaying, artwork: Artwork, image_path: Path) -> None:
        # Idle wallpapers are routed to every image output; unless asked
        # to show them, treat them as "nothing playing" so the device can
        # switch its backlight off. The idle clock goes before wallpapers.
        if now_playing.source == "idle" and (
            self.config.idle_clock or not self.config.show_idle_images
        ):
            self.on_idle()
            return

        if self.config.keep_first_image and now_playing.source != "idle":
            with self._lock:
                shown = self._now_playing
                keep = (
                    self._jpeg is not None
                    and not self._shows_text
                    and shown is not None
                    and shown.identity == now_playing.identity
                )
            if keep:
                # Same track, already showing its first image - keep it.
                return

        # The caller deletes image_path right after update() returns, so
        # render into memory now (a 480x480 JPEG is well under 100 KB).
        jpeg = render_for_panel(
            image_path,
            self.config.width,
            self.config.height,
            self.config.fit,
            self.config.jpeg_quality,
        )
        self._show(jpeg, now_playing, text=False)

    def frame_key(self, now_playing: NowPlaying) -> Hashable:
        return text_panel.lines_for(now_playing)

    def show_item(self, now_playing: NowPlaying) -> None:
        size = (self.config.width, self.config.height)
        image = text_panel.render(size, text_panel.lines_for(now_playing))
        self._show(_baseline_jpeg(image, self.config.jpeg_quality), now_playing, text=True)

    def _show(self, jpeg: bytes, now_playing: NowPlaying, text: bool) -> None:
        version = _version_of(jpeg)
        with self._lock:
            self._jpeg = jpeg
            self._version = version
            self._now_playing = now_playing
            self._shows_text = text
        logger.debug("ESP display image updated: %s (%d bytes)", version, len(jpeg))

    def on_idle(self) -> None:
        with self._lock:
            self._jpeg = None
            self._version = IDLE_STATE
            self._now_playing = None

    # -- HTTP --------------------------------------------------------------

    def snapshot(self) -> tuple[str, Optional[bytes], Optional[NowPlaying]]:
        """What the device should show right now: (version, JPEG, item).
        While idle that is the word clock if it is on, with no item."""
        with self._lock:
            if self._jpeg is None and self._clock_on():
                version, jpeg = self._clock_frame()
                return version, jpeg, None
            return self._version, self._jpeg, self._now_playing

    def _clock_on(self) -> bool:
        return self.config.idle_clock and not outside_active_hours(self.config)

    def _clock_frame(self) -> tuple[str, bytes]:
        """The clock for the current time, drawn when the device asks and
        only again once it reads differently. Call with the lock held."""
        now = _now()
        reading = word_clock.spoken_lines(
            now.hour, now.minute, self._clock_phrase, self.config.idle_clock_12h
        )
        if self._clock is None or self._clock[0] != reading:
            image = render_clock(
                reading,
                self.config.width,
                self.config.height,
                self._clock_theme,
                self._header_case,
                self._time_case,
            )
            jpeg = _baseline_jpeg(image, self.config.jpeg_quality)
            self._clock = (reading, _version_of(jpeg), jpeg)
        return self._clock[1], self._clock[2]

    def build_http_blueprint(self, url_prefix: str, sock=None) -> Blueprint:
        self._url_prefix = url_prefix
        bp = Blueprint("esp_display", __name__)

        @bp.get("/")
        def index():
            version, _jpeg, np = self.snapshot()
            return render_template(
                "esp_display/index.html",
                base=request.host_url.rstrip("/") + url_prefix,
                version=version,
                now_playing=np,
                width=self.config.width,
                height=self.config.height,
            )

        @bp.get("/state")
        def state():
            version, _jpeg, _np = self.snapshot()
            return Response(version, mimetype="text/plain", headers={"Cache-Control": "no-store"})

        @bp.get("/api/state")
        def api_state():
            version, _jpeg, np = self.snapshot()
            if version == IDLE_STATE:
                shown = "idle"
            else:
                shown = "playing" if np else "clock"
            payload = {
                "state": shown,
                "version": version,
                "title": np.title if np else "",
                "artist": np.subtitle if np and np.media_type == "music" else "",
                "album": np.album if np else "",
                "source": np.source if np else "",
                "media_type": np.media_type if np else "",
            }
            resp = jsonify(payload)
            resp.headers["Cache-Control"] = "no-store"
            return resp

        @bp.get("/image.jpg")
        def image():
            version, jpeg, _np = self.snapshot()
            if jpeg is None:
                return "", 404
            return Response(
                jpeg,
                mimetype="image/jpeg",
                headers={"Cache-Control": "no-store", "ETag": f'"{version}"'},
            )

        return bp
