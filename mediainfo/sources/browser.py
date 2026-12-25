"""Browser extension "now playing" source.

Unlike every other source, this one doesn't poll anything - it runs a
small WebSocket server (Flask + flask_sock, the same libraries the web/
info outputs already use) that the companion browser extension
(browser-extension/) connects to and pushes normalized now-playing events
into, one per active/changed tab. get_now_playing() just reads whatever
was most recently received, kept in memory - there is no outbound network
call in this source at all.

The extension is expected to already have normalized `media_type` to this
project's vocabulary ("music" | "movie" | "episode") per site, rather than
this source guessing it from whatever a site's own metadata calls itself -
see browser-extension/shared/media-state.js. An event carrying an optional
`series_title` (plus `season`/`episode`) is treated as an episode
regardless of its own `media_type`, mirroring how every other source
represents episodes (series name as title, "SxxEyy - episode title" as
subtitle).
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from typing import Optional

from flask import Flask, request
from flask_sock import Sock
from simple_websocket import ConnectionClosed
from werkzeug.serving import ThreadedWSGIServer

from mediainfo.config import BrowserConfig
from mediainfo.models import Artwork, NowPlaying
from mediainfo.sources.base import MediaSource

logger = logging.getLogger(__name__)

# Mirrors every other source: only "playing" entries are ever surfaced -
# paused/stopped tabs are treated the same as no tab at all (idle).
_ACTIVE_STATES = {"playing"}


class _BrowserServer(ThreadedWSGIServer):
    # server_close joins the handler threads once their reads have been unblocked.
    daemon_threads = False

    def __init__(self, host, port, app):
        self._connections: set[socket.socket] = set()
        self._lock = threading.Lock()
        super().__init__(host, port, app)

    def process_request(self, request, client_address):
        with self._lock:
            self._connections.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self._lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def shutdown(self):
        super().shutdown()
        with self._lock:
            for connection in self._connections:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # The peer already disconnected.


class BrowserSource(MediaSource):
    config_class = BrowserConfig
    name = "browser"

    def __init__(self, config: BrowserConfig):
        self.config = config
        self._lock = threading.Lock()
        # key (the event's "url", falling back to "site") -> (event dict,
        # time.monotonic() it was received at). One entry per distinct
        # tab/stream, so multiple open tabs don't clobber each other -
        # each fresh event for the same key just replaces its own entry.
        self._entries: dict = {}
        self.app = self._build_app()
        self._server: Optional[_BrowserServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._server is not None:
            return
        try:
            server = _BrowserServer(self.config.host, self.config.port, self.app)
        except SystemExit as exc:
            # Werkzeug converts bind errors to sys.exit. Let the reload roll back.
            raise OSError(f"Could not bind browser port {self.config.port}") from exc
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True, name="browser-source"
        )
        try:
            thread.start()
        except Exception:
            server.server_close()
            raise
        self._server, self._thread = server, thread

    def stop(self) -> None:
        if self._server is not None and self._thread is not None:
            self._server.shutdown()
            self._thread.join()
            self._server.server_close()
            self._server = self._thread = None
            with self._lock:
                self._entries.clear()

    def _build_app(self) -> Flask:
        app = Flask(__name__)
        sock = Sock(app)

        @sock.route("/ws")
        def _handler(conn):
            if not self._is_authorized(request.args):
                logger.warning(
                    "Browser source: rejected a connection with a missing/incorrect token"
                )
                return
            try:
                while True:
                    raw = conn.receive()
                    if raw is None:
                        break
                    self._handle_message(raw)
            except ConnectionClosed:
                return
            except Exception:
                logger.exception("Browser source: error handling a WebSocket message")

        return app

    def _is_authorized(self, args) -> bool:
        """True if this connection may proceed: no token configured means
        "accept anything" (fine on a trusted local network), otherwise the
        connection's "token" query parameter must match exactly."""
        return not self.config.token or args.get("token") == self.config.token

    def _handle_message(self, raw: str) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            logger.warning("Browser source: ignoring a non-JSON message")
            return
        if not isinstance(event, dict):
            logger.warning("Browser source: ignoring a message that isn't a JSON object")
            return

        key = event.get("url") or event.get("site")
        if not key:
            logger.warning("Browser source: ignoring an event with neither 'url' nor 'site'")
            return

        with self._lock:
            self._entries[key] = (event, time.monotonic())

    def get_now_playing(self) -> Optional[NowPlaying]:
        self.last_poll_failed = False
        cutoff = time.monotonic() - self.config.timeout

        with self._lock:
            # Drop stale entries here too, so a browser that's gone quiet
            # doesn't leave this dict growing forever.
            self._entries = {k: v for k, v in self._entries.items() if v[1] >= cutoff}
            fresh = list(self._entries.values())

        playing = [(event, ts) for event, ts in fresh if event.get("state") in _ACTIVE_STATES]
        if not playing:
            return None

        # The most recently updated actively-playing tab wins - a
        # reasonable proxy for "most relevant" without needing the
        # extension to track OS-level tab focus.
        event, _ = max(playing, key=lambda pair: pair[1])
        return self._to_now_playing(event)

    @staticmethod
    def _to_now_playing(event: dict) -> NowPlaying:
        images = []
        artwork_url = event.get("artwork_url")
        if artwork_url:
            images.append(
                Artwork(url=artwork_url, label=f"Artwork ({event.get('site', 'browser')})")
            )

        artist = event.get("artist") or ""
        duration = event.get("duration")
        progress = event.get("progress")
        site = event.get("site")
        media_type = event.get("media_type") or "movie"

        # Optional series/episode fields (Netflix, Disney+, SVT Play, Plex
        # Web) - when present, follow the same title/subtitle shape Kodi
        # uses for episodes (series name as title, "SxxEyy - episode
        # title" as subtitle) instead of the flat title/artist used for
        # movies and music.
        series_title = event.get("series_title")
        title = event.get("title") or ""
        subtitle = artist
        if series_title:
            media_type = "episode"
            season = event.get("season")
            episode = event.get("episode")
            if season is not None and episode is not None:
                subtitle = f"S{season:02d}E{episode:02d} - {title}"
            else:
                subtitle = title
            title = series_title

        return NowPlaying(
            source="browser",
            media_type=media_type,
            title=title,
            subtitle=subtitle,
            album=event.get("album") or "",
            artist=artist,
            season=event.get("season") if series_title else None,
            device=f"Browser ({site})" if site else "Browser",
            images=images,
            position_seconds=float(progress) if progress is not None else None,
            duration_seconds=float(duration) if duration is not None else None,
        )
