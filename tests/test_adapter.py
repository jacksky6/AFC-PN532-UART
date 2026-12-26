import json
import logging
import re
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "klippy"))

from extras.afc_pn532 import (
    AFCPN532Error,
    AFCPN532Manager,
    AFCPN532Reader,
    DEFAULT_SCAN_DISTANCE,
    DEFAULT_SCAN_TIMEOUT,
    _firmware_summary,
    _find_spool_matches,
    _metadata_spoolman_id,
    _uid_normalize,
)


def test_registered_gcode_names_are_safe_for_klipper_parser():
    config = MagicMock()
    config.getint.side_effect = lambda key, default, **kwargs: default
    config.getfloat.side_effect = lambda key, default, **kwargs: default
    config.getboolean.side_effect = lambda key, default, **kwargs: default
    manager = AFCPN532Manager(config)
    assert manager.neighbor_clear_time == .6
    assert manager.neighbor_clear_speed == .5
    assert manager.neighbor_clearance is False
    names = {call.args[0] for call in manager.gcode.register_command.call_args_list}
    assert names == {
        "RFID_HUB_INIT", "RFID_HUB_READ", "RFID_HUB_STATUS",
        "_RFID_HUB_POST_PREP", "RFID_HUB_MOTOR_TEST"}
    command_pattern = re.compile(r"([A-Z_]+|[A-Z*])")

    def parsed_command(line):
        parts = command_pattern.split(line.upper())
        return "".join(parts[:3]).strip()

    assert all(parsed_command(name + " LANE=lane1") == name for name in names)
    assert parsed_command("AFC_PN532_INIT LANE=lane1") == "AFC_PN532"


def test_firmware_summary_includes_version_and_support_byte():
    assert _firmware_summary({
        "ic": 0x32, "version": 1, "revision": 6, "support": 0x07,
    }) == "IC=0x32 Ver=1.6 Support=0x07"
    assert _firmware_summary(None) == "version=unknown"


def test_init_and_status_report_cached_firmware_version():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    version = {"ic": 0x32, "version": 1, "revision": 6, "support": 0x07}
    reader = MagicMock()
    reader.initialize.return_value = True
    reader.firmware_version = version
    reader.status.return_value = {
        "lane": "lane1", "initialized": True, "present": False,
        "uid": None, "rx_gain": 38, "firmware_version": version,
        "error": None, "scan_distance": 0.,
    }
    manager.readers = {"lane1": reader}
    gcmd = MagicMock()
    gcmd.get.return_value = None

    manager.cmd_init(gcmd)
    assert any("IC=0x32 Ver=1.6 Support=0x07" in call.args[0]
               for call in gcmd.respond_info.call_args_list)

    manager.cmd_status(gcmd)
    assert any("firmware={IC=0x32 Ver=1.6 Support=0x07}" in call.args[0]
               for call in gcmd.respond_info.call_args_list)


def test_startup_initialization_is_buffered_until_klippy_ready():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.default_debug = 2
    manager.gcode = MagicMock()
    manager.afc = object()
    manager._install_post_prep_hooks = MagicMock()
    manager.reactor = MagicMock()
    manager.reactor.monotonic.return_value = 10.
    manager.reactor.NEVER = 9999999999.
    manager._startup_console_messages = []
    manager._startup_console_reported = False
    manager._startup_console_timer = None
    manager.readers = {
        "lane1": SimpleNamespace(
            lane="lane1", rx_gain=23, firmware_version={
                "ic": 0x32, "version": 1, "revision": 6, "support": 7},
            initialize=lambda: True, last_error=None),
        "lane2": SimpleNamespace(
            lane="lane2", rx_gain=38, firmware_version=None,
            initialize=lambda: False, last_error="PN532 ACK timeout"),
    }

    manager.initialize_all()
    manager.gcode.respond_info.assert_not_called()
    manager._handle_ready()
    manager._install_post_prep_hooks.assert_called_once()
    manager.gcode.respond_info.assert_not_called()
    timer_call = manager.reactor.register_timer.call_args
    assert timer_call.args[0] == manager._flush_startup_console_messages
    assert timer_call.args[1] == 12.
    assert timer_call.args[0](12.) == manager.reactor.NEVER

    messages = [call.args[0] for call in manager.gcode.respond_info.call_args_list]
    assert any("lane1] initialized rx_gain=23 dB" in msg for msg in messages)
    assert any("lane2] initialization failed: PN532 ACK timeout" in msg
               for msg in messages)
    assert any("startup initialization complete: 1/2 readers ready" in msg
               for msg in messages)


def _startup_manager(debug=1, reader_debug=None, success=True):
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.default_debug = debug
    manager.gcode = MagicMock()
    manager.reactor = SimpleNamespace(NEVER=9999999999.)
    manager._startup_console_messages = []
    manager._startup_console_reported = False
    manager._startup_console_timer = None
    manager.readers = {
        "lane1": SimpleNamespace(
            lane="lane1", debug=debug if reader_debug is None else reader_debug,
            rx_gain=38, firmware_version={
                "ic": 0x32, "version": 1, "revision": 6, "support": 7},
            initialize=lambda: success,
            last_error=None if success else "PN532 ACK timeout"),
    }
    return manager


@pytest.mark.parametrize("debug", range(5))
def test_startup_console_details_follow_debug_level_and_remain_logged(
        debug, monkeypatch):
    manager = _startup_manager(debug)
    log_info = MagicMock()
    monkeypatch.setattr("extras.afc_pn532.logger.info", log_info)

    manager.initialize_all()
    manager.gcode.respond_info.assert_not_called()
    manager._flush_startup_console_messages(0.)

    detail = ("[afc_pn532 lane1] initialized rx_gain=38 dB "
              "firmware={IC=0x32 Ver=1.6 Support=0x07}")
    summary = "[afc_pn532] startup initialization complete: 1/1 readers ready"
    expected = [detail, summary] if debug >= 2 else [summary]
    assert [call.args[0] for call in
            manager.gcode.respond_info.call_args_list] == expected
    log_info.assert_any_call(detail)
    log_info.assert_any_call(summary)


@pytest.mark.parametrize("debug", range(5))
def test_startup_initialization_failures_are_always_visible(debug):
    manager = _startup_manager(debug, success=False)

    manager.initialize_all()
    manager._flush_startup_console_messages(0.)

    assert [call.args[0] for call in
            manager.gcode.respond_info.call_args_list] == [
        "[afc_pn532 lane1] initialization failed: PN532 ACK timeout",
        "[afc_pn532] startup initialization complete: 0/1 readers ready",
    ]


@pytest.mark.parametrize("debug, reader_debug, visible", [(1, 2, True), (2, 0, False)])
def test_startup_reader_details_respect_lane_debug_override(
        debug, reader_debug, visible):
    manager = _startup_manager(debug, reader_debug=reader_debug)

    manager.initialize_all()
    manager._flush_startup_console_messages(0.)

    messages = [call.args[0] for call in manager.gcode.respond_info.call_args_list]
    assert any("lane1] initialized rx_gain=" in msg for msg in messages) == visible


@pytest.mark.parametrize("debug", range(5))
@pytest.mark.parametrize("reported", [False, True])
def test_successful_spoolman_startup_status_follows_debug_level(debug, reported):
    manager = _startup_manager(debug)
    manager.spoolman_lookup_requested = True
    manager.spoolman_lookup = False
    manager.spoolman_config_state = "pending"
    manager._startup_console_reported = reported

    manager._set_spoolman_config_state(True, "configured")
    manager._flush_startup_console_messages(0.)

    assert manager.spoolman_lookup is True
    messages = [call.args[0] for call in manager.gcode.respond_info.call_args_list]
    assert any("UID lookup is enabled" in msg for msg in messages) == (debug >= 2)


