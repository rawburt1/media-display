"""Why an output shows what it shows, as short codes for /health.

Nothing here names what is playing: a song hidden by Hitster-safe mode must
not leak through its explanation.
"""

from __future__ import annotations

import datetime
from typing import Any, Optional

from mediainfo.models import NowPlaying
from mediainfo.output_filter import OUTSIDE_HOURS, filter_reason, outside_active_hours

# Why the output did or didn't get something to show. MEDIA_FILTERED,
# SOURCE_FILTERED and OUTSIDE_HOURS come from output_filter.
SELECTED = "selected"
NO_SOURCE = "no_source"
HIDDEN_MUSIC = "hidden_music"
SCREEN_OFF = "screen_off"

# What then happened on the output.
IDLE = "idle"
WAITING_ARTWORK = "waiting_artwork"
NO_ARTWORK = "no_artwork"
PENDING = "pending"
DELIVERED = "delivered"
RETRYING = "retrying"
FAILED = "failed"


def selection_reason(
    output: Any,
    item: Optional[NowPlaying],
    rejection: Optional[str],
    now: Optional[datetime.time] = None,
) -> str:
    """`item` is what the output's route group plays, and `rejection` why
    the group turned down the highest-priority source instead, if it did."""
    panel_off = getattr(output, "panel_off", None)
    if callable(panel_off) and panel_off(now) is True:
        return SCREEN_OFF
    config = getattr(output, "config", None)
    if outside_active_hours(config, now):
        return OUTSIDE_HOURS
    if item is None:
        return rejection or NO_SOURCE
    return filter_reason(item, config, now) or SELECTED


def delivery_state(
    reason: str,
    *,
    failed: bool,
    retry_scheduled: bool,
    pending: bool,
    lacks_picture: bool,
    enriching: bool,
    outcome: Optional[str],
) -> Optional[str]:
    """None means it isn't known. `outcome` is what the latest finished
    delivery showed: IDLE, NO_ARTWORK or DELIVERED."""
    if reason == SCREEN_OFF:
        return IDLE
    if failed:
        if retry_scheduled:
            return RETRYING
        return PENDING if pending else FAILED
    if reason != SELECTED:
        return IDLE
    if lacks_picture or (outcome == NO_ARTWORK and not pending):
        return WAITING_ARTWORK if enriching else NO_ARTWORK
    if pending:
        return PENDING
    return DELIVERED if outcome == DELIVERED else None
