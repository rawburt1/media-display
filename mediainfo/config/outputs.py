"""Config dataclasses for `outputs.*` plugins."""

from __future__ import annotations

import dataclasses
from typing import Any, Dict, List

import pydantic


@dataclasses.dataclass
class _OutputFilterMixin:
    """Optional per-output content filter fields.

    All fields default to "no restriction" so existing configs that omit
    them keep their current behaviour unchanged.

    Rule evaluation order (first failing rule blocks the output):
      1. deny_media_types  — block if media_type is in the list
      2. deny_sources      — block if source is in the list
      3. allow_media_types — block if non-empty AND media_type not in list
      4. allow_sources     — block if non-empty AND source not in list
      5. active_hours      — block if current local time is outside window

    deny always beats allow.  active_hours wraps around midnight, e.g.
    "22:00-06:00" means active from 22:00 through 06:00 the next morning.
    """

    allow_media_types: list = dataclasses.field(default_factory=list)
    deny_media_types: list = dataclasses.field(default_factory=list)
    allow_sources: list = dataclasses.field(default_factory=list)
    deny_sources: list = dataclasses.field(default_factory=list)
    # When True, send the output to idle whenever the current media is
    # blocked by the rules above.  When False (default), the output simply
    # keeps showing whatever it last received.
    idle_when_filtered: bool = False
    # "HH:MM-HH:MM" local-time window during which this output is active.
    # Leave empty (default) for always-on.
    active_hours: str = ""
    # Cosmetic display name for this instance, shown instead of "#2" etc.
    # in the config UI when a type has multiple instances - has no effect
    # on behavior. Purely a UI convenience, not related to filtering.
    label: str = ""