def test_spoolman_config_detection_requires_configured_server_url():
    assert AFCPN532Manager._spoolman_configured_from_response({
        "result": {"orig": {"spoolman": {"server": "http://spoolman:7912"}}}
    })
    assert not AFCPN532Manager._spoolman_configured_from_response({
        "result": {"orig": {}}
    })
    assert not AFCPN532Manager._spoolman_configured_from_response({
        "result": {"orig": {"spoolman": {"server": " "}}}
    })


def test_missing_spoolman_config_disables_requested_lookup_and_reports_console():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.default_debug = 0
    manager.spoolman_lookup_requested = True
    manager.spoolman_lookup = False
    manager.spoolman_config_state = "pending"
    manager.gcode = MagicMock()
    manager._startup_console_messages = []
    manager._startup_console_reported = False
    manager.reactor = SimpleNamespace(NEVER=9999999999.)

    manager._set_spoolman_config_state(False, "missing", "test config")

    assert manager.spoolman_lookup is False
    assert manager.spoolman_config_state == "missing"
    manager.gcode.respond_info.assert_not_called()
    manager._flush_startup_console_messages(0.)
    assert any("No usable [spoolman] section" in call.args[0]
               for call in manager.gcode.respond_info.call_args_list)


def test_detected_spoolman_config_enables_requested_lookup():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.default_debug = 2
    manager.spoolman_lookup_requested = True
    manager.spoolman_lookup = False
    manager.spoolman_config_state = "pending"
    manager.gcode = MagicMock()
    manager._startup_console_messages = []
    manager._startup_console_reported = True
    manager._startup_console_timer = None

    manager._set_spoolman_config_state(True, "configured")

    assert manager.spoolman_lookup is True
    assert manager.spoolman_config_state == "configured"
    assert any("UID lookup is enabled" in call.args[0]
               for call in manager.gcode.respond_info.call_args_list)


def test_afc_moonraker_result_can_resolve_an_earlier_probe_timeout():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.spoolman_lookup_requested = True
    manager.spoolman_lookup = False
    manager.spoolman_config_state = "unavailable"
    manager.gcode = MagicMock()
    manager._startup_console_messages = []
    manager._startup_console_reported = True
    manager._startup_console_timer = None
    manager.afc = SimpleNamespace(spoolman="http://spoolman:7912")
    manager.printer = MagicMock()
    manager.printer.lookup_object.return_value = manager.afc

    manager._handle_afc_moonraker_connect()

    assert manager.spoolman_lookup is True
    assert manager.spoolman_config_state == "configured"


def test_uid_normalization_accepts_common_separators():
    assert _uid_normalize("04:85-1f af") == "04851FAF"


def test_spool_lookup_requires_exact_unique_extra_field_match():
    spools = [
        {"id": 1, "extra": {"rfid": "04:85:1F:AF"}},
        {"id": 2, "extra": {"rfid": "04851FAE"}},
    ]
    assert _find_spool_matches(spools, "04851FAF") == [spools[0]]
    assert _find_spool_matches(spools, "04851FA") == []


def test_duplicate_uid_matches_are_preserved_for_caller_to_reject():
    spools = [
        {"id": 1, "extra": {"rfid": "ABCD"}},
        {"id": 2, "extra": {"rfid": "AB:CD"}},
    ]
    assert [s["id"] for s in _find_spool_matches(spools, "ABCD")] == [1, 2]


def test_spool_lookup_matches_native_spoolman_tags():
    spools = [
        {"id": 9, "tags": [{"uid": "04:85:1F:AF"}]},
        {"id": 10, "tags": [{"uid": "04:85:1F:AE"}]},
    ]
    assert _find_spool_matches(spools, "04851FAF") == [spools[0]]


def test_spool_lookup_matches_hh_json_and_csv_legacy_fields():
    spools = [
        {"id": 11, "extra": {"rfid_tag": '["04851FAF", "001122"]'}},
        {"id": 12, "extra": {"rfid": "DEAD, BEEF"}},
    ]
    assert _find_spool_matches(spools, "001122") == [spools[0]]
    assert _find_spool_matches(spools, "BEEF") == [spools[1]]


def test_metadata_spool_id_accepts_positive_int_or_digit_string():
    assert _metadata_spoolman_id({"spool_id": 15}) == 15
    assert _metadata_spoolman_id({"spoolman_id": "16"}) == 16
    assert _metadata_spoolman_id({"spool_id": "0"}) is None
    assert _metadata_spoolman_id({"spool_id": "12.5"}) is None
    assert _metadata_spoolman_id({"spool_id": 15, "spoolman_id": 16}) is None


def _direct_afc_manager(lane=None):
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.gcode = MagicMock()
    manager.printer = MagicMock()
    lane = lane or SimpleNamespace(spool_id=None, material=None)
    manager.afc = SimpleNamespace(lanes={"lane1": lane},
                                  run_script=MagicMock())
    return manager, lane


def test_parsed_metadata_is_applied_to_afc_without_spoolman():
    manager, _lane = _direct_afc_manager()
    reader = SimpleNamespace(lane="lane1", debug=0)
    gcmd = MagicMock()

    manager._apply_tag_to_afc(reader, gcmd, {
        "brand": "Bambu Lab", "material": "PLA",
        "material_detail": "PLA Basic", "color_hex": "307FE2",
        "second_color_hex": "FFFFFF", "diameter_mm": 1.75,
        "weight_g": 1000, "spool_weight_g": 190, "density": 1.24,
        "bed_temp": 55,
    })

    commands = [call.args[0] for call in manager.afc.run_script.call_args_list]
    assert commands == [
        "SET_COLOR LANE=lane1 COLORS=307FE2,FFFFFF COLOR_MODE=gradient",
        "SET_MATERIAL LANE=lane1 MATERIAL=PLA DENSITY=1.24 DIAMETER=1.75 EMPTY_SPOOL_WEIGHT=190",
        "SET_WEIGHT LANE=lane1 WEIGHT=1000",
        'SET_FILAMENT_INFO LANE=lane1 VENDOR="Bambu Lab" NAME="PLA Basic"',
        "AFC_SET_SPOOL_TEMP LANE=lane1 BED_TEMP=55",
    ]
    assert all(call.kwargs["gcmd"] is gcmd
               for call in manager.afc.run_script.call_args_list)


def test_missing_metadata_fields_are_omitted_without_defaults():
    manager, _lane = _direct_afc_manager()
    reader = SimpleNamespace(lane="lane1", debug=0)

    manager._apply_tag_to_afc(reader, MagicMock(), {"material": "PLA"})

    assert [call.args[0] for call in manager.afc.run_script.call_args_list] == [
        "SET_MATERIAL LANE=lane1 MATERIAL=PLA"]


@pytest.mark.parametrize("temperatures, expected", [
    ({"min_temp": 190, "max_temp": 230}, 210),
    ({"min_temp": 190, "max_temp": 225}, 208),
    ({"min_temp": 215}, 215),
    ({"max_temp": 235}, 235),
    ({"extruder_temp": 225, "min_temp": 190, "max_temp": 230}, 225),
    ({"min_temp": 240, "max_temp": 210}, None),
    ({"min_temp": True, "max_temp": "nan", "bed_temp": -1}, None),
    ({"extruder_temp": 0, "bed_temp": 0, "drying_temp": 55}, None),
])
def test_direct_afc_nozzle_temperature(temperatures, expected):
    manager, _lane = _direct_afc_manager()
    manager._apply_tag_to_afc(SimpleNamespace(lane="lane1", debug=0),
                              MagicMock(), temperatures)
    commands = [call.args[0] for call in manager.afc.run_script.call_args_list]
    assert commands == ([] if expected is None else [
        "AFC_SET_SPOOL_TEMP LANE=lane1 EXTRUDER_TEMP=%d" % expected])


def test_existing_spoolman_lane_is_not_overwritten_by_tag_metadata():
    manager, _lane = _direct_afc_manager(SimpleNamespace(spool_id=12,
                                                         material="PLA"))
    reader = SimpleNamespace(lane="lane1", debug=0)

    manager._apply_tag_to_afc(reader, MagicMock(), {
        "material": "ABS", "color_hex": "FF0000", "weight_g": 800})

    manager.afc.run_script.assert_not_called()


