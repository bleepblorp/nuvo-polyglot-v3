"""Pure-logic tests: command builders, response parsers, edge cases."""

from __future__ import annotations

import pytest

from nuvo_polyglot.protocol import (
    ErrorResponse, ZoneStatusResponse, ZoneSettingsResponse,
    FirmwareResponse, AllOffResponse, AllMuteOnResponse, AllMuteOffResponse,
    ExternalMuteOnResponse, ExternalMuteOffResponse, UnknownResponse,
    FirmwareVersion, PowerState,
    parse_response,
    zone_on, zone_off, zone_on_off, zone_status, zone_connect_status,
    zone_settings, zone_source, zone_volume_abs, zone_volume_up,
    zone_volume_down, zone_mute_on, zone_mute_off, zone_bass, zone_treble,
    zone_group_on, zone_group_off, all_off, all_mute_on, all_mute_off,
    version_query,
)


class TestCommandBuilders:
    def test_zone_on_zones_1_to_4(self):
        assert zone_on(1) == b"*Z01ON"
        assert zone_on(2) == b"*Z02ON"
        assert zone_on(3) == b"*Z03ON"
        assert zone_on(4) == b"*Z04ON"

    def test_zone_on_invalid_zone(self):
        with pytest.raises(ValueError):
            zone_on(0)
        with pytest.raises(ValueError):
            zone_on(5)

    def test_zone_off(self):
        assert zone_off(2) == b"*Z02OFF"

    def test_zone_onoff(self):
        assert zone_on_off(3) == b"*Z03ONOFF"

    def test_zone_status(self):
        assert zone_status(1) == b"*Z01STATUS"

    def test_zone_connect_status(self):
        assert zone_connect_status(1) == b"*Z01CONSR"

    def test_zone_settings(self):
        assert zone_settings(4) == b"*Z04SETSR"

    def test_zone_source(self):
        assert zone_source(1, 1) == b"*Z01SRC1"
        assert zone_source(4, 4) == b"*Z04SRC4"
        with pytest.raises(ValueError):
            zone_source(1, 0)
        with pytest.raises(ValueError):
            zone_source(1, 5)

    def test_zone_volume_abs_range(self):
        assert zone_volume_abs(1, 0) == b"*Z01VOL00"
        assert zone_volume_abs(1, 30) == b"*Z01VOL30"
        assert zone_volume_abs(1, 78) == b"*Z01VOL78"
        with pytest.raises(ValueError):
            zone_volume_abs(1, -1)
        with pytest.raises(ValueError):
            zone_volume_abs(1, 79)

    def test_zone_volume_up_down(self):
        assert zone_volume_up(2) == b"*Z02VOL+"
        assert zone_volume_down(2) == b"*Z02VOL-"

    def test_zone_mute(self):
        assert zone_mute_on(3) == b"*Z03MTON"
        assert zone_mute_off(3) == b"*Z03MTOFF"

    def test_zone_bass_format(self):
        assert zone_bass(1, -12) == b"*Z01BASS-12"
        assert zone_bass(1, 0) == b"*Z01BASS+00"
        assert zone_bass(1, 12) == b"*Z01BASS+12"
        with pytest.raises(ValueError):
            zone_bass(1, -11)
        with pytest.raises(ValueError):
            zone_bass(1, 13)

    def test_zone_treble_format(self):
        assert zone_treble(1, 0) == b"*Z01TREB+00"
        assert zone_treble(1, 8) == b"*Z01TREB+08"
        assert zone_treble(1, -8) == b"*Z01TREB-08"
        with pytest.raises(ValueError):
            zone_treble(1, -7)

    def test_zone_group_modern_firmware(self):
        fw = FirmwareVersion(1, 5)
        assert zone_group_on(1, fw) == b"*Z01GRPON"
        assert zone_group_off(1, fw) == b"*Z01GRPOFF"

    def test_zone_group_legacy_firmware(self):
        fw = FirmwareVersion(1, 1)
        assert zone_group_on(1, fw) == b"*Z01G1"
        assert zone_group_off(1, fw) == b"*Z01G0"

    def test_zone_group_v2_uses_modern(self):
        fw = FirmwareVersion(2, 0)
        assert zone_group_on(1, fw) == b"*Z01GRPON"

    def test_all_commands(self):
        assert all_off() == b"*ALLOFF"
        assert all_mute_on() == b"*ALLMON"
        assert all_mute_off() == b"*ALLMOFF"
        assert version_query() == b"*VER"


