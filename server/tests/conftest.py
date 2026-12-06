"""Shared fixtures. read_line is ported from battlemap-mcp (MIT)."""

from __future__ import annotations

import queue
import threading

import pytest


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """Servers the tests start never ask GitHub for releases."""
    monkeypatch.setenv("WORLDMAP_MCP_UPDATE_CHECK", "0")


@pytest.fixture
def read_line():
    """One line from a child's pipe, or a failure: never a hung suite."""

    def read(stream, timeout: float = 30.0):
        got: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: got.put(stream.readline()), daemon=True).start()
        try:
            return got.get(timeout=timeout)
        except queue.Empty:
            pytest.fail(f"the child wrote no line within {timeout}s")

    return read
