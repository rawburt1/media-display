"""Config validation: warns about common mistakes that otherwise fail
silently (a plugin enabled but missing from `priority`, a plugin enabled
with a blank credential, auth enabled with no real username/password).

Split out from __main__.py so this knowledge lives next to what it
validates rather than in the CLI entry point - run at startup and after
every config-file reload, since these mistakes are just as easy to make
through the config UI as by hand.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Optional

from mediainfo.config import Config

logger = logging.getLogger(__name__)

# (category, type name) -> required field name(s) for that type to be able
# to do anything once enabled. Deliberately excludes appletv's credentials
# (blank is a normal, expected state before `python -m mediainfo auth
# appletv` has been run, not a mistake) and anything with no credential at
# all (musicbrainz, wikipedia, library, sonos, kodi, shield, youtube, vinyl).
_REQUIRED_CREDENTIAL_FIELDS: dict[tuple, list] = {
    ("sources", "plex"): ["token"],
    ("sources", "emby"): ["api_key"],
    ("sources", "homeassistant"): ["token"],
    ("sources", "jellyfin"): ["api_key"],
    ("sources", "spotify"): ["client_id", "client_secret"],
    ("enrichers", "fanarttv"): ["api_key"],
    ("enrichers", "thetvdb"): ["api_key"],
    ("enrichers", "discogs"): ["token"],
    ("enrichers", "lastfm"): ["api_key"],
    ("enrichers", "sonarr"): ["api_key"],
    ("enrichers", "radarr"): ["api_key"],
    ("enrichers", "lidarr"): ["api_key"],
    ("idle", "unsplash"): ["access_key"],
    ("idle", "lastfm"): ["api_key"],
}


def output_address_error(config: Config) -> Optional[str]:
    """Why the enabled outputs that serve web pages can't each get an address
    of their own, or None if they can. The address comes from the type and,
    from the second instance on, its label (wiring._compute_url_mount()) -
    without one the program can't start at all, so the config UI must refuse
    to save such a config.
    """
    from mediainfo import registries
    from mediainfo.outputs.base import Output

    for name, instances in config.outputs.items():
        enabled = [c for c in instances if c.enabled]
        if len(enabled) < 2:
            continue
        cls: Any = registries.get_output_class(name)
        if cls is None or cls.build_http_blueprint is Output.build_http_blueprint:
            continue
        seen: set[str] = set()
        for number, instance in enumerate(enabled, 1):
            if number == 1 or not cls.serves_http_with(instance):
                continue
            label = instance.label
            if not label:
                return (
                    f"outputs.{name}: display {number} of {len(enabled)} needs a name (label). "
                    f"The name becomes part of its web address, so every display after the "
                    f"first must have one, e.g. bedroom."
                )
            if label in seen:
                return (
                    f"outputs.{name}: two displays are both named {label!r}. The name becomes "
                    f"part of the web address, so give each its own."
                )
            seen.add(label)
    return None


def validate_config(config: Config) -> None:
    """Log warnings for common config mistakes that otherwise fail
    silently. Run at startup and after every reload, since the mistakes
    this guards against are just as easy to make through the config UI
    later as they are by hand up front.
    """
    for name, source_config in config.sources.items():
        if source_config.enabled and name not in config.priority:
            logger.warning(
                "sources.%s is enabled but not listed in priority - it will never be "
                "polled. Add it to the priority list to actually use it.",
                name,
            )

    for (category, name), fields in _REQUIRED_CREDENTIAL_FIELDS.items():
        item = getattr(config, category).get(name)
        if item is None or not getattr(item, "enabled", False):
            continue
        missing = [f for f in fields if not getattr(item, f, None)]
        if missing:
            logger.warning(
                "%s.%s is enabled but %s %s blank - it will fail on every attempt.",
                category,
                name,
                " and ".join(missing),
                "is" if len(missing) == 1 else "are",
            )

    if config.auth.enabled and not (config.auth.username and config.auth.password):
        logger.warning(
            "auth.enabled is true but username/password is blank - this means *any* "
            "request presenting empty credentials will authenticate successfully, "
            "which is no real protection. Set a real username/password."
        )

    for (category, name), fields in _REQUIRED_CREDENTIAL_FIELDS.items():
        item = getattr(config, category).get(name)
        if item is None or not getattr(item, "enabled", False):
            continue
        for f in fields:
            val = getattr(item, f, None)
            if val and "${" in val:
                logger.warning(
                    "%s.%s.%s contains an unexpanded env var reference ('%s') — "
                    "the environment variable was not set at startup.",
                    category,
                    name,
                    f,
                    val,
                )


def validate_reload(old: Config, new: Config) -> None:
    """Reject unsafe runtime values before starting or stopping anything."""
    from mediainfo.config.sources import SOURCE_CONFIG_TYPES

    for name in (
        "poll_interval_seconds",
        "rotation_interval_seconds",
        "enrichment_deadline_seconds",
        "backoff_initial_seconds",
        "backoff_max_seconds",
        "nothing_playing_grace_seconds",
    ):
        value = getattr(new, name)
        minimum_ok = name == "nothing_playing_grace_seconds"
        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value < 0
            or (value == 0 and not minimum_ok)
        ):
            raise ValueError(f"Invalid {name}")
    if not isinstance(new.priority, list) or not all(isinstance(n, str) for n in new.priority):
        raise ValueError("priority must be a list of source names")
    if len(set(new.priority)) != len(new.priority):
        raise ValueError("Duplicate source in priority")
    for name in new.priority:
        if name not in SOURCE_CONFIG_TYPES and name not in old.priority:
            raise ValueError(f"Unknown source in priority: {name}")
        cfg = new.sources.get(name)
        if (
            cfg is None
            or not cfg.enabled
            or (cfg == old.sources.get(name) and name in old.priority)
        ):
            continue
        port = getattr(cfg, "port", None)
        if port is not None and not 1 <= port <= 65535:
            raise ValueError(f"Invalid port for {name}")
        for key in _REQUIRED_CREDENTIAL_FIELDS.get(("sources", name), ()):
            value = getattr(cfg, key, "")
            if not value or "${" in value:
                raise ValueError(f"Missing sources.{name}.{key}")
