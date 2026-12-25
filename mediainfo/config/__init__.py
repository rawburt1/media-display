"""Configuration loading: YAML file -> dataclasses.

Split into one module per plugin family (sources/outputs/enrichers/idle)
plus shared.py for cross-cutting config (cache/library/logging/auth) -
this module re-exports all of them so existing `from mediainfo.config
import X` call sites are unaffected by the split.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Union

import yaml

from mediainfo.config.enrichers import (
    ENRICHER_CONFIG_TYPES,
    AiArtworkConfig,
    DiscogsConfig,
    FanartTvConfig,
    FingerprintConfig,
    LastFmConfig,
    LibraryEnricherConfig,
    LidarrConfig,
    MediaDataArtworkEnricherConfig,
    MediaDataWordcloudConfig,
    MusicBrainzConfig,
    OmdbConfig,
    RadarrConfig,
    SonarrConfig,
    SvtConfig,
    TheTvDbConfig,
    TmdbConfig,
    WikipediaConfig,
)
from mediainfo.config.idle import (
    ArtsWallpaperConfig,
    IDLE_CONFIG_TYPES,
    LastFmHistoryConfig,
    LibraryIdleConfig,
    LocalWallpaperConfig,
    PexelsWallpaperConfig,
    UnsplashWallpaperConfig,
)
from mediainfo.config.migrations import CURRENT_CONFIG_VERSION, migrate_config
from mediainfo.config.outputs import (
    OUTPUT_CONFIG_TYPES,
    AutoRotateConfig,
    AutoRotatePresetConfig,
    ConfigUiConfig,
    EspDisplayConfig,
    FeedConfig,
    FolderConfig,
    InfoConfig,
    MqttConfig,
    NestHubConfig,
    Pixoo16Config,
    PixooConfig,
    ThemesConfig,
    UlanziConfig,
    VideoOutputConfig,
    WebConfig,
)
from mediainfo.config.shared import (
    AlertConfig,
    AuthConfig,
    CacheConfig,
    HistoryConfig,
    HttpServerConfig,
    LibraryConfig,
    LoggingConfig,
    MediaDataConfig,
    MediaDataRefreshConfig,
    OverridesConfig,
    PostersConfig,
)
from mediainfo.config.sources import (
    SOURCE_CONFIG_TYPES,
    AppleTvConfig,
    BrowserConfig,
    ChromecastConfig,
    EmbyConfig,
    Foobar2000Config,
    HomeAssistantConfig,
    JellyfinConfig,
    KodiConfig,
    LmsConfig,
    MopidyConfig,
    MpdConfig,
    PlexConfig,
    ShieldConfig,
    SonosConfig,
    SpotifyConfig,
    VinylConfig,
    VlcConfig,
    YoutubeConfig,
)
from mediainfo.config.text_enrichers import (
    TEXT_ENRICHER_CONFIG_TYPES,
    LrclibConfig,
    MediaDataLyricsEnricherConfig,
    OllamaTextConfig,
)
from mediainfo.config.themes import (
    THEMES_CONFIG_TYPES,
    ArtistSpotlightConfig,
    BlurredBackgroundConfig,
    CastMosaicConfig,
    ColorPaletteConfig,
    EqualizerConfig,
    GlowConfig,
    KenBurnsConfig,
    LyricsTickerConfig,
    MediaMosaicConfig,
    ProgressBarConfig,
    TimelineConfig,
    VinylThemeConfig,
    WordCloudConfig,
)

__all__ = [
    "AiArtworkConfig",
    "AlertConfig",
    "AppleTvConfig",
    "ArtistSpotlightConfig",
    "ArtsWallpaperConfig",
    "AuthConfig",
    "AutoRotateConfig",
    "AutoRotatePresetConfig",
    "BlurredBackgroundConfig",
    "BrowserConfig",
    "CacheConfig",
    "CastMosaicConfig",
    "ChromecastConfig",
    "ColorPaletteConfig",
    "Config",
    "ConfigUiConfig",
    "CURRENT_CONFIG_VERSION",
    "DiscogsConfig",
    "EmbyConfig",
    "ENRICHER_CONFIG_TYPES",
    "EqualizerConfig",
    "FanartTvConfig",
    "EspDisplayConfig",
    "FeedConfig",
    "FingerprintConfig",
    "FolderConfig",
    "Foobar2000Config",
    "GlowConfig",
    "HistoryConfig",
    "HomeAssistantConfig",
    "HttpServerConfig",
    "IDLE_CONFIG_TYPES",
    "InfoConfig",
    "JellyfinConfig",
    "KenBurnsConfig",
    "KodiConfig",
    "LastFmConfig",
    "LastFmHistoryConfig",
    "LibraryConfig",
    "LibraryEnricherConfig",
    "LibraryIdleConfig",
    "LidarrConfig",
    "LmsConfig",
    "LocalWallpaperConfig",
    "LoggingConfig",
    "LrclibConfig",
    "LyricsTickerConfig",
    "MediaDataArtworkEnricherConfig",
    "MediaDataConfig",
    "MediaDataLyricsEnricherConfig",
    "MediaDataRefreshConfig",
    "MediaDataWordcloudConfig",
    "MediaMosaicConfig",
    "MopidyConfig",
    "MpdConfig",
    "MqttConfig",
    "MusicBrainzConfig",
    "NestHubConfig",
    "OllamaTextConfig",
    "OmdbConfig",
    "OUTPUT_CONFIG_TYPES",
    "OverridesConfig",
    "PostersConfig",
    "PexelsWallpaperConfig",
    "Pixoo16Config",
    "PixooConfig",
    "PlexConfig",
    "ProgressBarConfig",
    "RadarrConfig",
    "ShieldConfig",
    "SonarrConfig",
    "SonosConfig",
    "SOURCE_CONFIG_TYPES",
    "SpotifyConfig",
    "SvtConfig",
    "TEXT_ENRICHER_CONFIG_TYPES",
    "TheTvDbConfig",
    "THEMES_CONFIG_TYPES",
    "ThemesConfig",
    "TimelineConfig",
    "TmdbConfig",
    "UlanziConfig",
    "UnsplashWallpaperConfig",
    "VideoOutputConfig",
    "VinylConfig",
    "VinylThemeConfig",
    "VlcConfig",
    "WebConfig",
    "WikipediaConfig",
    "WordCloudConfig",
    "YoutubeConfig",
]

_logger = logging.getLogger(__name__)

# Matches ${VAR_NAME} and ${VAR_NAME:-default} in YAML string values.
_ENV_VAR_RE = re.compile(r"\$\{([^}:]+)(?::-([^}]*))?\}")


def _expand_env_vars(value: Any) -> Any:
    """Recursively expand ${VAR} and ${VAR:-default} in all string values.

    ${VAR}          → value of VAR, or the literal '${VAR}' if not set
    ${VAR:-default} → value of VAR, or 'default' if not set

    Applied to the raw YAML dict before Config.from_dict() processes it,
    so credentials can be kept out of config.yaml and passed via the
    environment instead:
      sources:
        spotify:
          client_secret: ${SPOTIFY_CLIENT_SECRET}
    """
    if isinstance(value, str):

        def _replace(m: re.Match) -> str:
            var_name, fallback = m.group(1), m.group(2)
            env_val = os.environ.get(var_name)
            if env_val is not None:
                return env_val
            return fallback if fallback is not None else m.group(0)

        return _ENV_VAR_RE.sub(_replace, value)
    if isinstance(value, dict):
        return {k: _expand_env_vars(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env_vars(v) for v in value]
    return value


@dataclasses.dataclass
class Config:
    poll_interval_seconds: int
    # How often (in seconds) to switch to the next image for the currently
    # playing item, when more than one is available. Actual rotation is only
    # checked on poll ticks, so this is effectively rounded up to the nearest
    # multiple of poll_interval_seconds.
    rotation_interval_seconds: int
    priority: list[str]
    sources: dict[str, Any]
    # Each output type maps to a list of configs, so the same output type
    # (e.g. "web" or "ulanzi") can be configured multiple times to run
    # several instances side by side.
    outputs: dict[str, list[Any]]
    enrichers: dict[str, Any]
    # Lyrics/AI-generated-text plugins (see TEXT_ENRICHER_CONFIG_TYPES and
    # mediainfo/enrichers/text_base.py) - "lrclib" today.
    text_enrichers: dict[str, Any]
    idle: dict[str, Any]
    cache: CacheConfig
    library: LibraryConfig
    logging: LoggingConfig
    auth: AuthConfig
    # The single HTTP server every Flask-based output shares - see
    # HttpServerConfig. Replaces each output's own host/port fields
    # (removed in config_version 2 - see mediainfo/config/migrations.py).
    http: HttpServerConfig
    # Backoff for sources whose device/service couldn't be reached - see
    # MediaSource.last_poll_failed. Delay starts at backoff_initial_seconds,
    # doubles after each consecutive failure, and is capped at
    # backoff_max_seconds.
    backoff_initial_seconds: int = 30
    backoff_max_seconds: int = 300
    # How long (in seconds) to tolerate a source reporting "nothing
    # playing" before actually switching outputs to idle, while something
    # was already playing - covers a source briefly reporting no active
    # session for a single poll or two during normal playback (e.g.
    # Kodi's active-player list momentarily empty around a scene
    # transition) without flashing every output to idle and back.
    nothing_playing_grace_seconds: float = 2
    # Per-enricher wall-clock deadline (in seconds): if a single enricher
    # call hasn't returned by this long, the tick moves on to the next
    # enricher instead of blocking every display on it (C2 in
    # docs/architecture-usability-review-2026-07.md). An enricher whose own
    # config exposes `timeout_seconds` (e.g. ai_artwork, ollama_text) uses
    # that value instead - see mediainfo/orchestrator_artwork.py.
    enrichment_deadline_seconds: float = 30
    enrichment_budget_seconds: float = 45
    alerts: AlertConfig = dataclasses.field(default_factory=AlertConfig)
    overrides: OverridesConfig = dataclasses.field(default_factory=OverridesConfig)
    history: HistoryConfig = dataclasses.field(default_factory=HistoryConfig)
    posters: PostersConfig = dataclasses.field(default_factory=PostersConfig)
    # Order to try enabled idle wallpaper sources in (e.g. ["pexels",
    # "local", "unsplash"]) - mirrors the top-level `priority` list above,
    # but for idle sources. Any enabled idle source not listed here is
    # tried last, in the order it appears under `idle:`. Leave empty (the
    # default) to just use that config.yaml order for everyone.
    idle_priority: list[str] = dataclasses.field(default_factory=list)
    # "priority" (default): try idle sources in idle_priority order, use
    # the first one with wallpapers available - never mixed with another
    # source's pictures in the same batch. "random": same "use exactly one
    # source, never mixed" rule, but a source is picked at random each
    # batch instead of always preferring the highest-priority one.
    idle_mode: str = "priority"
    # Unified artwork/lyrics/metadata cache (see mediainfo/media_data_store.py),
    # read by the opt-in enrichers.mediadata / text_enrichers.mediadata plugins.
    mediadata: MediaDataConfig = dataclasses.field(default_factory=MediaDataConfig)

    @classmethod
    def load(cls, path: Union[str, Path], *, strict_reload: bool = False) -> "Config":
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(
                f"Config file not found: {path}. "
                "Copy config.example.yaml to config.yaml and fill in your settings."
            )

        with path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        if strict_reload:
            if not isinstance(raw, dict) or not raw:
                raise ValueError("Refusing to reload an empty or malformed configuration")
            for name in raw.get("sources") or {}:
                if name not in SOURCE_CONFIG_TYPES:
                    raise ValueError(f"Unknown source plugin: {name}")
        return cls.from_dict(_expand_env_vars(raw))

    @classmethod
    def from_dict(cls, raw: dict) -> "Config":
        """Build a Config from an already-parsed YAML dict.

        Split out from `load()` so callers that already hold a parsed dict
        (e.g. the `config` output's validate-before-save logic) can build
        and validate a Config without writing it to a file first.
        """
        raw = migrate_config(raw)
        budget = float(raw.get("enrichment_budget_seconds", 45))
        if not math.isfinite(budget) or budget <= 0:
            raise ValueError("enrichment_budget_seconds must be finite and positive")

        sources = {}
        for name, values in (raw.get("sources") or {}).items():
            if name not in SOURCE_CONFIG_TYPES:
                _logger.warning(
                    "Unknown source plugin %r in config — ignored. Check for typos.", name
                )
                continue
            sources[name] = SOURCE_CONFIG_TYPES[name](**values)

        outputs: dict[str, list[Any]] = {}
        for name, value in (raw.get("outputs") or {}).items():
            if name not in OUTPUT_CONFIG_TYPES:
                _logger.warning(
                    "Unknown output plugin %r in config — ignored. Check for typos.", name
                )
                continue
            config_cls = OUTPUT_CONFIG_TYPES[name]
            entries = value if isinstance(value, list) else [value]
            outputs[name] = [config_cls(**entry) for entry in entries]

        enrichers = {}
        for name, values in (raw.get("enrichers") or {}).items():
            if name not in ENRICHER_CONFIG_TYPES:
                _logger.warning(
                    "Unknown enricher plugin %r in config — ignored. Check for typos.", name
                )
                continue
            enrichers[name] = ENRICHER_CONFIG_TYPES[name](**values)

        text_enrichers = {}
        for name, values in (raw.get("text_enrichers") or {}).items():
            if name not in TEXT_ENRICHER_CONFIG_TYPES:
                _logger.warning(
                    "Unknown text enricher plugin %r in config — ignored. Check for typos.", name
                )
                continue
            text_enrichers[name] = TEXT_ENRICHER_CONFIG_TYPES[name](**values)

        idle = {}
        for name, values in (raw.get("idle") or {}).items():
            if name not in IDLE_CONFIG_TYPES:
                _logger.warning(
                    "Unknown idle wallpaper source %r in config — ignored. Check for typos.", name
                )
                continue
            idle[name] = IDLE_CONFIG_TYPES[name](**values)

        # Nested `refresh:` block - unlike the flat sections above, this one
        # doesn't fit the plain Cls(**raw) pattern since MediaDataConfig
        # itself nests another dataclass.
        media_data_raw = raw.get("mediadata") or {}
        mediadata = MediaDataConfig(
            path=media_data_raw.get("path", "./mediadata"),
            cache_first=media_data_raw.get("cache_first", True),
            refresh=MediaDataRefreshConfig(**(media_data_raw.get("refresh") or {})),
        )

        return cls(
            poll_interval_seconds=raw.get("poll_interval_seconds", 5),
            rotation_interval_seconds=raw.get("rotation_interval_seconds", 30),
            priority=raw.get("priority", []),
            sources=sources,
            outputs=outputs,
            enrichers=enrichers,
            text_enrichers=text_enrichers,
            idle=idle,
            cache=CacheConfig(**(raw.get("cache") or {})),
            library=LibraryConfig(**(raw.get("library") or {})),
            logging=LoggingConfig(**(raw.get("logging") or {})),
            auth=AuthConfig(**(raw.get("auth") or {})),
            http=HttpServerConfig(**(raw.get("http") or {})),
            backoff_initial_seconds=raw.get("backoff_initial_seconds", 30),
            backoff_max_seconds=raw.get("backoff_max_seconds", 300),
            nothing_playing_grace_seconds=raw.get("nothing_playing_grace_seconds", 2),
            enrichment_deadline_seconds=raw.get("enrichment_deadline_seconds", 30),
            enrichment_budget_seconds=budget,
            alerts=AlertConfig(**(raw.get("alerts") or {})),
            overrides=OverridesConfig(**(raw.get("overrides") or {})),
            history=HistoryConfig(**(raw.get("history") or {})),
            posters=PostersConfig(**(raw.get("posters") or {})),
            idle_priority=raw.get("idle_priority", []),
            idle_mode=raw.get("idle_mode", "priority"),
            mediadata=mediadata,
        )
