"""Tests for PeriodicThread."""

import logging
import threading

from mediainfo.outputs import periodic
from mediainfo.outputs.periodic import PeriodicThread


def test_survives_an_exception(caplog):
    calls = threading.Semaphore(0)

    def action():
        calls.release()
        raise RuntimeError("boom")

    thread = PeriodicThread("test-rotation", 0.005, action)
    with caplog.at_level(logging.ERROR):
        thread.start()
        try:
            for _ in range(3):
                assert calls.acquire(timeout=3)
        finally:
            thread.stop()
    assert "Error in test-rotation" in caplog.text


def test_stop_interrupts_a_long_wait():
    calls = []
    thread = PeriodicThread("test-rotation", 3600, lambda: calls.append(1))
    thread.start()
    worker = thread._thread
    thread.stop()
    assert not worker.is_alive()
    assert calls == []


def test_stuck_call_does_not_block_stop_or_come_back(monkeypatch, caplog):
    monkeypatch.setattr(periodic, "_JOIN_TIMEOUT_SECONDS", 0.02)
    entered, release, callers = threading.Event(), threading.Event(), []

    def action():
        callers.append(threading.current_thread())
        entered.set()
        release.wait(5)

    thread = PeriodicThread("test-rotation", 0.005, action)
    thread.start()
    stuck = thread._thread
    try:
        assert entered.wait(3)
        thread.stop()
        assert "test-rotation did not stop in time" in caplog.text
        thread.start()  # must not revive the stuck one
    finally:
        release.set()
    stuck.join(3)
    assert not stuck.is_alive()
    assert callers.count(stuck) == 1
    monkeypatch.setattr(periodic, "_JOIN_TIMEOUT_SECONDS", 3)
    thread.stop()
