"""From artwork to the frame a Pixoo shows - the one path used by both the
device output (mediainfo/outputs/pixoo.py) and the config UI's preview, so
they agree down to the pixel.

To add a setting: give LedSettings a field with the same name and default as
the config field, and use it in render_led(). The device, the preview and the
device's cache key all go by LedSettings' fields.

No dependency on mediainfo.config, like the rest of the pipeline.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Optional

from PIL import Image

from mediainfo.cache import flatten_transparency
from mediainfo.imaging.led_image import _crop_square, prepare_led_image
from mediainfo.imaging.pixoo16 import Comparison, compare
from mediainfo.imaging.text_removal import maybe_remove_text


@dataclasses.dataclass(frozen=True)
class LedSettings:
    """Every setting that affects the frame, apart from its size."""

    crop_strategy: str = "automatic"
    palette_size: int = 24
    dithering: str = "none"
    contrast_boost: str = "medium"
    saturation_boost: str = "medium"
    dark_image_boost: bool = True
    pixel_art_mode: bool = True
    text_detection_enabled: bool = False
    text_detection_model_path: str = ""
    remove_small_text: bool = True
    preserve_large_logos: bool = True
    text_removal_method: str = "inpaint"
    max_logo_area_percent: float = 25.0
    # Only used for 16x16 frames - one of pixoo16.MODES.
    pixoo16_profile: str = "legacy"

    @classmethod
    def from_config(cls, config: Any) -> LedSettings:
        return cls(**{f.name: getattr(config, f.name) for f in dataclasses.fields(cls)})


@dataclasses.dataclass
class LedRender:
    final: Image.Image
    # The part of the artwork that `final` was made from.
    cropped: Image.Image
    # What text removal did; None if it is off.
    text_decision: Optional[dict]
    # Every 16x16 profile, if they were rendered.
    comparison: Optional[Comparison]


def render_led(
    image: Image.Image, size: int, settings: LedSettings, *, all_profiles: bool = False
) -> LedRender:
    """`all_profiles` renders every 16x16 profile even when the chosen one
    doesn't need it (for comparing them); it never changes `final`."""
    image, decision = maybe_remove_text(
        flatten_transparency(image),
        target_size=size,
        enabled=settings.text_detection_enabled,
        model_path=settings.text_detection_model_path,
        remove_small_text=settings.remove_small_text,
        preserve_large_logos=settings.preserve_large_logos,
        removal_method=settings.text_removal_method,
        max_logo_area_percent=settings.max_logo_area_percent,
        crop_strategy=settings.crop_strategy,
    )
    options: dict[str, Any] = dict(
        crop_strategy=settings.crop_strategy,
        palette_size=settings.palette_size,
        dithering=settings.dithering,
        contrast_boost=settings.contrast_boost,
        saturation_boost=settings.saturation_boost,
        dark_image_boost=settings.dark_image_boost,
        pixel_art_mode=settings.pixel_art_mode,
    )
    mode = settings.pixoo16_profile
    comparison = None
    if size == 16 and (all_profiles or mode != "legacy"):
        comparison = compare(image, **options)
    if comparison is not None and mode != "legacy":
        cropped = comparison.crop
        final = comparison.frames[comparison.best if mode == "auto" else mode]
    else:
        cropped = _crop_square(image, settings.crop_strategy)
        final = prepare_led_image(image, size=size, **options)
    return LedRender(final, cropped, decision, comparison)
