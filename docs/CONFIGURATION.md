# Configuration

This add-on supports AFC BoxTurtle installations with one PN532 HSU/UART
reader per lane. It does not configure AFC lanes for you. The lane names in
`[afc_pn532 <lane>]` and `[AFC_stepper <lane>]` must match exactly.

## Hardware and firmware boundary

Install the custom firmware only on the RFID-UART-HUB MCU. The BoxTurtle MMU
controller remains on standard Klipper firmware. The bridge is configured as a
normal `[mcu ...]` over CAN or native USB. Each physical PN532 uses one unique
hardware UART channel on that bridge.

## Reader sections

Use one section for each lane. `rx_gain` accepts `18`, `23`, `33`, `38`, `43`,
or `48` dB and defaults to `23` dB. Initialization writes both the PN532
Type-A analog profile and the live receiver register, so a later scan does not
replace the configured gain with the PN532 power-on default.

`scan_distance` defaults to `0`, which keeps motion scanning disabled.
`scan_timeout`, `scan_speed`, and `scan_accel` only affect the optional scan
command.

## Optional virtual endstop

Add `afc_pn532:<lane>` to the corresponding `homing_endstop_pins` list to
make that reader available as a software homing endstop. The add-on polls
PN532 presence without blocking a Klipper homing callback. The endstop is only
used by `AFC_PN532_SCAN` or by an explicit AFC homing command.

A motion scan must be bounded and explicitly enabled. Use it only while the
printer is idle, the lane is not loaded to the hub, and the reader is on that
lane's independent filament path. The command restores the lane position after
the read. The add-on never changes AFC `load_to_hub` settings.

## Commands

```text
AFC_PN532_INIT [LANE=<lane>]
AFC_PN532_READ LANE=<lane>
AFC_PN532_SCAN LANE=<lane>
AFC_PN532_STATUS
```

`AFC_PN532_READ` performs a stationary UID read. When Spoolman lookup is
enabled, the UID is resolved through the Moonraker Spoolman proxy in a
background worker. A lane is updated only when exactly one spool contains the
UID in the configured `spoolman_rfid_key` field. Unknown, duplicate, stale, or
failed lookups leave the existing AFC lane assignment unchanged.

For automatic use, call `AFC_PN532_READ LANE=<lane>` from an AFC user hook such
as the lane's `post_prep_macro` after confirming that the hook's motion and
locking behavior is suitable for the installation. This add-on does not replace
AFC's own prep state machine.

## Spoolman behavior

Spoolman lookup is deliberately UID-first. Rich tag parsing is separate from
this path, so a rich-read failure never discards a successfully read UID.
