"""The config UI's LED preview of what a Pixoo is showing right now, on a
16x16 and a 64x64 screen side by side. See mediainfo/led_screens.py."""

from __future__ import annotations

import base64
import io
import logging
from typing import Any, Callable, Dict, Optional

from flask import Blueprint, Response, jsonify, request
from PIL import Image, UnidentifiedImageError

from mediainfo.cache import flatten_transparency
from mediainfo.led_screens import (
    READY,
    SIZES,
    UNAVAILABLE,
    LedPreview,
    LedScreens,
    PictureReading,
    ScreenKey,
)

logger = logging.getLogger(__name__)

MAX_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 16_000_000


class PictureTooLarge(ValueError):
    """Its message is meant for the user."""


def open_picture(data: bytes) -> Image.Image:
    """Raises PictureTooLarge, or OSError and the like if it isn't a picture."""
    if len(data) > MAX_BYTES:
        raise PictureTooLarge("Image exceeds 12 MiB")
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > MAX_PIXELS:
            raise PictureTooLarge("Image exceeds 16 megapixels")
        return flatten_transparency(image)


def png_base64(image: Image.Image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _key(screens: LedScreens, value: Any) -> ScreenKey:
    """Raises ValueError unless it names a running Pixoo."""
    if isinstance(value, dict):
        key = (value.get("type"), value.get("instance_index"))
        if isinstance(key[0], str) and type(key[1]) is int and screens.size(key) is not None:  # type: ignore[arg-type]
            return key  # type: ignore[return-value]
    raise ValueError("That screen isn't running")


def _targets(screens: LedScreens, source: ScreenKey, body: dict) -> Dict[int, Optional[ScreenKey]]:
    """Which screen to render for in each size. Left out: a running one if
    there is any. null: none, use the default settings."""
    given = body.get("targets", {})
    if not isinstance(given, dict) or not set(given) <= {str(s) for s in SIZES}:
        raise ValueError("Unknown screen size")
    targets: Dict[int, Optional[ScreenKey]] = {}
    for size in SIZES:
        if str(size) not in given:
            targets[size] = screens.default_target(size, source)
        elif given[str(size)] is None:
            targets[size] = None
        else:
            key = _key(screens, given[str(size)])
            if screens.size(key) != size:
                raise ValueError(f"That screen isn't {size}x{size}")
            targets[size] = key
    return targets


def _preview_json(preview: LedPreview) -> dict:
    return {
        "size": preview.size,
        "type": preview.screen[0] if preview.screen else None,
        "instance_index": preview.screen[1] if preview.screen else None,
        "simulated": preview.screen is None,
        "profile": preview.profile,
        "used_profile": preview.used_profile,
        "pinned": preview.pinned,
        "image": png_base64(preview.image),
    }


def compare_current(screens: LedScreens, body: Any) -> dict:
    """Raises ValueError for a screen or size that doesn't exist."""
    if not isinstance(body, dict):
        raise ValueError("A JSON object is required")
    source = _key(screens, body.get("source"))
    targets = _targets(screens, source, body)
    reading = screens.read(source)
    previews = []
    if reading.data is not None:
        try:
            open_picture(reading.data)
            previews = [
                _preview_json(screens.render(reading.data, size, target))
                for size, target in targets.items()
            ]
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            logger.warning("Could not preview the current picture", exc_info=True)
            reading = PictureReading(UNAVAILABLE, reading.version)
        # Rendering takes a while: it may have been hidden or replaced.
        reading = screens.recheck(source, reading) if reading.state == READY else reading
    ready = reading.state == READY and reading.data is not None
    return {
        "ok": True,
        "state": reading.state,
        "version": reading.version,
        "previews": previews if ready else [],
    }


def register_led_preview(bp: Blueprint, get_screens: Callable[[], Optional[LedScreens]]) -> None:
    def answer(payload: dict, status: int = 200) -> Response:
        response = jsonify(payload)
        response.status_code = status
        response.headers["Cache-Control"] = "no-store"
        return response

    @bp.get("/api/preview/pixoo/screens")
    def led_screens():
        screens = get_screens()
        return answer({"ok": True, "screens": screens.list() if screens else []})

    @bp.post("/api/preview/pixoo/current")
    def preview_current_pixoo():
        screens = get_screens()
        try:
            if screens is None:
                raise ValueError("No Pixoo is running")
            return answer(compare_current(screens, request.get_json(silent=True)))
        except ValueError as exc:
            return answer({"ok": False, "error": str(exc)}, 400)