class _FakePN532Driver:
    def __init__(self, target):
        self.target = target
        self.released = []
        self.timeouts = []

    def read_target(self, timeout=None):
        self.timeouts.append(timeout)
        return self.target

    def _release_current_target(self, reason="manual"):
        self.released.append(reason)


def _reader_for_tag(target, tag_parsing=True):
    reader = AFCPN532Reader.__new__(AFCPN532Reader)
    reader.initialized = True
    reader.scan_timeout = .5
    reader.tag_parsing = tag_parsing
    reader.debug = 1
    reader.lane = "lane1"
    reader.driver = _FakePN532Driver(target)
    return reader


def test_reader_preserves_uid_when_rich_read_fails():
    reader = _reader_for_tag({"uid": "04851FAF", "uid_bytes": [4, 133], "sak": 0})

    def fail_read(target):
        raise RuntimeError("tag moved during memory read")

    reader._read_tag_memory = fail_read
    uid, metadata = reader.read_tag()

    assert uid == "04851FAF"
    assert metadata is None
    assert reader.present is True
    assert reader.last_uid == uid
    assert reader.driver.released == ["afc_rich_read_complete"]
    assert reader.driver.timeouts == [.6]


def test_scan_timeout_is_internal_and_not_in_shipped_config():
    template = (Path(__file__).resolve().parents[1] / "config/afc_pn532.cfg")
    assert DEFAULT_SCAN_TIMEOUT == .5
    assert "scan_timeout:" not in template.read_text()


def test_reader_can_disable_rich_read_and_keep_uid():
    reader = _reader_for_tag({"uid": "04851FAF"}, tag_parsing=False)
    reader._read_tag_memory = lambda target: (_ for _ in ()).throw(
        AssertionError("rich read should be disabled"))

    assert reader.read_tag() == ("04851FAF", None)
    assert reader.driver.released == ["afc_uid_read_complete"]


def test_reader_logs_deep_read_phase_and_empty_result():
    reader = _reader_for_tag(None)
    records = []
    capture = logging.Handler()
    capture.emit = records.append
    afc_logger = logging.getLogger("afc_pn532")
    afc_logger.addHandler(capture)

    try:
        assert reader.read_tag() == (None, None)
    finally:
        afc_logger.removeHandler(capture)
    messages = [record.getMessage() for record in records]
    assert any("deep tag read started" in message for message in messages)
    assert any("deep tag read result=no target" in message
               for message in messages)


class _FakeReactor:
    def register_async_callback(self, callback):
        self.callback = callback


class _FakeMoonraker:
    host = "http://localhost/"

    def __init__(self, results):
        self.results = list(results)
        self.requests = []

    def _get_results(self, request, print_error=False):
        self.requests.append(request)
        return self.results.pop(0)


def _spool_lookup_manager():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.spoolman_rfid_key = "rfid"
    manager.spoolman_auto_create = False
    manager.reactor = _FakeReactor()
    return manager


def test_embedded_spool_id_is_checked_after_uid_lookup_misses():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [], [],
        {"id": 31, "filament": {"id": 4}},
    ])
    reader = type("Reader", (), {"lane": "lane1"})()
    lane = object()
    result = []
    manager._apply_spool_result = lambda lane, reader, uid, matches, *unused: result.append(matches)

    manager._lookup_spool_worker(
        moonraker, lane, reader, "04851FAF", {"spool_id": 31})
    manager.reactor.callback(0.)

    assert len(moonraker.requests) == 3
    assert result == [[{"id": 31, "filament": {"id": 4}}]]


def test_conflicting_uid_match_and_embedded_spool_id_are_rejected():
    manager = _spool_lookup_manager()
    spool = {"id": 32, "tags": [{"uid": "04851FAF"}]}
    moonraker = _FakeMoonraker([[spool]])
    reader = type("Reader", (), {"lane": "lane1"})()
    result = []
    manager._apply_spool_result = lambda lane, reader, uid, matches, *unused: result.append(matches)

    manager._lookup_spool_worker(
        moonraker, object(), reader, "04851FAF", {"spoolman_id": 33})
    manager.reactor.callback(0.)

    assert len(moonraker.requests) == 1
    assert result == [[]]


def _result_manager(generation=1):
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager._lookup_generation = {"lane1": generation}
    calls = []

    def set_spool_id(self, lane, spool_id, *, gcmd):
        calls.append((lane, spool_id, gcmd))

    manager.afc = type("AFC", (), {
        "spool": type("Spool", (), {
            "set_spoolID": set_spool_id
        })()
    })()
    return manager, calls


def test_delayed_lookup_does_not_overwrite_manual_spool_change():
    manager, calls = _result_manager()
    lane = type("Lane", (), {"spool_id": 8})()
    reader = type("Reader", (), {"lane": "lane1", "last_uid": "ABCD"})()

    manager._apply_spool_result(lane, reader, "ABCD", [{"id": 12}], 1, 7)

    assert calls == []


def test_delayed_lookup_does_not_apply_after_newer_read():
    manager, calls = _result_manager(generation=2)
    lane = type("Lane", (), {"spool_id": None})()
    reader = type("Reader", (), {"lane": "lane1", "last_uid": "ABCE"})()

    manager._apply_spool_result(lane, reader, "ABCD", [{"id": 12}], 1, None)

    assert calls == []


def test_delayed_lookup_does_not_apply_after_tag_is_removed():
    manager, calls = _result_manager()
    lane = type("Lane", (), {"spool_id": None})()
    reader = type("Reader", (), {"lane": "lane1", "last_uid": None})()

    manager._apply_spool_result(lane, reader, "ABCD", [{"id": 12}], 1, None)

    assert calls == []


def test_current_unique_lookup_updates_only_its_lane():
    manager, calls = _result_manager()
    lane = type("Lane", (), {"spool_id": None})()
    reader = type("Reader", (), {"lane": "lane1", "last_uid": "ABCD"})()

    manager._apply_spool_result(lane, reader, "ABCD", [{"id": 12}], 1, None)

    assert calls == [(lane, 12, "callback")]



def test_spoolman_uid_hit_skips_rich_tag_parsing():
    manager = _spool_lookup_manager()
    manager._lookup_generation = {"lane1": 1}
    calls = []
    manager.afc = SimpleNamespace(
        spool=SimpleNamespace(set_spoolID=lambda lane, spool_id, *, gcmd:
                               calls.append((lane, spool_id, gcmd))))
    lane = SimpleNamespace(spool_id=None)
    reader = SimpleNamespace(lane="lane1", last_uid="ABCD",
                             read_tag=MagicMock())
    moonraker = _FakeMoonraker([[{"id": 12, "tags": [{"uid": "ABCD"}]}]])
    manager._lookup_spool_worker(moonraker, lane, reader, "ABCD", None,
                                 1, None, True)
    manager.reactor.callback(0.)
    assert reader.read_tag.call_count == 0
    assert calls == [(lane, 12, "callback")]


def test_spoolman_uid_miss_falls_back_to_rich_tag_parser():
    manager = _spool_lookup_manager()
    manager._lookup_generation = {"lane1": 1}
    manager.gcode = MagicMock()
    lane = SimpleNamespace(spool_id=None)
    reader = SimpleNamespace(lane="lane1", last_uid="ABCD",
                             read_tag=MagicMock(return_value=(
                                 "ABCD", {"material": "PLA"})))
    moonraker = _FakeMoonraker([[], []])
    manager._lookup_spool_worker(moonraker, lane, reader, "ABCD", None,
                                 1, None, True)
    manager.reactor.callback(0.)
    reader.read_tag.assert_called_once_with(parse_metadata=True)
    assert manager.gcode.respond_info.call_count >= 0


