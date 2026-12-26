# Automatic scanning after BoxTurtle prep

Insert filament as usual. After AFC completes the lane preparation, the plugin
first tries a stationary UID read. An initial hit can trigger left-neighbor
N20 clearance before the UID is accepted. A miss starts a forward filament
scan when the existing motion safeguards permit it.

## Left-neighbor interference

A neighboring spool can place a second tag inside the target reader's field.
Clearance is opt-in through global `neighbor_clearance: True`. The default
is `False`, so installations without this interference keep normal scanning.
When enabled and the first stationary read finds a UID, the plugin runs the
left neighbor's N20 forward for `neighbor_clear_time`, default 0.6 seconds,
at `neighbor_clear_speed`, default 0.5 PWM duty. A duty of 0.5 means 50% and
does not specify an RPM. Lower duties require AFC `pwm: True`. The pulse
does not use AFC's optional full-power kick-start.

After switching the output off, the plugin allows 0.2 seconds to settle and
the target reader reads again. The duration measures the powered interval.
There is no motor position feedback or active brake, and a spool can coast
after power is removed. A UID from the second read continues through normal
processing.
A miss continues with the normal forward filament scan. If the left N20
ran forward, it rewinds once at the same PWM duty for the same powered time.
The rewind follows a stationary read or the target lane's completed return,
including a full-distance miss. With the defaults, the N20 runs for 0.6 s
in each direction at 50% duty. Matching pulses take up slack, but inertia
and slip can change the final position.

If the stationary reread finds a UID and a Spoolman miss could require
a deep read, the scanner waits up to 5 seconds for the UID lookup. It
finishes any required tag read before rewinding. A timeout is logged and
the late result is discarded so it cannot trigger a read after rewind.
Writes to Spoolman can finish in the background. Moving scans already
read the tag before returning and do not wait for Spoolman.

The neighbor is selected by physical AFC lane index within the same unit.
Each unit's first lane skips clearance. For two four-lane units named lane1-4
and lane5-8, lane1 and lane5 skip it, and lane8 uses lane7. Custom lane names
and unordered configuration are supported. Indices must increase from left to
right. Ambiguous indices or a missing adjacent index cause an error.

The neighbor may have a spool resting on its tray without any filament loaded.
Its PREP/LOAD sensors, Spoolman assignment, and weight are therefore ignored
for both pulses. Its motor must be idle and support both directions.
The target lane must have PREP/LOAD, and the physical Hub and toolhead path
must be empty. Printing, pauses, toolchanges, and active prep work prevent the
pulses. The plugin checks both outputs before releasing slack and checks
the target sensors, shared path and motor again before rewinding. An unsafe
path, failed move or shutdown stops the sequence. Check for slack after an
interrupted scan. The plugin never queues a delayed rewind for a later scan.

This is a physical attempt to move an interfering tag out of range. The plugin
does not infer tag ownership, compare UID aliases, or prove that a particular
spool moved. A second UID matching the first is accepted too. Verify motor
direction and actual spool rotation with the final reader placement. A stalled
motor or a tag that remains in range can still cause a wrong-spool read.

All three neighbor settings are global and cannot be overridden by a reader
section. Set `neighbor_clearance: False` to disable clearance. A zero time
also disables it. `RFID_HUB_READ` without `SCAN=1` remains motion-free. Use
`RFID_HUB_MOTOR_TEST LANE=lane1 DURATION=0.6 SPEED=0.5` to test the named motor
independently before relying on this behavior. The forward-only test remains available
when automatic neighbor clearance is disabled.

## Hub and scan direction

The scan always moves **forward from the lane's current AFC position**. It may
cross the shared Hub switch, matching Happy Hare's NFC scan behavior. Motion is
allowed only when the physical Hub reports empty. A virtual Hub cannot prove
that condition, so it permits a stationary read but disables motion scanning.