@dataclasses.dataclass
class _PixooSharedConfig(_OutputFilterMixin):
    """Settings that mean the same on every Divoom Pixoo, whatever its size."""

    enabled: bool = False
    ip: str = ""
    # Optional image transforms applied before the image is sent to the
    # display.  See config.example.yaml for the full list of available
    # transforms and their parameters.
    transforms: list = dataclasses.field(default_factory=list)
    # When set, save a 512×512 nearest-neighbour preview of the final image
    # here after each update (useful for visual QA).
    preview_path: str = ""
    # Turn the panel off during this daily window ("HH:MM-HH:MM", wraps
    # midnight, e.g. "23:00-07:00") and back on outside it. Unlike
    # active_hours (which switches to idle content), this actually powers
    # the LED matrix down. Empty = always on.
    screen_off_hours: str = ""
    # Daily brightness windows, one "HH:MM-HH:MM=<level>" string per entry
    # (e.g. "08:00-20:00=90", "20:00-08:00=15"). First matching window
    # wins; outside all windows the brightness is left alone. Level is
    # the Pixoo's native 0-100 range.
    brightness_schedule: list = dataclasses.field(default_factory=list)
    # How to pick the square crop before downscaling. "automatic" (default)
    # biases toward the top third for portrait sources (where poster faces/
    # titles usually sit) and centers otherwise; "center" always centers;
    # "poster_top" always biases toward the top (a no-op for
    # landscape/square sources). See mediainfo/led_image.py.
    crop_strategy: str = "automatic"
    # Number of colours in the final LED image's palette. Lower = bolder,
    # more "pixel art" blocks of colour; higher = more subtle gradients.
    palette_size: int = 24
    # Dithering applied during palette reduction: "none" (bold, clean
    # blocks - the default), "ordered" (subtle, structured), or
    # "floyd_steinberg" (heavier, can look noisy at 16x16).
    dithering: str = "none"
    # Contrast boost applied before downscaling: "off", "low", "medium"
    # (default, matches this pipeline's original hardcoded boost), "high".
    contrast_boost: str = "medium"
    # Saturation boost applied before downscaling: "off", "low", "medium"
    # (default), "high".
    saturation_boost: str = "medium"
    # Lift brightness on naturally dark source images so they don't render
    # mostly-black on the LEDs. Conservative and capped - see
    # mediainfo/led_image.py.
    dark_image_boost: bool = True
    # When enabled (default), downsample in two stages (LANCZOS to an
    # intermediate size, then nearest-neighbour to the final size) so the
    # result reads as intentional pixel art rather than a blurred photo.
    # When disabled, a single LANCZOS pass produces smoother output.
    pixel_art_mode: bool = True
    # Detect and remove small poster/cover typography (credits, subtitles,
    # track listings) before cropping and downscaling, so it doesn't
    # survive as unreadable noise at 16x16/64x64. Off by default - requires
    # `text_detection_model_path` to point at a locally-provided EAST text-
    # detection model file (not bundled/auto-downloaded). See
    # mediainfo/text_removal.py.
    text_detection_enabled: bool = False
    # Path to a frozen_east_text_detection.pb model file (OpenCV's EAST
    # text detector). Required for text_detection_enabled - if missing or
    # unloadable, the text-removal stage is skipped and a warning is
    # logged, same as if this were left disabled.
    text_detection_model_path: str = ""
    # Remove small/non-essential detected text (credits, subtitles, track
    # listings).
    remove_small_text: bool = True
    # Keep large titles/logos that remain legible at the final LED size
    # instead of removing them like small text.
    preserve_large_logos: bool = True
    # How detected text is actually removed: "inpaint" (best quality,
    # falls back to soft_fill if OpenCV is unavailable at removal time),
    # "soft_fill" (Pillow-only blurred local fill, no extra dependency),
    # or "crop_preference" (don't edit pixels - instead nudge the square
    # crop to avoid the text, when there's slack to do so).
    text_removal_method: str = "inpaint"
    # A detected text region larger than this percentage of the image is
    # treated as too big to be a normal logo ("uncertain") and left alone,
    # rather than being classified as a large logo or removed - see
    # mediainfo/text_removal.py's classify_regions().
    max_logo_area_percent: float = 25.0
    # Show the Swedish word clock (the same reading as /ordklocka) while
    # nothing is playing, instead of idle wallpapers or a black screen.
    # The 16x16 frame shows digits instead, hours above minutes (theme and
    # 12h below apply, phrase and letter case don't). Off by default.
    idle_clock: bool = False
    # How the clock looks: "plain" (warm white letters on black) or "neon"
    # (glowing pink and cyan tubes on a dark brick wall, like /ordklocka/neon).
    idle_clock_theme: str = "plain"
    # Read the afternoon the classic way too ("fem i halv tre" at 14:25)
    # instead of digitally ("fjorton tjugofem").
    idle_clock_12h: bool = False


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class PixooConfig(_PixooSharedConfig):
    """`outputs.pixoo`: the Divoom Pixoo64."""

    # LED matrix size in pixels. The 16x16 Pixoo has its own section, see
    # Pixoo16Config; `size: 16` here is still accepted, and is moved there
    # by config_version 4 (see migrations.py).
    size: int = 64
    # Only for `size: 16` entries that haven't been moved to pixoo16.
    pixoo16_profile: str = "legacy"
    # How the clock says :20 and :40 - "tjugo" ("tjugo över tre", "tjugo
    # i fyra") or "halv" ("tio i halv fyra", "tio över halv fyra").
    idle_clock_phrase: str = "tjugo"
    # Letter case of the Pixoo word clock, separately for "Klockan är" and
    # the time: "upper" (default, "KLOCKAN ÄR" / "FEM I HALV TRE") or
    # "sentence" (only the first letter capital: "Klockan är" / "Fem i
    # halv tre").
    idle_clock_header_case: str = "upper"
    idle_clock_time_case: str = "upper"
    # While something is playing, alternate between the artwork and the word
    # clock, this many seconds each (e.g. 60). 0 (default) = off, artwork
    # only. Pixoo64 only; uses the idle_clock_* phrase/theme/12h settings
    # but works whether or not idle_clock itself is on.
    playing_clock_alternate_seconds: int = 0
    # What to show while each kind of media plays: "artwork" (only the
    # picture), "alternate" (picture and word clock take turns,
    # playing_clock_alternate_seconds each - 60 if that is 0), "clock" (only
    # the word clock) or "auto" (default: "alternate" if
    # playing_clock_alternate_seconds is set and the kind is in
    # playing_clock_alternate_media_types, else "artwork"). The clock modes
    # are Pixoo64 only.
    music_display: str = "auto"
    movie_display: str = "auto"
    episode_display: str = "auto"
    # Older setting, used only by "auto" above: which media types alternate
    # with the clock - any of "music", "movie", "episode". Default: all.
    playing_clock_alternate_media_types: list = dataclasses.field(
        default_factory=lambda: ["music", "movie", "episode"]
    )
    # Show only the word clock, also while something is playing - no
    # artwork at all (overrides playing_clock_alternate_seconds and
    # music_layout). Uses the idle_clock_* look settings. Pixoo64 only.
    clock_only: bool = False
    # How music is shown: "full" (default) = album art fills the screen;
    # "split" = artist and song title in the word clock's font and theme
    # (idle_clock_theme) across the top half, the album art shrunk into the
    # bottom left quarter and a round clock in the bottom right. Artist and
    # title too long for three lines scroll across the top instead (the
    # Pixoo's own scrolling text, in the theme's colors). "banner" = the
    # album art fills the screen, with artist and title on a dark banner
    # across the top two lines (the Pixoo's own text, scrolling when too
    # long). "caption" = the album art 48x48, centered on black, with the
    # artist (5-pixel grey capitals) and title (7-pixel white capitals)
    # underneath; names too wide for the screen scroll. "slides" = the album
    # art full screen for 12 s, then artist and title full screen for 4 s in
    # colors from the album art (long names wrap). "info" = like "slides",
    # but artist, title and album on a line each; long names scroll with
    # server_host set, else wrap. Pixoo64 only.
    music_layout: str = "full"
    # How movies and TV series are shown: "full" (default) = the picture
    # fills the screen; "info" = the picture for 12 s, then the details -
    # the movie's title and year, or the series, episode title and season
    # and episode (s01e01). Long names as in music_layout "info". Pixoo64
    # only.
    movie_layout: str = "full"
    episode_layout: str = "full"
    # Keep the first picture shown for a song, movie or episode (usually the
    # player's own cover or poster) until something else plays, instead of
    # rotating between all pictures found.
    keep_first_image: bool = False
    # How the split, banner, slides and info layouts (also of movies and
    # series) write names: "upper" (default, all
    # capitals) or "written" (as the names are written, e.g. "Here Comes
    # the Sun", "ABBA").
    music_text_case: str = "upper"
    # Which font the split layout writes artist and title in: "clock"
    # (default; the word clock's letters and theme, the Pixoo's own text
    # only for names too long to fit, which scroll) or "pixoo" (always the
    # Pixoo's own text - every character, still when it fits, scrolling
    # when not; flat color, no neon glow, two lines).
    music_text_font: str = "clock"
    # This machine's LAN address (Pixoo64). When set, animations (the
    # caption layout's scrolling, the slides) are served as a GIF on the
    # shared HTTP server (config.http) for the Pixoo to fetch itself -
    # fast, so scrolling can move one pixel at a time. Empty: animations
    # are pushed frame by frame, slower and with coarser scrolling steps.
    server_host: str = ""


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class Pixoo16Config(_PixooSharedConfig):
    """`outputs.pixoo16`: the Divoom Pixoo 16x16. Only what works on a screen
    that small - no word clock, music layouts or animations."""

    # How artwork is redrawn as 16x16 pixel art: "legacy" (default, the
    # same processing as the Pixoo64), "auto" (picks the best profile per
    # image) or one fixed profile - see mediainfo/imaging/pixoo16.py.
    pixoo16_profile: str = "legacy"


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class WebConfig(_OutputFilterMixin):
    enabled: bool = False
    transforms: list = dataclasses.field(default_factory=list)
    # Image-change transition variants to exclude, e.g. [slide-left, zoom].
    # All variants (fade, slide-left, slide-right, slide-up, slide-down,
    # zoom) are used by default, picked at random per image change.
    transition_exclude: list = dataclasses.field(default_factory=list)
    # Show the Swedish word clock (also always available at /ordklocka)
    # full-screen instead of idle wallpapers/blank screen while nothing
    # is playing. Off by default.
    idle_clock: bool = False
    # Which clock idle_clock shows: "words" (the word clock grid, also at
    # /ordklocka), "split_flap" (an old railway departure board whose
    # flaps rattle to each word, also at /ordklocka/tavla), "matrix"
    # (code rain that writes the words, /ordklocka/matrix), "neon"
    # (/ordklocka/neon), "fridge_magnets" (/ordklocka/magneter), "bus_sign"
    # (/ordklocka/buss), "teletext" (/ordklocka/texttv), "letter_tiles"
    # (/ordklocka/brickor), "embroidery", "counter_drums", "balloons",
    # "constellations", "typographic", "terminal", "e_paper", "art",
    # "narrative", "swiss", "zen", "brutalist", "nixie", "led_matrix",
    # "waves", "word_cloud", "poetic", "day_line", "calendar", "circadian",
    # "pixel", "chalkboard", "sand", "roller_bands", "newspaper",
    # "screensaver", "perspective", "calligraphy", "variable_font",
    # "cut_outs" or "mechanical_flip" - see config.example.yaml for their
    # pages.
    idle_clock_style: str = "words"
    # Read the afternoon the classic way too ("fem i halv tre" at 14:25)
    # instead of digitally ("fjorton tjugofem") on the idle clock. The
    # clock pages themselves have a 12 h / 24 h toggle in their panel.
    idle_clock_12h: bool = False
    # No longer used (the weather word clock was removed). Still accepted
    # so existing configs that set it keep loading; it is ignored.
    weather_entity: str = ""


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class AutoRotateConfig:
    """Cycles the themes output between named presets - each a subset of
    the currently enabled themes - instead of always showing every
    enabled theme's data at once. Every enabled theme's CSS/JS still
    loads and its prepare() still runs every tick unchanged (see
    ThemesOutput._prepare_themes) - only which themes' payload entries
    actually reach the browser is filtered by the currently active
    preset, so rotating is instant with no re-computation.

    Off by default (enabled=False, or enabled with no presets) - the
    output falls back to its pre-auto-rotate behavior of showing every
    enabled theme simultaneously, unaffected."""

    enabled: bool = False
    # Seconds between rotating to the next preset.
    interval_seconds: int = 60
    # preset name -> either a plain list of theme names (e.g. {"minimal":
    # ["color_palette"]} - unconditioned, participates in timer rotation),
    # or {"themes": [...], "when": [...]} (conditioned - pinned active
    # whenever the current media type is in `when`, never rotated away
    # from - see ThemesOutput._current_preset_name()). Deliberately a raw
    # dict here, not validated (mirrors ThemesConfig.themes above) -
    # mediainfo.config.outputs.parse_presets() validates the actual
    # shape, called once from ThemesOutput.__init__. A preset naming an
    # unknown or disabled theme is accepted (just never produces a
    # payload entry, same as any unrequested theme).
    presets: Dict[str, Any] = dataclasses.field(default_factory=dict)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class AutoRotatePresetConfig:
    """One named theme group - see AutoRotateConfig.presets."""

    themes: List[str] = dataclasses.field(default_factory=list)
    # User-facing media types that auto-activate and pin this preset:
    # "music", "movie", "episode", "idle" (nothing playing / idle
    # wallpaper - see ThemesOutput's _IDLE_MEDIA_TYPE_ALIAS for how this
    # maps onto NowPlaying's actual internal "wallpaper" media_type).
    # Empty (the default) means an ordinary timer-rotation-pool preset,
    # exactly like every preset before this field existed.
    when: List[str] = dataclasses.field(default_factory=list)