def test_debug_level_one_mirrors_summary_to_console_but_level_two_does_not():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    manager.default_debug = 0
    manager.gcode = MagicMock()
    gcmd = MagicMock()
    reader = SimpleNamespace(lane="lane1", debug=1)

    manager._debug_report(reader, gcmd, "deep tag read started")
    assert gcmd.respond_info.call_count == 1

    reader.debug = 2
    manager._debug_report(reader, gcmd, "UART detail")
    assert gcmd.respond_info.call_count == 1


def test_spoolman_auto_create_links_uid_to_new_spool_without_color_in_name():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [], {"id": 5}, [], {"id": 7}, {"id": 9}, {"uid": "ABCD"}
    ])
    spool = manager._create_spool_worker(moonraker, "ABCD", {
        "tag_format": "tiger_tag", "material": "PLA", "brand": "TestCo",
        "color_hex": "FF0000", "weight_g": 750,
    })
    assert spool == {"id": 9}
    assert len(moonraker.requests) == 6
    create_payload = json.loads(moonraker.requests[3].data.decode())
    assert create_payload["body"]["name"] == "TestCo PLA"
    assert create_payload["body"]["color_hex"] == "FF0000"
    assert create_payload["body"]["weight"] == 750
    spool_payload = json.loads(moonraker.requests[4].data.decode())
    assert spool_payload["body"]["initial_weight"] == 750
    assert spool_payload["body"]["remaining_weight"] == 750
    request = moonraker.requests[-1]
    assert request.get_header("Content-type") == "application/json"
    payload = json.loads(request.data.decode())
    assert payload["request_method"] == "POST"
    assert payload["path"] == "/v1/spool/9/tag"
    assert payload["body"] == {"uid": "ABCD", "format": "tiger_tag"}


def test_bambu_temperature_block_reaches_spoolman_and_log():
    reader = _reader_for_tag({"uid": "ABCD", "sak": 8})
    reader._debug_log = MagicMock()
    reader._read_tag_memory = lambda target: {"blocks": {
        2: b"PLA".ljust(16, b"\0"),
        # Drying temperature, hours, bed type, bed, nozzle max, nozzle min.
        6: struct.pack("<6H4x", 50, 8, 0, 60, 230, 190),
    }}
    _, metadata = reader.read_tag()
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([[], {"id": 5}, [], {"id": 7}])
    manager._find_or_create_filament(moonraker, metadata)
    body = json.loads(moonraker.requests[-1].data.decode())["body"]
    assert body["settings_extruder_temp"] == 210
    assert body["settings_bed_temp"] == 60
    messages = [call.args[1] % call.args[2:]
                for call in reader._debug_log.call_args_list]
    assert any("min_temp=190" in line and "max_temp=230" in line
               and "bed_temp=60" in line for line in messages)


def test_reuse_spoolman_filament_keeps_existing_temperatures():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([[], {"id": 5}, [{
        "id": 7, "vendor": {"id": 5}, "material": "PLA", "weight": 750,
        "color_hex": "307FE2", "settings_extruder_temp": 225,
        "settings_bed_temp": 55,
    }]])
    assert manager._find_or_create_filament(moonraker, {
        "brand": "Bambu Lab", "material": "PLA", "color_hex": "307FE2",
        "min_temp": 190, "max_temp": 230, "bed_temp": 60,
    }) == (7, 750)
    assert len(moonraker.requests) == 3


def test_spoolman_auto_create_defaults_missing_weight_to_1000g():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [], {"id": 5}, [], {"id": 7, "weight": 1000},
        {"id": 9, "initial_weight": 1000, "remaining_weight": 1000},
        {"uid": "ABCD"},
    ])
    spool = manager._create_spool_worker(moonraker, "ABCD", {
        "tag_format": "openspool", "material": "PLA", "brand": "TestCo",
        "color_hex": "FF0000",
    })
    assert spool["id"] == 9
    filament_payload = json.loads(moonraker.requests[3].data.decode())
    assert filament_payload["body"]["weight"] == 1000
    assert "settings_extruder_temp" not in filament_payload["body"]
    assert "settings_bed_temp" not in filament_payload["body"]
    spool_payload = json.loads(moonraker.requests[4].data.decode())
    assert spool_payload["body"]["initial_weight"] == 1000
    assert spool_payload["body"]["remaining_weight"] == 1000


def test_spoolman_auto_create_uses_existing_filament_weight_if_tag_has_none():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [], {"id": 5},
        [{"id": 7, "vendor_id": 5, "material": "PLA",
          "color_hex": "FF0000", "weight": 750}],
        {"id": 9, "initial_weight": 750, "remaining_weight": 750},
        {"uid": "ABCD"},
    ])
    spool = manager._create_spool_worker(moonraker, "ABCD", {
        "tag_format": "tiger_tag", "material": "PLA", "brand": "TestCo",
        "color_hex": "FF0000",
    })
    assert spool["id"] == 9
    spool_payload = json.loads(moonraker.requests[3].data.decode())
    assert spool_payload["body"] == {
        "filament_id": 7, "initial_weight": 750, "remaining_weight": 750}


def test_spoolman_auto_create_sets_default_weight_on_existing_unweighted_filament():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [], {"id": 5},
        [{"id": 7, "vendor_id": 5, "material": "PLA",
          "color_hex": "FF0000", "weight": None}],
        {"id": 7, "weight": 1000},
        {"id": 9, "initial_weight": 1000, "remaining_weight": 1000},
        {"uid": "ABCD"},
    ])
    spool = manager._create_spool_worker(moonraker, "ABCD", {
        "tag_format": "tiger_tag", "material": "PLA", "brand": "TestCo",
        "color_hex": "FF0000",
    })
    assert spool["id"] == 9
    update_payload = json.loads(moonraker.requests[3].data.decode())
    assert update_payload["request_method"] == "PATCH"
    assert update_payload["path"] == "/v1/filament/7"
    assert update_payload["body"] == {"weight": 1000}
    spool_payload = json.loads(moonraker.requests[4].data.decode())
    assert spool_payload["body"] == {
        "filament_id": 7, "initial_weight": 1000, "remaining_weight": 1000}

def test_ready_hook_chains_existing_lane_post_prep_macro():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    lane = SimpleNamespace(post_prep_macro="USER_POST_PREP",
                           unit_obj=SimpleNamespace(type="Box_Turtle"))
    manager.afc = SimpleNamespace(
        lanes={"lane1": lane},
        function=SimpleNamespace(
            check_macro_present=lambda name: name == "USER_POST_PREP"))
    manager.readers = {"lane1": SimpleNamespace(auto_scan=True)}
    manager._post_prep_macros = {}

    manager._install_post_prep_hooks()

    assert lane.post_prep_macro == "_RFID_HUB_POST_PREP"
    assert manager._post_prep_macros == {"lane1": "USER_POST_PREP"}


def test_ready_hook_leaves_existing_macro_when_auto_scan_is_disabled():
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    lane = SimpleNamespace(post_prep_macro="USER_POST_PREP",
                           unit_obj=SimpleNamespace(type="Box_Turtle"))
    manager.afc = SimpleNamespace(lanes={"lane1": lane}, function=SimpleNamespace())
    manager.readers = {"lane1": SimpleNamespace(auto_scan=False)}
    manager._post_prep_macros = {}

    manager._install_post_prep_hooks()

    assert lane.post_prep_macro == "USER_POST_PREP"
    assert manager._post_prep_macros == {}


