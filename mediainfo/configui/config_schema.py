"""Form schema generation for the config UI: turns the registered source/
output/enricher/idle config dataclasses into JSON-serializable field
metadata (label, help text, essential/required, widget, choices) that the
client renders into a form - see config_ui.py's module docstring for the
overall design.

Split out of config_ui.py - this module is pure (no Flask, no file I/O,
no ConfigUiOutput state): everything here is either a constant table or a
function of its arguments alone.

Also carries the per-output content-filter helpers (_as_instance_list,
_get_filter_values, _validate_filter_fields, _clean_output_filter_defaults)
since they're part of the same "form data <-> config dataclass" shaping
concern, just for the filter fields specifically (see
_OutputFilterMixin in mediainfo/config/outputs.py) rather than the
per-type scalar fields.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Dict, List, Optional

import pydantic

from mediainfo.config.secrets import is_secret_field
from mediainfo.imaging.pixoo16 import MODES
from mediainfo.config import (
    ENRICHER_CONFIG_TYPES,
    IDLE_CONFIG_TYPES,
    OUTPUT_CONFIG_TYPES,
    SOURCE_CONFIG_TYPES,
    TEXT_ENRICHER_CONFIG_TYPES,
    THEMES_CONFIG_TYPES,
    AlertConfig,
    AuthConfig,
    AutoRotateConfig,
    CacheConfig,
    HistoryConfig,
    LibraryConfig,
    LoggingConfig,
    MediaDataConfig,
    OverridesConfig,
    PostersConfig,
)

# Filter fields live on _OutputFilterMixin (inherited by every output config).
# They are handled by a dedicated UI section instead of the auto-generated
# scalar fields, so we exclude them from _scalar_fields() to avoid duplication.
_FILTER_FIELD_NAMES = frozenset(
    {
        "allow_media_types",
        "deny_media_types",
        "allow_sources",
        "deny_sources",
        "idle_when_filtered",
        "active_hours",
    }
)

_FILTER_DEFAULTS: Dict[str, Any] = {
    "allow_media_types": [],
    "deny_media_types": [],
    "allow_sources": [],
    "deny_sources": [],
    "idle_when_filtered": False,
    "active_hours": "",
}

# Cosmetic per-instance display name (_OutputFilterMixin.label) - handled
# alongside the filter fields (its own bit of UI, not a generic scalar
# field) rather than through _scalar_fields().
_LABEL_FIELD_NAME = "label"

_KNOWN_MEDIA_TYPES = ["music", "movie", "episode"]

# Media types selectable as a theme-group trigger condition (AutoRotate-
# PresetConfig.when). Includes "idle" (nothing playing / idle wallpaper),
# unlike _KNOWN_MEDIA_TYPES above - the content-filter picker that constant
# feeds has no "idle" concept, so it gets its own list rather than mutating
# that one. See ThemesOutput's _IDLE_MEDIA_TYPE_ALIAS for how "idle" maps
# onto NowPlaying's actual internal "wallpaper" media_type at match time.
_GROUP_TRIGGER_MEDIA_TYPES = _KNOWN_MEDIA_TYPES + ["idle"]

# Categories whose type cards can be hidden from view (Media sources,
# Displays & outputs, Artwork & metadata) - see ConfigStore.get_hidden_types().
_HIDDEN_TYPE_CATEGORIES = ("sources", "outputs", "enrichers")

# Categories where each type has exactly one configured instance.
_SINGLE_INSTANCE_CATEGORIES: Dict[str, Dict[str, type]] = {
    "sources": SOURCE_CONFIG_TYPES,
    "enrichers": ENRICHER_CONFIG_TYPES,
    "idle": IDLE_CONFIG_TYPES,
    "text_enrichers": TEXT_ENRICHER_CONFIG_TYPES,
}

_GENERAL_FIELDS = [
    ("poll_interval_seconds", "int", 5),
    ("rotation_interval_seconds", "int", 30),
    # Source priority order, one name per line - see config.example.yaml.
    ("priority", "list", []),
    ("idle_priority", "list", []),
    ("idle_mode", "str", "priority"),
    ("backoff_initial_seconds", "int", 30),
    ("backoff_max_seconds", "int", 300),
    ("nothing_playing_grace_seconds", "float", 2),
]

# Singleton settings sections - like the categories above, but each backed
# by exactly one dataclass (no per-type registry), nested one level under
# their own YAML key (e.g. `cache:`) rather than at the top level like
# `general`'s fields. Keys in the form/values dict look like "cache.dir",
# not "cache.<type_name>.dir".
_FLAT_SECTIONS: Dict[str, type] = {
    "cache": CacheConfig,
    "history": HistoryConfig,
    "library": LibraryConfig,
    "overrides": OverridesConfig,
    # posters.entries (a list of per-show dicts) is excluded by
    # _scalar_fields like `transforms` - raw-YAML only.
    "posters": PostersConfig,
    "alerts": AlertConfig,
    "auth": AuthConfig,
    "logging": LoggingConfig,
    # MediaDataConfig.refresh is a nested dataclass, excluded by
    # _scalar_fields like `transforms`/`themes` elsewhere - only `path` and
    # `cache_first` are exposed here.
    "mediadata": MediaDataConfig,
}

# Form display titles for _FLAT_SECTIONS, in page order - sent to the page
# as schema["flat_sections"] so adding a section above shows up without
# touching the template.
_FLAT_SECTION_TITLES = [
    ("cache", "Cache"),
    ("history", "Playback History"),
    ("library", "Music Library Cache"),
    ("overrides", "Artwork Overrides"),
    ("posters", "Poster Store"),
    ("alerts", "Alerts"),
    ("auth", "Authentication"),
    ("logging", "Logging"),
    ("mediadata", "Unified Media Data Cache"),
]

# List-typed fields simple enough (a flat list of strings) to edit as a
# one-item-per-line text box in the form, rather than the "Advanced" raw
# YAML editor. `transforms` is deliberately excluded - it's a list of
# differently-shaped objects (see config.example.yaml), not a flat list of
# strings, so a generic form field can't represent it usefully.
_SIMPLE_LIST_FIELDS = {
    "speaker_ips",
    "blacklist",
    "device_ips",
    "ignore_apps",
    "transition_exclude",
    "brightness_schedule",
}

# Fields given a small structured "start-end" time-range widget client-side
# instead of a plain text box, since their format ("HH:MM-HH:MM") is easy
# to get wrong by hand. active_hours is excluded here - it's a filter field
# with its own dedicated UI section (see _FILTER_FIELD_NAMES).
_TIME_RANGE_FIELDS = {"screen_off_hours"}

# Single-choice fields shown as a row of buttons (the chosen one lit)
# instead of a dropdown.
_CHOICE_BUTTON_FIELDS = {
    "music_display",
    "movie_display",
    "episode_display",
    "idle_clock_header_case",
    "idle_clock_time_case",
    "music_text_case",
    "music_text_font",
    "music_layout",
    "movie_layout",
    "episode_layout",
}

# Settings a type still accepts in config.yaml but that the form leaves out:
# the 16x16 Pixoo has its own type (pixoo16), so these no longer matter here.
_FORM_EXCLUDED_FIELDS = {
    ("outputs", "pixoo"): frozenset({"size", "pixoo16_profile"}),
}

# Friendly names for choice values, per field - shown on buttons instead of
# the raw value.
_PIXOO_DISPLAY_LABELS = {
    "auto": "Auto",
    "artwork": "Artwork only",
    "alternate": "Artwork + clock",
    "clock": "Clock only",
}
_CLOCK_CASE_LABELS = {"upper": "CAPITALS", "sentence": "Initial capital"}
_CHOICE_LABELS: Dict[str, Dict[str, str]] = {
    "music_display": _PIXOO_DISPLAY_LABELS,
    "movie_display": _PIXOO_DISPLAY_LABELS,
    "episode_display": _PIXOO_DISPLAY_LABELS,
    "idle_clock_header_case": _CLOCK_CASE_LABELS,
    "idle_clock_time_case": _CLOCK_CASE_LABELS,
    "music_text_case": {"upper": "CAPITALS", "written": "As written"},
    "music_text_font": {"clock": "Word clock", "pixoo": "Pixoo"},
    "music_layout": {
        "full": "Full cover",
        "split": "Cover + clock",
        "banner": "Cover + banner",
        "caption": "Cover + caption",
        "slides": "Cover, then names",
        "info": "Cover, then artist, title, album",
    },
    "movie_layout": {"full": "Full picture", "info": "Picture, then title and year"},
    "episode_layout": {"full": "Full picture", "info": "Picture, then series and episode"},
}

# ---------------------------------------------------------------------------
# Presentation metadata: friendly labels/descriptions/help text, essential-
# vs-advanced grouping, and known enum choices. All of this is UI sugar
# layered on top of the dataclasses' own fields/comments - it does not
# change what gets validated or saved. Missing entries fall back to a
# humanized field name and no help text, so a newly-added plugin type still
# renders (just without hand-written copy) rather than erroring.
# ---------------------------------------------------------------------------

_CATEGORY_INFO: Dict[str, Dict[str, str]] = {
    "sources": {
        "label": "Media sources",
        "description": (
            "Where mediainfo gets “now playing” information from. Enable the "
            "ones that match your setup, then set their priority order below - "
            "the highest-priority active source wins."
        ),
    },
    "outputs": {
        "label": "Displays & outputs",
        "description": (
            "Where now-playing info actually gets shown or sent - a physical "
            "display, a web page, a smart-home integration, and more. You can "
            "run more than one of the same kind at once."
        ),
    },
    "enrichers": {
        "label": "Artwork & metadata",
        "description": (
            "Optional extra lookups that add better artwork, ratings, or "
            "details on top of what a source already provides. None of "
            "these are required."
        ),
    },
    "idle": {
        "label": "Idle screen",
        "description": "What to show on your displays when nothing is playing.",
    },
}

_TYPE_INFO: Dict[str, Dict[str, Dict[str, str]]] = {
    "sources": {
        "appletv": {
            "label": "Apple TV",
            "description": "Detects what's playing on an Apple TV via tvOS's now-playing API. Needs a one-time pairing (below).",
        },
        "browser": {
            "label": "Browser extension",
            "description": "Receives now-playing info pushed by the companion browser extension (YouTube, Spotify Web, Netflix, Disney+, SVT Play, Plex Web) over a WebSocket connection.",
        },
        "chromecast": {
            "label": "Chromecast / Google Cast",
            "description": "Polls Cast-compatible devices (Chromecasts, Google/Android TVs, smart speakers) directly by IP address.",
        },
        "emby": {
            "label": "Emby",
            "description": "Reads now-playing sessions from an Emby media server.",
        },
        "foobar2000": {
            "label": "foobar2000",
            "description": "Reads now-playing info from foobar2000 via the Beefweb Remote Control plugin.",
        },
        "homeassistant": {
            "label": "Home Assistant",
            "description": "Tracks media_player entity state from Home Assistant over its WebSocket API - useful for a device HA already tracks that mediainfo can't read directly.",
        },
        "jellyfin": {
            "label": "Jellyfin",
            "description": "Reads now-playing sessions from a Jellyfin media server.",
        },
        "kodi": {
            "label": "Kodi",
            "description": "Reads now-playing info from a Kodi media center over its JSON-RPC API.",
        },
        "lms": {
            "label": "Logitech Media Server",
            "description": "Reads now-playing info from a Logitech Media Server (Squeezebox) via its JSON-RPC API. Set player_id if you have more than one player.",
        },
        "mopidy": {
            "label": "Mopidy",
            "description": "Reads now-playing info from a Mopidy music server over its JSON-RPC API - works regardless of which Mopidy backend (Spotify, local files, ...) is actually playing.",
        },
        "mpd": {
            "label": "MPD (Music Player Daemon)",
            "description": "Reads now-playing info from an MPD server, and its embedded/folder cover art when available.",
        },
        "plex": {
            "label": "Plex",
            "description": "Reads now-playing sessions from a Plex Media Server.",
        },
        "shield": {
            "label": "Nvidia Shield (Android TV)",
            "description": "Reads the foreground app on an Android TV device (e.g. Nvidia Shield) over ADB.",
        },
        "sonos": {
            "label": "Sonos",
            "description": "Reads what's playing on Sonos speakers on your network.",
        },
        "spotify": {
            "label": "Spotify",
            "description": "Reads your current Spotify playback via the Spotify Web API.",
        },
        "vinyl": {
            "label": "Vinyl recognition",
            "description": "Identifies vinyl records played through a connected turntable, via the vinyl_recognizer service.",
        },
        "vlc": {
            "label": "VLC",
            "description": "Reads now-playing info from VLC media player via its built-in web/HTTP interface.",
        },
        "youtube": {
            "label": "YouTube (Android TV)",
            "description": "Reads the YouTube app's now-playing state on an Android TV device over ADB.",
        },
    },
    "outputs": {
        "config": {
            "label": "Configuration UI",
            "description": "This web page - lets you edit configuration and check status from a browser.",
        },
        "esp_display": {
            "label": "ESP32 display",
            "description": "Serves the current album art pre-sized for a small ESP32 screen (e.g. Waveshare ESP32-S3-Touch-LCD-4) running ESPHome.",
        },
        "feed": {
            "label": "RSS/Atom feed",
            "description": "Publishes now-playing info as an RSS/Atom feed for podcast/feed readers.",
        },
        "folder": {
            "label": "Folder export",
            "description": "Mirrors the current artwork/poster into a local folder, for other tools to pick up.",
        },
        "info": {
            "label": "Info page",
            "description": "A simple full-screen now-playing info page in a browser.",
        },
        "mqtt": {
            "label": "MQTT",
            "description": "Publishes now-playing events to an MQTT broker - handy for a Home Assistant integration.",
        },
        "nest_hub": {
            "label": "Google Nest Hub",
            "description": "Casts the current artwork to a Google Nest Hub or other Cast-compatible display.",
        },
        "pixoo": {
            "label": "Divoom Pixoo64",
            "description": "Sends the current artwork to a Divoom Pixoo64, the 64×64 LED display.",
        },
        "pixoo16": {
            "label": "Divoom Pixoo 16×16",
            "description": "Sends the current artwork, redrawn as pixel art, to a Divoom Pixoo 16×16 LED display.",
        },
        "themes": {
            "label": "Display Themes",
            "description": "A separate full-screen display (its own port) that layers selectable visual effects - color palette, blurred background, glow, and more - on top of the current artwork. Pick which themes to enable below.",
        },
        "ulanzi": {
            "label": "Ulanzi TC001 / AWTRIX3",
            "description": "Sends now-playing text and graphics to a Ulanzi TC001 or other AWTRIX3 device.",
        },
        "video": {
            "label": "Video display",
            "description": "Shows looping idle background video (Pexels/Pixabay) plus now-playing artwork in a browser.",
        },
        "web": {
            "label": "Web display",
            "description": "A full-screen now-playing display in any browser, with image transitions.",
        },
    },
    # Individual Display Theme plugins (see mediainfo/themes/), each
    # nested inside a "themes" output instance's own `themes:` config -
    # not a top-level category like the four above (no _SINGLE_INSTANCE_
    # CATEGORIES/OUTPUT_CONFIG_TYPES entry of its own).
    "themes": {
        "artist_spotlight": {
            "label": "Artist Spotlight",
            "description": "A portrait card with the current artist's photo and a short bio blurb.",
        },
        "blurred_background": {
            "label": "Blurred Background",
            "description": "Fills the screen behind the artwork with a heavily blurred, darkened copy of it.",
        },
        "cast_mosaic": {
            "label": "Cast/Crew Mosaic",
            "description": "A grid of top-billed cast headshots for the current movie/TV item. Needs enrichers.tmdb.fetch_cast enabled.",
        },
        "color_palette": {
            "label": "Color Palette",
            "description": "Shows the current artwork's dominant colors as a strip of swatches.",
        },
        "equalizer": {
            "label": "Equalizer",
            "description": "A decorative bar/wave animation suggesting audio activity. Music only - not a real audio visualizer, since no source exposes an actual audio signal.",
        },
        "glow": {
            "label": "Glow",
            "description": "A soft, slowly pulsing ambient glow behind the artwork, colored from it.",
        },
        "ken_burns": {
            "label": "Ken Burns",
            "description": "A slow, continuous pan/zoom on the artwork - the classic documentary-style effect.",
        },
        "lyrics_ticker": {
            "label": "Lyrics Ticker",
            "description": "A karaoke-style ticker highlighting the current line of time-synced lyrics. Music only - needs synced lyrics available (e.g. via text_enrichers.lrclib).",
        },
        "media_mosaic": {
            "label": "Media Mosaic",
            "description": "A grid of related artwork (other albums, other posters/fanart) alongside the current pick.",
        },
        "progress_bar": {
            "label": "Now Playing Progress",
            "description": "A real-data full-width playback progress border along one screen edge. Works for music, movies, and TV whenever position/duration are known.",
        },
        "timeline": {
            "label": "Timeline",
            "description": "A list of the artist's other albums alongside the current one. Music only - needs Lidarr configured, or just shows the current album.",
        },
        "vinyl": {
            "label": "Vinyl",
            "description": "Shows the album art as a spinning vinyl record. Music only.",
        },
        "word_cloud": {
            "label": "Word Cloud",
            "description": "Shows a word cloud built from the lyrics (music) or plot summary (movies/TV), colored from the artwork.",
        },
    },
    "enrichers": {
        "discogs": {"label": "Discogs", "description": "Looks up album cover art on Discogs."},
        "fanarttv": {
            "label": "Fanart.tv",
            "description": "Fetches high-quality movie/TV backdrops and posters.",
        },
        "fingerprint": {
            "label": "Audio fingerprinting",
            "description": "Identifies vinyl audio via the vinyl_recognizer service's fingerprint matching.",
        },
        "lastfm": {"label": "Last.fm", "description": "Fetches artist photos from Last.fm."},
        "library": {
            "label": "Local music library",
            "description": "Looks up cached metadata from mediainfo's own local music library, avoiding repeat external lookups.",
        },
        "lidarr": {
            "label": "Lidarr",
            "description": "Adds a discography list from your Lidarr library.",
        },
        "musicbrainz": {
            "label": "MusicBrainz",
            "description": "Looks up album cover art via the free Cover Art Archive - no API key needed.",
        },
        "omdb": {"label": "OMDb", "description": "Adds movie/show ratings from OMDb."},
        "radarr": {
            "label": "Radarr",
            "description": "Confirms movie details against your Radarr library.",
        },
        "sonarr": {
            "label": "Sonarr",
            "description": "Confirms TV show/episode details against your Sonarr library.",
        },
        "svt": {
            "label": "SVT Play",
            "description": "Resolves Swedish SVT Play titles, so other enrichers can find matching artwork.",
        },
        "thetvdb": {
            "label": "TheTVDB",
            "description": "Fetches TV show/episode artwork and details.",
        },
        "tmdb": {
            "label": "TMDB",
            "description": "Fetches movie/TV artwork and ratings from The Movie Database.",
        },
        "wikipedia": {
            "label": "Wikipedia",
            "description": "Adds a short plot or artist summary from Wikipedia - no API key needed.",
        },
    },
    "idle": {
        "arts": {
            "label": "Art pictures",
            "description": "Shows public-domain artworks from the Art Institute of Chicago's open collection while idle - no API key needed.",
        },
        "lastfm": {
            "label": "Last.fm scrobble history",
            "description": "Shows album art from your recent Last.fm listening history while idle.",
        },
        "library": {
            "label": "Local music library",
            "description": "Shows album art for random albums from your local music library while idle.",
        },
        "local": {
            "label": "Local folder",
            "description": "Shows pictures from a local folder (e.g. your own photos) while idle.",
        },
        "pexels": {
            "label": "Pexels photos",
            "description": "Shows photos from Pexels matching your search queries while idle.",
        },
        "unsplash": {
            "label": "Unsplash photos",
            "description": "Shows photos from Unsplash matching your search queries while idle.",
        },
    },
}

# Enrichers grouped by purpose for the "Artwork & metadata" page, instead of
# one flat alphabetical list. Every key in ENRICHER_CONFIG_TYPES should
# appear in exactly one group - a group membership test in
# tests/test_config_ui.py catches a new enricher forgetting to be added here.
_ENRICHER_GROUPS: Dict[str, List[str]] = {
    "Movie & TV artwork": ["fanarttv", "thetvdb"],
    "Ratings & summaries": ["tmdb", "omdb", "wikipedia"],
    "Music artwork & artist info": ["musicbrainz", "discogs", "lastfm", "lidarr", "fingerprint"],
    "Local media services": ["library", "sonarr", "radarr", "svt"],
}

# Fields shown "up front" on a card; everything else is collapsed under an
# "Advanced" toggle by default. A generic name-based allowlist rather than a
# per-type list - it covers the common "identity" fields for every plugin
# without needing to hand-curate 40+ types individually.
_ESSENTIAL_FIELD_NAMES = frozenset(
    {
        "enabled",
        "host",
        "ip",
        "device_ip",
        "device_ips",
        "server_host",
        "port",
        "api_key",
        "token",
        "client_id",
        "client_secret",
        "username",
        "password",
        "dir",
        "speaker_ips",
        "topic",
        "entity_id",
        "queries",
        "size",
        "adb_key_path",
        "webhook_url",
        # The Automation & schedules page's core timing knobs - kept visible
        # up front there rather than collapsed, since they're the whole point
        # of that page (backoff_* stays advanced - rarely tuned).
        "poll_interval_seconds",
        "rotation_interval_seconds",
        "nothing_playing_grace_seconds",
        # The word clock shown while nothing plays (web pages and the
        # Pixoo64) - picking a clock is a headline feature, not a tweak.
        "idle_clock",
        "idle_clock_style",
        "idle_clock_theme",
        "idle_clock_phrase",
        "idle_clock_12h",
        "idle_clock_header_case",
        "idle_clock_time_case",
        "playing_clock_alternate_seconds",
        "clock_only",
        "music_display",
        "movie_display",
        "episode_display",
        # The Pixoo 16x16's main choice: how covers become pixel art.
        "pixoo16_profile",
    }
)

# Fields that must be non-empty for the plugin to actually work, beyond just
# being enabled - drives the Overview page's "missing required settings"
# warning and a "required" hint next to the field itself. Deliberately not
# exhaustive (e.g. sonos/appletv have no strictly-required field here -
# sonos auto-discovers, appletv is filled in by the pairing wizard).
_REQUIRED_FIELDS: Dict[str, Dict[str, frozenset]] = {
    "sources": {
        "chromecast": frozenset({"device_ips"}),
        "emby": frozenset({"host", "api_key"}),
        "homeassistant": frozenset({"host", "token"}),
        "jellyfin": frozenset({"host", "api_key"}),
        "kodi": frozenset({"host"}),
        "plex": frozenset({"host", "token"}),
        "shield": frozenset({"host"}),
        "spotify": frozenset({"client_id", "client_secret"}),
        "vinyl": frozenset({"host"}),
        "vlc": frozenset({"password"}),
        "youtube": frozenset({"host"}),
    },
    "outputs": {
        "nest_hub": frozenset({"device_ip", "server_host"}),
        "pixoo": frozenset({"ip"}),
        "pixoo16": frozenset({"ip"}),
        "ulanzi": frozenset({"device_ip"}),
    },
    "enrichers": {
        "discogs": frozenset({"token"}),
        "fanarttv": frozenset({"api_key"}),
        "lastfm": frozenset({"api_key"}),
        "lidarr": frozenset({"host", "api_key"}),
        "omdb": frozenset({"api_key"}),
        "radarr": frozenset({"host", "api_key"}),
        "sonarr": frozenset({"host", "api_key"}),
        "thetvdb": frozenset({"api_key"}),
        "tmdb": frozenset({"api_key"}),
    },
}

# Known enum-like str fields rendered as a <select> instead of free text.
# Keyed by field name only (not type) - none of these names collide across
# the different dataclasses in mediainfo/config/.
_ENUM_CHOICES: Dict[str, List[str]] = {
    "idle_mode": ["priority", "random"],
    "ui": ["form", "dashboard"],
    "swatch_position": ["bottom", "top", "side"],
    "corner": ["bottom-right", "bottom-left", "top-right", "top-left", "center"],
    "color_source": ["album_art", "fixed"],
    "style": ["bars", "wave"],
    "position": ["bottom", "top"],
    "level": ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    "source": ["pexels", "pixabay"],
    "pixoo16_profile": list(MODES),
    "crop_strategy": ["automatic", "center", "poster_top"],
    "fit": ["contain", "cover"],
    "dithering": ["none", "ordered", "floyd_steinberg"],
    "contrast_boost": ["off", "low", "medium", "high"],
    "saturation_boost": ["off", "low", "medium", "high"],
    "text_removal_method": ["inpaint", "soft_fill", "crop_preference"],
    "idle_clock_phrase": ["tjugo", "halv"],
    "music_layout": ["full", "split", "banner", "caption", "slides", "info"],
    "movie_layout": ["full", "info"],
    "episode_layout": ["full", "info"],
    "idle_clock_header_case": ["upper", "sentence"],
    "idle_clock_time_case": ["upper", "sentence"],
    "music_text_case": ["upper", "written"],
    "music_text_font": ["clock", "pixoo"],
    "music_display": ["auto", "artwork", "alternate", "clock"],
    "movie_display": ["auto", "artwork", "alternate", "clock"],
    "episode_display": ["auto", "artwork", "alternate", "clock"],
    "idle_clock_theme": ["plain", "neon"],
    "idle_clock_style": [
        "words",
        "split_flap",
        "matrix",
        "neon",
        "fridge_magnets",
        "bus_sign",
        "teletext",
        "letter_tiles",
        "embroidery",
        "counter_drums",
        "balloons",
        "constellations",
        "typographic",
        "terminal",
        "e_paper",
        "art",
        "narrative",
        "swiss",
        "zen",
        "brutalist",
        "nixie",
        "led_matrix",
        "waves",
        "word_cloud",
        "poetic",
        "day_line",
        "calendar",
        "circadian",
        "pixel",
        "chalkboard",
        "sand",
        "roller_bands",
        "newspaper",
        "screensaver",
        "perspective",
        "calligraphy",
        "variable_font",
        "cut_outs",
        "mechanical_flip",
    ],
    "transition_exclude": ["fade", "slide-left", "slide-right", "slide-up", "slide-down", "zoom"],
}

# Generic help text shared by fields of the same name across many plugin
# types (host/port/api_key/... mean roughly the same thing everywhere).
_FIELD_HELP: Dict[str, str] = {
    "enabled": "Turn this on to start using it.",
    "host": "The device or server's hostname or IP address on your network.",
    "port": "The network port it listens on - the default is usually correct.",
    "username": "Login username, if this service requires one.",
    "password": "Login password, if this service requires one.",
    "api_key": "A credential from the service's own website or app - see its help text below for where to get one.",
    "token": "An access token from the service's own website or app.",
    "ip": "The device's IP address on your network.",
    "device_ip": "The device's IP address on your network.",
    "device_ips": "One IP address per line.",
    "speaker_ips": "One IP address per line - any single speaker can reveal your whole Sonos household.",
    "queries": 'Comma-separated search terms, e.g. "nature,ocean,mountains".',
    "topic": "The MQTT topic to publish now-playing events to.",
    "dir": "A folder path on this machine (inside the container, if running under Docker).",
}

# Overrides for specific "<category>.<type>.<field>" combinations, where
# the generic help text above isn't specific enough.
_FIELD_HELP_OVERRIDES: Dict[str, str] = {
    "sources.spotify.redirect_uri": (
        "Must exactly match the redirect URI registered in your Spotify developer dashboard app. "
        "Spotify doesn't accept localhost - use 127.0.0.1."
    ),
    "sources.homeassistant.entity_id": "The media_player entity to track, e.g. media_player.apple_tv_4k - find it under Settings → Devices & Services → Entities in Home Assistant. Leave blank to track every media_player entity and report whichever one is playing.",
    "sources.chromecast.ignore_apps": 'Cast app names to ignore (e.g. screensaver apps). Also list any Nest Hub used as an output here, to avoid it detecting its own cast image as "now playing".',
    "sources.shield.adb_key_path": "Generated automatically on first run if missing - accept the authorization prompt on the device's screen.",
    "sources.youtube.adb_key_path": "Generated automatically on first run if missing. Use a different key file than sources.shield if pointed at the same device.",
    "outputs.web.idle_clock": "Show a Swedish word clock full-screen while nothing is playing, instead of idle wallpapers. The clock is also always available at /ordklocka.",
    "outputs.web.weather_entity": "No longer used: the weather word clock was removed. Kept so older configs still load; it can be left blank.",
    "outputs.web.idle_clock_12h": 'Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem"). Each clock page also has a 12 h / 24 h toggle in its panel.',
    "outputs.web.idle_clock_style": '"words" is the word clock grid (/ordklocka); "split_flap" is an old railway departure board whose flaps rattle to each word (/ordklocka/tavla); "matrix" has falling green code rain write the words (/ordklocka/matrix); "neon" is a flickering neon sign on a brick wall (/ordklocka/neon); "fridge_magnets" slides letter magnets into place on a fridge door (/ordklocka/magneter); "bus_sign" is an orange LED bus destination sign (/ordklocka/buss); "teletext" is a Text-TV page (/ordklocka/texttv); "letter_tiles" lays the words out as wooden letter tiles on a word game board (/ordklocka/brickor); "embroidery": cross-stitch embroidery in a hoop, stitched letter by letter (/ordklocka/broderi); "counter_drums": rolling letter drums like an old mechanical counter (/ordklocka/rakneverk); "balloons": letter balloons floating in the sky (/ordklocka/ballonger); "constellations": the words as constellations in a night sky (/ordklocka/stjarnor); "typographic": huge type showing only the current words, which glide to their new places when the time changes (/ordklocka/typografi); "terminal": green or amber text typed on an old computer terminal, with optional blinking cursor and CRT effect (/ordklocka/terminal); "e_paper": black text on white or warm grey paper, like an e-book reader (/ordklocka/epapper); "art": the words drift across the screen, change size and form new patterns, like living digital art (/ordklocka/konst); "narrative": natural language, e.g. "Klockan är snart halv fyra på eftermiddagen" or "Klockan är snart femton trettio" (/ordklocka/berattande); "swiss": Swiss graphic design: big black letters on white, one accent colour, placed asymmetrically in a strict grid (/ordklocka/schweiz); "zen": a single quiet phrase in the middle of an empty screen, with slow fades (/ordklocka/zen); "brutalist": huge letters, hard contrasts and words broken over several lines (/ordklocka/brutal); "nixie": glowing orange letters inside old nixie tubes, with glass reflections (/ordklocka/nixie); "led_matrix": words made of small LED dots on a railway station timetable sign (/ordklocka/ledmatris); "waves": words float across the screen like waves; the current ones rise out of the motion (/ordklocka/vagor); "word_cloud": all time words scattered as a word cloud; the current ones grow and light up (/ordklocka/ordmoln); "poetic": short poetic lines such as "Morgonen har just passerat nio" or "Midnatten närmar sig" (/ordklocka/poetisk); "day_line": a horizontal line for the whole day with the parts of the day marked (/ordklocka/dagslinje); "calendar": a tear-off calendar with weekday, date and time in words (/ordklocka/kalender); "circadian": the background slowly shifts from warm morning tones to deep night blue, with the parts of the day (/ordklocka/dygnsrytm); "pixel": classic 8-bit style with big pixel letters that bounce into place (/ordklocka/pixel); "chalkboard": written in chalk on a blackboard, wiped and rewritten when the time changes (/ordklocka/griffeltavla); "sand": letters pressed into fine sand; an invisible rake wipes the old words and draws the new ones (/ordklocka/sand); "roller_bands": words printed on vertical bands that roll up or down and stop at the right word, like an old mechanical information sign (/ordklocka/rullband); "newspaper": an old newspaper front page whose headline is the time, with date, weekday and part of the day below (/ordklocka/tidning); "screensaver": old screensaver styles: the words bounce around, rotate in 3D or fly through a star field (/ordklocka/skarmslackare); "perspective": the letters scattered in 3D space; a virtual camera moves to the one angle where they line up and become readable (/ordklocka/perspektiv); "calligraphy": an invisible calligrapher writes the time with elegant pen strokes, in a choice of styles (/ordklocka/kalligrafi); "variable_font": a variable font whose width, weight and slant keep changing; the letters stretch and shrink when the time changes (/ordklocka/variabel); "cut_outs": words put together from letters cut out of different newspapers, each with its own font, colour and size (/ordklocka/urklipp); "mechanical_flip": a mechanical flip clock in a ridged frame (/ordklocka/mekanisk).',
    "outputs.esp_display.width": "Screen width in pixels. 480 for the Waveshare ESP32-S3-Touch-LCD-4.",
    "outputs.esp_display.height": "Screen height in pixels. 480 for the Waveshare ESP32-S3-Touch-LCD-4.",
    "outputs.esp_display.jpeg_quality": "JPEG quality from 1 to 95. Lower gives smaller files that load faster on the display.",
    "outputs.esp_display.fit": '"contain" shows the whole image with black bars if its shape differs from the screen; "cover" fills the screen and crops the edges.',
    "outputs.esp_display.show_idle_images": "Show idle wallpapers while nothing plays. Leave off to let the display switch its backlight off instead.",
    "outputs.esp_display.keep_first_image": "Keep the first cover shown for a track (usually the speaker's own, e.g. Sonos') until the track changes, instead of switching to a cover found online and rotating between images.",
    "outputs.esp_display.idle_clock": 'Show a Swedish word clock ("klockan är fem i halv tre") while nothing is playing, instead of a dark screen or idle wallpapers. To turn it off at night, set the hours this display is active.',
    "outputs.esp_display.idle_clock_theme": '"plain" is warm white letters on black; "neon" is glowing pink and cyan neon tubes on a dark brick wall.',
    "outputs.esp_display.idle_clock_12h": 'Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem").',
    "outputs.esp_display.idle_clock_phrase": '"tjugo" says "tjugo över tre" / "tjugo i fyra" at :20 and :40; "halv" says "tio i halv fyra" / "tio över halv fyra".',
    "outputs.esp_display.idle_clock_header_case": 'How the word clock writes "Klockan är": all capitals ("KLOCKAN ÄR") or with only the first letter capital ("Klockan är").',
    "outputs.esp_display.idle_clock_time_case": 'How the word clock writes the time: all capitals ("FEM I HALV TRE") or with only the first letter capital ("Fem i halv tre").',
    "outputs.pixoo.screen_off_hours": "Turn the panel off during this daily window, e.g. 23:00-07:00. Leave both times empty to always keep it on.",
    "outputs.pixoo.crop_strategy": 'How to pick the square crop before downscaling. "automatic" biases toward the top third for portrait sources (posters/covers) and centers otherwise.',
    "outputs.pixoo.palette_size": "Number of colours in the final image's palette. Lower (8-16) gives bolder pixel-art blocks; higher (24-32) allows subtler gradients.",
    "outputs.pixoo.dithering": '"none" gives bold, clean colour blocks (recommended for small displays). "ordered" is subtler; "floyd_steinberg" is heavier and can look noisy at 16×16.',
    "outputs.pixoo.contrast_boost": "Contrast applied before downscaling, so colours stay punchy at low resolution.",
    "outputs.pixoo.saturation_boost": "Saturation applied before downscaling.",
    "outputs.pixoo.dark_image_boost": "Lift brightness on naturally dark artwork so it isn't mostly black on the LEDs.",
    "outputs.pixoo.pixel_art_mode": "Downsample in two stages for crisp, intentional pixel blocks instead of a single blurrier resize.",
    "outputs.pixoo.text_detection_enabled": "Detect and remove small poster/cover text (credits, subtitles) before downscaling. Requires text_detection_model_path.",
    "outputs.pixoo.text_detection_model_path": "Path to a frozen_east_text_detection.pb file (OpenCV's EAST text detector) - not bundled, you'll need to provide your own.",
    "outputs.pixoo.remove_small_text": "Remove small, non-essential detected text (credits, subtitles, track listings).",
    "outputs.pixoo.preserve_large_logos": "Keep large titles/logos that remain legible at the final LED size instead of removing them.",
    "outputs.pixoo.text_removal_method": '"inpaint" gives the best reconstruction; "soft_fill" needs no extra dependency; "crop_preference" nudges the crop to avoid text instead of editing pixels.',
    "outputs.pixoo.max_logo_area_percent": "A detected text region larger than this is treated as too big to be a normal logo and left alone.",
    "outputs.pixoo.idle_clock": 'Show a Swedish word clock ("klockan är fem i halv tre") while nothing is playing, instead of idle wallpapers or a black screen.',
    "outputs.pixoo.idle_clock_phrase": '"tjugo" says "tjugo över tre" / "tjugo i fyra" at :20 and :40; "halv" says "tio i halv tre" / "tio över halv tre".',
    "outputs.pixoo.idle_clock_12h": 'Use a 12-hour clock: the afternoon reads the classic way too ("fem i halv tre" at 14:25) instead of digitally ("fjorton tjugofem").',
    "outputs.pixoo.playing_clock_alternate_seconds": "While something is playing, switch between the album/poster artwork and the word clock, this many seconds each (60 = one minute of each). 0 shows only the artwork. Pixoo64 only.",
    "outputs.pixoo.idle_clock_header_case": 'How the word clock writes "Klockan är": all capitals ("KLOCKAN ÄR") or with only the first letter capital ("Klockan är").',
    "outputs.pixoo.idle_clock_time_case": 'How the word clock writes the time: all capitals ("FEM I HALV TRE") or with only the first letter capital ("Fem i halv tre").',
    "outputs.pixoo.music_text_case": 'How the split, banner, slides and info layouts write names, also for movies and TV series: all capitals ("HERE COMES THE SUN") or as the names are written ("Here Comes the Sun"). The caption layout always uses capitals.',
    "outputs.pixoo.music_text_font": "Which letters the split music layout uses for artist and title: the word clock's (with the theme's glow; the Pixoo's own text only scrolls names too long to fit) or always the Pixoo's own text (every character shown, still when it fits, scrolling when not).",
    "outputs.pixoo.music_display": "What the Pixoo64 shows while music plays: the album art only, album art and word clock taking turns (Alternate seconds each, a minute if that is 0), or only the word clock. Auto follows the older alternate settings.",
    "outputs.pixoo.movie_display": "What the Pixoo64 shows while a movie plays: the poster only, poster and word clock taking turns, or only the word clock. Auto follows the older alternate settings.",
    "outputs.pixoo.episode_display": "What the Pixoo64 shows while a TV series plays: the picture only, picture and word clock taking turns, or only the word clock. Auto follows the older alternate settings.",
    "outputs.pixoo.clock_only": "Show only the word clock, also while something is playing - no album art, posters or wallpapers. Pixoo64 only.",
    "outputs.pixoo.server_host": "This computer's address on your home network (e.g. 192.168.1.40), Pixoo64 only. When set, the Pixoo fetches animations (scrolling titles, the slides layout) by itself as one GIF: they start much faster and long titles scroll smoothly. Leave empty to send animations picture by picture.",
    "outputs.pixoo.music_layout": '"full" lets the album art fill the screen; "split" writes the artist and song title across the top half in the word clock\'s letters and theme, with the album art shrunk into the bottom left quarter and a round clock in the bottom right. Names too long to fit scroll across the top instead. "banner" lets the album art fill the screen with the artist and title on a dark banner across the top two lines, scrolling when too long. "caption" shows the album art smaller (48x48) and centered on black, with the artist in small grey letters and the song title in white underneath, scrolling when too long. "slides" shows the album art full screen for 12 seconds, then the artist and song title full screen for 4, in colors taken from the album art; long names wrap onto more lines. "info" does the same with artist, song title and album on a line each; long names scroll if Server host is filled in, otherwise they wrap. Pixoo64 only.',
    "outputs.pixoo.keep_first_image": "Keep the first picture shown for a song, movie or episode (usually the player's own cover or poster) until something else plays, instead of rotating between all pictures found.",
    "outputs.pixoo.movie_layout": '"full" lets the poster fill the screen; "info" shows the poster for 12 seconds, then the movie\'s title and year. Long titles scroll if Server host is filled in, otherwise they wrap. Pixoo64 only.',
    "outputs.pixoo.episode_layout": '"full" lets the picture fill the screen; "info" shows the picture for 12 seconds, then the series, the episode title, and season and episode (s01e01). Long names scroll if Server host is filled in, otherwise they wrap. Pixoo64 only.',
    "outputs.pixoo.idle_clock_theme": '"plain" is warm white letters on black; "neon" is glowing pink and cyan neon tubes on a dark brick wall, like /ordklocka/neon.',
    "outputs.ulanzi.screen_off_hours": "Turn the display off during this daily window, e.g. 23:00-07:00. Leave both times empty to always keep it on.",
    "outputs.mqtt.ha_discovery": "Automatically add a mediainfo device with now-playing sensors to Home Assistant.",
    "outputs.mqtt.qos": "0 = at most once, 1 = at least once, 2 = exactly once. 0 is fine for most setups.",
    "outputs.video.queries": "Comma-separated search queries; one is picked at random per refresh.",
    "outputs.video.source": "Which stock video provider to pull idle background clips from.",
    "themes.color_palette.swatch_count": "How many color swatches to show, most-prevalent first.",
    "themes.color_palette.swatch_position": "Where the swatch strip appears on screen.",
    "themes.blurred_background.blur_radius": "How heavily to blur the background - higher is softer.",
    "themes.blurred_background.brightness": "1.0 = unchanged, below 1 darkens (keeps foreground text/art readable), above 1 brightens.",
    "themes.word_cloud.corner": "Where the word cloud appears on screen.",
    "themes.word_cloud.size_vw": "Width as a percentage of screen width (it's square, so this sets its height too, capped to screen height).",
    "themes.glow.intensity": "How visible the glow is at its peak, from 0 (invisible) to 1 (fully visible).",
    "themes.glow.color_source": '"album_art" colors the glow from the artwork\'s own dominant color; "fixed" always uses fixed_color below.',
    "themes.glow.fixed_color": 'A CSS color (e.g. #ff8800) used when color_source is "fixed".',
    "themes.glow.pulse": "Slowly grow and shrink the glow on a loop, instead of staying a fixed size.",
    "themes.ken_burns.duration_seconds": "Seconds for one full pan/zoom cycle - lower is more noticeable motion.",
    "themes.ken_burns.opacity": "How visible the animated layer is, from 0 (invisible) to 1 (fully visible).",
    "themes.vinyl.corner": "Where the record appears on screen.",
    "themes.vinyl.size_vmin": "Diameter as a percentage of the shorter screen dimension.",
    "themes.vinyl.rotation_seconds": "Seconds for one full rotation - lower spins faster. Purely decorative - it can't stop on pause, since no source reports that state.",
    "themes.media_mosaic.corner": "Where the mosaic appears on screen.",
    "themes.media_mosaic.size_vw": "Max width as a percentage of screen width.",
    "themes.media_mosaic.max_tiles": "Cap on how many tiles to include - only artwork already available for the current item (other albums, posters, fanart) is used, never fetched specially.",
    "themes.lyrics_ticker.position": "Which screen edge the ticker runs along.",
    "themes.lyrics_ticker.show_next_line": "Show the upcoming line, faded, below the current one.",
    "themes.progress_bar.position": "Which screen edge the progress border runs along.",
    "themes.progress_bar.thickness_px": "Height of the border in pixels.",
    "themes.progress_bar.color": "A CSS color (e.g. #ff8800) for the filled portion.",
    "themes.artist_spotlight.corner": "Where the artist card appears on screen.",
    "themes.artist_spotlight.size_vw": "Max width as a percentage of screen width.",
    "themes.artist_spotlight.show_bio": "Show a short bio snippet below the artist name.",
    "themes.cast_mosaic.corner": "Where the cast grid appears on screen.",
    "themes.cast_mosaic.size_vw": "Max width as a percentage of screen width.",
    "themes.cast_mosaic.max_cast": "Cap on how many cast members to show - further capped by enrichers.tmdb.cast_size.",
    "themes.timeline.corner": "Where the album list appears on screen.",
    "themes.timeline.max_albums": "Cap on how many albums to list. Needs enrichers.lidarr configured with the playing artist in your Lidarr library - otherwise this just shows the current album.",
    "themes.equalizer.style": '"bars" shows a row of animated bars; "wave" shows a scrolling waveform ribbon. Purely decorative - not driven by real audio.',
    "themes.equalizer.position": "Which screen edge the strip runs along - all four corners are already used by other themes' defaults.",
    "themes.equalizer.bar_count": 'Number of bars, style="bars" only.',
    "themes.equalizer.opacity": "How visible the effect is, from 0 (invisible) to 1 (fully visible).",
    "enrichers.thetvdb.pin": 'Only needed for "user-supported" TheTVDB API keys.',
    "enrichers.lidarr.max_discography_items": "Cap on how many tracks to list for a prolific artist.",
    "enrichers.tmdb.fetch_cast": "Fetch top-billed cast (name, character, headshot) for the Cast/Crew Mosaic Display Theme. Off by default - one extra TMDb API call per new movie/TV item.",
    "enrichers.tmdb.cast_size": "Cap on how many top-billed cast members to store.",
    "idle.local.dir": "Each subfolder here is treated as one destination - one is picked at random each refresh.",
    "idle.local.batch_size": "Number of pictures to pick per refresh, from within the chosen destination.",
}

# The Pixoo 16x16: its own text where it differs, otherwise the Pixoo64's.
_FIELD_HELP_OVERRIDES.update(
    {
        **{
            key.replace("outputs.pixoo.", "outputs.pixoo16."): text
            for key, text in _FIELD_HELP_OVERRIDES.items()
            if key.startswith("outputs.pixoo.")
        },
        "outputs.pixoo16.pixoo16_profile": "How covers are redrawn as pixel art. Auto ranks nine profiles for each image. Icon follows common advice for 16×16 icons: few colours, strong contrast, no stray pixels. Legacy uses the same processing as the Pixoo64.",
        "outputs.pixoo16.crop_strategy": 'How to pick the square crop. "automatic" follows the subject, or with the legacy profile biases toward the top third of tall images.',
        "outputs.pixoo16.idle_clock": "Show the time as digits, hours above minutes, while nothing is playing - instead of idle wallpapers or a black screen.",
        "outputs.pixoo16.idle_clock_theme": 'The digits\' colors: "plain" is warm white, "neon" is pink and cyan.',
        "outputs.pixoo16.idle_clock_12h": "Use a 12-hour clock.",
    }
)

# Small set of abbreviations that shouldn't be capitalized like a normal
# word when turning a field name into a friendly label.
_ACRONYMS = {
    "ip": "IP",
    "ips": "IPs",
    "id": "ID",
    "url": "URL",
    "mqtt": "MQTT",
    "qos": "QoS",
    "ha": "HA",
    "tv": "TV",
    "adb": "ADB",
    "rss": "RSS",
    "ssl": "SSL",
    "db": "DB",
    "mbid": "MBID",
    "api": "API",
}


def _humanize(name: str) -> str:
    """Turn a snake_case field name into a friendly label, e.g.
    "device_ip" -> "Device IP", "api_key" -> "API key"."""
    words = name.split("_")
    out = []
    for i, word in enumerate(words):
        lower = word.lower()
        if lower in _ACRONYMS:
            out.append(_ACRONYMS[lower])
        elif i == 0:
            out.append(word.capitalize())
        else:
            out.append(word)
    return " ".join(out)


def _field_help(category: Optional[str], type_name: Optional[str], field_name: str) -> str:
    if category and type_name:
        override = _FIELD_HELP_OVERRIDES.get(f"{category}.{type_name}.{field_name}")
        if override:
            return override
    return _FIELD_HELP.get(field_name, "")


def _is_required(category: Optional[str], type_name: Optional[str], field_name: str) -> bool:
    if category is None or type_name is None:
        return False
    return field_name in _REQUIRED_FIELDS.get(category, {}).get(type_name, frozenset())


def _field_widget(field_name: str) -> Optional[str]:
    if field_name in _TIME_RANGE_FIELDS:
        return "time_range"
    if field_name in _CHOICE_BUTTON_FIELDS:
        return "choice_buttons"
    if field_name == "brightness_schedule":
        return "brightness_schedule"
    return None


def _scalar_fields(
    cls: type, category: Optional[str] = None, type_name: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Return [{"name", "type", "default", "secret", "label", "help",
    "essential", "required", "widget", "choices"?}] for a config dataclass'
    bool/int/float/str fields, plus any simple flat-list-of-strings field
    named in _SIMPLE_LIST_FIELDS (type "list", rendered as a one-item-per-
    line text box, or a structured widget for brightness_schedule) - other
    list-typed fields (e.g. `transforms`, a list of differently-shaped
    objects) are excluded and only editable via the page's "Advanced" raw
    YAML editor.

    `category`/`type_name` (e.g. "sources"/"kodi") are used to look up
    type-specific help text and required-field metadata - pass None for
    contexts without one (only used today for "general", which has none of
    either).

    Filter fields (_FILTER_FIELD_NAMES) and the cosmetic `label` field are
    also excluded here - they are rendered by their own dedicated bits of
    UI instead (the "Content filters" section and the instance-name input,
    respectively).
    """
    excluded = _FORM_EXCLUDED_FIELDS.get((category or "", type_name or ""), frozenset())
    fields = []
    for f in dataclasses.fields(cls):
        if f.name in _FILTER_FIELD_NAMES or f.name == _LABEL_FIELD_NAME:
            continue
        if f.name in excluded:
            continue
        if f.type == "list" and f.name in _SIMPLE_LIST_FIELDS:
            list_default = (
                list(f.default_factory()) if f.default_factory is not dataclasses.MISSING else []
            )
            list_entry: Dict[str, Any] = {
                "name": f.name,
                "type": "list",
                "default": list_default,
                "secret": False,
                "label": _humanize(f.name),
                "help": _field_help(category, type_name, f.name),
                "essential": f.name in _ESSENTIAL_FIELD_NAMES,
                "required": False,
                "widget": _field_widget(f.name),
            }
            list_choices = _ENUM_CHOICES.get(f.name)
            if list_choices:
                list_entry["choices"] = list_choices
            if f.name in _CHOICE_LABELS:
                list_entry["choice_labels"] = _CHOICE_LABELS[f.name]
            fields.append(list_entry)
            continue
        if f.type not in ("bool", "int", "float", "str"):
            continue
        default = f.default if f.default is not dataclasses.MISSING else ""
        # A pydantic dataclass field declared with pydantic.Field(...)
        # (e.g. for a range constraint) reports that FieldInfo object as
        # its dataclasses.fields() default rather than the plain value -
        # unwrap it so the schema still reports the actual default.
        if isinstance(default, pydantic.fields.FieldInfo):
            default = default.default
        entry: Dict[str, Any] = {
            "name": f.name,
            "type": f.type,
            "default": default,
            "secret": is_secret_field(f.name),
            "label": _humanize(f.name),
            "help": _field_help(category, type_name, f.name),
            "essential": f.name in _ESSENTIAL_FIELD_NAMES,
            "required": _is_required(category, type_name, f.name),
            "widget": _field_widget(f.name),
        }
        choices = _ENUM_CHOICES.get(f.name)
        if choices:
            entry["choices"] = choices
        if f.name in _CHOICE_LABELS:
            entry["choice_labels"] = _CHOICE_LABELS[f.name]
        fields.append(entry)
    return fields


