"""Registries mapping config section names to plugin classes.

Classes are referenced by dotted import path here and resolved lazily (on
first use, via `resolve()`) rather than imported eagerly - this module is
imported by most of the app (wiring.py, health.py, config_dashboard.py,
the test suite's registry-completeness checks), so eagerly importing all
~35 plugin modules' own dependencies (Flask, pyatv, paho-mqtt, spotipy,
adb_shell, ...) just to build this file's dicts would be wasted work for
any process that never actually uses most of them.

Adding a new source, output, or enricher starts here (and in
mediainfo/config/, where the matching `*_CONFIG_TYPES` dict lives) -
keep both registries' keys in sync, since a key present in one but not
the other silently produces a "not configured"/"unknown" plugin instead
of an error (see tests/test_registries.py).

Every plugin class also self-declares its own `name` (registry key) and
`config_class` (its *_CONFIG_TYPES entry) - see e.g. MediaSource.name/
config_class. This is deliberately *not* used to build the dicts below
(that would mean eagerly importing every plugin module just to read its
class attributes, defeating the lazy-resolution point above); instead
tests/test_registries.py resolves each class once at test time and
cross-checks it against the registry entry it's filed under, so a
registry key silently pointing at the wrong class (or a stale/renamed
self-declared name) fails a test instead of drifting unnoticed (H3 in
docs/architecture-usability-review-2026-07.md).
"""

from __future__ import annotations

import importlib
import logging
from typing import Optional, Union

logger = logging.getLogger(__name__)

SOURCE_CLASSES: dict[str, Union[str, type]] = {
    "appletv": "mediainfo.sources.appletv.AppleTvSource",
    "browser": "mediainfo.sources.browser.BrowserSource",
    "chromecast": "mediainfo.sources.chromecast.ChromecastSource",
    "emby": "mediainfo.sources.jellyfin.EmbySource",
    "foobar2000": "mediainfo.sources.foobar2000.Foobar2000Source",
    "homeassistant": "mediainfo.sources.homeassistant.HomeAssistantSource",
    "jellyfin": "mediainfo.sources.jellyfin.JellyfinSource",
    "kodi": "mediainfo.sources.kodi.KodiSource",
    "lms": "mediainfo.sources.lms.LmsSource",
    "mopidy": "mediainfo.sources.mopidy.MopidySource",
    "mpd": "mediainfo.sources.mpd.MpdSource",
    "plex": "mediainfo.sources.plex.PlexSource",
    "shield": "mediainfo.sources.shield.ShieldSource",
    "sonos": "mediainfo.sources.sonos.SonosSource",
    "spotify": "mediainfo.sources.spotify.SpotifySource",
    "vinyl": "mediainfo.sources.vinyl.VinylSource",
    "vlc": "mediainfo.sources.vlc.VlcSource",
    "youtube": "mediainfo.sources.youtube.YoutubeSource",
}

OUTPUT_CLASSES: dict[str, Union[str, type]] = {
    "config": "mediainfo.outputs.config_ui.ConfigUiOutput",
    "esp_display": "mediainfo.outputs.esp_display.EspDisplayOutput",
    "feed": "mediainfo.outputs.feeds.FeedOutput",
    "folder": "mediainfo.outputs.folder.FolderOutput",
    "info": "mediainfo.outputs.info.InfoOutput",
    "mqtt": "mediainfo.outputs.mqtt.MqttOutput",
    "nest_hub": "mediainfo.outputs.nest_hub.NestHubOutput",
    "pixoo": "mediainfo.outputs.pixoo.PixooOutput",
    "pixoo16": "mediainfo.outputs.pixoo.Pixoo16Output",
    "themes": "mediainfo.outputs.themes.ThemesOutput",
    "ulanzi": "mediainfo.outputs.ulanzi.UlanziOutput",
    "video": "mediainfo.outputs.video.VideoOutput",
    "web": "mediainfo.outputs.web.WebOutput",
}

