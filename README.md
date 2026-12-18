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
- Spoolman UID lookup and AFC lane assignment.
- Optional, bounded filament motion scanning through an AFC virtual endstop.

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
- [Development and testing](docs/DEVELOPMENT.md)
- [Source attribution](docs/SOURCE_ATTRIBUTION.md)

## Status

The initial implementation is under development. Hardware operation and AFC
motion scanning must be documented as validated only after testing on a
BoxTurtle installation with the RFID-UART-HUB.
