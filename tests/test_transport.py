"""Integration tests: transport over a fake Nuvo. Verify wire behavior."""

from __future__ import annotations

import asyncio
import logging

import pytest

from nuvo_polyglot.transport import GC100Transport, TransportError
from nuvo_polyglot.protocol import (
    FirmwareVersion, PowerState, ZoneStatusResponse, ZoneSettingsResponse,
    FirmwareResponse,
    parse_response,
)
from tests.fakes import FakeNuvo

log = logging.getLogger(__name__)


async def _capture_server_on_port(port: int):
    """Replace a server on the given port with one that captures raw bytes."""
    captured: list[bytes] = []

    async def handle(reader, writer):
        try:
            while True:
                line = await reader.readuntil(b"\r")
                captured.append(line)
                writer.write(b"ALLOFF\r")
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        except asyncio.CancelledError:
            raise
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    return await asyncio.start_server(handle, host="127.0.0.1", port=port), captured


@pytest.mark.asyncio
async def test_connect_and_disconnect(fake_nuvo_factory):
    host, port, server, nuvo = await fake_nuvo_factory()
    t = GC100Transport(host, port)
    await t.connect()
    assert t.is_connected
    await t.close()
    assert not t.is_connected


@pytest.mark.asyncio
async def test_context_manager(fake_nuvo_factory):
    host, port, server, nuvo = await fake_nuvo_factory()
    async with GC100Transport(host, port) as t:
        assert t.is_connected
    assert not t.is_connected


@pytest.mark.asyncio
async def test_request_version_modern_firmware(fake_nuvo_factory):
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 5))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        line = await t.request(b"*VER", expect=lambda l: l.startswith(b"MPU_A4D_v"))
        r = parse_response(line)
        assert isinstance(r, FirmwareResponse)
        assert r.version == FirmwareVersion(1, 5)


@pytest.mark.asyncio
async def test_request_version_legacy_firmware(fake_nuvo_factory):
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 1))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        line = await t.request(b"*VER", expect=lambda l: l.startswith(b"MPU_A4D_v"))
        r = parse_response(line)
        assert r.version == FirmwareVersion(1, 1)


@pytest.mark.asyncio
async def test_send_appends_cr(fake_nuvo_factory):
    """Transport must ensure outgoing commands end with \\r even when caller omits it."""
    host, port, server, _ = await fake_nuvo_factory()
    server.close()
    await server.wait_closed()

    capture, captured = await _capture_server_on_port(port)
    async with GC100Transport(host, port) as t:
        await t.send(b"*VER")  # no \r
        await asyncio.sleep(0.1)
    capture.close()
    await capture.wait_closed()

    assert captured, "expected at least one captured line"
    assert captured[0] == b"*VER\r"


@pytest.mark.asyncio
async def test_50ms_spacing_enforced(fake_nuvo_factory):
    """send() must wait at least 50 ms between calls."""
    host, port, server, nuvo = await fake_nuvo_factory()
    times: list[float] = []
    original = nuvo.handle_command

    def timed(cmd):
        times.append(asyncio.get_event_loop().time())
        return original(cmd)

    nuvo.handle_command = timed

    # Use request() so each command's response is awaited before the next send —
    # that way the server definitely processes all 3 before close().
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01ON", expect=lambda l: l.startswith(b"Z01PWR"))
        await t.request(b"*Z01OFF", expect=lambda l: l.startswith(b"Z01PWR"))
        await t.request(b"*Z01ON", expect=lambda l: l.startswith(b"Z01PWR"))

    assert len(times) == 3
    for i in range(1, len(times)):
        gap = times[i] - times[i - 1]
        assert gap >= 0.045, f"gap {gap:.3f}s < 0.045s (50 ms throttle broken)"


@pytest.mark.asyncio
async def test_zone_on_changes_status(fake_nuvo_factory):
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 5))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01ON", expect=lambda l: l.startswith(b"Z01PWR"))
        line = await t.request(b"*Z01STATUS", expect=lambda l: l.startswith(b"Z01PWR"))
        r = parse_response(line)
        assert isinstance(r, ZoneStatusResponse)
        assert r.zone == 1
        assert r.power == PowerState.ON


@pytest.mark.asyncio
async def test_zone_volume_change(fake_nuvo_factory):
    host, port, server, nuvo = await fake_nuvo_factory()
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01VOL25", expect=lambda l: l.startswith(b"Z01PWR"))
        line = await t.request(b"*Z01STATUS", expect=lambda l: l.startswith(b"Z01PWR"))
        r = parse_response(line)
        assert r.volume_db == 25


@pytest.mark.asyncio
async def test_volume_up_decreases_db(fake_nuvo_factory):
    host, port, server, nuvo = await fake_nuvo_factory()
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01VOL30", expect=lambda l: l.startswith(b"Z01PWR"))
        await t.request(b"*Z01VOL+", expect=lambda l: l.startswith(b"Z01PWR"))
        line = await t.request(b"*Z01STATUS", expect=lambda l: l.startswith(b"Z01PWR"))
        r = parse_response(line)
        assert r.volume_db == 29


