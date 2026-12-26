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

Put shared reader settings such as `rx_gain`, `tag_parsing`, `scan_distance`,
`scan_speed`, `scan_accel`, and `debug` in `[afc_pn532]`. These settings can be
overridden in an individual `[afc_pn532 <lane>]` section. Lane sections normally
only need `uart_mcu` and `uart_channel`. `neighbor_clearance`,
`neighbor_clear_time`, and `neighbor_clear_speed` are global settings with no
per-lane overrides.

The PN532 virtual endstop uses a fixed 20 ms non-blocking poll interval, matching
Happy Hare's PN532 homing path. It is kept internal because this add-on supports
one reader implementation and does not need a user tuning option.
`spoolman_lookup` enables UID-first lookup and automatic lane assignment when
a unique Spoolman match is found. With it enabled, a unique UID match skips
rich tag parsing. A miss falls back to the parser. Set `spoolman_lookup: False`
to parse the tag directly without contacting Spoolman. In this mode, parsed
fields are applied to the AFC lane through AFC's public `SET_*` commands. An
existing Spoolman assignment is left unchanged. `spoolman_rfid_key`
names the legacy Spoolman extra field to search for the UID. Native Spoolman
tags are also searched. `spoolman_auto_create` is off by default and must be
enabled separately before an unmatched parsed tag can create a Spoolman
vendor, filament, spool, and native UID link.

When `spoolman_lookup: True`, startup checks Moonraker's `server/config` for a
usable `[spoolman]` section. If none is configured, lookup is automatically
disabled and the startup message explains that parsed fields will be applied
directly to AFC. The check runs outside Klipper's reactor thread. If Moonraker
is still starting, the add-on retries briefly. AFC's own Moonraker connection
event can also confirm the final state.