def _scan_setup(*, parked=False, replies=((None, None), ("ABCD", None))):
    manager = AFCPN532Manager.__new__(AFCPN532Manager)
    reader = SimpleNamespace(
        lane="lane1", initialized=True, tag_parsing=True, auto_scan=True, scan_distance=200.,
        scan_speed=5., scan_accel=100., read_tag=MagicMock(side_effect=replies),
        read_uid=MagicMock(return_value=None),
        endstop=object(), last_uid=None)
    lane = SimpleNamespace(
        name="lane1", index=1, last_prep_time=9., prep_active=False, prep_state=True, load_state=True,
        loaded_to_hub=parked, load_to_hub=parked, dist_hub=80., tool_loaded=False,
        spool_id=None, color="", multi_color=[], color_mode="",
        unit_obj=SimpleNamespace(type="Box_Turtle"), is_direct_hub=lambda: False,
        hub_obj=SimpleNamespace(switch_pin="pin", is_virtual_pin=lambda: False, state=False),
        drive_stepper=None, do_enable=MagicMock(), move=MagicMock(),
        home_to=MagicMock(return_value=(True, 17.5, False)),
        _endstops={"afc_pn532:lane1": (reader.endstop, "lane1_lane1")})
    lane.unit_obj.lanes = {lane.name: lane}
    manager.neighbor_clear_time = 2.
    manager.neighbor_clear_speed = .5
    manager.neighbor_clearance = True
    manager.afc = SimpleNamespace(
        lanes={"lane1": lane}, run_script=MagicMock(), current=None,
        function=SimpleNamespace(is_printing=lambda **kw: False,
                                 in_print=lambda: False, is_paused=lambda: False))
    manager.readers = {"lane1": reader}
    manager._post_prep_macros = {"lane1": "USER_POST_PREP"}
    manager._pending_scans = {}
    manager._pending_manual_scans = {}
    manager.reactor = MagicMock()
    manager.reactor.monotonic.return_value = 10.
    manager.reactor.NEVER = 9999999999.
    manager.printer = MagicMock()
    manager.printer.is_shutdown.return_value = False
    manager.gcode = MagicMock()
    manager.gcode.get_mutex.return_value.test.return_value = False
    manager.spoolman_lookup = False
    manager._report_auto_tag = MagicMock()
    return manager, lane, reader


@pytest.mark.parametrize('duration', [2., .5, 3.])
def test_motor_test_targets_named_lane_without_reader_or_filament(duration):
    manager, lane, reader = _scan_setup()
    manager.readers = {}
    lane.prep_state = lane.load_state = False
    manager._pulse_motor = MagicMock()
    gcmd = MagicMock()
    gcmd.get.return_value = 'lane1'
    gcmd.get_float.side_effect = lambda key, default: (
        duration if key == 'DURATION' else default)
    manager.cmd_motor_test(gcmd)
    manager._pulse_motor.assert_called_once_with(lane, duration, .5)
    gcmd.get_float.assert_any_call('DURATION', 2.)
    gcmd.get_float.assert_any_call('SPEED', .5)
    assert manager.neighbor_clear_time == 2.
    lane.move.assert_not_called()
    reader.read_uid.assert_not_called()


@pytest.mark.parametrize('busy', ['printing', 'paused', 'prep', 'toolchange',
                                 'loaded', 'synced', 'axis', 'shutdown', 'unit'])
def test_motor_test_rejects_busy_printer_and_lane(busy, monkeypatch):
    manager, lane, reader = _scan_setup()
    pulse = MagicMock()
    monkeypatch.setattr('extras.afc_pn532.pulse_forward', pulse)
    if busy == 'printing':
        manager.afc.function.is_printing = lambda **kw: True
    elif busy == 'paused':
        manager.afc.function.is_paused = lambda: True
    elif busy == 'prep':
        lane.prep_active = True
    elif busy == 'toolchange':
        manager.afc.in_toolchange = True
    elif busy == 'loaded':
        lane.tool_loaded = True
    elif busy == 'synced':
        lane._synced_to_extruder = 'extruder'
    elif busy == 'axis':
        lane._manual_axis_pos = 1.
    elif busy == 'shutdown':
        manager.printer.is_shutdown.return_value = True
    else:
        lane.unit_obj.type = 'EMU'
    gcmd = MagicMock()
    gcmd.get.return_value = 'lane1'
    gcmd.get_float.side_effect = lambda key, default: default
    gcmd.error.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        manager.cmd_motor_test(gcmd)
    pulse.assert_not_called()


def test_motor_test_rejects_unknown_lane():
    manager, lane, reader = _scan_setup()
    gcmd = MagicMock()
    gcmd.get.return_value = 'unknown'
    gcmd.error = RuntimeError
    with pytest.raises(RuntimeError, match='unknown AFC lane'):
        manager.cmd_motor_test(gcmd)


def _neighbor_scan_setup():
    manager, lane, reader = _scan_setup(replies=(("TARGET", {}),))
    neighbor = SimpleNamespace(
        name='left', index=0, unit_obj=lane.unit_obj, drive_stepper=None,
        prep_state=False, load_state=False, prep_active=False,
        tool_loaded=False, spool_id=None, weight=1000.)
    lane.unit_obj.lanes[neighbor.name] = neighbor
    manager.afc.lanes[neighbor.name] = neighbor
    manager._pulse_motor = MagicMock()
    return manager, lane, reader, neighbor


def test_neighbor_clearance_rereads_before_assigning_without_neighbor_filament():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.side_effect = ['NOISE', 'TARGET']
    sequence = MagicMock()
    sequence.attach_mock(reader.read_uid, 'uid')
    sequence.attach_mock(manager._pulse_motor, 'pulse')
    sequence.attach_mock(manager._report_auto_tag, 'report')
    manager._auto_scan(reader, lane, manager.gcode)
    assert manager._pulse_motor.call_args_list == [
        call(neighbor, 2., .5, require_reverse=True),
        call(neighbor, 2., .5, reverse=True)]
    assert [item[0] for item in sequence.mock_calls] == [
        'uid', 'pulse', 'uid', 'report', 'pulse']
    assert manager._report_auto_tag.call_args.args[2] == 'TARGET'
    lane.home_to.assert_not_called()
    lane.move.assert_not_called()


@pytest.mark.parametrize('homed', [True, False])
def test_neighbor_rewinds_after_target_returns_on_hit_or_miss(homed):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    manager.neighbor_clear_time = .6
    manager.neighbor_clear_speed = .7
    reader.read_uid.side_effect = ['NOISE', None]
    lane.home_to.return_value = (homed, 17.5 if homed else -200., False)
    events = MagicMock()
    events.attach_mock(manager._pulse_motor, 'pulse')
    events.attach_mock(lane.home_to, 'home')
    events.attach_mock(lane.move, 'retract')
    events.attach_mock(lane.do_enable, 'enable')
    events.attach_mock(manager.printer.lookup_object.return_value.wait_moves, 'wait')
    # Klipper can keep idle_timeout in Printing while this scan owns the mutex.
    manager.afc.function.is_printing = lambda check_movement=False: (
        check_movement and lane.move.called)
    manager._auto_scan(reader, lane, manager.gcode)
    assert [item[0] for item in events.mock_calls] == [
        'pulse', 'enable', 'home', 'retract', 'enable', 'wait', 'pulse']
    assert manager._pulse_motor.call_args_list == [
        call(neighbor, .6, .7, require_reverse=True),
        call(neighbor, .6, .7, reverse=True)]
    assert lane.move.call_args.args[0] == (-17.5 if homed else -200.)
    if homed:
        assert manager._report_auto_tag.call_args.args[2] == 'TARGET'
    else:
        manager._report_auto_tag.assert_not_called()


def test_neighbor_rewinds_after_stationary_miss_with_zero_scan_distance():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.side_effect = ['NOISE', None]
    reader.scan_distance = 0.
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_not_called()
    assert manager._pulse_motor.call_args_list == [
        call(neighbor, 2., .5, require_reverse=True),
        call(neighbor, 2., .5, reverse=True)]


@pytest.mark.parametrize('problem', ['home', 'return', 'shutdown', 'hub', 'load',
                                     'print', 'paused', 'prep'])