def parse_presets(raw: Dict[str, Any]) -> Dict[str, AutoRotatePresetConfig]:
    """Parse AutoRotateConfig.presets' raw dict into real
    AutoRotatePresetConfig instances. Each value is either a plain list of
    theme names (today's shape, always unconditioned) or a
    {"themes": [...], "when": [...]} mapping. Preserves the input's
    declaration order - relied on by ThemesOutput for rotation order and
    for "first preset wins" when two presets' `when` overlap."""
    result: Dict[str, AutoRotatePresetConfig] = {}
    for name, value in (raw or {}).items():
        if isinstance(value, list):
            result[name] = AutoRotatePresetConfig(themes=value)
        else:
            result[name] = AutoRotatePresetConfig(**(value or {}))
    return result


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class ThemesConfig(_OutputFilterMixin):
    """A completely separate display from `web` (its own page, at the
    /themes path) that layers selectable, combinable visual effects
    ("Display Themes" - see mediainfo/themes/) on top of the current
    artwork/metadata. Themes enabled at once render simultaneously into
    one combined look, not as alternate single-active skins - see
    mediainfo/outputs/themes.py."""

    enabled: bool = False
    transforms: list = dataclasses.field(default_factory=list)
    # Image-change transition variants to exclude - see WebConfig above.
    transition_exclude: list = dataclasses.field(default_factory=list)
    # One entry per theme, keyed by theme name (e.g. {"glow": {"enabled":
    # true, "intensity": 0.6}}) - deliberately a raw dict, not validated
    # here (mirrors `transforms: list` above): each theme's own config
    # dataclass (mediainfo.config.themes.THEMES_CONFIG_TYPES) validates
    # its own entry via parse_themes(), called from ThemesOutput.__init__.
    themes: dict = dataclasses.field(default_factory=dict)
    # Optionally cycle between named subsets of the enabled themes above,
    # instead of always showing all of them at once - see AutoRotateConfig.
    auto_rotate: AutoRotateConfig = dataclasses.field(default_factory=AutoRotateConfig)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class InfoConfig(_OutputFilterMixin):
    enabled: bool = False
    # Image transforms applied before display. Left empty by default so
    # this output shows artwork at its original (high) resolution, unlike
    # outputs aimed at small physical displays.
    transforms: list = dataclasses.field(default_factory=list)
    # Image-change transition variants to exclude - see WebConfig above.
    transition_exclude: list = dataclasses.field(default_factory=list)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class ConfigUiConfig(_OutputFilterMixin):
    enabled: bool = False
    # "form" (default): the full editable config.yaml form + raw YAML
    # editor. "dashboard": a read-focused status overview of sources/
    # outputs/enrichers with filtering and a per-item connection test -
    # useful for running a second instance (see `label`, since instances
    # now share one HTTP server/port and are told apart by their path
    # prefix instead) dedicated to "is everything working", without write
    # access to config.yaml.
    ui: str = "form"
    # Lets whoever knows it run the music quiz (docs/quiz.md), also from the
    # home network. Empty: the quiz is off.
    quiz_password: str = ""


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class EspDisplayConfig(_OutputFilterMixin):
    enabled: bool = False
    # Panel resolution in pixels - the image is resized server-side to
    # exactly this size (480x480 for the Waveshare ESP32-S3-Touch-LCD-4).
    width: int = pydantic.Field(default=480, ge=16, le=2048)
    height: int = pydantic.Field(default=480, ge=16, le=2048)
    # "contain" shows the whole image with black bars when its shape differs
    # from the panel; "cover" fills the panel and crops the overflow.
    fit: str = "contain"
    # JPEG quality 1-95. Lower = smaller, faster downloads on the device.
    jpeg_quality: int = pydantic.Field(default=85, ge=1, le=95)
    # Show idle wallpapers while nothing plays. Off by default: the device
    # sees state "idle" and can switch its backlight off instead.
    show_idle_images: bool = False
    # Keep the first image shown for a track (usually the source's own
    # cover, e.g. Sonos') until the track changes: no switch to a cover
    # found by the artwork lookups, and no rotation between images.
    keep_first_image: bool = False
    # Show the Swedish word clock while nothing is playing, instead of a dark
    # screen or idle wallpapers. Dark outside active_hours. The other
    # idle_clock_* settings mean the same as on PixooConfig.
    idle_clock: bool = False
    idle_clock_theme: str = "plain"
    idle_clock_12h: bool = False
    idle_clock_phrase: str = "tjugo"
    idle_clock_header_case: str = "upper"
    idle_clock_time_case: str = "upper"
    transforms: list = dataclasses.field(default_factory=list)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class FeedConfig(_OutputFilterMixin):
    enabled: bool = False
    # Feed channel title shown in podcast/RSS apps.
    title: str = "Now Playing"


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class FolderConfig(_OutputFilterMixin):
    enabled: bool = False
    # Directory that mirrors the album art / fanart / posters for whatever
    # is currently playing. Replaced whenever the item changes, and cleared
    # while idle.
    dir: str = "./artwork"
    transforms: list = dataclasses.field(default_factory=list)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class NestHubConfig(_OutputFilterMixin):
    enabled: bool = False
    # IP address of the Google Nest Hub (or other Cast-compatible display).
    device_ip: str = ""
    # This machine's LAN address, so the Nest Hub can fetch the image being
    # cast (Cast devices load media via HTTP URL, not a direct push) from
    # the shared HTTP server (config.http) - not a bind address itself, so
    # it survives the config_version 2 host/port cleanup that removed every
    # other per-output host/port field (see mediainfo/config/migrations.py).
    server_host: str = ""
    transforms: list = dataclasses.field(default_factory=list)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class UlanziConfig(_OutputFilterMixin):
    enabled: bool = False
    # IP address of the Ulanzi TC001 (or other AWTRIX3 device).
    device_ip: str = ""
    # Name of the AWTRIX3 "custom app" used to show now-playing text.
    app_name: str = "now_playing"
    # Optional HTTP basic auth, if configured in AWTRIX3's settings.
    username: str = ""
    password: str = ""
    # Turn the matrix off during this daily window ("HH:MM-HH:MM", wraps
    # midnight, e.g. "23:00-07:00") and back on outside it, via AWTRIX3's
    # /api/power. Empty = always on.
    screen_off_hours: str = ""
    # Daily brightness windows, one "HH:MM-HH:MM=<level>" string per entry
    # (e.g. "08:00-20:00=180", "20:00-08:00=10"). First matching window
    # wins; outside all windows the brightness is left alone. Level is
    # AWTRIX3's native 0-255 range, applied via /api/settings BRI - only
    # effective while AWTRIX3's own auto-brightness (ABRI) is off.
    brightness_schedule: list = dataclasses.field(default_factory=list)


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class MqttConfig(_OutputFilterMixin):
    """Spike: this is the first config dataclass converted from plain
    @dataclasses.dataclass to pydantic's dataclass integration (roadmap
    item 4 - evaluating Pydantic for config validation), kept deliberately
    small in scope. It stays a stdlib-compatible dataclass - dataclasses.
    fields(MqttConfig) still works unchanged, so config_schema.py's schema
    generation and health.py's config_detail_fields() need no changes -
    but construction now raises pydantic.ValidationError (with per-field,
    human-readable messages) instead of a generic TypeError on a bad
    type, an out-of-range value, or an unknown/typo'd key (extra="forbid"
    restores - and improves on - the implicit rejection stdlib dataclasses
    already gave for typo'd keys).
    """

    enabled: bool = False
    # Hostname or IP of the MQTT broker.
    host: str = "localhost"
    port: int = pydantic.Field(default=1883, ge=1, le=65535)
    # Topic to publish now-playing events to.
    topic: str = "mediainfo/now_playing"
    # MQTT client identifier (must be unique per broker connection).
    client_id: str = "mediainfo"
    # Optional broker credentials (leave blank if auth is not configured).
    username: str = ""
    password: str = ""
    # QoS level: 0 = at most once, 1 = at least once, 2 = exactly once.
    qos: int = pydantic.Field(default=0, ge=0, le=2)
    # Retain the last published message so new subscribers immediately see
    # the current state.
    retain: bool = True
    # Publish Home Assistant MQTT discovery messages on every (re)connect,
    # so a "mediainfo" device with now-playing sensors appears in HA
    # automatically - no YAML needed on the HA side. Requires HA's MQTT
    # integration with discovery enabled (its default). Also publishes an
    # availability topic (<topic>/availability) with a last-will, so the
    # entities show "unavailable" in HA when this process goes away.
    ha_discovery: bool = False
    # Topic prefix HA listens on for discovery messages - only change it
    # if your HA instance uses a non-default discovery_prefix.
    ha_discovery_prefix: str = "homeassistant"