# Outputs that need extra constructor arguments beyond their own config
# (e.g. ConfigUiOutput needs the path to config.yaml to read/write it; web
# needs the global rotation interval and the ImageCache up front, to drive
# its own per-client rotation before the first on_new_item() call ever
# arrives (e.g. idle wallpapers shown at startup, before anything plays) -
# see WebOutput's docstring for why it can't just reuse the orchestrator's
# rotation like other outputs do). Flask-based outputs no longer take
# config.auth here for install_auth()'s sake - that's called once,
# centrally, by SharedHttpServer (mediainfo/outputs/http_server.py). The
# `config` output is the one exception: it still takes config.auth and
# config.http.host, but only to decide whether to show its own "you're
# exposed without auth" warning banner - see
# ConfigUiOutput._is_exposed_without_auth().
OUTPUT_EXTRA_ARGS = {
    "config": lambda config, config_path, cache: (
        config_path,
        config.auth,
        config.http.host,
    ),
    "web": lambda config, config_path, cache: (config.rotation_interval_seconds, cache),
    # http_port, not config.auth like the others (nest_hub's blueprint
    # doesn't call install_auth itself anymore - see
    # mediainfo/outputs/http_server.py.SharedHttpServer, which does that
    # once for the whole shared app) - it needs the shared server's port to
    # build the Cast device's absolute image URL (see
    # NestHubOutput._cast_image()).
    "nest_hub": lambda config, config_path, cache: (config.http.port,),
    # Pixoo disk-caches its LED-prepared derivative via the shared
    # ImageCache (see mediainfo/led_image.py + ImageCache.get_derived_path)
    # instead of reprocessing the image on every update().
    # Plus the shared server's port, for the URL the Pixoo64 fetches its
    # animations from (see PixooOutput._play_gif()).
    "pixoo": lambda config, config_path, cache: (cache, config.http.port),
    "pixoo16": lambda config, config_path, cache: (cache,),
    # Themes get the shared ImageCache the same way every other output
    # does - via on_new_item(now_playing, cache), not the constructor
    # (mirrors info/web's own image-path resolution: the orchestrator
    # already resolves/transforms the image before update() is called;
    # a theme's own per-item ImageCache.get_derived_path() bakes happen
    # in on_new_item(), which already receives cache as an argument). No
    # longer needs config.auth either - install_auth() is centralized in
    # SharedHttpServer now.
}

# Display Theme plugins (see mediainfo/themes/base.py) hosted by the
# `themes` output (mediainfo/outputs/themes.py). Configured via
# mediainfo.config.themes.THEMES_CONFIG_TYPES, not one of the *_CONFIG_TYPES
# dicts below, since a theme isn't its own output/enricher - it's nested
# inside one `themes` output instance's own `themes:` config.
THEME_CLASSES: dict[str, Union[str, type]] = {
    "artist_spotlight": "mediainfo.themes.artist_spotlight.ArtistSpotlightTheme",
    "blurred_background": "mediainfo.themes.blurred_background.BlurredBackgroundTheme",
    "cast_mosaic": "mediainfo.themes.cast_mosaic.CastMosaicTheme",
    "color_palette": "mediainfo.themes.color_palette.ColorPaletteTheme",
    "equalizer": "mediainfo.themes.equalizer.EqualizerTheme",
    "glow": "mediainfo.themes.glow.GlowTheme",
    "ken_burns": "mediainfo.themes.ken_burns.KenBurnsTheme",
    "lyrics_ticker": "mediainfo.themes.lyrics_ticker.LyricsTickerTheme",
    "media_mosaic": "mediainfo.themes.media_mosaic.MediaMosaicTheme",
    "progress_bar": "mediainfo.themes.progress_bar.ProgressBarTheme",
    "timeline": "mediainfo.themes.timeline.TimelineTheme",
    "vinyl": "mediainfo.themes.vinyl.VinylTheme",
    "word_cloud": "mediainfo.themes.word_cloud.WordCloudTheme",
}

ENRICHER_CLASSES: dict[str, Union[str, type]] = {
    "ai_artwork": "mediainfo.enrichers.ai_artwork.AiArtworkEnricher",
    "discogs": "mediainfo.enrichers.discogs.DiscogsEnricher",
    "fanarttv": "mediainfo.enrichers.fanarttv.FanartTvEnricher",
    "fingerprint": "mediainfo.enrichers.fingerprint.FingerprintEnricher",
    "lastfm": "mediainfo.enrichers.lastfm.LastFmEnricher",
    "library": "mediainfo.enrichers.library.LibraryEnricher",
    "lidarr": "mediainfo.enrichers.lidarr.LidarrEnricher",
    "mediadata": "mediainfo.enrichers.mediadata.MediaDataArtworkEnricher",
    "musicbrainz": "mediainfo.enrichers.musicbrainz.MusicBrainzEnricher",
    "omdb": "mediainfo.enrichers.omdb.OmdbEnricher",
    "radarr": "mediainfo.enrichers.radarr.RadarrEnricher",
    "sonarr": "mediainfo.enrichers.sonarr.SonarrEnricher",
    "svt": "mediainfo.enrichers.svt.SvtEnricher",
    "thetvdb": "mediainfo.enrichers.thetvdb.TheTvDbEnricher",
    "tmdb": "mediainfo.enrichers.tmdb.TmdbEnricher",
    "wikipedia": "mediainfo.enrichers.wikipedia.WikipediaEnricher",
}

# Foundation for roadmap items 8/9 (lyrics / AI-generated text enrichers,
# see mediainfo/enrichers/text_base.py). Adding another plugin means one
# entry here (dotted class path) plus its config dataclass in
# mediainfo.config.TEXT_ENRICHER_CONFIG_TYPES.
TEXT_ENRICHER_CLASSES: dict[str, Union[str, type]] = {
    "lrclib": "mediainfo.enrichers.lrclib.LrclibEnricher",
    "mediadata": "mediainfo.enrichers.mediadata_lyrics.MediaDataLyricsEnricher",
    "ollama_text": "mediainfo.enrichers.ollama_text.OllamaTextEnricher",
}