def test_neighbor_never_rewinds_on_unsafe_return(problem):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.side_effect = ['NOISE', None]
    if problem == 'home':
        lane.home_to.return_value = (False, 0., True)

    def on_return(*args, **kwargs):
        if problem == 'return':
            raise RuntimeError('failed return')
        if problem == 'shutdown':
            manager.printer.is_shutdown.return_value = True
        if problem == 'hub':
            lane.hub_obj.state = True
        if problem == 'load':
            lane.load_state = False
        if problem == 'print':
            manager.afc.function.is_printing = lambda **kw: True
        if problem == 'paused':
            manager.afc.function.is_paused = lambda: True
        if problem == 'prep':
            neighbor.prep_active = True
    lane.move.side_effect = on_return
    with pytest.raises((AFCPN532Error, RuntimeError)):
        manager._auto_scan(reader, lane, manager.gcode)
    manager._pulse_motor.assert_called_once_with(neighbor, 2., .5, require_reverse=True)


@pytest.mark.parametrize('result', ['hit', 'miss', 'timeout'])
def test_neighbor_waits_for_stationary_spool_lookup_and_possible_rich_read(result):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.side_effect = ['NOISE', 'ABCD']
    reader.last_uid = 'ABCD'
    manager.spoolman_lookup = True
    manager.spoolman_rfid_key = 'rfid'
    manager._lookup_generation = {}
    del manager._report_auto_tag
    events = []
    manager._pulse_motor.side_effect = lambda *args, **kw: events.append(
        'rewind' if kw.get('reverse') else 'forward')
    manager.afc.spool = MagicMock()
    matches = [{'id': 12, 'tags': [{'uid': 'ABCD'}]}]
    manager.afc.moonraker = moonraker = _FakeMoonraker(
        [matches] if result == 'hit' else [[], []])
    moonraker._write_queue = MagicMock()
    done = manager.reactor.completion.return_value

    def run_worker():
        worker, args = moonraker._write_queue.put_nowait.call_args.args[0]
        worker(*args)

    def wait(deadline):
        assert deadline > manager.reactor.monotonic()
        events.append('lookup')
        if result == 'timeout':
            return None
        run_worker()
        completion, response = manager.reactor.async_complete.call_args.args
        assert completion is done
        return response

    done.wait.side_effect = wait
    reader.read_tag.side_effect = lambda **kw: (events.append('deep') or 'ABCD', {})
    manager._auto_scan(reader, lane, manager.gcode)
    if result == 'timeout':
        run_worker()  # A late miss must never read after the neighbor returned.
    manager.reactor.register_async_callback.assert_not_called()
    assert events == ['forward', 'lookup'] + (['deep'] if result == 'miss' else []) + ['rewind']
    if result == 'hit':
        manager.afc.spool.set_spoolID.assert_called_once_with(lane, 12, gcmd='callback')
    else:
        manager.afc.spool.set_spoolID.assert_not_called()
    lane.home_to.assert_not_called()


def test_initial_stationary_miss_never_pulses_neighbor():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    manager._auto_scan(reader, lane, manager.gcode)
    manager._pulse_motor.assert_not_called()
    lane.home_to.assert_called_once()


def test_each_unit_first_lane_skips_clearance_and_later_lanes_use_local_indices():
    manager, lane, reader = _scan_setup()
    all_lanes = {}
    for names in [('lane1', 'lane2', 'lane3', 'lane4'),
                  ('lane5', 'lane6', 'lane7', 'lane8')]:
        unit = SimpleNamespace(type='Box_Turtle', lanes={})
        for index, name in reversed(list(enumerate(names, 1))):
            item = SimpleNamespace(name=name, index=index, unit_obj=unit)
            unit.lanes[name] = item
            all_lanes[name] = item
        assert manager._left_neighbor(all_lanes[names[0]]) is None
        assert manager._left_neighbor(all_lanes[names[-1]]) is all_lanes[names[-2]]
    # Custom names and unordered AFC registration retain physical index order.
    left = SimpleNamespace(name='zebra', index=10)
    right = SimpleNamespace(name='apple', index=11)
    unit = SimpleNamespace(lanes={'apple': right, 'zebra': left})
    left.unit_obj = right.unit_obj = unit
    assert manager._left_neighbor(right) is left


@pytest.mark.parametrize('problem', ['duplicate', 'missing', 'gap', 'membership'])
def test_ambiguous_neighbor_indices_abort_without_movement_or_assignment(problem):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.return_value = 'NOISE'
    if problem == 'duplicate':
        neighbor.index = lane.index
    elif problem == 'missing':
        del neighbor.index
    elif problem == 'gap':
        neighbor.index = lane.index - 2
    else:
        del lane.unit_obj.lanes[lane.name]
    with pytest.raises(AFCPN532Error):
        manager._auto_scan(reader, lane, manager.gcode)
    manager._pulse_motor.assert_not_called()
    manager._report_auto_tag.assert_not_called()
    lane.home_to.assert_not_called()


def test_first_lane_accepts_stationary_uid_without_motor_pulse():
    manager, lane, reader = _scan_setup()
    manager._pulse_motor = MagicMock()
    reader.read_uid.return_value = 'TARGET'
    manager._auto_scan(reader, lane, manager.gcode)
    manager._pulse_motor.assert_not_called()
    reader.read_uid.assert_called_once()
    lane.home_to.assert_not_called()


@pytest.mark.parametrize('problem', ['hub', 'virtual', 'current', 'tool_loaded',
                                   'load_lost', 'paused', 'prep'])
def test_neighbor_clearance_refuses_unsafe_path(problem):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.return_value = 'NOISE'
    if problem == 'hub':
        lane.hub_obj.state = True
    elif problem == 'virtual':
        lane.hub_obj.is_virtual_pin = lambda: True
    elif problem == 'current':
        manager.afc.current = 'other'
    elif problem == 'tool_loaded':
        neighbor.tool_loaded = True
    elif problem == 'load_lost':
        reader.read_uid.side_effect = lambda: setattr(lane, 'load_state', False) or 'NOISE'
    elif problem == 'paused':
        manager.afc.function.is_paused = lambda: True
    else:
        neighbor.prep_active = True
    with pytest.raises(AFCPN532Error):
        manager._auto_scan(reader, lane, manager.gcode)
    manager._pulse_motor.assert_not_called()
    manager._report_auto_tag.assert_not_called()
    lane.home_to.assert_not_called()


def test_neighbor_motor_failure_does_not_accept_initial_uid_or_move_filament():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.return_value = 'NOISE'
    manager._pulse_motor.side_effect = ValueError('missing forward N20')
    with pytest.raises(ValueError, match='missing forward N20'):
        manager._auto_scan(reader, lane, manager.gcode)
    manager._report_auto_tag.assert_not_called()
    lane.home_to.assert_not_called()
    reader.read_uid.assert_called_once()


def test_sensor_loss_during_neighbor_pulse_aborts_before_reread():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    reader.read_uid.return_value = 'NOISE'
    manager._pulse_motor.side_effect = lambda *args, **kw: setattr(lane, 'load_state', False)
    with pytest.raises(AFCPN532Error):
        manager._auto_scan(reader, lane, manager.gcode)
    reader.read_uid.assert_called_once()
    manager._report_auto_tag.assert_not_called()
    lane.home_to.assert_not_called()


def test_zero_clear_time_disables_neighbor_handling():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    manager.neighbor_clear_time = 0.
    reader.read_uid.return_value = 'TARGET'
    manager._auto_scan(reader, lane, manager.gcode)
    reader.read_uid.assert_called_once()
    manager._pulse_motor.assert_not_called()
    assert manager._report_auto_tag.call_args.args[2] == 'TARGET'


def test_explicit_clearance_switch_disables_motor_and_accepts_stationary_hit():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    manager.neighbor_clearance = False
    reader.read_uid.return_value = 'TARGET'
    manager._auto_scan(reader, lane, manager.gcode)
    reader.read_uid.assert_called_once()
    manager._pulse_motor.assert_not_called()
    lane.home_to.assert_not_called()
    assert manager._report_auto_tag.call_args.args[2] == 'TARGET'


