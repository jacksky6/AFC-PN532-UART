import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "klippy" / "extras"))

from afc_pn532 import _find_spool_matches, _uid_normalize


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
