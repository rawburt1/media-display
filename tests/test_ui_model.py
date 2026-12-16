"""Tests for the Fas 1 GUI-redesign backend model: ui_model.UiComponent/
UiPipeline/UiDashboard and their builder (ui_builder.py), plus the new
read-only /api/ui/* routes in config_ui.py. See
docs/gui-redesign-phase0-inventory.md for the overall plan.
"""

import shutil
from pathlib import Path

from unittest.mock import patch

import pytest
from flask import Flask

from mediainfo.config import ConfigUiConfig
from mediainfo.configui.config_schema import _build_schema
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.configui.ui_builder import build_components, build_dashboard
from mediainfo.configui.ui_model import UiComponent, UiPipeline

EXAMPLE_CONFIG = Path(__file__).resolve().parents[1] / "config.example.yaml"


def _output(config_path, **kwargs):
    return ConfigUiOutput(ConfigUiConfig(enabled=True), config_path, **kwargs)


def _client(out, url_prefix=""):
    """See tests/test_nest_hub.py for the harness pattern (H1, see
    docs/architecture-usability-review-2026-07.md). static_folder=None
    matches the real SharedHttpServer - see its own comment for why."""
    app = Flask("mediainfo.outputs.config_ui", static_folder=None)
    app.register_blueprint(out.build_http_blueprint(url_prefix), url_prefix=url_prefix or None)
    return app.test_client()


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE_CONFIG, path)
    return path


@pytest.fixture
def incomplete_config_path(tmp_path):
    """Same fixture idea as tests/test_config_ui.py's incomplete_config_path
    (kept file-local per this repo's no-conftest.py convention): blanks
    sources.kodi.host on an otherwise-enabled, otherwise-untouched Kodi
    source."""
    path = tmp_path / "config.yaml"
    text = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    text = text.replace(
        "host: 192.168.1.21       # IP address of the machine running Kodi",
        'host: ""                 # IP address of the machine running Kodi',
    )
    path.write_text(text, encoding="utf-8")
    return path


def _components(config_path):
    return _output(config_path)._build_ui_components()


def _by_id(components, id_):
    return next(c for c in components if c.id == id_)


# ---------------------------------------------------------------------------
# build_components(): category/type mapping
# ---------------------------------------------------------------------------


def test_enabled_source_is_media_component(config_path):
    kodi = _by_id(_components(config_path), "sources.kodi")
    assert kodi.category == "media"
    assert kodi.component_type == "source"
    assert kodi.enabled is True
    assert kodi.status in ("enabled", "connected")


def test_disabled_source_has_disabled_status(config_path):
    # A source with no section at all in config.yaml falls back to its
    # (disabled) default - N1 made every registered source type present in
    # config.example.yaml (see tests/test_config_example_coverage.py), so
    # this needs its own minimal config rather than relying on one of them
    # being incidentally absent.
    config_path.write_text("sources:\n  kodi:\n    enabled: true\n", encoding="utf-8")
    emby = _by_id(_components(config_path), "sources.emby")
    assert emby.enabled is False
    assert emby.status == "disabled"


def test_enabled_output_is_display_component(config_path):
    web = _by_id(_components(config_path), "outputs.web")
    assert web.category == "display"
    assert web.component_type == "output"
    assert web.enabled is True


def test_output_plumbing_types_are_excluded(config_path):
    ids = {c.id for c in _components(config_path)}
    assert "outputs.config" not in ids
    assert "outputs.themes" not in ids


def test_output_component_supports_multiple(config_path):
    # The new shell's instance picker (H5 M6) only renders for components
    # with this flag set - confirm it's still true rather than silently
    # regressing.
    web = _by_id(_components(config_path), "outputs.web")
    assert web.supports_multiple is True


def test_multi_instance_output_has_no_stale_showing_the_first_warning(config_path):
    # Pre-M6, a second+ instance was invisible from the new shell entirely,
    # flagged with a "showing the first" warning. The instance picker (H5
    # M6) makes every instance reachable, so that warning is gone now -
    # confirm it doesn't linger.
    config_path.write_text(
        """
outputs:
  folder:
    - enabled: true
      dir: ./artwork
    - enabled: true
      dir: ./artwork2
"""
    )
    folder = _by_id(_components(config_path), "outputs.folder")
    assert not any("showing the first" in w for w in folder.warnings)