IDLE_CLASSES: dict[str, Union[str, type]] = {
    "arts": "mediainfo.idle.arts.ArtsWallpaperSource",
    "lastfm": "mediainfo.idle.lastfm.LastFmWallpaperSource",
    "library": "mediainfo.idle.library.LibraryWallpaperSource",
    "local": "mediainfo.idle.local.LocalWallpaperSource",
    "pexels": "mediainfo.idle.pexels.PexelsWallpaperSource",
    "unsplash": "mediainfo.idle.unsplash.UnsplashWallpaperSource",
}

# Which extra constructor argument (if any) wiring.build_enrichers() /
# build_text_enrichers() / build_idle_source() must pass a plugin, beyond
# its own config, is now self-declared on the class via `capabilities`
# ("library", "cache_dir", "mediadata" - see ArtworkEnricher.capabilities)
# instead of a hand-maintained by-registry-key set here (H3 in
# docs/architecture-usability-review-2026-07.md) - a plugin that needs one
# of these declares it on itself, so it can't drift out of sync with a
# parallel list.

# Config attributes to include per output type in the /health response.
OUTPUT_DETAIL_FIELDS: dict = {
    "config": ["label"],
    "esp_display": ["label", "width", "height"],
    "feed": ["label", "title"],
    "folder": ["label", "dir"],
    "info": ["label"],
    "mqtt": ["label", "host", "port", "topic"],
    "nest_hub": ["label", "device_ip"],
    "pixoo": ["label", "ip"],
    "pixoo16": ["label", "ip"],
    "themes": ["label"],
    "ulanzi": ["label", "device_ip"],
    "video": ["label"],
    "web": ["label"],
}


def resolve(path: str) -> Optional[type]:
    """Import and return the class at a dotted path, e.g.
    "mediainfo.sources.kodi.KodiSource" - or None (logged) if that plugin's
    own dependency isn't installed (see N3 in
    docs/architecture-usability-review-2026-07.md: most requirements.txt
    packages are also available as pyproject.toml extras for a leaner
    install, e.g. `pip install mediainfo[appletv]` instead of the full
    `-r requirements.txt`). Every get_*_class() below funnels through this
    one function, so a missing dependency is skipped the same way an
    unknown plugin name already is - see wiring.py's build_sources() etc.,
    which treat a None return as "log and move on", not "crash the whole
    boot sequence" - rather than duplicating that handling per call site.
    """
    module_path, _, class_name = path.rpartition(".")
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        logger.error(
            "Could not load %s (%s): %s. Install its dependency (see "
            "requirements.txt, or `pip install mediainfo[extra]` - see "
            "pyproject.toml's optional-dependencies) or remove it from config.yaml.",
            class_name,
            path,
            exc,
        )
        return None
    return getattr(module, class_name)


def _resolve_entry(entry: Union[str, type, None]) -> Optional[type]:
    if entry is None:
        return None
    if isinstance(entry, str):
        return resolve(entry)
    return entry  # already a class - e.g. patched directly in tests


def get_source_class(name: str) -> Optional[type]:
    return _resolve_entry(SOURCE_CLASSES.get(name))


def get_output_class(name: str) -> Optional[type]:
    return _resolve_entry(OUTPUT_CLASSES.get(name))


def get_enricher_class(name: str) -> Optional[type]:
    return _resolve_entry(ENRICHER_CLASSES.get(name))


def get_text_enricher_class(name: str) -> Optional[type]:
    return _resolve_entry(TEXT_ENRICHER_CLASSES.get(name))


def get_idle_class(name: str) -> Optional[type]:
    return _resolve_entry(IDLE_CLASSES.get(name))


def get_theme_class(name: str) -> Optional[type]:
    return _resolve_entry(THEME_CLASSES.get(name))


def _name_for_class(registry: dict, cls: type) -> Optional[str]:
    """Reverse lookup: registry key for an already-imported class, by
    comparing its dotted path against the registry - no import needed,
    since `cls` is already loaded by the time this is called (it's only
    ever used on instantiated, active outputs/enrichers)."""
    path = f"{cls.__module__}.{cls.__qualname__}"
    for name, entry in registry.items():
        if entry == path or entry is cls:
            return name
    return None


def output_name_for_class(cls: type) -> Optional[str]:
    return _name_for_class(OUTPUT_CLASSES, cls)


def instance_keys(outputs: list) -> "list[tuple[str, int]]":
    """Each running output's (type, index among the running ones of that
    type) - how /health and the config UI tell them apart."""
    counts: dict[str, int] = {}
    keys = []
    for output in outputs:
        name = output_name_for_class(type(output)) or type(output).__name__
        keys.append((name, counts.get(name, 0)))
        counts[name] = counts.get(name, 0) + 1
    return keys


def enricher_name_for_class(cls: type) -> Optional[str]:
    return _name_for_class(ENRICHER_CLASSES, cls)
