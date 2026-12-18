# Configuration

The configuration interface is being implemented against AFC's current lane
and homing APIs. This file and `config/afc_pn532.cfg` are kept in sync with the
shipped code.

## Hardware and firmware boundary

The custom firmware belongs on the RFID-UART-HUB MCU, which bridges its local
hardware UART to Klipper over CAN or native USB. The BoxTurtle MMU controller
continues to use ordinary Klipper firmware. Configure the bridge as a regular
`[mcu ...]` in the printer configuration.

## Reader mapping

Create one `[afc_pn532 <lane>]` section for every BoxTurtle lane with a reader.
The lane name must match the corresponding `[AFC_stepper <lane>]` name. Each
section claims one unique `(uart_mcu, uart_channel)` pair. A reader is never
shared by multiple lanes.

The supported gain values are `18`, `23`, `33`, `38`, `43`, and `48` dB. The
initial default is `23` dB, based on the tested RFID-UART-HUB setup. Gain is
written to both the PN532 Type A profile and the live receiver register.

## Motion scan

A motion scan is disabled unless `scan_distance` is greater than zero. When
enabled, the add-on uses the named lane's AFC stepper and a reader-backed
virtual endstop to stop within a bounded forward move. It then reads the tag
while stationary and returns the same measured distance to restore the starting
position.

Only enable motion scanning when the reader lies on the independent filament
path between that lane's LOAD datum and the shared entrance. The lane must be
at LOAD, not loaded to the hub or toolhead, and AFC and the printer must be idle.
Automatic prep scanning additionally requires AFC's `load_to_hub: False` for
that lane. The add-on must never infer or change this setting automatically.

## Spoolman behavior

The add-on resolves a tag UID against Spoolman and assigns a lane only when one
exact spool match is found. Missing, ambiguous, already-assigned, offline, or
stale results leave AFC's current lane assignment unchanged. Rich tag parsing
is informational. UID lookup remains available when a rich read is unsupported
or fails.