The supplied four-lane config includes an optional `load_to_hub: False`
override for each AFC lane. It skips AFC's calibrated `dist_hub` pre-feed, so
the stationary PN532 check and any forward scan begin at the LOAD position.
After a scan hit or miss, the plugin returns to that starting position. This
changes the normal BoxTurtle prep staging behavior for these lanes. The
override is not required for the plugin to work. Remove it to keep AFC's
existing `load_to_hub` behavior. If a lane already defines `load_to_hub`, edit
that existing option instead of adding a duplicate.

The scanner still uses the physical Hub switch (`hub.state`) as an occupancy
guard. A virtual Hub cannot prove that the shared path is clear, so it permits
a stationary read but disables motion scanning.

## Motion and return

`scan_distance` is the maximum forward movement and defaults to 700 mm. It has
no fixed upper limit. Set it to the measured safe travel for the lane. A larger
value allows the filament to move farther along its path, so confirm the full
travel cannot enter an unsafe shared or toolhead path. Set
`scan_distance: 0` to disable filament scanning. Neighbor motor clearance is
controlled separately by `neighbor_clearance`. The PN532 virtual endstop
stops the forward move when it detects a tag. Both a hit and a normal full
travel miss return by AFC's reported distance, so the lane is restored to its
starting position. Return movement uses AFC's rewind assist.

At the default 50 mm/s, a full 700 mm search and return takes about 28 seconds
plus acceleration and read time. A shorter window can miss a tag farther along
the filament path. The setting is a maximum travel budget, not a guarantee
that every spool circumference will be covered.

Calibrate the lane's parking position, Hub switch location, feed direction,
rewind assist, and mechanical clearance before enabling the default scan. The
plugin cannot measure slip, slack, or the merge position. It does not use
`dist_hub` as a scan limit.

## Timing and safeguards

- At Klipper ready, the plugin chains each enabled BoxTurtle lane's existing
  `post_prep_macro` in memory. The original macro runs first with its usual
  `LANE` argument. The supplied config includes an optional per-lane
  `load_to_hub: False` override for the scan starting position. The automatic
  scanner also works with AFC's existing setting.
- A real prep event schedules a scan after AFC releases the lane. The plugin
  waits up to 15 seconds for prep, including TD-1, and other motion to finish.
  It drops stale requests and skips prints, pauses, direct-hub lanes, virtual
  hubs, occupied hubs, and lanes with an existing tool load.
- Movement requires PREP and LOAD, an idle drive, a registered reader endstop,
  an empty physical Hub, and no lane loaded into the toolhead or undergoing
  another PREP cycle.
- During the move, the PN532 acts as a software endstop. A hit stops the
  search, then the reader checks the tag again before the lane returns. A
  different UID cancels the result. Rich tag parsing happens at the trigger
  position so a later return cannot move the tag out of reading range. The
  scan result is handed to AFC before the return move. With Spoolman lookup
  disabled, parsed metadata is applied immediately. With lookup enabled, the
  UID request starts before the return move, but Spoolman requests remain
  asynchronous and the lane assignment may finish after the lane has returned.
- If rich tag data cannot be read after the probe has reported a UID, the UID
  is still sent to Spoolman lookup. A matching existing spool can therefore be
  assigned without a successful rich-tag read. Failed rich reads cannot supply
  metadata for creating a new spool.
- AFC has no separate unknown-filament style. Fluidd's reel component treats
  an empty SVG fill as black, so before an automatic scan the adapter uses the
  valid fully transparent color `#00000000` for a lane with no spool assignment
  or real color. The line still shows a reel while its filament fill remains
  invisible. Spoolman or a parsed tag replaces this live display value when a
  real color is available.
- If motion fails, a sensor clears, or return fails, check the filament
  position before continuing. The plugin cannot infer a safe return from an
  unknown position.

For a stationary test, use `RFID_HUB_READ LANE=lane1`. To explicitly run the
bounded motion scan after the stationary read, use
`RFID_HUB_READ LANE=lane1 SCAN=1`. This manual mode bypasses only the automatic
`prep_active` callback requirement. Hub occupancy, lane state, endstop, motion,
and return checks remain enabled. The motion scan is queued until the current
G-code command releases Klipper's G-code mutex, then waits for AFC prep work to
finish. See [configuration](CONFIGURATION.md) for lane mappings.
