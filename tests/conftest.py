"""Fixtures shared by every test."""

import pytest


@pytest.fixture(autouse=True)
def no_channel_switch_wait(monkeypatch):
    """The Pixoo 16x16 output waits for the real device to change channel."""
    monkeypatch.setattr("mediainfo.outputs.pixoo._CHANNEL_SWITCH_SECONDS", 0)