def test_enricher_is_metadata_component(config_path):
    musicbrainz = _by_id(_components(config_path), "enrichers.musicbrainz")
    assert musicbrainz.category == "metadata"
    assert musicbrainz.component_type == "enricher"


def test_text_enricher_is_metadata_component(config_path):
    lrclib = _by_id(_components(config_path), "text_enrichers.lrclib")
    assert lrclib.category == "metadata"
    assert lrclib.component_type == "text_enricher"
    assert lrclib.supports_test is False


def test_theme_is_appearance_component(config_path):
    themes = _components(config_path)
    theme_ids = {c.id for c in themes if c.component_type == "theme"}
    assert "themes.vinyl" in theme_ids
    vinyl = _by_id(themes, "themes.vinyl")
    assert vinyl.category == "appearance"


def test_theme_disabled_when_its_host_output_is_disabled(config_path):
    # config.example.yaml has outputs.themes.enabled: false but
    # outputs.themes.themes.vinyl.enabled: true - a theme can't be "on" if
    # the output that would render it is off.
    vinyl = _by_id(_components(config_path), "themes.vinyl")
    assert vinyl.enabled is False


def test_theme_group_editor_is_appearance_component(config_path):
    editor = _by_id(_components(config_path), "themes.auto_rotate")
    assert editor.category == "appearance"
    assert editor.component_type == "theme_group_editor"
    field_names = {f.name for f in editor.essential_fields + editor.advanced_fields}
    assert field_names == {"enabled", "interval_seconds"}


def test_idle_source_is_media_component_without_test_support(config_path):
    idle = _by_id(_components(config_path), "idle.local")
    assert idle.category == "media"
    assert idle.component_type == "idle_source"
    assert idle.supports_test is False


def test_mediadata_and_cache_are_library_components(config_path):
    components = _components(config_path)
    mediadata = _by_id(components, "mediadata")
    cache = _by_id(components, "cache")
    assert mediadata.category == "library"
    assert mediadata.component_type == "mediadata"
    assert cache.category == "library"


def test_flat_sections_without_enabled_field_are_unknown_status(config_path):
    cache = _by_id(_components(config_path), "cache")
    assert cache.status == "unknown"


def test_auth_and_logging_are_advanced_components(config_path):
    components = _components(config_path)
    assert _by_id(components, "auth").category == "advanced"
    assert _by_id(components, "logging").category == "advanced"


def test_alerts_is_health_component(config_path):
    assert _by_id(_components(config_path), "alerts").category == "health"


# ---------------------------------------------------------------------------
# Required-field / needs_configuration status
# ---------------------------------------------------------------------------


def test_enabled_component_missing_required_field_needs_configuration(
    incomplete_config_path,
):
    kodi = _by_id(_components(incomplete_config_path), "sources.kodi")
    assert kodi.status == "needs_configuration"
    assert kodi.configured is False
    assert any("host" in w for w in kodi.warnings)


def test_disabled_component_with_missing_fields_has_no_warning(config_path):
    # A source that's not configured (enabled=False by default) and is
    # missing its required host/api_key must not surface as a warning,
    # since it's off by design (matches _compute_overview's existing
    # semantics). Custom minimal config, not config.example.yaml - N1 made
    # every registered source type present there (see
    # tests/test_config_example_coverage.py), so nothing in it is both
    # disabled and missing required fields anymore.
    config_path.write_text("sources:\n  kodi:\n    enabled: true\n", encoding="utf-8")
    emby = _by_id(_components(config_path), "sources.emby")
    assert emby.enabled is False
    assert emby.status == "disabled"
    assert emby.warnings == []


def test_secret_required_field_set_is_not_flagged_missing(config_path):
    # spotify.client_secret is required, secret, and set (to a placeholder)
    # in config.example.yaml - ConfigStore masks its *value* to "" (by
    # design), so "missing" must be computed from secrets_set, not value.
    spotify = _by_id(_components(config_path), "sources.spotify")
    assert spotify.status != "needs_configuration"
    assert spotify.configured is True


