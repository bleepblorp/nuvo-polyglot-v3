"""Pure-logic Nuvo Simplese (NV-A4D) protocol layer.

Builds command bytes and parses response lines into typed objects. No I/O —
the transport layer wraps this with TCP and timing.

Reference: NVA4D Serial Control Protocol, revision 0.4, April 15, 2006.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union

# Protocol constants (per the A4D spec)

ZONE_MIN, ZONE_MAX = 1, 4
SOURCE_MIN, SOURCE_MAX = 1, 4
VOL_MIN, VOL_MAX = 0, 78        # 0 = max, 78 = -78 dB (effectively muted)
BASS_CMD_MIN, BASS_CMD_MAX = -12, 12   # command: 2 dB steps
EQ_RESP_MIN, EQ_RESP_MAX = -8, 8       # SETTINGS response: 1 dB steps
MIN_CMD_SPACING_SEC = 0.050            # 50 ms per protocol doc


# Typed values

class PowerState(str, Enum):
    ON = "ON"
    OFF = "OFF"


@dataclass(frozen=True)
class FirmwareVersion:
    major: int
    minor: int

    def __str__(self) -> str:
        return f"v{self.major}.{self.minor:02d}"

    @property
    def uses_modern_group_cmd(self) -> bool:
        """Units below v1.02 use *Z0xG1 / *Z0xG0 instead of GRPON/GRPOFF."""
        if self.major > 1:
            return True
        return self.major == 1 and self.minor >= 2


# Response objects (tagged union, dispatch via isinstance)

@dataclass(frozen=True)
class ErrorResponse:
    """Server returned #?<CR> — protocol error or unrecognized command."""


@dataclass(frozen=True)
class ZoneStatusResponse:
    """#Z0xPWRppp,SRCs,GRPt,VOLyy<CR>

    Per spec: GRPt where t=1 means group on, t=0 means group off.
    VOLyy is 'MT' (mute asserted) or 'XM' (external mute held) instead of dB.
    """
    zone: int
    power: PowerState
    source: int
    group: bool
    volume_db: Optional[int]   # 0..78; None if MT or XM
    external_mute: bool        # True iff VOLyy == "XM"


@dataclass(frozen=True)
class ZoneSettingsResponse:
    """#Z0x,BASSyy,TREByy,GRPq<CR>

    Per spec: GRPq where q=0 means group on, q=1 means group off
    (this follows the hardware DIP switch definition, opposite of STATUS).
    EQ response range is -8..+8 in 1 dB steps per spec.
    """
    zone: int
    bass_db: int
    treble_db: int
    group: bool


@dataclass(frozen=True)
class FirmwareResponse:
    """#MPU_A4D_vx.yy<CR>"""
    version: FirmwareVersion


@dataclass(frozen=True)
class AllOffResponse:
    """#ALLOFF<CR>"""


@dataclass(frozen=True)
class AllMuteOnResponse:
    """#ALLMON<CR>"""


@dataclass(frozen=True)
class AllMuteOffResponse:
    """#ALLMOFF<CR>"""


@dataclass(frozen=True)
class ExternalMuteOnResponse:
    """#EXTMON<CR>"""


@dataclass(frozen=True)
class ExternalMuteOffResponse:
    """#EXTMOFF<CR>"""


@dataclass(frozen=True)
class UnknownResponse:
    """Couldn't classify — passed through to the caller for logging."""
    text: str


ParsedResponse = Union[
    ErrorResponse, ZoneStatusResponse, ZoneSettingsResponse,
    FirmwareResponse,
    AllOffResponse, AllMuteOnResponse, AllMuteOffResponse,
    ExternalMuteOnResponse, ExternalMuteOffResponse,
    UnknownResponse,
]


# Validators

def _validate_zone(zone: int) -> None:
    if not (ZONE_MIN <= zone <= ZONE_MAX):
        raise ValueError(f"zone must be {ZONE_MIN}..{ZONE_MAX}, got {zone}")


def _validate_source(src: int) -> None:
    if not (SOURCE_MIN <= src <= SOURCE_MAX):
        raise ValueError(f"source must be {SOURCE_MIN}..{SOURCE_MAX}, got {src}")


def _validate_volume_db(vol: int) -> None:
    if not (VOL_MIN <= vol <= VOL_MAX):
        raise ValueError(f"volume must be {VOL_MIN}..{VOL_MAX} dB below max, got {vol}")


def _validate_eq_cmd(val: int, label: str) -> None:
    if val < BASS_CMD_MIN or val > BASS_CMD_MAX or val % 2 != 0:
        raise ValueError(f"{label} must be {BASS_CMD_MIN}..{BASS_CMD_MAX} in 2 dB steps, got {val}")


def _format_signed_eq(val: int) -> str:
    """Format -12..+12 as 3-char signed: '+12', '+00', '-12'."""
    sign = "+" if val >= 0 else "-"
    return f"{sign}{abs(val):02d}"


def _parse_signed(s: str) -> int:
    """Parse '+12' / '+00' / '-08' / '0' / '-8' etc. into int."""
    if not s:
        raise ValueError("empty signed value")
    if s[0] in "+-":
        sign = -1 if s[0] == "-" else 1
        digits = s[1:]
    else:
        sign = 1
        digits = s
    if not digits.isdigit():
        raise ValueError(f"invalid signed value: {s!r}")
    return sign * int(digits)


# Command builders — return bytes WITHOUT the trailing <CR>.
# The transport appends \r.

def zone_on(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}ON".encode("ascii")


def zone_off(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}OFF".encode("ascii")


def zone_on_off(zone: int) -> bytes:
    """Toggle. Same effect as pressing the power button on the keypad."""
    _validate_zone(zone)
    return f"*Z0{zone}ONOFF".encode("ascii")