@pytest.mark.asyncio
async def test_volume_down_at_zero_mutes(fake_nuvo_factory):
    """Per spec, ramping volume down to lowest point asserts mute."""
    host, port, server, nuvo = await fake_nuvo_factory()
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01ON", expect=lambda l: l.startswith(b"Z01PWR"))
        await t.request(b"*Z01VOL00", expect=lambda l: l.startswith(b"Z01PWR"))
        for _ in range(80):  # VOL00 → VOL78 via 78 decrements
            await t.request(b"*Z01VOL-", expect=lambda l: l.startswith(b"Z01PWR"))
        line = await t.request(b"*Z01STATUS", expect=lambda l: l.startswith(b"Z01PWR"))
        r = parse_response(line)
        assert r.volume_db is None
        assert r.power == PowerState.ON  # still on, just muted


@pytest.mark.asyncio
async def test_settings_round_trip_modern_firmware(fake_nuvo_factory):
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 5))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01GRPON", expect=lambda l: l.startswith(b"Z01,"))
        line = await t.request(b"*Z01SETSR", expect=lambda l: l.startswith(b"Z01,"))
        r = parse_response(line)
        assert isinstance(r, ZoneSettingsResponse)
        assert r.group is True


@pytest.mark.asyncio
async def test_settings_round_trip_legacy_firmware(fake_nuvo_factory):
    """v1.01 unit uses G1/G0 instead of GRPON/GRPOFF."""
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 1))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        await t.request(b"*Z01G1", expect=lambda l: l.startswith(b"Z01,"))
        line = await t.request(b"*Z01SETSR", expect=lambda l: l.startswith(b"Z01,"))
        r = parse_response(line)
        assert isinstance(r, ZoneSettingsResponse)
        assert r.group is True


@pytest.mark.asyncio
async def test_unsolicited_event_delivered(fake_nuvo_factory):
    """When the fake Nuvo pushes an unsolicited line, the transport delivers it via events()."""
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 5))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)

    received: list[bytes] = []

    async with GC100Transport(host, port) as t:
        async def collect():
            async for line in t.events():
                received.append(line)
                return
        task = asyncio.create_task(collect())
        await asyncio.sleep(0.05)  # let reader start
        await nuvo.broadcast_line(b"EXTMON")
        try:
            await asyncio.wait_for(task, timeout=2.0)
        except asyncio.TimeoutError:
            task.cancel()

    assert len(received) == 1
    assert received[0] == b"EXTMON"


@pytest.mark.asyncio
async def test_unsolicited_does_not_block_request(fake_nuvo_factory):
    """If an unsolicited line arrives first, request() should skip past it
    and still return the matching response."""
    nuvo = FakeNuvo(firmware=FirmwareVersion(1, 5))
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)

    async with GC100Transport(host, port) as t:
        # Wait for the fake to register our writer before broadcasting.
        for _ in range(100):
            if nuvo._writers:
                break
            await asyncio.sleep(0.01)
        assert nuvo._writers, "fake never registered the transport's writer"
        # Inject an unsolicited EXTMON before we send *VER
        await nuvo.broadcast_line(b"EXTMON")
        await asyncio.sleep(0.05)
        line = await t.request(b"*VER", expect=lambda l: l.startswith(b"MPU_A4D_v"))
        r = parse_response(line)
        assert isinstance(r, FirmwareResponse)
        assert r.version == FirmwareVersion(1, 5)


@pytest.mark.asyncio
async def test_request_timeout(fake_nuvo_factory):
    """request() with an unmatchable expect should time out."""
    host, port, server, nuvo = await fake_nuvo_factory()
    async with GC100Transport(host, port) as t:
        with pytest.raises(asyncio.TimeoutError):
            await t.request(
                b"*VER",
                expect=lambda l: l.startswith(b"NEVER_MATCH"),
                timeout=0.3,
            )


@pytest.mark.asyncio
async def test_send_without_connect_raises():
    t = GC100Transport("127.0.0.1", 1)
    with pytest.raises(TransportError):
        await t.send(b"*VER")


@pytest.mark.asyncio
async def test_poweron_garbage_ignored(fake_nuvo_factory):
    """The first 4 seconds after poweron contain garbage from the firmware-query
    program. The transport should swallow those bytes (they're not \\r-terminated)
    and still answer subsequent commands correctly."""
    nuvo = FakeNuvo(
        firmware=FirmwareVersion(1, 5),
        poweron_garbage_bytes=b"\x01\x02\x03garbage\x04\x05",
    )
    host, port, server, nuvo = await fake_nuvo_factory(nuvo)
    async with GC100Transport(host, port) as t:
        # Don't read until \\r — wait a moment for the garbage to be buffered
        # (the reader will be waiting for \\r and not yield anything yet).
        await asyncio.sleep(0.05)
        line = await t.request(b"*VER", expect=lambda l: l.startswith(b"MPU_A4D_v"))
        r = parse_response(line)
        assert isinstance(r, FirmwareResponse)