@pydantic.dataclasses.dataclass(config=pydantic.ConfigDict(extra="forbid"))
class VideoOutputConfig(_OutputFilterMixin):
    enabled: bool = False
    # Primary video source: "pexels" or "pixabay".
    source: str = "pexels"
    # Comma-separated search queries; one is chosen at random per refresh.
    queries: str = "nature,ocean,mountains"
    # How often (seconds) to fetch a fresh video batch while idle.
    refresh_interval_seconds: int = 3600
    # Number of videos to request per batch (Pixabay caps at 20).
    batch_size: int = 15
    # API key for https://www.pexels.com/api/
    pexels_api_key: str = ""
    # API key for https://pixabay.com/api/docs/ (used when source = "pixabay")
    pixabay_api_key: str = ""
    # Image-change transition variants to exclude - see WebConfig above.
    transition_exclude: list = dataclasses.field(default_factory=list)


# Registry mapping config section names to their dataclass types. Adding a
# new output starts here.
OUTPUT_CONFIG_TYPES: dict[str, type] = {
    "config": ConfigUiConfig,
    "esp_display": EspDisplayConfig,
    "feed": FeedConfig,
    "folder": FolderConfig,
    "info": InfoConfig,
    "mqtt": MqttConfig,
    "nest_hub": NestHubConfig,
    "pixoo": PixooConfig,
    "pixoo16": Pixoo16Config,
    "themes": ThemesConfig,
    "ulanzi": UlanziConfig,
    "video": VideoOutputConfig,
    "web": WebConfig,
}
