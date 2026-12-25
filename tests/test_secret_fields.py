"""Secret config fields: one classification, for both the config form and
/health - and none of their values in /health."""

import dataclasses
import json
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from mediainfo.config import Config
from mediainfo.config.enrichers import ENRICHER_CONFIG_TYPES
from mediainfo.config.idle import IDLE_CONFIG_TYPES
from mediainfo.config.outputs import OUTPUT_CONFIG_TYPES
from mediainfo.config.secrets import is_secret_field
from mediainfo.config.sources import SOURCE_CONFIG_TYPES
from mediainfo.configui.config_schema import _scalar_fields
from mediainfo.health import config_detail_fields, make_health_provider
from mediainfo.registries import OUTPUT_DETAIL_FIELDS

_MARKER = "sEcReT-value"
_SECTIONS = {
    "sources": SOURCE_CONFIG_TYPES,
    "enrichers": ENRICHER_CONFIG_TYPES,
    "outputs": OUTPUT_CONFIG_TYPES,
    "idle": IDLE_CONFIG_TYPES,
}


@pytest.mark.parametrize(
    "name",
    [
        "password",
        "token",
        "refresh_token",
        "api_key",
        "pexels_api_key",
        "access_key",
        "client_secret",
        "pin",
        "mrp_credentials",
        "adb_key_path",
        "API_KEY",
    ],
)
def test_secret_names(name):
    assert is_secret_field(name)


@pytest.mark.parametrize("name", ["host", "port", "username", "client_id", "label", "entity_id"])
def test_ordinary_names(name):
    assert not is_secret_field(name)


def _filled(cls):
    """An enabled config with every secret text field set to the marker."""
    secrets = {
        f.name: _MARKER
        for f in dataclasses.fields(cls)
        if f.type == "str" and is_secret_field(f.name)
    }
    return cls(enabled=True, **secrets), set(secrets)


@pytest.mark.parametrize("section, name", [(s, n) for s, types in _SECTIONS.items() for n in types])
def test_form_and_health_agree(section, name):
    cls = _SECTIONS[section][name]
    config, secrets = _filled(cls)
    form = {f["name"]: f["secret"] for f in _scalar_fields(cls, section, name)}
    assert {n for n, secret in form.items() if secret} >= secrets & set(form)
    shown = config_detail_fields(config)
    assert not [n for n in shown if form.get(n) or is_secret_field(n)]
    assert _MARKER not in json.dumps(shown)


@pytest.mark.parametrize("active", [False, True])
def test_no_secret_value_in_the_health_payload(active):
    config = Config.from_dict({})
    for section, types in _SECTIONS.items():
        filled = {name: _filled(cls)[0] for name, cls in types.items()}
        assert any(_MARKER in str(vars(c)) for c in filled.values())
        setattr(
            config, section, {n: [c] for n, c in filled.items()} if section == "outputs" else filled
        )

    def plugin(name, **attributes):
        plugin = MagicMock(availability_reason=None, **attributes)
        plugin.name = name
        plugin.health_check.return_value = None
        return plugin

    orch = MagicMock(sources=[], enrichers=[], idle_source=None)
    if active:
        orch.sources = [plugin(name) for name in config.sources]
    orch.get_health.return_value = {
        "active_source": None,
        "source_last_polled_ago": {},
        "output_errors": {},
        "source_backoff_seconds": {},
        "source_failing_for_seconds": {},
        "uptime_seconds": 0,
        "seconds_since_last_tick": 1,
        "poll_interval_seconds": 5,
        "rotation_interval_seconds": 30,
        "now_playing": None,
        "idle_wallpapers_loaded": 0,
        "hitster_safe": False,
    }
    payload = make_health_provider(orch, config, [])()
    assert {s["name"] for s in payload["sources"]} >= set(config.sources)
    assert _MARKER not in json.dumps(payload)


def test_output_details_name_no_secret_fields():
    assert not [f for fields in OUTPUT_DETAIL_FIELDS.values() for f in fields if is_secret_field(f)]


def test_health_does_not_load_the_config_ui():
    code = "import sys, mediainfo.health; sys.exit(any('configui' in m for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 0