def zone_status(zone: int) -> bytes:
    """Request zone status. Response: ZoneStatusResponse."""
    _validate_zone(zone)
    return f"*Z0{zone}STATUS".encode("ascii")


def zone_connect_status(zone: int) -> bytes:
    """Alias for zone_status per the protocol doc."""
    _validate_zone(zone)
    return f"*Z0{zone}CONSR".encode("ascii")


def zone_settings(zone: int) -> bytes:
    """Request zone settings (bass/treble/group). Response: ZoneSettingsResponse."""
    _validate_zone(zone)
    return f"*Z0{zone}SETSR".encode("ascii")


def zone_source(zone: int, source: int) -> bytes:
    _validate_zone(zone)
    _validate_source(source)
    return f"*Z0{zone}SRC{source}".encode("ascii")


def zone_volume_abs(zone: int, db_below_max: int) -> bytes:
    _validate_zone(zone)
    _validate_volume_db(db_below_max)
    return f"*Z0{zone}VOL{db_below_max:02d}".encode("ascii")


def zone_volume_up(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}VOL+".encode("ascii")


def zone_volume_down(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}VOL-".encode("ascii")


def zone_mute_on(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}MTON".encode("ascii")


def zone_mute_off(zone: int) -> bytes:
    _validate_zone(zone)
    return f"*Z0{zone}MTOFF".encode("ascii")


def zone_bass(zone: int, db: int) -> bytes:
    _validate_zone(zone)
    _validate_eq_cmd(db, "bass")
    return f"*Z0{zone}BASS{_format_signed_eq(db)}".encode("ascii")


def zone_treble(zone: int, db: int) -> bytes:
    _validate_zone(zone)
    _validate_eq_cmd(db, "treble")
    return f"*Z0{zone}TREB{_format_signed_eq(db)}".encode("ascii")


def zone_group_on(zone: int, fw: FirmwareVersion) -> bytes:
    """Source group ON. Routes to GRPON on fw >= 1.02, G1 on older."""
    _validate_zone(zone)
    if fw.uses_modern_group_cmd:
        return f"*Z0{zone}GRPON".encode("ascii")
    return f"*Z0{zone}G1".encode("ascii")


def zone_group_off(zone: int, fw: FirmwareVersion) -> bytes:
    _validate_zone(zone)
    if fw.uses_modern_group_cmd:
        return f"*Z0{zone}GRPOFF".encode("ascii")
    return f"*Z0{zone}G0".encode("ascii")


def all_off() -> bytes:
    return b"*ALLOFF"


def all_mute_on() -> bytes:
    return b"*ALLMON"


def all_mute_off() -> bytes:
    return b"*ALLMOFF"


def version_query() -> bytes:
    return b"*VER"


# Response parser

_STATUS_RE = re.compile(
    r"^Z0(\d)PWR(ON|OFF),SRC(\d),GRP([01]),VOL(\d\d|MT|XM)$"
)


def parse_response(line: bytes) -> ParsedResponse:
    """Parse one response line (without leading '#' or trailing CR).

    Lines that don't match any known shape are returned as UnknownResponse.
    If the caller passes a line WITH a leading '#' (raw wire bytes), it's
    stripped first.
    """
    text = line.decode("ascii", errors="replace").strip()
    if text.startswith("#"):
        text = text[1:]
    if text == "?":
        return ErrorResponse()
    if text == "ALLOFF":
        return AllOffResponse()
    if text == "ALLMON":
        return AllMuteOnResponse()
    if text == "ALLMOFF":
        return AllMuteOffResponse()
    if text == "EXTMON":
        return ExternalMuteOnResponse()
    if text == "EXTMOFF":
        return ExternalMuteOffResponse()
    if text.startswith("MPU_A4D_v"):
        try:
            v = text[len("MPU_A4D_v"):]
            major_s, _, minor_s = v.partition(".")
            return FirmwareResponse(FirmwareVersion(int(major_s), int(minor_s)))
        except (ValueError, IndexError):
            return UnknownResponse(text)
    if text.startswith("Z0") and "PWR" in text:
        return _parse_status_response(text)
    if text.startswith("Z0") and "BASS" in text:
        return _parse_settings_response(text)
    return UnknownResponse(text)


def _parse_status_response(text: str) -> ParsedResponse:
    m = _STATUS_RE.match(text)
    if not m:
        return UnknownResponse(text)
    zone_s, power_s, src_s, grp_s, vol_s = m.groups()
    return ZoneStatusResponse(
        zone=int(zone_s),
        power=PowerState(power_s),
        source=int(src_s),
        group=(grp_s == "1"),
        volume_db=None if vol_s in ("MT", "XM") else int(vol_s),
        external_mute=(vol_s == "XM"),
    )


def _parse_settings_response(text: str) -> ParsedResponse:
    parts = text.split(",")
    if len(parts) != 4:
        return UnknownResponse(text)
    zone_token, bass_token, treb_token, grp_token = parts
    if (
        not zone_token.startswith("Z0") or len(zone_token) != 3
        or not zone_token[2].isdigit()
        or not bass_token.startswith("BASS")
        or not treb_token.startswith("TREB")
        or not grp_token.startswith("GRP")
        or grp_token[3:] not in ("0", "1")
    ):
        return UnknownResponse(text)
    try:
        bass = _parse_signed(bass_token[4:])
        treb = _parse_signed(treb_token[4:])
    except ValueError:
        return UnknownResponse(text)
    return ZoneSettingsResponse(
        zone=int(zone_token[2]),
        bass_db=bass,
        treble_db=treb,
        group=(grp_token[3:] == "0"),  # q=0 means group on per spec
    )
