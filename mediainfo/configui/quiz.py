"""The music quiz's pages and API. See mediainfo/quiz.py and docs/quiz.md.

Being on the home network, or using the config UI, doesn't make someone the
host: every host command needs the quiz password, wherever it comes from.
"""

from __future__ import annotations

import hmac
import mimetypes
from typing import Any, Callable, Optional
from urllib.parse import unquote

from flask import Blueprint, Response, jsonify, render_template, request

from mediainfo.app_services import QuizCommands
from mediainfo.cache import ImageCache
from mediainfo.quiz import StaleCommand

PASSWORD_HEADER = "X-Quiz-Password"
_STALE = "The song or step has changed since. Check and choose again."


def register_quiz(
    bp: Blueprint,
    url_prefix: str,
    password: str,
    get_commands: Callable[[], Optional[QuizCommands]],
    get_cache: Callable[[], Optional[ImageCache]],
) -> None:
    def answer(payload: dict, status: int = 200) -> Response:
        response = jsonify(payload)
        response.status_code = status
        response.headers["Cache-Control"] = "no-store"
        return response

    def refusal() -> Optional[Response]:
        """What to answer someone who may not run the quiz, else None."""
        if not password or get_commands() is None:
            error = "The quiz is off. Set quiz_password under outputs, config in the raw config (Advanced), and restart."
            return answer({"ok": False, "error": error}, 503)
        given = unquote(request.headers.get(PASSWORD_HEADER, ""))
        if not hmac.compare_digest(given.encode(), password.encode()):
            return answer({"ok": False, "error": "Wrong quiz password."}, 401)
        return None

    def host_state(commands: QuizCommands, status: int = 200, **extra: Any) -> Response:
        state = {**commands.quiz.host_view(), "sources": commands.sources()}
        return answer({"ok": status == 200, **state, **extra}, status)

    def host(action: Callable[[QuizCommands, dict], None]) -> Response:
        refused = refusal()
        commands = get_commands()
        if refused is not None or commands is None:
            return refused or answer({"ok": False}, 503)
        body = request.get_json(silent=True)
        try:
            action(commands, body if isinstance(body, dict) else {})
        except StaleCommand:
            return host_state(commands, 409, error=_STALE)
        except ValueError as exc:
            return host_state(commands, 400, error=str(exc))
        return host_state(commands)

    @bp.get("/api/quiz/host")
    def quiz_host():
        return host(lambda commands, body: None)

    @bp.post("/api/quiz/start")
    def quiz_start():
        return host(lambda commands, body: commands.start(body.get("source")))

    @bp.post("/api/quiz/year")
    def quiz_year():
        return host(
            lambda commands, body: commands.quiz.set_year(body.get("round_id"), body.get("year"))
        )

    @bp.post("/api/quiz/next")
    def quiz_next():
        return host(
            lambda commands, body: commands.quiz.reveal_next(body.get("round_id"), body.get("step"))
        )

    @bp.post("/api/quiz/hide")
    def quiz_hide():
        return host(lambda commands, body: commands.quiz.hide())

    @bp.post("/api/quiz/stop")
    def quiz_stop():
        return host(lambda commands, body: commands.quiz.stop())

    @bp.get("/api/quiz/display")
    def quiz_display():
        commands = get_commands()
        return answer(commands.quiz.participant_view() if commands else {"active": False})

    @bp.get("/api/quiz/cover/<round_id>")
    def quiz_cover(round_id: str):
        missing = Response("", 404, {"Cache-Control": "no-store"})
        commands, cache = get_commands(), get_cache()
        cover = commands.quiz.cover(round_id) if commands else None
        if commands is None or cache is None or cover is None:
            return missing
        try:
            path = cache.get_path(cover, tier="music")
            data = path.read_bytes() if path is not None else None
        except Exception:
            return missing  # Not logged: the address could give the song away.
        # Fetching takes a while: it may have been hidden or replaced.
        if data is None or path is None or commands.quiz.cover(round_id) is not cover:
            return missing
        kind = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        return Response(data, 200, headers, mimetype=kind)

    @bp.get("/quiz")
    def quiz_page():
        page = render_template("config_ui/quiz.html", url_prefix=url_prefix)
        return Response(page, headers={"Cache-Control": "no-store"})
