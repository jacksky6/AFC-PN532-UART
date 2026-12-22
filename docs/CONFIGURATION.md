# Configuration

This add-on supports AFC BoxTurtle installations with one PN532 HSU/UART
reader per lane. The supplied configuration template shows the standard
four-lane layout, mapping `lane1` through `lane4` to UART channels `0` through
`3`. Remove unused sections or edit lane names and channel assignments to
match the installation. The template adds the PN532 virtual endstop to the
matching AFC lane section. Lane names in `[afc_pn532 <lane>]` and
`[AFC_stepper <lane>]` must match exactly.

## Hardware and firmware boundary

Install the custom firmware only on the RFID-UART-HUB MCU. The BoxTurtle MMU
controller remains on standard Klipper firmware. The bridge is configured as a
normal `[mcu ...]` over CAN or native USB. The shipped config has an active CAN
`[mcu rfid]` section with a UUID placeholder. Replace it with the hub's CAN UUID
and interface. For native USB, replace the CAN options with the hub's
serial-by-id path. Each physical PN532 uses one unique hardware UART channel on
that bridge.

## Reader sections

Put shared reader settings in `[afc_pn532]`. They apply to every lane and can
be overridden in an individual `[afc_pn532 <lane>]` section. Lane sections
normally only need `uart_mcu` and `uart_channel`.

`probe_poll_interval` sets the virtual-endstop polling interval in seconds.
`spoolman_lookup` enables UID lookup and automatic lane assignment when a
unique Spoolman match is found. `spoolman_rfid_key` names the legacy Spoolman
extra field to search for the UID. Native Spoolman tags are also searched.

`rx_gain` accepts `18`, `23`, `33`, `38`, `43`, or `48` dB and defaults to
`38` dB, the PN532 Type-A receiver default. Initialization writes both the
PN532 Type-A analog profile and the live receiver register, so a later scan
does not replace the configured gain with the configured value.

`tag_parsing` defaults to `True`. It enables best-effort reads for supported
NDEF/NTAG and MIFARE Classic tags, including TigerTag, OpenSpool, OpenTag3D,
OpenPrintTag, Bambu, QIDI, and Creality formats. It also accepts a positive
`spool_id` or `spoolman_id` in NDEF JSON. A rich-read or parser failure does not
discard the UID. `pycryptodome` is optional and is needed for the encrypted
Bambu and Creality formats. `cbor2` is optional for OpenPrintTag CBOR payloads.
This add-on does not support PrusaTag/SLIX2.

`scan_distance` defaults to `0`, which keeps motion scanning disabled, and is
limited to 200 mm. `scan_speed` and
`scan_accel` apply only to the optional motion scan. `scan_timeout` is the
PN532 target-detection timeout used by stationary reads and motion scans.

## Virtual endstop mappings

The default four-lane configuration includes an `homing_endstop_pins` entry
for each matching `[AFC_stepper laneN]`. Klipper merges these repeated sections
with AFC's lane definitions. AFC's normal homing continues to use its selected
endstop. The PN532 endstop is selected explicitly by `RFID_HUB_SCAN` or an
explicit AFC homing command.

If a lane already has a custom `homing_endstop_pins` option, combine the
existing endstop names and `afc_pn532:<lane>` in one comma-separated option.
Duplicate option values do not combine automatically.

The add-on polls PN532 presence without blocking a Klipper homing callback.

A motion scan must be bounded and explicitly enabled. Use it only while the
printer is idle, the lane is not loaded to the hub, and the reader is on that
lane's independent filament path. Filament must be present at the lane's LOAD
sensor. The command restores the lane position after the read. The add-on never
changes AFC `load_to_hub` settings.

## Commands

```text
RFID_HUB_INIT [LANE=<lane>]
RFID_HUB_READ LANE=<lane>
RFID_HUB_SCAN LANE=<lane>
RFID_HUB_STATUS
```

The add-on registers only `RFID_HUB_*` commands to keep AFC's command names
available. Update any macros that call the old `AFC_NFC_*` commands. Keep
the existing `[afc_pn532]` sections and `afc_pn532:<lane>` endstop names.

`RFID_HUB_READ` performs a stationary UID read. When Spoolman lookup is
enabled, the UID is resolved through the Moonraker Spoolman proxy in a
background worker. Matching checks Spoolman's native tag list and legacy
extra fields, including Happy Hare's `rfid_tag` field and the configured
`spoolman_rfid_key`. A lane is updated only when exactly one spool contains
the UID. Unknown, duplicate, conflicting, or failed lookups leave the existing
AFC lane assignment unchanged. If no UID match exists, a valid embedded
`spool_id` or `spoolman_id` is accepted only after the referenced Spoolman
record is confirmed to exist.

Initialization queries `GetFirmwareVersion` as part of waking the PN532 and
reports the IC, firmware version, and support byte. That response is cached
for `RFID_HUB_STATUS`, so checking status does not send another version query.

Supported tag metadata is also reported in the command response. Results from
an older read are ignored, and a pending result is discarded if the tag is
removed or the AFC lane's spool assignment changes before it returns.

For automatic use, call `RFID_HUB_READ LANE=<lane>` from an AFC user hook such
as the lane's `post_prep_macro`. This is a stationary read and does not start
additional lane motion. Preserve any existing macro behavior when adding the
command. This add-on does not replace AFC's prep state machine.

## Spoolman behavior

Spoolman lookup is deliberately UID-first. Rich tag parsing is separate from
this path, so a rich-read failure never discards a successfully read UID. An
embedded spool ID is only a fallback when the UID is not already registered,
and a mismatch between a registered UID and an embedded spool ID is rejected.
