"""Temporary display modes: a few screens chosen to show music or films in
ways that complement each other, until the mode is set back or the app
restarts.

A mode never starts playback, changes what a screen is allowed to show or
overrides its schedule. It only changes how a chosen screen shows an item of
the matching kind; anything else is shown as usual.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from mediainfo.output_filter import ContentRules

NORMAL = "normal"
MUSIC = "music"
FILM = "film"
MODES = (NORMAL, MUSIC, FILM)
_MEDIA_TYPES = {MUSIC: ("music",), FILM: ("movie", "episode")}

# What a chosen screen does (Output.mode_role).
COVER = "cover"  # album cover or poster, filling the screen
SYMBOL = "symbol"  # a small symbol and a progress bar
TEXT = "text"  # artist, title and album, or title and time left
PAGE = "page"  # the web page: a wide picture and lyrics or a description
# Drawn from the item itself, through Output.show_item().
DRAWN = (SYMBOL, TEXT)
WITHOUT_PICTURE = (*DRAWN, PAGE)

_TYPE_NAMES = {
    "pixoo": "Pixoo 64",
    "pixoo16": "Pixoo 16",
    "esp_display": "ESP32 display",
    "web": "Web display",
}

ScreenKey = Tuple[str, int]  # output type, index among its running instances


def role_for(mode_role: Optional[str], mode: str, media_type: str) -> Optional[str]:
    """How a chosen screen shows `media_type`, or None for as usual."""
    return mode_role if media_type in _MEDIA_TYPES.get(mode, ()) else None


def _effective(config: Any) -> Tuple[frozenset, ...]:
    """A screen's content rules, equal for rules that let the same things
    through: denying what an allow list already leaves out changes nothing."""
    rules = ContentRules.from_config(config)
    result = []
    for allow, deny in (
        (frozenset(rules.allow_media_types), frozenset(rules.deny_media_types)),
        (frozenset(rules.allow_sources), frozenset(rules.deny_sources)),
    ):
        # An empty allow list lets everything through, so keep the two apart
        # when denying leaves nothing of it.
        result += [allow - deny, frozenset()] if allow - deny else [allow, deny]
    return tuple(result)


@dataclasses.dataclass(frozen=True)
class ModeState:
    mode: str = NORMAL
    members: Tuple[ScreenKey, ...] = ()
    # Goes up with every change.
    version: int = 0
    # Why the app itself went back to normal, if it did.
    reason: str = ""


class StaleVersion(Exception):
    """The mode was changed since the caller read it."""


class DisplayModes:
    """The mode in use. Lives as long as the outputs do, through reloads."""

    def __init__(self, outputs: Sequence[Any]) -> None:
        self._lock = threading.Lock()
        self._screens: Dict[ScreenKey, Tuple[int, Any]] = {}
        counts: Dict[str, int] = {}
        for index, output in enumerate(outputs):
            name = getattr(output, "name", None)
            if not isinstance(name, str):
                continue
            number = counts.get(name, 0)
            counts[name] = number + 1
            if isinstance(getattr(output, "mode_role", None), str):
                self._screens[(name, number)] = (index, output)
        # Not 0: a page left open since before a restart must not match.
        self._state = ModeState(version=int(time.time()))
        self._listener: Optional[Callable[[], None]] = None

    def state(self) -> ModeState:
        with self._lock:
            return self._state

    def indices(self, state: ModeState) -> frozenset:
        """The chosen outputs, by index."""
        return frozenset(self._screens[key][0] for key in state.members)

    def screens(self) -> List[dict]:
        return [
            {"type": key[0], "instance_index": key[1], "name": self._name(key)}
            for key in self._screens
        ]

    def _name(self, key: ScreenKey) -> str:
        label = getattr(self._screens[key][1].config, "label", "") or ""
        return label.strip() or f"{_TYPE_NAMES.get(key[0], key[0])} {key[1] + 1}"

    def listen(self, listener: Callable[[], None]) -> None:
        with self._lock:
            self._listener = listener

    def change(self, version: int, mode: str, members: Sequence[ScreenKey]) -> ModeState:
        """All or nothing. Raises StaleVersion, or ValueError with a message
        for the user."""
        if mode not in MODES:
            raise ValueError("Unknown mode")
        # Back to normal needs no screens.
        chosen = () if mode == NORMAL else tuple(members)
        if mode != NORMAL:
            self._check(chosen)
        with self._lock:
            if version != self._state.version:
                raise StaleVersion
            self._state = state = ModeState(mode, chosen, version + 1)
            listener = self._listener
        if listener is not None:
            listener()
        return state

    def _check(self, chosen: Tuple[ScreenKey, ...]) -> None:
        if not chosen:
            raise ValueError("Choose at least one screen")
        if len(set(chosen)) != len(chosen):
            raise ValueError("The same screen was chosen twice")
        if any(key not in self._screens for key in chosen):
            raise ValueError("One of the screens isn't running")
        rules = [_effective(self._screens[key][1].config) for key in chosen]
        for key, other in zip(chosen, rules):
            if other != rules[0]:
                raise ValueError(
                    f"{self._name(chosen[0])} and {self._name(key)} have different content"
                    " filters, so they could show different things. Give them the same"
                    " filters, or choose other screens."
                )

    def carry_over(self, previous: "DisplayModes") -> "DisplayModes":
        """Which of the two to use after a reload: `previous`, if its screens
        are still the same ones with the same filters."""
        before = previous.state()
        same = all(
            key in self._screens and self._screens[key][1] is previous._screens[key][1]
            for key in before.members
        )
        if same and previous._screens.keys() == self._screens.keys():
            try:
                if before.mode != NORMAL:
                    self._check(before.members)
                return previous
            except ValueError:
                pass
        if before.mode != NORMAL:
            self._state = ModeState(
                version=before.version + 1,
                reason="Back to normal: the screens or their filters changed.",
            )
        return self