def _output_filter_fields() -> List[Dict[str, Any]]:
    """The _OutputFilterMixin fields (see _FILTER_FIELD_NAMES above) as
    their own field list - the same shape _scalar_fields() produces, but
    built by hand since these aren't walked from a dataclass here (every
    output config's copy is identical, mixin-inherited). _scalar_fields()
    itself still excludes these by name for the old shell, which renders
    them via its own bespoke "Content filters" section (app.html's
    renderOutputFilters()) - this is what gives the new shell an
    equivalent data source (see ui_builder.py's _output_components()).

    One deliberate simplification versus app.html: no allow/deny "mode"
    toggle. app.html shows one of allow_media_types/deny_media_types (and
    allow_sources/deny_sources) at a time, selected by a mode button, with
    its own client-only state to track which mode is selected before
    either list has anything in it. Showing both lists directly instead
    needs no such state, and is no less safe: config_store.py's
    _validate_filter_fields() already rejects a value present in both the
    allow and deny list for the same field with a clear error, so nothing
    new needs validating here.
    """
    return [
        {
            "name": "allow_media_types",
            "type": "list",
            "default": [],
            "secret": False,
            "label": "Only show media types",
            "help": "Leave empty to show every media type.",
            "essential": False,
            "required": False,
            "widget": None,
            "choices": _KNOWN_MEDIA_TYPES,
        },
        {
            "name": "deny_media_types",
            "type": "list",
            "default": [],
            "secret": False,
            "label": "Never show media types",
            "help": "Leave empty to not block any media type.",
            "essential": False,
            "required": False,
            "widget": None,
            "choices": _KNOWN_MEDIA_TYPES,
        },
        {
            "name": "allow_sources",
            "type": "list",
            "default": [],
            "secret": False,
            "label": "Only show sources",
            "help": "Leave empty to show every source.",
            "essential": False,
            "required": False,
            "widget": None,
            "choices": sorted(SOURCE_CONFIG_TYPES.keys()),
        },
        {
            "name": "deny_sources",
            "type": "list",
            "default": [],
            "secret": False,
            "label": "Never show sources",
            "help": "Leave empty to not block any source.",
            "essential": False,
            "required": False,
            "widget": None,
            "choices": sorted(SOURCE_CONFIG_TYPES.keys()),
        },
        {
            "name": "idle_when_filtered",
            "type": "bool",
            "default": False,
            "secret": False,
            "label": "Go idle when filtered out",
            "help": (
                "When on, this display switches to its idle screen instead of just "
                "freezing on the last item, whenever the rules above block what's "
                "currently playing."
            ),
            "essential": False,
            "required": False,
            "widget": None,
        },
        {
            "name": "active_hours",
            "type": "str",
            "default": "",
            "secret": False,
            "label": "Active hours",
            "help": (
                "Example: 08:00 to 22:00 keeps this display active only during the "
                "day. Leave both empty for always-on."
            ),
            "essential": False,
            "required": False,
            "widget": "time_range",
        },
        {
            "name": "label",
            "type": "str",
            "default": "",
            "secret": False,
            "label": "Display name",
            "help": 'Optional - shown instead of "Instance #2" etc. when there\'s more than one of this type.',
            "essential": False,
            "required": False,
            "widget": None,
        },
    ]