class TestResponseParser:
    def test_error(self):
        assert isinstance(parse_response(b"?"), ErrorResponse)

    def test_status_on(self):
        r = parse_response(b"Z01PWRON,SRC2,GRP1,VOL30")
        assert isinstance(r, ZoneStatusResponse)
        assert r.zone == 1
        assert r.power == PowerState.ON
        assert r.source == 2
        assert r.group is True
        assert r.volume_db == 30
        assert r.external_mute is False

    def test_status_off(self):
        r = parse_response(b"Z02PWROFF,SRC1,GRP0,VOL45")
        assert r.zone == 2
        assert r.power == PowerState.OFF
        assert r.group is False
        assert r.volume_db == 45

    def test_status_mt(self):
        r = parse_response(b"Z03PWRON,SRC1,GRP0,VOLMT")
        assert r.volume_db is None
        assert r.external_mute is False

    def test_status_xm(self):
        r = parse_response(b"Z04PWRON,SRC1,GRP0,VOLXM")
        assert r.volume_db is None
        assert r.external_mute is True

    def test_status_volume_at_min(self):
        r = parse_response(b"Z01PWROFF,SRC1,GRP0,VOL78")
        assert r.volume_db == 78

    def test_settings(self):
        r = parse_response(b"Z01,BASS+00,TREB+02,GRP0")
        assert isinstance(r, ZoneSettingsResponse)
        assert r.zone == 1
        assert r.bass_db == 0
        assert r.treble_db == 2
        assert r.group is True  # q=0 means group on per doc

    def test_settings_group_off(self):
        r = parse_response(b"Z01,BASS+00,TREB+00,GRP1")
        assert r.group is False

    def test_settings_negative_eq(self):
        r = parse_response(b"Z01,BASS-08,TREB-04,GRP0")
        assert r.bass_db == -8
        assert r.treble_db == -4

    def test_firmware(self):
        r = parse_response(b"MPU_A4D_v1.05")
        assert isinstance(r, FirmwareResponse)
        assert r.version == FirmwareVersion(1, 5)

    def test_firmware_v_2(self):
        r = parse_response(b"MPU_A4D_v2.00")
        assert r.version == FirmwareVersion(2, 0)

    def test_firmware_v_1_01(self):
        r = parse_response(b"MPU_A4D_v1.01")
        assert r.version == FirmwareVersion(1, 1)

    def test_all_off(self):
        assert isinstance(parse_response(b"ALLOFF"), AllOffResponse)

    def test_all_mute(self):
        assert isinstance(parse_response(b"ALLMON"), AllMuteOnResponse)
        assert isinstance(parse_response(b"ALLMOFF"), AllMuteOffResponse)

    def test_external_mute(self):
        assert isinstance(parse_response(b"EXTMON"), ExternalMuteOnResponse)
        assert isinstance(parse_response(b"EXTMOFF"), ExternalMuteOffResponse)

    def test_unknown(self):
        assert isinstance(parse_response(b"random gibberish"), UnknownResponse)
        assert parse_response(b"random gibberish").text == "random gibberish"

    def test_malformed_status_falls_back_to_unknown(self):
        assert isinstance(parse_response(b"Z01PWRFOO"), UnknownResponse)

    def test_malformed_settings_falls_back_to_unknown(self):
        assert isinstance(parse_response(b"Z01,BASSFOO,TREB+00,GRP0"), UnknownResponse)


class TestFirmwareVersion:
    def test_modern_group_cmd_threshold(self):
        assert FirmwareVersion(1, 5).uses_modern_group_cmd is True
        assert FirmwareVersion(1, 2).uses_modern_group_cmd is True
        assert FirmwareVersion(1, 1).uses_modern_group_cmd is False
        assert FirmwareVersion(1, 0).uses_modern_group_cmd is False
        assert FirmwareVersion(0, 99).uses_modern_group_cmd is False
        assert FirmwareVersion(2, 0).uses_modern_group_cmd is True

    def test_str(self):
        assert str(FirmwareVersion(1, 5)) == "v1.05"
        assert str(FirmwareVersion(2, 0)) == "v2.00"
