# Troubleshooting

## Klipper does not start

Confirm that the RFID-UART-HUB is the only MCU using the custom PN532 bridge
firmware. The BoxTurtle AFC MCU remains on standard Klipper. Check the active
`[mcu rfid]` UUID or serial-by-id path and verify that every
`uart_channel` is unique.

The add-on registers `afc_pn532:<lane>` as a virtual endstop. If another
`[AFC_stepper <lane>]` section already has `homing_endstop_pins`, combine the
values in one comma-separated option. A plain file or a missing reader section
is not overwritten by the installer.

## Reader status and static test

With the default `debug: 1`, a successful startup shows only the reader-ready
summary in the web console. Set top-level `debug: 2` to also show firmware,
gain, and normal Spoolman configuration status during startup. Initialization
failures and automatic Spoolman fallback are always shown. All startup details
are recorded in `afc_pn532.log` regardless of `debug`.

```text
RFID_HUB_INIT LANE=lane1
RFID_HUB_STATUS
RFID_HUB_READ LANE=lane1
RFID_HUB_READ LANE=lane1 SCAN=1
```

`RFID_HUB_READ` never moves filament unless `SCAN=1` is supplied. With
`debug: 1`, the console shows the high-level UID, Spoolman lookup, and deep
tag-read phases. Use `afc_pn532.log` at
`debug: 3` or `4` for bridge frames, PN532 acknowledgements, and target details.
`SCAN=1` reports that the scan is queued, then starts it after the command's
G-code lock is released. If AFC prep activity continues, it waits up to 15
seconds and reports a timeout instead of starting while the lane is busy.
Check the
configured `rx_gain` against the supported values `18, 23, 33, 38, 43, 48`.
The default is 38 dB, the PN532 Type-A default. Gain has a large effect on
coupling distance, so test it with the tag and antenna in their final position.

## Testing an N20 spool motor

With the printer idle, test the named spool motor independently of NFC and
filament movement. Keep hands clear of the rollers.

```gcode
RFID_HUB_MOTOR_TEST LANE=lane1 DURATION=0.6 SPEED=0.5
RFID_HUB_MOTOR_TEST LANE=lane1 DURATION=0.6 SPEED=0.6
```

The forward output runs at the requested PWM duty and pays out slack. The
test works even when automatic neighbor clearance is disabled. It does not
use a full-power kick-start or rewind. Unlike AFC's weight-gated
`TEST_ESPOOLER_ASSIST`, it also runs
when the spool weighs 1000 g or has no filament loaded. It requires the lane's
forward N20 output and an inactive motor, but no PN532 reader on that lane.
Check the configured direction before using this for neighbor interference.
The duration controls the powered interval. The command also has a short
scheduling lead and a 0.2-second settling wait. It cannot measure physical
spool motion or prevent coasting after output-off. If it appears too fast,
lower `SPEED` and check for slipping or a stalled motor. Fractional duty
requires AFC `pwm: True`. `SPEED` and `DURATION` do not change saved settings.

## Automatic scan does not start

Automatic scanning is attached only to BoxTurtle lanes and only after a real
AFC prep event. A restart alone does not scan an already loaded lane. The
plugin skips motion when the printer is printing, paused, moving, using a
direct hub, using a virtual hub, when a tool-loaded lane exists, or when the
physical hub is occupied.

The lane must have a matching `afc_pn532:<lane>` endstop in its
`homing_endstop_pins`. The search moves forward by at most `scan_distance`,
which defaults to 700 mm and has no fixed upper limit. The supplied config
optionally sets `load_to_hub: False` so the scan starts at the LOAD position
without AFC's `dist_hub` pre-feed. This setting is not required for scanning.
Without the override, scanning starts from AFC's normal post-prep position.
The scan does not use `dist_hub` as a limit. Set `scan_distance: 0` to disable
filament scanning, and `neighbor_clearance: False` to disable left-neighbor motor
clearance. A normal no-tag result returns the measured travel to
the starting position.
The default moving scan uses AFC's short homing values, `50 mm/s` and
`300 mm/s²`. Override `scan_speed` and `scan_accel` only when the lane and
reader mechanics require it.
An error during homing or return leaves the lane state uncertain and requires a
physical position check before another load.

## A neighboring spool is read

Enable `neighbor_clearance: True` only when this interference is present.
Check AFC's physical lane indices and forward N20 direction. The first lane of
each unit skips neighbor clearance. Other lanes pulse their left neighbor
only when the initial stationary read already finds a UID. No neighbor spool
assignment or loaded filament is required.

Look for `N20 forward pulse complete` followed by `N20 reverse pulse complete`
for the same left lane in `afc_pn532.log`. Both directions must be configured
in AFC. A scan interrupted by a motion or sensor fault may leave slack. Check
the spool before starting another scan. The standalone motor test always
leaves the spool unwound.

Test the left motor directly with `RFID_HUB_MOTOR_TEST` and adjust the global
`neighbor_clear_time` and `neighbor_clear_speed` for the rotation needed to
move the tag out of range. Watch for a roller slipping or a spool stalling. This is one timed
clearance attempt and does not prove UID ownership. The normal stationary read
test does not perform clearance. Use `RFID_HUB_READ LANE=lane2 SCAN=1` to test
the complete guarded scan path.

## Spoolman does not assign a lane

Check that Moonraker has a working `[spoolman]` server and that the UID is
linked to exactly one spool. Duplicate native tags or legacy extra fields are
intentionally rejected. With lookup enabled, the log distinguishes a UID
lookup miss from a rich tag parse failure. Auto-create requires
`spoolman_auto_create: True` and a parsed material field. It never runs when
`spoolman_lookup: False`.

## Direct mode does not update AFC

With `spoolman_lookup: False`, check `afc_pn532.log` for `AFC metadata apply` and
`AFC command` entries. The tag must contain a supported field. Missing fields
are intentionally ignored. A lane with an existing `spool_id` is also left
unchanged so a Spoolman assignment is not overwritten. If an individual AFC
command fails, the log includes the command and exception while other fields
continue to be attempted. Confirm that the installed AFC version provides
`SET_COLOR`, `SET_MATERIAL`, `SET_WEIGHT`, `SET_FILAMENT_INFO`, and
`AFC_SET_SPOOL_TEMP`.

## Installation and updates

The installer updates only its own checkout, symlinks the Klipper extension,
and creates `afc_pn532.cfg` when missing. It does not restart Klipper. Existing
configuration is preserved unless you explicitly approve a versioned merge.
After changing the configuration, restart Klipper manually while the printer
is idle.