def _general_field_schema() -> List[Dict[str, Any]]:
    fields = []
    for name, field_type, default in _GENERAL_FIELDS:
        entry: Dict[str, Any] = {
            "name": name,
            "type": field_type,
            "default": default,
            "secret": False,
            "label": _humanize(name),
            "help": _field_help(None, None, name),
            "essential": name in _ESSENTIAL_FIELD_NAMES,
            "required": False,
            "widget": _field_widget(name),
        }
        choices = _ENUM_CHOICES.get(name)
        if choices:
            entry["choices"] = choices
        fields.append(entry)
    return fields


def _build_schema() -> Dict[str, Any]:
    schema: Dict[str, Any] = {"general": _general_field_schema()}
    for section, cls in _FLAT_SECTIONS.items():
        schema[section] = _scalar_fields(cls, "flat", section)
    for category, registry in _SINGLE_INSTANCE_CATEGORIES.items():
        schema[category] = {
            name: _scalar_fields(cls, category, name) for name, cls in registry.items()
        }
    schema["outputs"] = {
        name: _scalar_fields(cls, "outputs", name) for name, cls in OUTPUT_CONFIG_TYPES.items()
    }
    # Individual theme plugins (see _TYPE_INFO's "themes" category above) -
    # a themes output instance's own picker UI iterates this, not
    # schema["outputs"] (which only describes the "themes" output type
    # itself: host/port/enabled/etc.).
    schema["themes"] = {
        name: _scalar_fields(cls, "themes", name) for name, cls in THEMES_CONFIG_TYPES.items()
    }
    # AutoRotateConfig.enabled/interval_seconds - the "groups" (presets)
    # dict itself isn't _scalar_fields-representable and is rendered by
    # its own bespoke UI (see ui_builder._auto_rotate_component).
    schema["auto_rotate"] = _scalar_fields(AutoRotateConfig)
    schema["filter_meta"] = {
        "media_types": _KNOWN_MEDIA_TYPES,
        "known_sources": sorted(SOURCE_CONFIG_TYPES.keys()),
    }
    schema["auto_rotate_meta"] = {"media_types": _GROUP_TRIGGER_MEDIA_TYPES}
    schema["flat_sections"] = [{"key": key, "title": title} for key, title in _FLAT_SECTION_TITLES]
    schema["type_info"] = _TYPE_INFO
    schema["category_info"] = _CATEGORY_INFO
    schema["enricher_groups"] = _ENRICHER_GROUPS
    return schema


