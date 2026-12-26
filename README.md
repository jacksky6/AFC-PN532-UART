# AFC-PN532-UART

An independent Klipper extension for using the tested Happy Hare PN532 MCU-UART
reader path with AFC BoxTurtle lanes. The scope is one PN532 UART reader per
configured lane, connected through an RFID-UART-HUB MCU.

The project is being developed as a standalone AFC add-on. It does not modify
AFC source files and does not require Happy Hare.

## Scope

- AFC BoxTurtle lanes only.
- PN532 HSU/UART readers connected to the RFID-UART-HUB MCU bridge.
- One physical reader and one MCU UART channel per configured lane.
- The configuration template maps a standard four-lane BoxTurtle to UART
  channels 0-3. Remove or edit sections for other lane counts and names.
- Spoolman UID lookup, supported rich-tag parsing, and AFC lane assignment.
- Optional direct AFC lane updates when Spoolman lookup is disabled. Missing tag
  fields are ignored and existing Spoolman assignments are protected.
- Automatic, bounded lane scanning after successful AFC preparation.
- Optional left-neighbor N20 clearance after an initial stationary tag hit.
  The motor rewinds at the same duty and duration after the scan. Clearance
  defaults to off. A separate motor test runs forward only.

I2C, SPI, host USB-to-TTL serial adapters, EMU, reader sharing, tag writing,
and ISO 15693 / SLIX2 are outside this project's scope.

## Firmware

Only the RFID-UART-HUB MCU needs the PN532 UART bridge firmware. The BoxTurtle
MMU controller keeps its regular Klipper firmware. The host communicates with
the bridge MCU over CAN or native USB, while the PN532 connects to one of the
bridge's hardware UART ports.

- [PN532 UART bridge firmware](https://github.com/jacksky6/klipper/tree/pn532-uart-bridge)
- [Firmware build and protocol notes](https://github.com/jacksky6/klipper/blob/pn532-uart-bridge/docs/PN532_UART.md)

## Documentation

- [Installation](docs/INSTALLATION.md)
- [Configuration and commands](docs/CONFIGURATION.md)
- [Automatic post-prep scanning](docs/AUTOMATIC_SCANNING.md)
- [Spoolman lookup and auto-create](docs/SPOOLMAN.md)
- [Supported tag formats](docs/TAG_FORMATS.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Development and testing](docs/DEVELOPMENT.md)
- [Source attribution](docs/SOURCE_ATTRIBUTION.md)

## Validation status

The software includes unit tests for the PN532 protocol, MCU bridge transport,
Spoolman matching, UID preservation during rich reads, and supported tag
parsing. It has not yet been validated on a physical BoxTurtle installation as
part of this repository work. Confirm the reader wiring and lane travel limits
before relying on automatic post-prep scanning. Automatic scanning is enabled
by default and can be disabled with `auto_scan: False`.
