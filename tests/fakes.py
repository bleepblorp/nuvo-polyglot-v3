"""Test fixtures: a stateful FakeNuvo that speaks the A4D protocol."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Optional

from nuvo_polyglot.protocol import (
    FirmwareVersion, PowerState, ZONE_MIN, ZONE_MAX,
)

log = logging.getLogger(__name__)


@dataclass
class FakeZoneState:
    power: PowerState = PowerState.OFF
    source: int = 1
    group: bool = False
    volume_db: int = 30
    mute: bool = False
    bass_db: int = 0
    treble_db: int = 0


@dataclass
class FakeNuvo:
    """Stateful fake Nuvo Simplese. Maintains per-zone state and replies
    like the real device to incoming commands. Also exposes broadcast_line()
    so tests can simulate unsolicited pushes (keypad, external mute, etc.).
    """
    firmware: FirmwareVersion = field(default_factory=lambda: FirmwareVersion(1, 5))
    external_mute_held: bool = False
    zones: dict[int, FakeZoneState] = field(
        default_factory=lambda: {
            z: FakeZoneState() for z in range(ZONE_MIN, ZONE_MAX + 1)
        }
    )
    poweron_garbage_bytes: bytes = b""
    _writers: list[asyncio.StreamWriter] = field(default_factory=list)
    _loop: Optional[asyncio.AbstractEventLoop] = None

    def status_bytes(self, zone: int) -> bytes:
        z = self.zones[zone]
        vol = "MT" if z.mute else f"{z.volume_db:02d}"
        if self.external_mute_held:
            vol = "XM"
        return (
            f"#Z0{zone}PWR{z.power.value},SRC{z.source},"
            f"GRP{1 if z.group else 0},VOL{vol}"
        ).encode("ascii")

    def settings_bytes(self, zone: int) -> bytes:
        z = self.zones[zone]
        bass = _signed(z.bass_db)
        treb = _signed(z.treble_db)
        # Per spec, GRPq where q=0 means group on (DIP switch convention).
        return (
            f"#Z0{zone},BASS{bass},TREB{treb},GRP{0 if z.group else 1}"
        ).encode("ascii")

    def handle_command(self, cmd: bytes) -> Optional[bytes]:
        """Process one command (already stripped of \\r). Return the response
        bytes (without trailing \\r), or None if no response is expected.
        Unknown commands return b"?" (becomes ErrorResponse).
        """
        text = cmd.decode("ascii", errors="replace").strip()
        if text == "*VER":
            return f"MPU_A4D_v{self.firmware.major}.{self.firmware.minor:02d}".encode("ascii")
        if text == "*ALLOFF":
            for z in self.zones.values():
                z.power = PowerState.OFF
            return b"ALLOFF"
        if text == "*ALLMON":
            for z in self.zones.values():
                z.mute = True
            return b"ALLMON"
        if text == "*ALLMOFF":
            for z in self.zones.values():
                z.mute = False
            return b"ALLMOFF"
        if text.startswith("*Z0"):
            return self._handle_zone_command(text)
        return b"?"

    def _handle_zone_command(self, text: str) -> Optional[bytes]:
        if len(text) < 5 or text[3] not in "1234":
            return b"?"
        zone = int(text[3])
        z = self.zones[zone]
        rest = text[4:]
        if rest == "ON":
            z.power = PowerState.ON
            return self.status_bytes(zone)
        if rest == "OFF":
            z.power = PowerState.OFF
            return self.status_bytes(zone)
        if rest == "ONOFF":
            z.power = (
                PowerState.OFF if z.power == PowerState.ON else PowerState.ON
            )
            return self.status_bytes(zone)
        if rest in ("STATUS", "CONSR"):
            return self.status_bytes(zone)
        if rest == "SETSR":
            return self.settings_bytes(zone)
        if rest.startswith("SRC") and len(rest) == 4 and rest[3].isdigit():
            z.source = int(rest[3])
            return self.status_bytes(zone)
        if rest == "VOL+":
            z.volume_db = max(0, z.volume_db - 1)
            if z.mute:
                z.mute = False
            return self.status_bytes(zone)
        if rest == "VOL-":
            z.volume_db = min(78, z.volume_db + 1)
            if z.volume_db == 78:
                z.mute = True
            return self.status_bytes(zone)
        if (
            rest.startswith("VOL")
            and len(rest) == 5
            and rest[3:5].isdigit()
        ):
            z.volume_db = int(rest[3:5])
            z.mute = False
            return self.status_bytes(zone)
        if rest == "MTON":
            z.mute = True
            return self.status_bytes(zone)
        if rest == "MTOFF":
            z.mute = False
            return self.status_bytes(zone)
        if rest.startswith("BASS") and len(rest) == 7:
            try:
                z.bass_db = _parse_signed_field(rest[4:7])
            except ValueError:
                return b"?"
            return self.settings_bytes(zone)
        if rest.startswith("TREB") and len(rest) == 7:
            try:
                z.treble_db = _parse_signed_field(rest[4:7])
            except ValueError:
                return b"?"
            return self.settings_bytes(zone)
        if rest == "GRPON":
            z.group = True
            return self.settings_bytes(zone)
        if rest == "GRPOFF":
            z.group = False
            return self.settings_bytes(zone)
        if rest == "G1":
            z.group = True
            return self.settings_bytes(zone)
        if rest == "G0":
            z.group = False
            return self.settings_bytes(zone)
        return b"?"

    def register_writer(self, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)

    def unregister_writer(self, writer: asyncio.StreamWriter) -> None:
        try:
            self._writers.remove(writer)
        except ValueError:
            pass

    async def broadcast_line(self, line: bytes) -> None:
        """Send a line to every connected client (simulates an unsolicited push)."""
        payload = line if line.endswith(b"\r") else line + b"\r"
        for w in list(self._writers):
            try:
                w.write(payload)
                await w.drain()
            except Exception:
                pass


def _signed(val: int) -> str:
    return f"{'+' if val >= 0 else '-'}{abs(val):02d}"


def _parse_signed_field(s: str) -> int:
    sign = -1 if s[0] == "-" else 1
    digits = s[1:] if s[0] in "+-" else s
    if not digits.isdigit():
        raise ValueError(f"invalid signed field: {s!r}")
    return sign * int(digits)


async def start_fake_nuvo(nuvo: FakeNuvo) -> tuple[str, int, asyncio.Server]:
    """Start a fake Nuvo on a random free port. Returns (host, port, server)."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        log.debug("fake nuvo: connection from %s", peer)
        nuvo.register_writer(writer)
        try:
            if nuvo.poweron_garbage_bytes:
                garbage = nuvo.poweron_garbage_bytes
                if not garbage.endswith(b"\r"):
                    garbage += b"\r"
                writer.write(garbage)
                await writer.drain()
            while True:
                line = await reader.readuntil(b"\r")
                cmd = line.rstrip(b"\r")
                log.debug("fake nuvo: cmd %r", cmd)
                response = nuvo.handle_command(cmd)
                if response is not None:
                    writer.write(response + b"\r")
                    await writer.drain()
        except asyncio.IncompleteReadError:
            log.debug("fake nuvo: peer closed")
        except asyncio.CancelledError:
            raise
        except ConnectionResetError:
            log.debug("fake nuvo: peer reset")
        except Exception:
            log.exception("fake nuvo: error")
        finally:
            nuvo.unregister_writer(writer)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_server(handle, host="127.0.0.1", port=0)
    port = server.sockets[0].getsockname()[1]
    return "127.0.0.1", port, server
