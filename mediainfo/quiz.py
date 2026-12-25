"""An optional music quiz on top of Hitster-safe mode: the host reveals the
playing song step by step on a page of its own, while every ordinary screen
keeps hiding it.

The song is kept here only, in memory, one round at a time. Participants get
answers built field by field from what has been revealed; nothing here is
logged or added to the history, health or MQTT.
"""

from __future__ import annotations

import dataclasses
import secrets
import threading
from typing import Any, Callable, Optional, Tuple

from mediainfo.models import Artwork, NowPlaying

HIDDEN, YEAR, ARTIST, TITLE, COVER = range(5)
UNKNOWN = "Unknown"


class StaleCommand(Exception):
    """The command was for another round or step."""


@dataclasses.dataclass
class _Round:
    # Random, so it says nothing about the song.
    id: str
    identity: tuple
    artist: str
    title: str
    cover: Optional[Artwork]
    year: Optional[int]
    year_from_player: bool
    step: int = HIDDEN


def parse_year(value: Any) -> Optional[int]:
    """None for no year. Raises ValueError unless it is four digits."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if isinstance(value, bool) or not (len(text) == 4 and text.isascii() and text.isdigit()):
        raise ValueError("The year must be four digits")
    return int(text)


class Quiz:
    """Lives as long as the outputs do, through reloads. Safe to use from any
    thread."""

    def __init__(self, protected: Callable[[], bool]) -> None:
        """`protected`: whether Hitster-safe mode is on. Without it, nothing
        is ever revealed."""
        self._protected = protected
        self._lock = threading.Lock()
        self._source: Optional[str] = None  # None: no quiz is running
        # Tells a late answer from an earlier quiz apart.
        self._game = 0
        self._round: Optional[_Round] = None
        self._rounds = 0

    # -- the poll loop ----------------------------------------------------

    def watched(self) -> Optional[Tuple[int, str]]:
        """The running quiz and the source it listens to. Ask before reading
        the source, and pass the first part on to observe()."""
        with self._lock:
            return None if self._source is None else (self._game, self._source)

    def observe(self, game: int, item: Optional[NowPlaying], clean: Callable[[str], str]) -> None:
        """What the source just answered; None if nothing, or no contact."""
        if item is not None and item.media_type != "music":
            item = None
        with self._lock:
            if self._source is None or game != self._game:
                return
            if item is None:
                self._round = None
                return
            if self._round is not None and self._round.identity == item.identity:
                return
            try:
                year = parse_year(item.year)
            except ValueError:
                year = None
            self._rounds += 1
            self._round = _Round(
                id=secrets.token_urlsafe(9),
                identity=item.identity,
                artist=item.subtitle.strip(),
                title=clean(item.title).strip(),
                cover=next(
                    (a for a in item.images if not a.is_artist_photo and not a.is_wordcloud), None
                ),
                year=year,
                year_from_player=year is not None,
            )

    # -- the host ---------------------------------------------------------

    def start(self, source: str) -> None:
        """Turn Hitster-safe mode on first."""
        with self._lock:
            self._game += 1
            self._source, self._round, self._rounds = source, None, 0

    def stop(self) -> None:
        with self._lock:
            self._game += 1
            self._source = self._round = None

    def running(self) -> bool:
        with self._lock:
            return self._source is not None

    def _current(self, round_id: Any, step: Any) -> _Round:
        current = self._round
        if (
            current is None
            or not self._protected()
            or round_id != current.id
            or type(step) is not int
            or step != current.step
        ):
            raise StaleCommand
        return current

    def set_year(self, round_id: Any, year: Any) -> None:
        """Only before anything has been revealed. Raises ValueError for a
        year that isn't one, else StaleCommand."""
        parsed = parse_year(year)
        with self._lock:
            current = self._current(round_id, HIDDEN)
            current.year, current.year_from_player = parsed, False

    def reveal_next(self, round_id: Any, step: Any) -> None:
        """`step`: the one the host sees now, so a second click does nothing."""
        with self._lock:
            current = self._current(round_id, step)
            if current.step == COVER:
                raise StaleCommand
            current.step += 1

    def hide(self) -> None:
        """Start the round over under another id: older commands and cover
        addresses stop working."""
        with self._lock:
            if self._round is not None:
                self._round.step = HIDDEN
                self._round.id = secrets.token_urlsafe(9)

    def host_view(self) -> dict:
        """For the host only. Leaves the song out all the same: the host's
        screen may be seen by the players."""
        with self._lock:
            current = self._round
            return {
                "active": self._source is not None,
                "source": self._source,
                "round": self._rounds,
                "round_id": current.id if current else None,
                "step": current.step if current else HIDDEN,
                "year": current.year if current else None,
                "year_from_player": bool(current and current.year_from_player),
            }

    # -- the participants -------------------------------------------------

    def participant_view(self) -> dict:
        """Exactly what may be shown now, and nothing else."""
        with self._lock:
            if self._source is None or not self._protected():
                return {"active": False}
            current = self._round
            if current is None:
                return {"active": True, "round": self._rounds, "round_id": None, "step": HIDDEN}
            view: dict = {
                "active": True,
                "round": self._rounds,
                "round_id": current.id,
                "step": current.step,
            }
            if current.step >= YEAR:
                view["year"] = str(current.year) if current.year is not None else UNKNOWN
            if current.step >= ARTIST:
                view["artist"] = current.artist or UNKNOWN
            if current.step >= TITLE:
                view["title"] = current.title or UNKNOWN
            if current.step >= COVER:
                view["cover"] = current.cover is not None
            return view

    def cover(self, round_id: str) -> Optional[Artwork]:
        """The round's cover, only while it is revealed."""
        with self._lock:
            current = self._round
            if current is None or not self._protected():
                return None
            return current.cover if current.id == round_id and current.step == COVER else None