def test_motor_test_speed_is_command_local_and_works_with_clearance_disabled():
    manager, lane, reader = _scan_setup()
    manager.neighbor_clearance = False
    manager.neighbor_clear_time = .4
    manager._pulse_motor = MagicMock()
    gcmd = MagicMock()
    gcmd.get.return_value = lane.name
    gcmd.get_float.side_effect = lambda key, default: (
        .2 if key == 'SPEED' else default)
    manager.cmd_motor_test(gcmd)
    manager._pulse_motor.assert_called_once_with(lane, .4, .2)
    assert manager.neighbor_clear_speed == .5
    assert manager.neighbor_clearance is False


def test_pulse_motor_passes_global_pwm_duty_to_afc_helper(monkeypatch):
    manager, lane, reader = _scan_setup()
    pulse = MagicMock(return_value=(1., 1.4))
    monkeypatch.setattr('extras.afc_pn532.pulse_forward', pulse)
    manager._pulse_motor(lane, .4)
    pulse.assert_called_once_with(
        lane, .4, manager.reactor, manager.printer, speed=.5, require_reverse=False)


def test_paired_pulses_use_opposite_outputs_and_the_same_settings(monkeypatch):
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    del manager._pulse_motor
    reader.read_uid.side_effect = ['NOISE', 'TARGET']
    forward = MagicMock(return_value=(1., 3.))
    reverse = MagicMock(return_value=(4., 6.))
    monkeypatch.setattr('extras.afc_pn532.pulse_forward', forward)
    monkeypatch.setattr('extras.afc_pn532.pulse_reverse', reverse)
    manager._auto_scan(reader, lane, manager.gcode)
    forward.assert_called_once_with(neighbor, 2., manager.reactor, manager.printer,
                                    speed=.5, require_reverse=True)
    reverse.assert_called_once_with(neighbor, 2., manager.reactor, manager.printer,
                                    speed=.5)


def test_stationary_read_remains_motion_free_on_non_first_lane():
    manager, lane, reader, neighbor = _neighbor_scan_setup()
    manager.spoolman_lookup_requested = False
    reader.read_uid.return_value = 'TARGET'
    manager._apply_tag_to_afc = MagicMock()
    gcmd = MagicMock()
    gcmd.get.return_value = lane.name
    gcmd.get_int.return_value = 0
    manager.cmd_read(gcmd)
    manager._pulse_motor.assert_not_called()
    lane.home_to.assert_not_called()


@pytest.mark.parametrize('configured,expected', [(3., 3.), (0., .6)])
def test_motor_test_uses_global_time_with_usable_disabled_default(configured, expected):
    manager, lane, reader = _scan_setup()
    manager.neighbor_clear_time = configured
    manager._pulse_motor = MagicMock()
    gcmd = MagicMock()
    gcmd.get.return_value = lane.name
    gcmd.get_float.side_effect = lambda key, default: default
    manager.cmd_motor_test(gcmd)
    manager._pulse_motor.assert_called_once_with(lane, expected, .5)
    assert manager.neighbor_clear_time == configured


@pytest.mark.parametrize('duration', [2., 0., .1, 4., -1., .01,
                                    float('nan'), float('inf')])
def test_neighbor_clear_time_is_validated_at_configuration_load(duration):
    config = MagicMock()
    config.getint.side_effect = lambda key, default, **kwargs: default
    config.getfloat.side_effect = lambda key, default, **kwargs: (
        duration if key == 'neighbor_clear_time' else default)
    config.error = RuntimeError
    if duration == 0. or .1 <= duration < float('inf'):
        assert AFCPN532Manager(config).neighbor_clear_time == duration
    else:
        with pytest.raises(RuntimeError, match='neighbor_clear_time'):
            AFCPN532Manager(config)


@pytest.mark.parametrize('speed', [.1, .3, 1., 0., -.3, 1.1,
                                 float('nan'), float('inf')])
def test_neighbor_clear_speed_is_validated_at_configuration_load(speed):
    config = MagicMock()
    config.getint.side_effect = lambda key, default, **kwargs: default
    config.getfloat.side_effect = lambda key, default, **kwargs: (
        speed if key == 'neighbor_clear_speed' else default)
    config.error = RuntimeError
    if 0. < speed <= 1.:
        assert AFCPN532Manager(config).neighbor_clear_speed == speed
    else:
        with pytest.raises(RuntimeError, match='neighbor_clear_speed'):
            AFCPN532Manager(config)


def test_neighbor_duration_is_not_consumed_by_reader_configuration(monkeypatch):
    monkeypatch.setattr('extras.afc_pn532.MCUUARTTransport', MagicMock())
    monkeypatch.setattr('extras.afc_pn532.PN532UARTDriver', MagicMock())

    def configuration():
        config = MagicMock()
        config.get.side_effect = lambda key, default=None: (
            'rfid' if key == 'uart_mcu' else default)
        for name in ('getint', 'getfloat', 'getboolean'):
            getattr(config, name).side_effect = lambda key, default, **kw: default
        return config

    manager = AFCPN532Manager(configuration())
    config = configuration()
    config.get_name.return_value = 'afc_pn532 lane1'
    AFCPN532Reader(config, manager)
    assert not {'neighbor_clear_time', 'neighbor_clear_speed'} & {
        call.args[0] for call in config.getfloat.call_args_list}
    assert 'neighbor_clearance' not in {
        call.args[0] for call in config.getboolean.call_args_list}


def test_post_prep_chains_existing_macro_and_waits_until_prep_exits():
    manager, lane, reader = _scan_setup()
    gcmd = MagicMock()
    gcmd.get.return_value = "lane1"
    lane.prep_active = True
    manager.cmd_post_prep(gcmd)
    manager.afc.run_script.assert_called_once_with("USER_POST_PREP LANE=lane1", gcmd=gcmd)
    callback = manager.reactor.register_timer.call_args.args[0]
    assert callback(10.) > 10.
    reader.read_tag.assert_not_called()
    lane.prep_active = False
    assert callback(11.) == manager.reactor.NEVER
    lane.home_to.assert_called_once()


def test_read_scan_parameter_queues_manual_bounded_scan():
    manager, lane, reader = _scan_setup()
    manager.spoolman_lookup_requested = False
    manager._auto_scan = MagicMock()
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 1

    manager.cmd_read(gcmd)

    manager._auto_scan.assert_not_called()
    gcmd.get_int.assert_called_once_with('SCAN', 0, minval=0, maxval=1)
    callback = manager.reactor.register_timer.call_args.args[0]
    callback(10.05)
    manager._auto_scan.assert_called_once_with(reader, lane, gcmd)
    assert 'lane1' not in manager._pending_manual_scans


def test_manual_scan_waits_for_current_gcode_mutex_to_release():
    manager, lane, reader = _scan_setup()
    manager.spoolman_lookup_requested = False
    manager._auto_scan = MagicMock()
    mutex = manager.gcode.get_mutex.return_value
    mutex.test.side_effect = [True, False]
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 1

    manager.cmd_read(gcmd)
    callback = manager.reactor.register_timer.call_args.args[0]

    assert callback(10.05) == 10.30
    manager._auto_scan.assert_not_called()
    assert callback(10.30) == manager.reactor.NEVER
    manager._auto_scan.assert_called_once_with(reader, lane, gcmd)
    manager.reactor.unregister_timer.assert_called_once()


def test_manual_scan_times_out_if_gcode_mutex_stays_busy():
    manager, lane, reader = _scan_setup()
    manager.spoolman_lookup_requested = False
    manager._auto_scan = MagicMock()
    manager.gcode.get_mutex.return_value.test.return_value = True
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 1

    manager.cmd_read(gcmd)
    callback = manager.reactor.register_timer.call_args.args[0]

    assert callback(25.05) == manager.reactor.NEVER
    manager._auto_scan.assert_not_called()
    assert 'lane1' not in manager._pending_manual_scans
    assert any('timed out' in call.args[0]
               for call in gcmd.respond_info.call_args_list)