# ---------------------------------------------------------------------------
# Health mapping
# ---------------------------------------------------------------------------


def test_health_error_status_maps_to_component_error(config_path):
    out = _output(config_path)
    schema = _build_schema()
    values, secrets_set = out._store.get_values()
    output_instances, output_secrets_set = out._store.get_output_instances()
    health = {
        "sources": [{"name": "kodi", "status": "error", "last_error": "Could not connect"}],
        "outputs": [],
        "enrichers": [],
        "idle_sources": [],
    }
    components = build_components(
        schema, values, secrets_set, output_instances, output_secrets_set, {}, health
    )
    kodi = _by_id(components, "sources.kodi")
    assert kodi.status == "error"
    assert kodi.health == "error"
    assert "Could not connect" in kodi.warnings


def test_health_warning_status_maps_to_component_warning(config_path):
    """Fas 10: "warning" is a new, additive raw status - a Warning-health
    device (e.g. NETWORK_UNREACHABLE) must not read as "error"."""
    out = _output(config_path)
    schema = _build_schema()
    values, secrets_set = out._store.get_values()
    output_instances, output_secrets_set = out._store.get_output_instances()
    health = {
        "sources": [{"name": "kodi", "status": "warning", "last_error": "Unavailable"}],
        "outputs": [],
        "enrichers": [],
        "idle_sources": [],
    }
    components = build_components(
        schema, values, secrets_set, output_instances, output_secrets_set, {}, health
    )
    kodi = _by_id(components, "sources.kodi")
    assert kodi.status == "warning"


def test_source_gets_activity_from_health_entry(config_path):
    out = _output(config_path)
    schema = _build_schema()
    values, secrets_set = out._store.get_values()
    output_instances, output_secrets_set = out._store.get_output_instances()
    health = {
        "sources": [
            {"name": "kodi", "status": "idle", "activity": "sleeping", "activity_label": "Sleeping"}
        ],
        "outputs": [],
        "enrichers": [],
        "idle_sources": [],
    }
    components = build_components(
        schema, values, secrets_set, output_instances, output_secrets_set, {}, health
    )
    kodi = _by_id(components, "sources.kodi")
    assert kodi.activity == "sleeping"
    assert kodi.activity_label == "Sleeping"


def test_non_source_component_has_no_activity(config_path):
    """Outputs/enrichers/themes are Health-only - activity always None,
    regardless of what health.py reports for other component types."""
    for c in _components(config_path):
        if c.component_type != "source":
            assert c.activity is None
            assert c.activity_label is None


def test_output_ignores_activity_even_if_present_in_health_entry(config_path):
    out = _output(config_path)
    schema = _build_schema()
    values, secrets_set = out._store.get_values()
    output_instances, output_secrets_set = out._store.get_output_instances()
    health = {
        "sources": [],
        "outputs": [{"type": "web", "status": "ok", "activity": "playing"}],
        "enrichers": [],
        "idle_sources": [],
    }
    components = build_components(
        schema, values, secrets_set, output_instances, output_secrets_set, {}, health
    )
    web = _by_id(components, "outputs.web")
    assert web.activity is None


# ---------------------------------------------------------------------------
# Secrets: never leak a raw value, across every built component
# ---------------------------------------------------------------------------


def test_no_component_leaks_a_secret_value(config_path):
    for c in _components(config_path):
        for f in c.essential_fields + c.advanced_fields:
            if f.secret:
                assert f.value == ""


def test_list_field_with_known_choices_carries_them_through(config_path):
    # transition_exclude has a fixed set of valid values (config_schema.py's
    # _ENUM_CHOICES) - the new shell renders these as a toggle-button picker
    # instead of the freeform textarea used for e.g. speaker_ips.
    web = _by_id(_components(config_path), "outputs.web")
    field = next(
        f for f in web.essential_fields + web.advanced_fields if f.name == "transition_exclude"
    )
    assert field.choices == ["fade", "slide-left", "slide-right", "slide-up", "slide-down", "zoom"]


