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
                 "source", "media_type"}
  /image.jpg   - the current image (baseline JPEG, width x height); 404
                 while idle
  /            - a small status page with a preview and the URLs above
"""

from __future__ import annotations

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
from mediainfo.imaging import text_panel
from mediainfo.models import Artwork, NowPlaying
from mediainfo.imaging.transforms import parse_pipeline
from mediainfo.outputs.base import Output

logger = logging.getLogger(__name__)

IDLE_STATE = "idle"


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

    # -- orchestrator hooks -----------------------------------------------

    def update(self, now_playing: NowPlaying, artwork: Artwork, image_path: Path) -> None:
        # Idle wallpapers are routed to every image output; unless asked
        # to show them, treat them as "nothing playing" so the device can
        # switch its backlight off.
        if now_playing.source == "idle" and not self.config.show_idle_images:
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
        version = hashlib.sha1(jpeg).hexdigest()[:12]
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
        with self._lock:
            return self._version, self._jpeg, self._now_playing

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
            payload = {
                "state": "idle" if version == IDLE_STATE else "playing",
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