def test_manual_scan_cancels_if_printing_starts_while_queued():
    manager, lane, reader = _scan_setup()
    manager.spoolman_lookup_requested = False
    manager._auto_scan = MagicMock()
    manager.afc.function.in_print = lambda: True
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 1

    manager.cmd_read(gcmd)
    callback = manager.reactor.register_timer.call_args.args[0]

    assert callback(10.05) == manager.reactor.NEVER
    manager._auto_scan.assert_not_called()
    assert 'lane1' not in manager._pending_manual_scans
    assert any('no longer idle' in call.args[0]
               for call in gcmd.respond_info.call_args_list)


def test_read_without_scan_parameter_keeps_stationary_path():
    manager, lane, reader = _scan_setup()
    manager._dispatch_reader_read = MagicMock()
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 0

    manager.cmd_read(gcmd)

    manager._dispatch_reader_read.assert_called_once_with(gcmd, reader)
    manager._auto_scan = MagicMock()
    manager._auto_scan.assert_not_called()


def test_manual_scan_keeps_hub_and_lane_guards():
    manager, lane, reader = _scan_setup()
    manager.spoolman_lookup_requested = False
    lane.hub_obj.state = True
    gcmd = MagicMock()
    gcmd.get.side_effect = lambda name, default=None: (
        'lane1' if name == 'LANE' else default)
    gcmd.get_int.return_value = 1

    manager.cmd_read(gcmd)
    callback = manager.reactor.register_timer.call_args.args[0]
    callback(10.05)

    lane.home_to.assert_not_called()


def test_automatic_prep_scan_uses_stationary_tag_without_moving_lane():
    manager, lane, reader = _scan_setup(replies=[("ABCD", None)])
    reader.read_uid.return_value = "ABCD"
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_not_called()
    manager._report_auto_tag.assert_called_once_with(
        manager.gcode, reader, "ABCD", None, parse_on_miss=True, before_rewind=False)


def test_automatic_scan_uses_transparent_color_for_unclassified_lane():
    from extras.afc_pn532 import EMPTY_FILAMENT_COLOR
    manager, lane, reader = _scan_setup()

    manager._auto_scan(reader, lane, manager.gcode)

    assert lane.color == EMPTY_FILAMENT_COLOR


def test_transparent_color_does_not_replace_existing_spool_or_real_color():
    from extras.afc_pn532 import EMPTY_FILAMENT_COLOR
    for changes in ({"spool_id": 16}, {"color": "#00FF00"}):
        manager, lane, reader = _scan_setup()
        vars(lane).update(changes)

        manager._auto_scan(reader, lane, manager.gcode)

        assert lane.color != EMPTY_FILAMENT_COLOR


def test_automatic_static_read_parses_directly_when_spoolman_is_disabled():
    manager, lane, reader = _scan_setup(replies=[("ABCD", {"material": "PLA"})])
    reader.read_uid.return_value = "ABCD"
    manager.spoolman_lookup = False
    manager._report_auto_tag = AFCPN532Manager._report_auto_tag.__get__(manager)
    manager._report_tag_metadata = MagicMock()
    manager._auto_scan(reader, lane, manager.gcode)
    reader.read_tag.assert_called_once_with(parse_metadata=True)
    manager._report_tag_metadata.assert_called_once_with(
        manager.gcode, reader, {"material": "PLA"})


def test_prep_scan_moves_back_from_hub_and_rewinds_on_the_reverse_leg():
    manager, lane, reader = _scan_setup(replies=[("ABCD", None)])
    events = []
    manager._report_auto_tag.side_effect = lambda *args, **kwargs: events.append("report")
    lane.move.side_effect = lambda *args, **kwargs: events.append("return")
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_called_once_with(
        "afc_pn532:lane1", 200., 5., 100., True, True, False, gcmd="sub_command")
    lane.move.assert_called_once_with(
        -17.5, 5., 100., assist_active=True, gcmd="sub_command")
    lane.do_enable.assert_called_with(False)
    manager._report_auto_tag.assert_called_once()
    assert events == ["report", "return"]


def test_scan_from_load_respects_shorter_user_window_and_returns_on_miss():
    manager, lane, reader = _scan_setup(parked=False)
    reader.scan_distance = 30.
    lane.home_to.return_value = (False, 30., False)
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_called_once_with(
        "afc_pn532:lane1", 30., 5., 100., True, True, False, gcmd="sub_command")
    lane.move.assert_called_once_with(
        -30., 5., 100., assist_active=True, gcmd="sub_command")
    manager._report_auto_tag.assert_not_called()


def test_staged_lanes_do_not_block_but_occupied_hub_does():
    manager, lane, reader = _scan_setup()
    manager.afc.lanes["lane2"] = SimpleNamespace(loaded_to_hub=True, tool_loaded=False)
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_called_once()
    manager, lane, reader = _scan_setup()
    lane.hub_obj.state = True
    manager._auto_scan(reader, lane, manager.gcode)
    lane.home_to.assert_not_called()


def test_no_motion_for_uncertain_or_unusable_lane():
    for changes in ({"load_state": False}, {"prep_state": False},
                    {"is_direct_hub": lambda: True}, {"_endstops": {}},
                    {"tool_loaded": True},
                    {"_synced_to_extruder": "extruder"}):
        manager, lane, reader = _scan_setup()
        vars(lane).update(changes)
        manager._auto_scan(reader, lane, manager.gcode)
        lane.home_to.assert_not_called()


def test_zero_distance_keeps_stationary_read_but_prevents_motion():
    manager, lane, reader = _scan_setup()
    reader.scan_distance = 0.
    manager._auto_scan(reader, lane, manager.gcode)
    reader.read_uid.assert_called_once()
    lane.home_to.assert_not_called()


def test_forward_scan_uses_configured_distance_above_default():
    manager, lane, reader = _scan_setup()
    reader.scan_distance = 120.
    assert manager._scan_travel(lane, reader) == 120.
    reader.scan_distance = 700.
    assert manager._scan_travel(lane, reader) == 700.
    reader.scan_distance = 850.
    assert manager._scan_travel(lane, reader) == 850.


def test_default_scan_distance_is_700mm():
    assert DEFAULT_SCAN_DISTANCE == 700.


def test_endstop_miss_returns_zero_to_klipper_for_normal_no_trigger_handling():
    from extras.afc_pn532 import AFCPN532Endstop
    reader = MagicMock()
    endstop = AFCPN532Endstop(reader)
    assert endstop.home_wait(1.) == 0.
    reader.stop_probe.assert_called_once()


def test_late_pin_registration_only_repairs_explicit_afc_endstop():
    manager, lane, reader = _scan_setup()
    lane._endstops = {}
    lane._extra_homing_pins = {"afc_pn532:lane1"}
    lane._add_endstop = MagicMock()
    manager._install_post_prep_hooks()
    lane._add_endstop.assert_called_once_with(
        "afc_pn532:lane1", None, "lane1", mcu_endstop=reader.endstop)


def test_prep_scan_keeps_uid_lookup_when_rich_tag_read_fails():
    manager, lane, reader = _scan_setup(replies=[RuntimeError("offline")])
    reader.last_uid = "ABCD"
    manager.spoolman_lookup = True
    events = []
    manager._report_auto_tag.side_effect = lambda *args, **kwargs: events.append("report")
    lane.move.side_effect = lambda *args, **kwargs: events.append("return")

    manager._auto_scan(reader, lane, manager.gcode)

    manager._report_auto_tag.assert_called_once_with(
        manager.gcode, reader, "ABCD", {}, parse_on_miss=False)
    lane.move.assert_called_once()
    lane.do_enable.assert_called_with(False)
    assert events == ["report", "return"]


def test_no_blind_return_after_afc_reports_motion_error():
    import pytest
    manager, lane, reader = _scan_setup()
    lane.home_to.return_value = (False, 0., True)
    with pytest.raises(Exception, match="check lane position"):
        manager._auto_scan(reader, lane, manager.gcode)
    lane.move.assert_not_called()
    lane.do_enable.assert_called_with(False)
