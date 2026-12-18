"""Discrete PN532 receiver-gain values validated by the PN532 UART bridge implementation."""

RX_GAIN_CODES = {
    "pn532": {
        18: 0b010,
        23: 0b011,
        33: 0b100,
        38: 0b101,
        43: 0b110,
        48: 0b111,
    },
}

RX_GAIN_DB = tuple(RX_GAIN_CODES["pn532"])
