"""NuvoController node — one per Simplese unit."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import udi_interface

from nuvo_polyglot.protocol import (
    AllOffResponse, ErrorResponse, ExternalMuteOffResponse, ExternalMuteOnResponse,
    FirmwareResponse, UnknownResponse, ZoneSettingsResponse, ZoneStatusResponse,
    all_mute_off, all_mute_on, all_off, parse_response, version_query,
    zone_settings, zone_status,
)
from nuvo_polyglot.transport import GC100Transport

LOGGER = udi_interface.LOGGER


class NuvoController(udi_interface.Node):
    """Represents one Nuvo Simplese unit behind a GC-100 passthrough port.

    Owns its own GC100Transport and runs an event-dispatcher task that
    parses incoming lines and applies state to the right zone child.
    """

    id = "nuvo_ctrl"

    drivers = [
        {"driver": "ST", "value": 0, "uom": 2},      # online (bool)
        {"driver": "GV0", "value": 0, "uom": 25},     # firmware major
        {"driver": "GV1", "value": 0, "uom": 25},     # firmware minor
    ]

    def __init__(
        self,
        polyglot: udi_interface.Interface,
        primary: str,
        address: str,
        name: str,
        gc100_host: str,
        gc100_port: int,
    ) -> None:
        super().__init__(polyglot, primary, address, name)
        self.gc100_host = gc100_host
        self.gc100_port = gc100_port
        self.firmware: Optional[object] = None  # FirmwareVersion
        self.transport: Optional[GC100Transport] = None
        self.zones: list = []  # list[NuvoZone]
        self._dispatcher_task: Optional[asyncio.Task] = None
        self._stopping = False

    # ----- Lifecycle (async, called from main loop) -----

    async def start_async(self) -> None:
        """Connect to GC-100, query firmware, start event dispatcher."""
        try:
            self.transport = GC100Transport(self.gc100_host, self.gc100_port)
            await self.transport.connect()
            self.setDriver("ST", 1, True, True)
        except Exception as e:
            LOGGER.error(f"{self.name}: connect failed: {e}")
            self.setDriver("ST", 0, True, True)
            return

        try:
            line = await self.transport.request(
                version_query(),
                expect=lambda l: l.startswith(b"MPU_A4D_v"),
                timeout=5.0,
            )
            r = parse_response(line)
            if isinstance(r, FirmwareResponse):
                self.firmware = r.version
                self.setDriver("GV0", r.version.major, True, True)
                self.setDriver("GV1", r.version.minor, True, True)
                LOGGER.info(f"{self.name}: firmware {r.version}")
            else:
                LOGGER.warning(f"{self.name}: unexpected firmware response: {r!r}")
        except Exception as e:
            LOGGER.error(f"{self.name}: firmware query failed: {e}")

        # Query initial state of each zone
        for zone in self.zones:
            try:
                await self._send_initial_queries(zone)
            except Exception:
                LOGGER.exception(f"{self.name}: initial query for zone {zone.zone_number} failed")

        self._dispatcher_task = asyncio.create_task(
            self._dispatch_loop(), name=f"{self.name}-dispatcher"
        )

    async def _send_initial_queries(self, zone) -> None:
        """Query status + settings for one zone, applying results to the zone node."""
        assert self.transport is not None
        z = zone.zone_number
        try:
            line = await self.transport.request(
                zone_status(z),
                expect=lambda l, z=z: l.startswith(f"Z0{z}PWR".encode()),
                timeout=5.0,
            )
            r = parse_response(line)
            if isinstance(r, ZoneStatusResponse):
                zone.apply_status(r)
        except Exception:
            LOGGER.exception(f"{self.name}: zone {z} STATUS query failed")

        try:
            line = await self.transport.request(
                zone_settings(z),
                expect=lambda l, z=z: l.startswith(f"Z0{z},".encode()),
                timeout=5.0,
            )
            r = parse_response(line)
            if isinstance(r, ZoneSettingsResponse):
                zone.apply_settings(r)
        except Exception:
            LOGGER.exception(f"{self.name}: zone {z} SETSR query failed")

        zone.setDriver("ST", 1, True, True)

    async def stop_async(self) -> None:
        """Cancel dispatcher, close transport, mark offline."""
        self._stopping = True
        if self._dispatcher_task and not self._dispatcher_task.done():
            self._dispatcher_task.cancel()
            try:
                await self._dispatcher_task
            except asyncio.CancelledError:
                pass
        self._dispatcher_task = None
        if self.transport is not None:
            await self.transport.close()
            self.transport = None
        self.setDriver("ST", 0, True, True)
        for z in self.zones:
            z.setDriver("ST", 0, True, True)

    async def _dispatch_loop(self) -> None:
        assert self.transport is not None
        try:
            async for line in self.transport.events():
                if self._stopping:
                    return
                try:
                    self._handle_event(line)
                except Exception:
                    LOGGER.exception(f"{self.name}: error handling event {line!r}")
        except asyncio.CancelledError:
            return
        except Exception:
            LOGGER.exception(f"{self.name}: dispatcher crashed")

    def _handle_event(self, line: bytes) -> None:
        r = parse_response(line)
        if isinstance(r, ZoneStatusResponse):
            zone = self._get_zone(r.zone)
            if zone:
                zone.apply_status(r)
            return
        if isinstance(r, ZoneSettingsResponse):
            zone = self._get_zone(r.zone)
            if zone:
                zone.apply_settings(r)
            return
        if isinstance(r, AllOffResponse):
            LOGGER.info(f"{self.name}: ALLOFF broadcast")
            for zone in self.zones:
                zone.apply_status_from_alloff()
            return
        if isinstance(r, ExternalMuteOnResponse):
            LOGGER.info(f"{self.name}: external mute ON")
            return
        if isinstance(r, ExternalMuteOffResponse):
            LOGGER.info(f"{self.name}: external mute OFF")
            return
        if isinstance(r, ErrorResponse):
            LOGGER.warning(f"{self.name}: Nuvo returned error")
            return
        if isinstance(r, UnknownResponse):
            LOGGER.debug(f"{self.name}: unparsed line: {r.text!r}")

    def _get_zone(self, zone_number: int):
        for z in self.zones:
            if z.zone_number == zone_number:
                return z
        return None

    def add_zone(self, zone_number: int, name: str):
        """Create a child zone node. Caller is responsible for addNode on PG3x."""
        address = f"z{zone_number}"
        from nuvo_polyglot.nodes.zone import NuvoZone
        zone = NuvoZone(self.polyglot, address, self.address, name, zone_number, self)
        self.zones.append(zone)
        return zone

    # ----- Transport operations used by zone command handlers -----

    async def send(self, cmd: bytes) -> None:
        """Send a command. Response will arrive via the dispatcher."""
        if self.transport is None:
            LOGGER.warning(f"{self.name}: send while transport not connected")
            return
        await self.transport.send(cmd)

    # ----- PG3x command handlers (sync) -----

    def cmd_all_off(self, command) -> None:
        self._run(self.send(all_off()))

    def cmd_all_mute_on(self, command) -> None:
        self._run(self.send(all_mute_on()))

    def cmd_all_mute_off(self, command) -> None:
        self._run(self.send(all_mute_off()))

    def cmd_query_all(self, command) -> None:
        self._run(self._query_all_async())

    def cmd_discover(self, command) -> None:
        LOGGER.info(f"{self.name}: DISCOVER")
        self._run(self._query_all_async())

    async def _query_all_async(self) -> None:
        for z in self.zones:
            await self._send_initial_queries(z)

    def _run(self, coro) -> None:
        """Schedule `coro` on the main loop and block the calling thread."""
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, self.polyglot.loop)
            fut.result(timeout=10)
        except Exception:
            LOGGER.exception(f"{self.name}: command failed")

    commands = {
        "ALLOFF": cmd_all_off,
        "ALL_MUTE_ON": cmd_all_mute_on,
        "ALL_MUTE_OFF": cmd_all_mute_off,
        "QUERY_ALL": cmd_query_all,
        "DISCOVER": cmd_discover,
    }
