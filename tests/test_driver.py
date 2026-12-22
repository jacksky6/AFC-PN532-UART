"""Focused PN532 HSU protocol tests using an in-memory UART transport."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "klippy" / "extras"))

from afc_pn532_impl.pn532_core import PN532_ACK, _parse_inlist_payload
from afc_pn532_impl.pn532_uart import (
    FRAME_ACK,
    PN532UARTDriver,
    _HSUFrameReader,
)


def pn532_response(command: int, payload: bytes) -> bytes:
    """Build a checksummed PN532 response frame."""
    body = bytes([0xD5, command + 1]) + payload
    length = len(body)
    lcs = (-length) & 0xFF
    dcs = (-sum(body)) & 0xFF
    return bytes([0x00, 0x00, 0xFF, length, lcs]) + body + bytes([dcs, 0x00])


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, delay: float) -> None:
        self.now += delay


class FakeUART:
    def __init__(self, uid: bytes | None = bytes.fromhex("04851FAF732681")) -> None:
        self.uid = uid
        self.rx = bytearray()
        self.commands: list[int] = []
        self.register = 0x59
        self.profile_gain = 0x59

    def open(self) -> "FakeUART":
        return self

    def close(self) -> None:
        return

    def reset_input_buffer(self, quiet_time: float = 0.0) -> None:
        self.rx.clear()

    def write(self, data: bytes) -> int:
        data = bytes(data)
        if data == bytes(PN532_ACK):
            return len(data)
        start = data.find(b"\x00\x00\xff")
        if start < 0 or len(data) < start + 8:
            return len(data)
        frame = data[start:]
        command = frame[6]
        params = frame[7:-2]
        self.commands.append(command)
        response = self._response(command, params)
        if response is not None:
            self.rx.extend(bytes(PN532_ACK))
            self.rx.extend(response)
        return len(data)

    def read(self, size: int = 256) -> bytes:
        data = bytes(self.rx[:size])
        del self.rx[:size]
        return data

    def flush(self) -> None:
        return

    def _response(self, command: int, params: bytes) -> bytes | None:
        if command == 0x02:
            payload = bytes([0x32, 0x01, 0x06, 0x07])
        elif command == 0x14:
            payload = b"\x00"
        elif command == 0x32:
            if params and params[0] == 0x0A:
                self.profile_gain = params[1]
            payload = b"\x00"
        elif command == 0x08:
            if len(params) == 3 and params[:2] == b"\x63\x16":
                self.register = params[2]
            payload = b"\x00"
        elif command == 0x06:
            payload = bytes([self.register])
        elif command == 0x4A:
            if self.uid is None:
                payload = b"\x00"
            else:
                payload = bytes([1, 1, 0x00, 0x04, 0x00, len(self.uid)]) + self.uid
        elif command == 0x52:
            payload = b"\x00"
        else:
            payload = b"\x00"
        return pn532_response(command, payload)


class DriverFixture:
    def __init__(self, uid: bytes | None = bytes.fromhex("04851FAF732681")) -> None:
        self.clock = Clock()
        self.uart = FakeUART(uid)
        self.driver = PN532UARTDriver(
            "rfid:uart0",
            "lane0",
            debug=0,
            sleep_fn=self.clock.sleep,
            time_fn=self.clock.monotonic,
            uart_transport=self.uart,
        )


def test_init_wakes_reader_and_configures_sam() -> None:
    fixture = DriverFixture()

    fixture.driver.init()

    assert fixture.uart.commands[:2] == [0x02, 0x14]
    assert fixture.uart.commands.count(0x02) == 1
    assert fixture.driver.firmware_version == {
        "ic": 0x32, "version": 1, "revision": 6, "support": 0x07,
        "text": "v1.6 (IC: 0x32, Support: 0x07)",
    }


def test_gain_updates_type_a_profile_and_live_register() -> None:
    fixture = DriverFixture()
    fixture.driver.init()

    assert fixture.driver.set_rx_gain(23)

    register, actual_gain = fixture.driver.get_rx_gain()
    assert fixture.uart.profile_gain == 0x39
    assert register == 0x39
    assert actual_gain == 23
    assert fixture.uart.commands[-4:] == [0x32, 0x08, 0x06, 0x06]


def test_read_target_returns_normalized_uid() -> None:
    fixture = DriverFixture()
    fixture.driver.init()

    target = fixture.driver.read_target(timeout=0.1)

    assert target is not None
    assert target["uid"] == "04851FAF732681"
    assert target["uid_bytes"] == list(bytes.fromhex("04851FAF732681"))


def test_nonblocking_probe_consumes_ack_then_target_response() -> None:
    fixture = DriverFixture()
    fixture.driver.init()

    assert fixture.driver.probe_start()
    assert fixture.driver.probe_poll() is None
    assert fixture.driver.probe_poll() is True
    assert fixture.driver.current_uid_hex == "04851FAF732681"


def test_nonblocking_probe_reports_empty_field_without_faulting_reader() -> None:
    fixture = DriverFixture(uid=None)
    fixture.driver.init()

    assert fixture.driver.probe_start()
    assert fixture.driver.probe_poll() is None
    assert fixture.driver.probe_poll() is False
    assert fixture.driver.current_uid is None
    assert not fixture.driver._faulted


def test_inlist_parser_rejects_malformed_uid_length() -> None:
    assert _parse_inlist_payload([1, 1, 0, 4, 0, 7, 0]) is None


def test_uart_framer_holds_partial_ack_until_complete() -> None:
    chunks = [b"\x00\x00\xff\x00", b"\xff\x00"]

    def read(_size: int) -> bytes:
        return chunks.pop(0) if chunks else b""

    framer = _HSUFrameReader(read)

    assert framer.pump()
    assert framer.next_frame() is None
    assert framer.pump()
    frame = framer.next_frame()
    assert frame == (FRAME_ACK, bytes(PN532_ACK))


def test_uart_framer_discards_bad_checksum_frame() -> None:
    frame = bytearray(pn532_response(0x02, bytes([0x32, 0x01, 0x06, 0x07])))
    frame[-2] ^= 0x01
    chunks = [bytes(frame)]
    framer = _HSUFrameReader(lambda _size: chunks.pop(0) if chunks else b"")

    assert framer.pump()
    assert framer.next_frame() is None
    assert framer.bad_frames == 1