def _as_instance_list(raw: Any) -> list:
    """Outputs may be configured in YAML as a single dict or a list of dicts
    (for multiple instances of the same output type) - normalize to a list.
    """
    if isinstance(raw, list):
        return raw
    return [raw] if raw else []


def _get_filter_values(instance: dict) -> dict:
    result = {}
    for name, default in _FILTER_DEFAULTS.items():
        val = instance.get(name, default)
        if isinstance(default, list):
            result[name] = list(val) if isinstance(val, list) else list(default)
        else:
            result[name] = val if val is not None else default
    return result


def _validate_filter_fields(data: Any) -> Optional[str]:
    from mediainfo.output_filter import validate_active_hours

    outputs = data.get("outputs") or {}
    for type_name, raw in outputs.items():
        for i, inst in enumerate(_as_instance_list(raw)):
            label = f"outputs.{type_name}[{i + 1}]"
            allow_t = set(inst.get("allow_media_types") or [])
            deny_t = set(inst.get("deny_media_types") or [])
            conflict = allow_t & deny_t
            if conflict:
                return f"{label}: media type in both allow and deny: {', '.join(sorted(conflict))}"
            allow_s = set(inst.get("allow_sources") or [])
            deny_s = set(inst.get("deny_sources") or [])
            conflict_s = allow_s & deny_s
            if conflict_s:
                return f"{label}: source in both allow and deny: {', '.join(sorted(conflict_s))}"
            ah = inst.get("active_hours") or ""
            if ah:
                err = validate_active_hours(ah)
                if err:
                    return f"{label}.active_hours: {err}"
    return None


def _clean_output_filter_defaults(data: Any) -> None:
    outputs = data.get("outputs") or {}
    for _type_name, raw in list(outputs.items()):
        for instance in _as_instance_list(raw):
            for name in ("allow_media_types", "deny_media_types", "allow_sources", "deny_sources"):
                if isinstance(instance.get(name), list) and not instance[name]:
                    instance.pop(name, None)
            if instance.get("idle_when_filtered") is False:
                instance.pop("idle_when_filtered", None)
            if not instance.get("active_hours"):
                instance.pop("active_hours", None)
            if not instance.get("label"):
                instance.pop("label", None)
