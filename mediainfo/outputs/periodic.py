"""A stoppable background thread that calls one function at a fixed interval."""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# A call can be stuck sending to a client that has gone away. Shutdown must
# not wait for that forever (Docker kills the process after 10 seconds).
_JOIN_TIMEOUT_SECONDS = 3.0


class PeriodicThread:
    """start() and stop() can be called repeatedly. The first call to
    `action` comes one interval after start()."""

    def __init__(self, name: str, interval_seconds: float, action: Callable[[], None]):
        self._name = name
        self._interval_seconds = interval_seconds
        self._action = action
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            # A new event each time, so a thread that outlived stop()'s
            # timeout can't come back to life.
            self._stop_event = threading.Event()
            thread = threading.Thread(
                target=self._run, args=(self._stop_event,), daemon=True, name=self._name
            )
            thread.start()
            self._thread = thread

    def stop(self) -> None:
        """Returns once a call in progress has finished, within limits."""
        with self._lock:
            thread, self._thread = self._thread, None
            self._stop_event.set()
        if thread is None:
            return
        thread.join(timeout=_JOIN_TIMEOUT_SECONDS)
        if thread.is_alive():
            logger.warning("%s did not stop in time", self._name)

    def _run(self, stop_event: threading.Event) -> None:
        while not stop_event.wait(self._interval_seconds):
            try:
                self._action()
            except Exception:
                # Without this, one unexpected error (e.g. a bad artwork URL)
                # would silently end the rotation for good.
                logger.exception("Error in %s", self._name)
