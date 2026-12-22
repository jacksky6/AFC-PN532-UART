import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "klippy"))

from extras.afc_pn532 import (
    AFCPN532Manager,
    AFCPN532Reader,
    _firmware_summary,
    _find_spool_matches,
    _metadata_spoolman_id,
    _uid_normalize,
)


def test_registered_gcode_names_are_safe_for_klipper_parser():
    config = MagicMock()
    config.getint.side_effect = lambda key, default, **kwargs: default
    manager = AFCPN532Manager(config)
    names = {call.args[0] for call in manager.gcode.register_command.call_args_list}
    assert names == {
        "RFID_HUB_INIT", "RFID_HUB_READ", "RFID_HUB_SCAN", "RFID_HUB_STATUS"}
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


class _FakePN532Driver:
    def __init__(self, target):
        self.target = target
        self.released = []

    def read_target(self, timeout=None):
        return self.target

    def _release_current_target(self, reason="manual"):
        self.released.append(reason)


def _reader_for_tag(target, tag_parsing=True):
    reader = AFCPN532Reader.__new__(AFCPN532Reader)
    reader.initialized = True
    reader.scan_timeout = .35
    reader.tag_parsing = tag_parsing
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


def test_reader_can_disable_rich_read_and_keep_uid():
    reader = _reader_for_tag({"uid": "04851FAF"}, tag_parsing=False)
    reader._read_tag_memory = lambda target: (_ for _ in ()).throw(
        AssertionError("rich read should be disabled"))

    assert reader.read_tag() == ("04851FAF", None)
    assert reader.driver.released == ["afc_uid_read_complete"]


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
    manager.reactor = _FakeReactor()
    return manager


def test_embedded_spool_id_is_checked_after_uid_lookup_misses():
    manager = _spool_lookup_manager()
    moonraker = _FakeMoonraker([
        [],
        {"id": 31, "filament": {"id": 4}},
    ])
    reader = type("Reader", (), {"lane": "lane1"})()
    lane = object()
    result = []
    manager._apply_spool_result = lambda lane, reader, uid, matches, *unused: result.append(matches)

    manager._lookup_spool_worker(
        moonraker, lane, reader, "04851FAF", {"spool_id": 31})
    manager.reactor.callback(0.)

    assert len(moonraker.requests) == 2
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
