"""What each running Pixoo shows, for the config UI's comparison of the same
picture on a 16x16 and a 64x64 screen. Read-only: nothing here downloads,
writes a file or touches a device.
"""

from __future__ import annotations

import dataclasses
import io
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from mediainfo.config import Pixoo16Config, PixooConfig
from mediainfo.imaging.led_render import LedSettings, render_led
from mediainfo.imaging.pixoo16 import load_pin

SIZES = (16, 64)

# Picture states. Only READY comes with a picture.
READY = "ready"
WAITING = "waiting"  # something is playing, its picture isn't here yet
UNAVAILABLE = "unavailable"
HIDDEN = "hidden"  # a song, while Hitster-safe mode is on

ScreenKey = Tuple[str, int]  # output type, index among its running instances


@dataclasses.dataclass(frozen=True)
class ShownPicture:
    identity: tuple
    path: Path


class PictureHolder:
    """The latest picture given to one output, before LED scaling."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._picture: Optional[ShownPicture] = None
        self._version = 0

    def set(self, picture: Optional[ShownPicture]) -> None:
        with self._lock:
            if picture != self._picture:
                self._picture = picture
                self._version += 1

    def get(self) -> Tuple[Optional[ShownPicture], int]:
        with self._lock:
            return self._picture, self._version


@dataclasses.dataclass(frozen=True)
class PictureReading:
    state: str
    # Goes up when the output gets another picture.
    version: int
    data: Optional[bytes] = None


@dataclasses.dataclass
class LedPreview:
    size: int
    image: Image.Image
    # None: no such screen is running, so this uses the default settings.
    screen: Optional[ScreenKey]
    profile: str
    # The profile that made the picture: Auto's choice, or `profile` itself.
    used_profile: str
    pinned: bool


class LedScreens:
    def __init__(
        self,
        screens: Dict[ScreenKey, Tuple[int, Any]],
        picture_state: Callable[[int], Tuple[str, Optional[ShownPicture]]],
    ) -> None:
        """`screens`: output index and output per running Pixoo.
        `picture_state`: see Orchestrator.picture_state."""
        self._screens = screens
        self._picture_state = picture_state

    def list(self) -> List[dict]:
        return [
            {
                "type": key[0],
                "instance_index": key[1],
                "label": getattr(output.config, "label", "") or "",
                "size": output.config.size,
                **self._status(key),
            }
            for key, (_, output) in self._screens.items()
        ]

    def size(self, key: ScreenKey) -> Optional[int]:
        """None if no such screen is running."""
        entry = self._screens.get(key)
        return None if entry is None else entry[1].config.size

    def _status(self, key: ScreenKey) -> dict:
        reading, _ = self._current(key)
        return {"state": reading.state, "version": reading.version}

    def _current(self, key: ScreenKey) -> Tuple[PictureReading, Optional[ShownPicture]]:
        index, output = self._screens[key]
        # Version first: if the picture changes in between, the version read
        # is the old one and is found outdated later.
        version = output.shown.get()[1]
        state, picture = self._picture_state(index)
        return PictureReading(state, version), picture

    def read(self, key: ScreenKey) -> PictureReading:
        """The picture file's bytes, if it may be shown and still is the
        current one after reading it."""
        before, picture = self._current(key)
        if picture is None:
            return before
        try:
            data = picture.path.read_bytes()
        except OSError:
            data = None
        after = self.recheck(key, before)
        if after != before:
            return after
        if data is None:
            return PictureReading(UNAVAILABLE, before.version)
        return dataclasses.replace(before, data=data)

    def recheck(self, key: ScreenKey, reading: PictureReading) -> PictureReading:
        """`reading` if it still holds, else the current state without a
        picture. Call right before answering."""
        now, _ = self._current(key)
        if (now.state, now.version) == (reading.state, reading.version):
            return reading
        return now if now.state != READY else PictureReading(WAITING, now.version)

    def default_target(self, size: int, source: ScreenKey) -> Optional[ScreenKey]:
        if self.size(source) == size:
            return source
        return next((k for k, (_, o) in self._screens.items() if o.config.size == size), None)

    def render(self, data: bytes, size: int, target: Optional[ScreenKey]) -> LedPreview:
        """The LED frame `target` would make of this picture - its saved
        picture for it, if there is one."""
        if target is None:
            defaults = Pixoo16Config() if size == 16 else PixooConfig()
            settings = LedSettings.from_config(defaults)
            if size != 16:
                settings = dataclasses.replace(settings, pixoo16_profile="legacy")
        else:
            output = self._screens[target][1]
            settings = output.led_settings(size)
            if size == 16:
                pin = load_pin(output.cache.cache_dir, output.config.ip, data)
                if pin is not None:
                    profile = settings.pixoo16_profile
                    return LedPreview(size, pin, target, profile, profile, True)
        with Image.open(io.BytesIO(data)) as image:
            rendered = render_led(image, size, settings)
        used = settings.pixoo16_profile
        if used == "auto" and rendered.comparison is not None:
            used = rendered.comparison.best
        return LedPreview(size, rendered.final, target, settings.pixoo16_profile, used, False)


def find_led_screens(outputs: List[Any], keys: List[ScreenKey]) -> Dict[ScreenKey, Tuple[int, Any]]:
    return {
        key: (index, output)
        for index, (key, output) in enumerate(zip(keys, outputs))
        if isinstance(getattr(output, "shown", None), PictureHolder)
    }