def test_list_field_choice_labels_and_default_carry_through(config_path):
    pixoo = _by_id(_components(config_path), "outputs.pixoo")
    field = next(
        f
        for f in pixoo.essential_fields + pixoo.advanced_fields
        if f.name == "playing_clock_alternate_media_types"
    )
    assert field.choices == ["music", "movie", "episode"]
    assert field.default == ["music", "movie", "episode"]
    assert field.choice_labels == {
        "music": "Music (albums)",
        "movie": "Movies",
        "episode": "TV series",
    }


def test_time_range_widget_marker_carries_through(config_path):
    pixoo = _by_id(_components(config_path), "outputs.pixoo")
    field = next(
        f for f in pixoo.essential_fields + pixoo.advanced_fields if f.name == "screen_off_hours"
    )
    assert field.widget == "time_range"


def test_brightness_schedule_widget_marker_carries_through(config_path):
    pixoo = _by_id(_components(config_path), "outputs.pixoo")
    field = next(
        f for f in pixoo.essential_fields + pixoo.advanced_fields if f.name == "brightness_schedule"
    )
    assert field.widget == "brightness_schedule"


def test_word_clock_choices_are_shown_up_front(config_path):
    components = _components(config_path)
    pixoo = _by_id(components, "outputs.pixoo")
    essential = {f.name: f for f in pixoo.essential_fields}
    assert {"idle_clock", "idle_clock_theme", "idle_clock_phrase"} <= essential.keys()
    assert essential["idle_clock_theme"].choices == ["plain", "neon"]
    web = _by_id(components, "outputs.web")
    assert {"idle_clock", "idle_clock_style"} <= {f.name for f in web.essential_fields}


# ---------------------------------------------------------------------------
# filter_fields: _OutputFilterMixin fields as their own block (H5 M3)
# ---------------------------------------------------------------------------


def test_output_component_has_filter_fields(config_path):
    pixoo = _by_id(_components(config_path), "outputs.pixoo")
    names = {f.name for f in pixoo.filter_fields}
    assert names == {
        "allow_media_types",
        "deny_media_types",
        "allow_sources",
        "deny_sources",
        "idle_when_filtered",
        "active_hours",
        "label",
    }


def test_filter_field_choices_and_widgets(config_path):
    pixoo = _by_id(_components(config_path), "outputs.pixoo")
    by_name = {f.name: f for f in pixoo.filter_fields}
    assert by_name["allow_media_types"].choices == ["music", "movie", "episode"]
    assert by_name["allow_sources"].choices == sorted(by_name["allow_sources"].choices)
    assert "sonos" in by_name["allow_sources"].choices
    assert by_name["active_hours"].widget == "time_range"
    assert by_name["idle_when_filtered"].type == "bool"
    assert by_name["label"].type == "str"


def test_non_output_components_have_no_filter_fields(config_path):
    # Sources/enrichers/themes don't have _OutputFilterMixin at all. config/
    # themes outputs don't get a component at all (see
    # test_output_plumbing_types_are_excluded above), so they're not
    # re-checked here.
    kodi = _by_id(_components(config_path), "sources.kodi")
    assert kodi.filter_fields == []


def test_config_path_points_at_the_right_yaml_location(config_path):
    components = _components(config_path)
    assert _by_id(components, "sources.kodi").config_path == "sources.kodi"
    assert _by_id(components, "outputs.pixoo").config_path == "outputs.pixoo"
    assert _by_id(components, "enrichers.fanarttv").config_path == "enrichers.fanarttv"


# ---------------------------------------------------------------------------
# /api/ui/components, /api/ui/component/<id>
# ---------------------------------------------------------------------------


