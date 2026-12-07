"""NuvoZone node — one per audio zone (4 per Simplese)."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import udi_interface

from nuvo_polyglot.protocol import (
    PowerState, ZoneSettingsResponse, ZoneStatusResponse,
    parse_response,
    zone_bass, zone_group_off, zone_group_on, zone_mute_off, zone_mute_on,
    zone_off, zone_on, zone_settings, zone_source, zone_status,
    zone_treble, zone_volume_abs, zone_volume_down, zone_volume_up,
)

LOGGER = udi_interface.LOGGER


class NuvoZone(udi_interface.Node):
    """One audio zone of a Simplese unit.

    Drivers map to the device's status response:
      PWR  0=OFF, 1=ON
      SRC  1..4
      GRP  0=off, 1=on
      VOL  0..79 (dB below max; 79 == effectively muted)
      MUTE 0=unmuted, 1=muted (MT or XM)
      BASS -12..+12 dB in 2 dB steps
      TREB -12..+12 dB in 2 dB steps
    """

    id = "nuvo_zone"

    drivers = [
        {"driver": "ST", "value": 0, "uom": 2},     # online (bool)
        {"driver": "PWR", "value": 0, "uom": 25},   # 0=OFF 1=ON
        {"driver": "SRC", "value": 1, "uom": 25},   # 1..4
        {"driver": "GRP", "value": 0, "uom": 2},    # bool
        {"driver": "VOL", "value": 0, "uom": 25},   # 0..79
        {"driver": "MUTE", "value": 0, "uom": 2},   # bool
        {"driver": "BASS", "value": 0, "uom": 56},  # -12..+12 signed
        {"driver": "TREB", "value": 0, "uom": 56},  # -12..+12 signed
    ]

    def __init__(
        self,
        polyglot: udi_interface.Interface,
        primary: str,
        address: str,
        name: str,
        zone_number: int,
        controller,  # NuvoController (avoid circular import)
    ) -> None:
        super().__init__(polyglot, primary, address, name)
        self.zone_number = zone_number
        self.controller = controller

    # ----- State application (called by controller dispatcher) -----

    def apply_status(self, r: ZoneStatusResponse) -> None:
        if r.zone != self.zone_number:
            return
        self.setDriver("PWR", 1 if r.power == PowerState.ON else 0, True, True)
        self.setDriver("SRC", r.source, True, True)
        self.setDriver("GRP", 1 if r.group else 0, True, True)
        # Mute / volume: status response carries "MT" or "XM" instead of dB.
        if r.external_mute:
            # External mute held — device reports XM; we report mute on, vol at min.
            self.setDriver("MUTE", 1, True, True)
            self.setDriver("VOL", 79, True, True)
        elif r.volume_db is None:
            self.setDriver("MUTE", 1, True, True)
            self.setDriver("VOL", 79, True, True)
        else:
            self.setDriver("MUTE", 0, True, True)
            self.setDriver("VOL", r.volume_db, True, True)

    def apply_settings(self, r: ZoneSettingsResponse) -> None:
        if r.zone != self.zone_number:
            return
        self.setDriver("BASS", r.bass_db, True, True)
        self.setDriver("TREB", r.treble_db, True, True)
        self.setDriver("GRP", 1 if r.group else 0, True, True)

    def apply_status_from_alloff(self) -> None:
        self.setDriver("PWR", 0, True, True)

    # ----- PG3x command handlers (sync, called by PG3x threads) -----

    def cmd_don(self, command) -> None:
        self._run(self.controller.send(zone_on(self.zone_number)))

    def cmd_dof(self, command) -> None:
        self._run(self.controller.send(zone_off(self.zone_number)))

    def cmd_set_src(self, command) -> None:
        try:
            src = int(command.get("source"))
        except (TypeError, ValueError):
            LOGGER.error(f"{self.name}: invalid source: {command.get('source')!r}")
            return
        self._run(self.controller.send(zone_source(self.zone_number, src)))

    def cmd_set_vol(self, command) -> None:
        try:
            vol = int(command.get("volume"))
        except (TypeError, ValueError):
            LOGGER.error(f"{self.name}: invalid volume: {command.get('volume')!r}")
            return
        self._run(self.controller.send(zone_volume_abs(self.zone_number, vol)))

    def cmd_vol_up(self, command) -> None:
        self._run(self.controller.send(zone_volume_up(self.zone_number)))

    def cmd_vol_dn(self, command) -> None:
        self._run(self.controller.send(zone_volume_down(self.zone_number)))

    def cmd_mute_on(self, command) -> None:
        self._run(self.controller.send(zone_mute_on(self.zone_number)))

    def cmd_mute_off(self, command) -> None:
        self._run(self.controller.send(zone_mute_off(self.zone_number)))

    def cmd_set_bass(self, command) -> None:
        try:
            bass = int(command.get("bass"))
        except (TypeError, ValueError):
            LOGGER.error(f"{self.name}: invalid bass: {command.get('bass')!r}")
            return
        self._run(self.controller.send(zone_bass(self.zone_number, bass)))

    def cmd_set_treb(self, command) -> None:
        try:
            treb = int(command.get("treble"))
        except (TypeError, ValueError):
            LOGGER.error(f"{self.name}: invalid treble: {command.get('treble')!r}")
            return
        self._run(self.controller.send(zone_treble(self.zone_number, treb)))

    def cmd_grp_on(self, command) -> None:
        fw = self.controller.firmware
        if fw is None:
            LOGGER.warning(f"{self.name}: GRP_ON before firmware known")
            return
        self._run(self.controller.send(zone_group_on(self.zone_number, fw)))

    def cmd_grp_off(self, command) -> None:
        fw = self.controller.firmware
        if fw is None:
            LOGGER.warning(f"{self.name}: GRP_OFF before firmware known")
            return
        self._run(self.controller.send(zone_group_off(self.zone_number, fw)))

    def cmd_query(self, command) -> None:
        """Query status + settings, applying responses as they arrive."""
        self._run(self.query_async())

    async def query_async(self) -> None:
        """Refresh this zone's state from the device."""
        ctrl = self.controller
        if ctrl.transport is None or ctrl.firmware is None:
            return
        z = self.zone_number
        try:
            line = await ctrl.transport.request(
                zone_status(z),
                expect=lambda l, z=z: l.startswith(f"Z0{z}PWR".encode()),
                timeout=5.0,
            )
            r = parse_response(line)
            if isinstance(r, ZoneStatusResponse):
                self.apply_status(r)
        except Exception:
            LOGGER.exception(f"{self.name}: STATUS query failed")
        try:
            line = await ctrl.transport.request(
                zone_settings(z),
                expect=lambda l, z=z: l.startswith(f"Z0{z},".encode()),
                timeout=5.0,
            )
            r = parse_response(line)
            if isinstance(r, ZoneSettingsResponse):
                self.apply_settings(r)
        except Exception:
            LOGGER.exception(f"{self.name}: SETSR query failed")

    def cmd_discover(self, command) -> None:
        LOGGER.info(f"{self.name}: DISCOVER")
        self._run(self.query_async())

    def _run(self, coro) -> None:
        """Schedule `coro` on the main loop and block the calling thread."""
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, self.controller.polyglot.loop)
            fut.result(timeout=10)
        except Exception:
            LOGGER.exception(f"{self.name}: command failed")

    commands = {
        "DON": cmd_don,
        "DOF": cmd_dof,
        "SET_SRC": cmd_set_src,
        "SET_VOL": cmd_set_vol,
        "VOL_UP": cmd_vol_up,
        "VOL_DN": cmd_vol_dn,
        "MUTE_ON": cmd_mute_on,
        "MUTE_OFF": cmd_mute_off,
        "SET_BASS": cmd_set_bass,
        "SET_TREB": cmd_set_treb,
        "GRP_ON": cmd_grp_on,
        "GRP_OFF": cmd_grp_off,
        "QUERY": cmd_query,
        "DISCOVER": cmd_discover,
    }
