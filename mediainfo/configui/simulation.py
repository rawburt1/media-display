"""Test mode: five made-up situations, run through the same rules and LED
rendering as real playback, on made-up screens.

Nothing here creates an output, reads the config or cache, or uses the
network. Only the delivery result is invented; the rest is computed.
"""

from __future__ import annotations

import dataclasses
import datetime
from types import SimpleNamespace
from typing import Any, List, Optional, Sequence

from PIL import Image, ImageDraw

from mediainfo.config import Pixoo16Config, PixooConfig, UlanziConfig
from mediainfo.configui.led_preview import png_base64
from mediainfo.diagnostics import DELIVERED, IDLE, delivery_state, selection_reason
from mediainfo.display_schedule import DisplaySchedule
from mediainfo.imaging.led_render import LedSettings, render_led
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator_state import route_item
from mediainfo.output_filter import ContentRules

SCENARIO = "demo"
# The made-up clock, so that a schedule gives the same result every time.
DEMO_TIME = datetime.time(20, 0)
_RETRY_SECONDS = 2


@dataclasses.dataclass(frozen=True)
class VirtualScreen:
    name: str
    config: Any
    # 0 for a screen that only shows text.
    size: int


@dataclasses.dataclass(frozen=True)
class _Step:
    title: str
    expect: str
    item: NowPlaying
    cover: Optional[str] = None
    first_screen_offline: bool = False


def _song(name: str, cover: Optional[str], position: float = 30) -> NowPlaying:
    return NowPlaying(
        source="simulated player",
        media_type="music",
        title=f"Song {name}",
        subtitle="Example Artist",
        album="Example Album",
        images=[Artwork(url=f"simulation:{cover}")] if cover else [],
        position_seconds=position,
        duration_seconds=120,
    )


_STEPS = (
    _Step("A song starts", "The song and its cover are shown.", _song("A", "album"), "album"),
    _Step(
        "The next song on the same album",
        "It counts as a new song, although the cover is the same.",
        _song("B", "album", 0),
        "album",
    ),
    _Step(
        "A film takes over",
        "The poster is shown, and nothing is left of the song.",
        NowPlaying(
            source="simulated film player",
            media_type="movie",
            title="Example Film",
            subtitle="2026",
            images=[Artwork(url="simulation:poster")],
            genres=["Science Fiction"],
            position_seconds=1800,
            duration_seconds=7200,
        ),
        "poster",
    ),
    _Step(
        "A song without a cover",
        "Text screens show the song. Picture screens say that there is no picture.",
        _song("C", None),
    ),
    _Step(
        "One screen is offline",
        "The first screen fails and is tried again. The others are not affected.",
        _song("D", "single"),
        "single",
        first_screen_offline=True,
    ),
)
STEP_COUNT = len(_STEPS)


def default_screens() -> List[VirtualScreen]:
    return [
        VirtualScreen("Simulated Pixoo 64", PixooConfig(), 64),
        VirtualScreen("Simulated Pixoo 16", Pixoo16Config(), 16),
        VirtualScreen("Simulated text screen", UlanziConfig(), 0),
    ]


def _picture(name: str) -> Image.Image:
    image = Image.new(
        "RGB", (480, 480), {"poster": "#101830", "single": "#e8c547"}.get(name, "#7a1f3d")
    )
    draw = ImageDraw.Draw(image)
    if name == "poster":
        draw.ellipse((150, 60, 330, 240), fill="#f2efe4")
        draw.polygon([(0, 480), (240, 250), (480, 480)], fill="#3f7fbf")
    elif name == "single":
        draw.rectangle((120, 120, 360, 360), fill="#1c3f60")
    else:
        draw.ellipse((90, 90, 390, 390), fill="#f4a259")
        draw.ellipse((200, 200, 280, 280), fill="#7a1f3d")
    return image


def simulate(
    step: int, now: datetime.time = DEMO_TIME, screens: Optional[Sequence[VirtualScreen]] = None
) -> dict:
    """Step 1 to STEP_COUNT, else ValueError. `now` is the made-up time that
    the screens' schedules go by."""
    if not 1 <= step <= STEP_COUNT:
        raise ValueError("Unknown step")
    current = _STEPS[step - 1]
    item = current.item
    previous = _STEPS[step - 2].item if step > 1 else None
    results = []
    for number, screen in enumerate(screens if screens is not None else default_screens()):
        results.append(
            _on_screen(screen, current, now, offline=current.first_screen_offline and number == 0)
        )
    position, duration = item.position_seconds, item.duration_seconds
    return {
        "simulated": True,
        "scenario": SCENARIO,
        "step": step,
        "steps": STEP_COUNT,
        "title": current.title,
        "expect": current.expect,
        "item": {
            "source": item.source,
            "media_type": item.media_type,
            "title": item.title,
            "subtitle": item.subtitle,
            "genres": list(item.genres),
            "progress": position / duration if position is not None and duration else None,
        },
        "new_item": previous is None or previous.identity != item.identity,
        "screens": results,
    }


def _on_screen(screen: VirtualScreen, step: _Step, now: datetime.time, offline: bool) -> dict:
    config = screen.config
    schedule = DisplaySchedule(getattr(config, "screen_off_hours", ""))
    item, rejection = route_item(ContentRules.from_config(config), [step.item])
    reason = selection_reason(
        SimpleNamespace(config=config, panel_off=schedule.panel_off), item, rejection, now
    )
    selected = reason == "selected"
    lacks_picture = bool(screen.size) and step.cover is None
    state = delivery_state(
        reason,
        failed=offline and selected,
        retry_scheduled=offline and selected,
        pending=False,
        lacks_picture=lacks_picture,
        enriching=False,
        outcome=DELIVERED if selected else IDLE,
    )
    image = None
    if screen.size and step.cover and state == DELIVERED:
        rendered = render_led(_picture(step.cover), screen.size, LedSettings.from_config(config))
        image = png_base64(rendered.final)
    text = None
    if not screen.size and state == DELIVERED:
        text = f"{step.item.subtitle} - {step.item.title}"
    return {
        "name": screen.name,
        "size": screen.size,
        "diagnostics": {
            "selection_reason": reason,
            "delivery_state": state,
            "retry_in_seconds": _RETRY_SECONDS if offline and selected else None,
            "last_success_ago_seconds": None,
        },
        "image": image,
        "text": text,
    }
