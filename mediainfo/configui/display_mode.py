"""The config UI's display mode API. See mediainfo/display_modes.py."""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Tuple

from flask import Blueprint, jsonify, request

from mediainfo.app_services import OrchestratorCommands
from mediainfo.display_modes import ModeState, ScreenKey, StaleVersion


def _members(value: Any) -> List[ScreenKey]:
    if not isinstance(value, list):
        raise ValueError("A list of screens is required")
    keys = []
    for entry in value:
        name = entry.get("type") if isinstance(entry, dict) else None
        number = entry.get("instance_index") if isinstance(entry, dict) else None
        if not isinstance(name, str) or type(number) is not int:
            raise ValueError("One of the screens isn't running")
        keys.append((name, number))
    return keys


def register_display_mode(
    bp: Blueprint, get_commands: Callable[[], Optional[OrchestratorCommands]]
) -> None:
    def current(get: Callable[[], Tuple[ModeState, List[dict]]]) -> dict:
        state, screens = get()
        chosen = set(state.members)
        return {
            "mode": state.mode,
            "version": state.version,
            "reason": state.reason,
            "screens": [
                {**s, "chosen": (s["type"], s["instance_index"]) in chosen} for s in screens
            ],
        }

    @bp.get("/api/display-mode")
    def display_mode():
        commands = get_commands()
        if commands is None or commands.get_display_mode is None:
            return jsonify(ok=False, error="Display modes aren't available"), 503
        return jsonify(ok=True, **current(commands.get_display_mode))

    @bp.post("/api/display-mode")
    def change_display_mode():
        commands = get_commands()
        get = commands.get_display_mode if commands else None
        change = commands.set_display_mode if commands else None
        if get is None or change is None:
            return jsonify(ok=False, error="Display modes aren't available"), 503
        body = request.get_json(silent=True)
        try:
            if not isinstance(body, dict) or type(body.get("version")) is not int:
                raise ValueError("The mode's version is required")
            if not isinstance(body.get("mode"), str):
                raise ValueError("Unknown mode")
            change(body["version"], body["mode"], _members(body.get("members", [])))
        except StaleVersion:
            error = "The mode was changed somewhere else. Check it and try again."
            return jsonify(ok=False, error=error, **current(get)), 409
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **current(get))