def test_api_ui_components_returns_a_list(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/components").get_json()
    assert isinstance(data, list)
    assert len(data) > 0
    assert {"id", "category", "component_type", "status", "essential_fields"} <= data[0].keys()


def test_api_ui_component_returns_the_matching_one(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/component/sources.kodi").get_json()
    assert data["id"] == "sources.kodi"
    assert data["category"] == "media"


def test_api_ui_component_unknown_id_is_404(config_path):
    out = _output(config_path)
    resp = _client(out).get("/api/ui/component/does.not.exist")
    assert resp.status_code == 404
    assert "error" in resp.get_json()


def test_api_ui_components_does_not_leak_secrets(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/components").get_json()
    for c in data:
        for f in c["essential_fields"] + c["advanced_fields"]:
            if f["secret"]:
                assert f["value"] == ""


# ---------------------------------------------------------------------------
# /api/ui/pipelines
# ---------------------------------------------------------------------------


def test_api_ui_pipelines_returns_one_default_pipeline(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/pipelines").get_json()
    assert len(data) == 1
    assert data[0]["id"] == "default"


def test_pipeline_buckets_only_enabled_components(config_path):
    # emby is enabled in config.example.yaml as of N1 (see
    # tests/test_config_example_coverage.py), so a disabled-source check
    # needs its own minimal config instead.
    config_path.write_text(
        "sources:\n  kodi:\n    enabled: true\noutputs:\n  web:\n    enabled: true\n",
        encoding="utf-8",
    )
    out = _output(config_path)
    data = _client(out).get("/api/ui/pipelines").get_json()[0]
    assert "sources.kodi" in data["media_component_ids"]
    assert "sources.emby" not in data["media_component_ids"]
    assert "outputs.web" in data["display_component_ids"]
    assert "outputs.config" not in data["display_component_ids"]
    assert "outputs.themes" not in data["display_component_ids"]


def test_pipeline_with_no_enabled_sources_is_empty_not_broken(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("poll_interval_seconds: 5\n", encoding="utf-8")
    out = _output(path)
    data = _client(out).get("/api/ui/pipelines").get_json()[0]
    assert data["media_component_ids"] == []
    assert data["display_component_ids"] == []


# ---------------------------------------------------------------------------
# /api/ui/dashboard
# ---------------------------------------------------------------------------


def test_api_ui_dashboard_returns_expected_shape(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert "now_playing" in data
    assert "restart_required" in data
    assert data["pipeline"]["id"] == "default"
    assert "health" in data and "counts_by_status" in data["health"]


def test_api_ui_dashboard_has_no_warnings_for_intentionally_disabled_components(
    config_path,
):
    # http_host="127.0.0.1": isolates this from the (legitimate, separate)
    # "exposed without auth" warning, which fires by default now that the
    # shared HTTP server defaults to 0.0.0.0 - see
    # test_overview_reports_exposed_without_auth in test_config_ui.py for
    # that behavior's own dedicated coverage.
    out = _output(config_path, http_host="127.0.0.1")
    # Pin the temp-dir probe too, so a nearly-full /tmp on the machine
    # running the tests can't add its own (legitimate) warning here.
    with patch("mediainfo.configui.output.check_temp_dir", return_value=None):
        data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["health"]["warnings"] == []


def test_api_ui_dashboard_surfaces_needs_configuration_warning(incomplete_config_path):
    out = _output(incomplete_config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert any("host" in w for w in data["health"]["warnings"])


def test_api_ui_dashboard_works_without_currently_playing_data(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["now_playing"] is None
    assert data["active_source"] is None


def test_dashboard_quick_actions_has_no_restart_action_by_default(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["restart_required"] is False
    assert [a["id"] for a in data["quick_actions"]].count("restart") == 0


def test_api_ui_dashboard_includes_empty_activity_summary_without_health_provider(config_path):
    out = _output(config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["activity_summary"] == {}


# ---------------------------------------------------------------------------
# build_dashboard(): activity_summary (Fas 10)
# ---------------------------------------------------------------------------


def _component(component_type="source", activity=None, status="connected"):
    return UiComponent(
        id=f"sources.{activity or 'x'}",
        name="x",
        category="media",
        component_type=component_type,
        description="",
        enabled=True,
        configured=True,
        status=status,
        health="unknown",
        config_path="sources.x",
        supports_test=False,
        supports_multiple=False,
        requires_restart=False,
        activity=activity,
    )


def test_build_dashboard_counts_activity_by_source_only():
    pipeline = UiPipeline(id="default", name="Default")
    components = [
        _component(component_type="source", activity="playing"),
        _component(component_type="source", activity="playing"),
        _component(component_type="source", activity="sleeping"),
        # Not a source - must not contribute even though it has an
        # activity value (outputs/enrichers never legitimately do, but
        # this guards the isolation regardless).
        _component(component_type="output", activity="playing"),
        # A source with no activity (unmigrated + no health wired) - must
        # not appear as a bogus "None" bucket.
        _component(component_type="source", activity=None),
    ]
    dashboard = build_dashboard(components, pipeline, {}, None)
    assert dashboard.activity_summary == {"playing": 2, "sleeping": 1}


# ---------------------------------------------------------------------------
# build_dashboard(): page_links quick-open actions
# ---------------------------------------------------------------------------


def test_dashboard_has_no_page_link_actions_when_none_are_live():
    pipeline = UiPipeline(id="default", name="Default")
    dashboard = build_dashboard([], pipeline, {}, None)
    assert [a for a in dashboard.quick_actions if a.id.startswith("open_page_")] == []


def test_dashboard_page_link_actions_use_friendly_labels_and_hrefs():
    from mediainfo.app_services import PageLink

    pipeline = UiPipeline(id="default", name="Default")
    page_links = [
        PageLink(name="web", url_prefix=""),
        PageLink(name="themes", url_prefix="/themes"),
    ]
    dashboard = build_dashboard([], pipeline, {}, None, page_links)
    page_actions = [a for a in dashboard.quick_actions if a.id.startswith("open_page_")]

    by_id = {a.id: a for a in page_actions}
    assert by_id["open_page_web_1"].label == "Now Playing Display"
    # web's own url_prefix is "" (root-mounted) - rendered as "/", not ""
    # (an empty href would just reload whatever page you're already on).
    assert by_id["open_page_web_1"].href == "/"
    assert by_id["open_page_themes_1"].label == "Themes Overlay"
    assert by_id["open_page_themes_1"].href == "/themes"


def test_dashboard_synthesizes_a_health_link_from_the_web_output():
    from mediainfo.app_services import PageLink

    pipeline = UiPipeline(id="default", name="Default")
    page_links = [PageLink(name="web", url_prefix="")]
    dashboard = build_dashboard([], pipeline, {}, None, page_links)

    health_action = next(a for a in dashboard.quick_actions if a.id == "open_page_health")
    assert health_action.label == "Health Dashboard"
    assert health_action.href == "/health"


def test_dashboard_has_no_health_link_when_web_output_is_disabled():
    from mediainfo.app_services import PageLink

    pipeline = UiPipeline(id="default", name="Default")
    page_links = [PageLink(name="themes", url_prefix="/themes")]
    dashboard = build_dashboard([], pipeline, {}, None, page_links)

    assert [a for a in dashboard.quick_actions if a.id == "open_page_health"] == []


def test_dashboard_disambiguates_multiple_instances_of_the_same_output_type():
    from mediainfo.app_services import PageLink

    pipeline = UiPipeline(id="default", name="Default")
    page_links = [
        PageLink(name="nest_hub", url_prefix="/nest_hub"),
        PageLink(name="nest_hub", url_prefix="/nest_hub-bedroom"),
    ]
    dashboard = build_dashboard([], pipeline, {}, None, page_links)
    page_actions = [a for a in dashboard.quick_actions if a.id.startswith("open_page_nest_hub")]

    assert [a.label for a in page_actions] == ["Nest Hub Display", "Nest Hub Display (2)"]
    assert [a.href for a in page_actions] == ["/nest_hub", "/nest_hub-bedroom"]


def test_dashboard_quick_actions_are_bare_in_shell_hash_fragments():
    # Media/Metadata/Appearance/Displays/Health/Advanced all have their own
    # in-shell section (see ADR 0001/H5 - the classic shell is gone), so
    # every one of these quick actions is a same-page hash fragment, not a
    # separate route - no own_url_prefix needed.
    pipeline = UiPipeline(id="default", name="Default")
    dashboard = build_dashboard([], pipeline, {}, None)
    by_id = {a.id: a for a in dashboard.quick_actions}

    assert by_id["configure_media"].href == "#media"
    assert by_id["configure_metadata"].href == "#metadata"
    assert by_id["configure_appearance"].href == "#appearance"
    assert by_id["configure_displays"].href == "#displays"
    assert by_id["open_health"].href == "#health"
    assert by_id["open_advanced"].href == "#advanced"


# ---------------------------------------------------------------------------
# build_dashboard(): needs_setup (Fas 11)
# ---------------------------------------------------------------------------


def test_needs_setup_true_when_no_source_or_output_enabled():
    pipeline = UiPipeline(id="default", name="Default")
    dashboard = build_dashboard([], pipeline, {}, None)
    assert dashboard.needs_setup is True


def test_needs_setup_true_when_only_a_source_is_enabled():
    # A source with nowhere to show it is just as unfinished as having
    # neither - OR, not AND (see build_dashboard()).
    pipeline = UiPipeline(id="default", name="Default", media_component_ids=["sources.kodi"])
    dashboard = build_dashboard([], pipeline, {}, None)
    assert dashboard.needs_setup is True


def test_needs_setup_true_when_only_an_output_is_enabled():
    # The real-world default (config.starter.yaml, what setup.sh installs)
    # enables several outputs but zero sources - this must still trigger
    # the wizard, since nothing will ever appear on those displays.
    pipeline = UiPipeline(id="default", name="Default", display_component_ids=["outputs.web"])
    dashboard = build_dashboard([], pipeline, {}, None)
    assert dashboard.needs_setup is True


def test_needs_setup_false_when_source_and_output_are_both_enabled():
    pipeline = UiPipeline(
        id="default",
        name="Default",
        media_component_ids=["sources.kodi"],
        display_component_ids=["outputs.web"],
    )
    dashboard = build_dashboard([], pipeline, {}, None)
    assert dashboard.needs_setup is False


def test_dashboard_quick_actions_leads_with_restart_action_when_restart_required(
    config_path,
):
    out = _output(config_path)
    out._restart_required = True
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["restart_required"] is True
    first = data["quick_actions"][0]
    assert first["id"] == "restart"
    assert first["kind"] == "restart"
    assert first["href"] == "/api/restart"


# ---------------------------------------------------------------------------
# Per-output restart tracking (Foreman: 001)
# ---------------------------------------------------------------------------


def test_output_component_requires_restart_when_type_in_restart_set(config_path):
    # An output whose type is in the restart-required set gets requires_restart=True
    out = _output(config_path)
    # Simulate that web output type has changed
    out._restart_required_outputs.add("web")
    components = out._build_ui_components()
    web = _by_id(components, "outputs.web")
    assert web.requires_restart is True


def test_output_component_does_not_require_restart_when_type_not_in_set(config_path):
    # An output whose type is NOT in the restart-required set gets requires_restart=False
    out = _output(config_path)
    out._restart_required_outputs.add("pixoo")  # only pixoo, not web
    components = out._build_ui_components()
    web = _by_id(components, "outputs.web")
    assert web.requires_restart is False


def test_output_component_status_is_restart_required_when_in_restart_set(config_path):
    # UiComponent.status is "restart_required" for outputs in the restart set
    out = _output(config_path)
    out._restart_required_outputs.add("web")
    components = out._build_ui_components()
    web = _by_id(components, "outputs.web")
    assert web.status == "restart_required"


def test_output_component_status_is_normal_when_not_in_restart_set(config_path):
    # UiComponent.status derives normally (not "restart_required") for outputs not in the set
    out = _output(config_path)
    out._restart_required_outputs.add("pixoo")  # only pixoo
    components = out._build_ui_components()
    web = _by_id(components, "outputs.web")
    # web is enabled and configured in config.example.yaml, so it's "enabled" or "connected"
    assert web.status != "restart_required"
    assert web.status in ("enabled", "connected")


def test_output_status_restart_required_overrides_normal_health_but_not_disabled(config_path):
    # restart_required status takes priority over health-derived status,
    # but not over disabled
    out = _output(config_path)
    out._restart_required_outputs.add("pixoo")

    schema = _build_schema()
    values, secrets_set = out._store.get_values()
    output_instances, output_secrets_set = out._store.get_output_instances()
    # Provide health showing pixoo as connected/ok
    health = {
        "sources": [],
        "outputs": [{"type": "pixoo", "status": "ok"}],
        "enrichers": [],
        "idle_sources": [],
    }
    components = build_components(
        schema,
        values,
        secrets_set,
        output_instances,
        output_secrets_set,
        {},
        health,
        restart_required_outputs=frozenset(out._restart_required_outputs),
    )
    pixoo = _by_id(components, "outputs.pixoo")
    # restart_required takes priority over ok status
    assert pixoo.status == "restart_required"


def test_disabled_output_keeps_disabled_status_despite_restart_required(config_path):
    # disabled status is more fundamental than restart_required
    config_path.write_text(
        """
outputs:
  pixoo:
    - enabled: false
"""
    )
    out = _output(config_path)
    # Mark a disabled output's type as needing restart
    out._restart_required_outputs.add("pixoo")
    components = out._build_ui_components()
    pixoo = _by_id(components, "outputs.pixoo")
    # disabled takes priority over restart_required in status
    assert pixoo.status == "disabled"
    # but requires_restart is still set since type is in the restart set
    assert pixoo.requires_restart is True


def test_missing_configuration_status_takes_priority_over_restart_required(config_path):
    # needs_configuration takes priority over restart_required (more fundamental)
    config_path.write_text(
        """
outputs:
  pixoo:
    - enabled: true
"""
    )
    out = _output(config_path)
    out._restart_required_outputs.add("pixoo")
    components = out._build_ui_components()
    pixoo = _by_id(components, "outputs.pixoo")
    # Missing required field (ip) takes priority
    assert pixoo.status == "needs_configuration"
    # And requires_restart is still set for the component
    assert pixoo.requires_restart is True


def test_api_ui_components_includes_restart_required_status(config_path):
    # The /api/ui/components endpoint includes the per-output restart status
    out = _output(config_path)
    out._restart_required_outputs.add("web")

    data = _client(out).get("/api/ui/components").get_json()
    web_component = next(c for c in data if c["id"] == "outputs.web")
    assert web_component["requires_restart"] is True
    assert web_component["status"] == "restart_required"


def test_multiple_output_types_marked_for_restart(config_path):
    # Multiple different output types can be marked for restart independently
    out = _output(config_path)
    out._restart_required_outputs.add("web")
    out._restart_required_outputs.add("pixoo")

    components = out._build_ui_components()
    web = _by_id(components, "outputs.web")
    pixoo = _by_id(components, "outputs.pixoo")

    assert web.requires_restart is True
    assert web.status == "restart_required"
    assert pixoo.requires_restart is True
    assert pixoo.status == "restart_required"


# ---------------------------------------------------------------------------
# build_dashboard(): temp dir (/tmp) usage
# ---------------------------------------------------------------------------


def _temp_dir(percent, warning):
    return {
        "path": "/tmp",
        "used_bytes": int(percent * 1024**3 * 2 / 100),
        "total_bytes": 2 * 1024**3,
        "free_bytes": 0,
        "percent": percent,
        "warning": warning,
    }


def test_dashboard_passes_temp_dir_through_without_warning_when_ok():
    pipeline = UiPipeline(id="default", name="Default")
    temp_dir = _temp_dir(1.0, False)
    dashboard = build_dashboard([], pipeline, {"temp_dir": temp_dir}, None)
    assert dashboard.temp_dir == temp_dir
    assert not any("Temp space" in w for w in dashboard.health.warnings)


def test_dashboard_warns_when_temp_dir_nearly_full():
    pipeline = UiPipeline(id="default", name="Default")
    dashboard = build_dashboard([], pipeline, {"temp_dir": _temp_dir(91.5, True)}, None)
    assert any("Temp space (/tmp) is 91.5% full" in w for w in dashboard.health.warnings)


def test_dashboard_temp_dir_absent_when_unreadable():
    pipeline = UiPipeline(id="default", name="Default")
    dashboard = build_dashboard([], pipeline, {"temp_dir": None}, None)
    assert dashboard.temp_dir is None


def test_api_ui_dashboard_includes_temp_dir(config_path, monkeypatch):
    monkeypatch.setattr("mediainfo.configui.output.check_temp_dir", lambda: _temp_dir(42.0, False))
    out = _output(config_path)
    data = _client(out).get("/api/ui/dashboard").get_json()
    assert data["temp_dir"]["percent"] == 42.0
    assert data["temp_dir"]["warning"] is False
