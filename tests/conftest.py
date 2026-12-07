"""Pytest fixtures."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

import pytest
import pytest_asyncio

from nuvo_polyglot.transport import GC100Transport
from tests.fakes import FakeNuvo, start_fake_nuvo


@pytest_asyncio.fixture
async def fake_nuvo_factory() -> AsyncIterator:
    """Yields a factory that starts a fresh FakeNuvo on a free port.

    Each call returns (host, port, server, nuvo). The server is closed at
    fixture teardown.
    """
    started: list[tuple] = []

    async def factory(nuvo: FakeNuvo | None = None):
        n = nuvo or FakeNuvo()
        host, port, server = await start_fake_nuvo(n)
        started.append(server)
        return host, port, server, n

    yield factory

    for server in started:
        server.close()
        try:
            await server.wait_closed()
        except Exception:
            pass