When direct AFC updates are enabled, the add-on maps available tag fields as
follows. `color_hex` and `second_color_hex` use `SET_COLOR`, `material`,
`density`, `diameter_mm`, and `spool_weight_g` use `SET_MATERIAL`, `weight_g`
uses `SET_WEIGHT`, `brand` and `material_detail` use `SET_FILAMENT_INFO`, and
[nozzle and bed temperatures](SPOOLMAN.md#temperature-selection) use
`AFC_SET_SPOOL_TEMP`. Missing or invalid
fields are omitted, so the add-on does not replace them with parser or AFC
defaults. The parser's internal `filament_id` is not sent as AFC's
`FILAMENT_ID` because those identifiers have different meanings.

`rx_gain` accepts `18`, `23`, `33`, `38`, `43`, or `48` dB and defaults to
`38` dB, the PN532 Type-A receiver default. Initialization writes both the
PN532 Type-A analog profile and the live receiver register, so a later scan
keeps the configured gain.

`tag_parsing` defaults to `True`. It enables best-effort reads for supported
NDEF/NTAG and MIFARE Classic tags, including TigerTag, OpenSpool, OpenTag3D,
OpenPrintTag, Bambu, QIDI, and Creality formats. It also accepts a positive
`spool_id` or `spoolman_id` in NDEF JSON. A rich-read or parser failure does not
discard the UID. See [optional dependencies](TAG_FORMATS.md#optional-dependencies)
for the built-in CBOR decoder and the formats that need an extra library.
This add-on does not support PrusaTag/SLIX2.

`auto_scan` defaults to `True`. After AFC successfully prepares a lane, the
add-on performs a stationary read, optional left-neighbor clearance, and then
a bounded lane scan if needed.
`scan_distance` defaults to 700 mm and sets the maximum forward lane travel
during that scan. It has no fixed upper limit. Choose a distance verified safe
for the full lane path, since a larger value can move filament farther into
shared or toolhead paths. Zero disables filament scanning. To also disable
left-neighbor N20 movement, leave `neighbor_clearance: False`.
Use `auto_scan: False` to disable the hook. `scan_speed` and `scan_accel` control
the automatic scan and default to AFC's short homing values, 50 mm/s and
300 mm/s². PN532 target detection uses an internal 0.5-second timeout. It is
fixed for this reader implementation and is not exposed as a configuration
option. If an existing `afc_pn532.cfg` contains `scan_timeout`, remove that
line manually before restarting Klipper.

Three settings in `[afc_pn532]` control left-neighbor interference clearance.

```ini
neighbor_clearance: False
neighbor_clear_time: 0.6
neighbor_clear_speed: 0.5
```

`neighbor_clearance` is the explicit enable switch and defaults to `False`.
Enable it when neighboring tags interfere. Installations with no such
interference can keep the normal scan behavior without a neighboring motor
pulse. `neighbor_clear_time` is the powered interval per direction in seconds and defaults
to 0.6. Positive values must be finite and at least 0.1 seconds. Zero also
disables clearance. `neighbor_clear_speed` is a finite PWM duty above 0
through 1, defaulting to 0.5 for 50% duty. This is an electrical duty setting,
and actual RPM depends on motor and load. Values below 1 require AFC
`pwm: True` for both motor directions. The plugin keeps AFC's configured PWM cycle
time and skips its optional full-power kick-start for these pulses.

When enabled, if an automatic scan or `RFID_HUB_READ ... SCAN=1` finds a UID
on its first stationary read, the plugin runs the same unit's left neighboring
N20 forward at the configured duty and time, then checks the target reader
again. That new UID is used, or a normal forward filament scan starts on a
miss. Once the target read and any return movement finish, the same motor
rewinds once with the same settings, even if the scan found no tag.
The first lane in each unit skips clearance. A normal stationary
`RFID_HUB_READ` never runs the motor.

Physical order comes from the numeric index in AFC's lane `unit` setting,
such as `Turtle_1:1`. Configure increasing indices from left to right. Lane
names, tool mappings, and configuration order do not determine the neighbor.
Duplicate or missing adjacent indices abort clearance with a diagnostic.
The left lane does not need a PN532 reader, filament at PREP/LOAD, a Spoolman
assignment, or a low spool weight. The target lane must have PREP/LOAD and an
empty physical Hub and toolhead path. A missing or unsuitable reverse output
prevents the initial pulse. See [automatic scanning](AUTOMATIC_SCANNING.md) for the
physical limitations of this check.

`debug` accepts cumulative levels from 0 through 4. Level 0 suppresses optional
debug details while warnings and errors remain logged. Level 1 records basic
scan and tag-read summaries in `afc_pn532.log` and mirrors selected summaries to
the Fluidd or Mainsail console. Level 2 includes level 1 and adds AFC scan
decisions and movement details in `afc_pn532.log`. Level 3 includes levels 1 and 2
and adds PN532 probe and protocol diagnostics. Level 4 includes levels 1 through
3 and adds detailed PN532 transactions and low-level UART frame diagnostics.
Only selected level-1 summaries are mirrored to the web console. Normal command
responses may still appear there at any level.

The adapter writes its own asynchronous log beside Klipper's configured log
file. The file is named `afc_pn532.log`, rolls over at 10 MB, and keeps one
backup as `afc_pn532.log.1`. Adapter and PN532 driver records do not propagate
into `klippy.log`. G-code responses sent to the web console remain separate.

Reader startup initialization results are buffered while the MCU connection is
being established, then reported shortly after Klippy reaches ready so
Moonraker can forward them to the Fluidd/Mainsail console. At `debug: 0` or `1`,
a successful startup shows only the reader-ready summary. At levels `2` through
`4`, the console also shows each reader's firmware and gain, plus normal
Spoolman configuration status. Per-lane `debug` overrides apply to that reader's
initialization details. Spoolman status uses the top-level `debug` setting.
Reader initialization failures and automatic Spoolman fallback remain visible
at every level. All startup messages are written to `afc_pn532.log`, including
details hidden from the console. Manual `RFID_HUB_INIT` and `RFID_HUB_STATUS`
responses remain available at every level.

## Virtual endstop mappings

The default four-lane configuration includes an `homing_endstop_pins` entry
and an optional `load_to_hub: False` override for each matching
`[AFC_stepper laneN]`. Klipper merges these repeated sections with AFC's lane
definitions. The override skips AFC's `dist_hub` pre-feed so the PN532 scan
starts at the LOAD position. This changes normal BoxTurtle prep staging for
those lanes, but is not required for the plugin to work. Remove the override
to keep AFC's existing `load_to_hub` behavior. If the lane already defines
`load_to_hub`, edit that existing option instead of adding a duplicate. AFC's
normal homing continues to use its selected endstop. The PN532 endstop is
selected internally by the automatic post-prep scan.

If a lane already has a custom `homing_endstop_pins` option, combine the
existing endstop names and `afc_pn532:<lane>` in one comma-separated option.
Duplicate option values do not combine automatically.

The [automatic scan](AUTOMATIC_SCANNING.md) stays within the individual
lane's configured travel. The supplied lane config offers
`load_to_hub: False` as an optional way to begin scanning from the LOAD
position.

## Commands

```text
RFID_HUB_INIT [LANE=<lane>]
RFID_HUB_READ LANE=<lane>
RFID_HUB_READ LANE=<lane> SCAN=1
RFID_HUB_STATUS
RFID_HUB_MOTOR_TEST LANE=<lane> [DURATION=<seconds>] [SPEED=<duty>]
```

The add-on registers only `RFID_HUB_*` commands to keep AFC's command names
available. Keep the existing `[afc_pn532]` sections and `afc_pn532:<lane>` endstop names.

`RFID_HUB_MOTOR_TEST` runs the named lane's N20 forward/unspooling output
for the requested duration and PWM duty. Defaults come from
`neighbor_clear_time` and `neighbor_clear_speed`, normally 0.6 seconds and
0.5 duty. A zero configured time uses the 0.6-second default for the test.
The test works even when `neighbor_clearance: False`. Explicit `DURATION`
and `SPEED` values apply only to that command and do not change configuration.
The command drives the named lane's motor directly.
It does not move the filament stepper or require a reader, spool assignment,
low spool weight, or triggered PREP/LOAD sensors. Run it only with safe spool
clearance. Durations must be finite and at least 0.1 seconds. It refuses a
printing, paused, moving, or prepping printer, an active toolchange, a
tool-loaded or synchronized target lane, and busy N20 outputs.

The plugin uses AFC's existing motor interfaces without modifying AFC. Start
and stop are queued on the MCU before the plugin yields. The time is the
powered interval, and there is no feedback measuring physical spool rotation
or final rest. A 0.2-second settling wait follows the scheduled output-off
time. Motor and spool inertia can cause additional coasting. The standalone
motor test runs forward only and applies no active brake. A
failure while scheduling requests Klipper shutdown to avoid leaving a
partially scheduled motor output running. N20 outputs must use zero as their
shutdown value.

`RFID_HUB_READ` performs a stationary UID read by default. When Spoolman lookup is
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

With `spoolman_lookup: False`, `RFID_HUB_READ` and automatic post-prep scans
apply parsed metadata immediately through AFC's public lane commands. The
commands are logged individually. A command failure is logged and does not
discard the UID or stop the rest of the available metadata from being applied.

`RFID_HUB_READ LANE=<lane>` is the manual stationary read test. Add `SCAN=1`
to run the same scan used by the automatic post-prep path, including neighbor
clearance after an initial UID hit and bounded filament motion on a miss.
This explicit command does not require AFC's
`prep_active` callback, but it still requires an idle printer, a triggered
lane prep/load state, an untriggered physical Hub switch, a registered PN532
endstop, and a safe return path. It does not bypass any of those checks.
The moving scan is queued until the current G-code command releases Klipper's
G-code mutex. It waits up to 15 seconds for Klipper and AFC prep activity to
become idle, then cancels if printing or paused activity starts.
Automatic reads are attached to AFC's successful post-prep hook. The add-on
chains the lane's existing `post_prep_macro` before its scan and does not
require users to edit that macro. Set `auto_scan: False` to leave AFC's hook
and lane position alone. `SCAN=1` is intended for remote testing and can move
filament by up to the configured `scan_distance`.

## Spoolman behavior

Spoolman lookup is deliberately UID-first. Rich tag parsing is separate from
this path, so a rich-read failure never discards a successfully read UID. An
embedded spool ID is only a fallback when the UID is not already registered,
and a mismatch between a registered UID and an embedded spool ID is rejected.
See [Spoolman lookup and auto-create](SPOOLMAN.md) for the request order,
legacy field compatibility, and persistent creation safeguards.
