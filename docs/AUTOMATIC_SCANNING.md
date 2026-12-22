# Automatic scanning after BoxTurtle prep

Insert filament as usual. After AFC loads the lane, the plugin first tries to
read the tag with the spool still. A detected UID ends the search, even if the
tag has no usable metadata. Only a miss can start a move.

## Where the filament moves

AFC normally advances by `dist_hub` **before** calling the post-prep macro.
This is the lane's parking position just short of the shared path. Multiple
lanes can be parked here at once.

| AFC setting and confirmed state | Search direction | Return |
| --- | --- | --- |
| `load_to_hub: True`, parked | Back toward LOAD with rewind assist | Forward to the parking position |
| `load_to_hub: False`, at LOAD | Forward toward the parking position | Back toward LOAD with rewind assist |
| Setting and state disagree | Stationary only | No move |

The travel limit is the smaller of `scan_distance` (default 200 mm) and
`dist_hub - 10 mm`. For example, an 80 mm lane can search up to 70 mm.
At the default 5 mm/s, a full search and return on that lane takes about
28 seconds plus acceleration and read time. A short search can miss a tag
on the far side of a spool. There is no full-revolution guarantee.

**Calibrate each lane's AFC parking distance and check rewind operation first.**
The 10 mm margin assumes a correctly parked lane. The plugin cannot measure
slip, slack or the actual location of the merge. Existing post-prep macros
must leave the lane at its AFC position. Set `scan_distance: 0` for stationary
reads only or `auto_scan: False` to leave the AFC hook untouched. Both settings
can be overridden per reader.

## Timing and safeguards

- At Klipper ready, the plugin chains each enabled BoxTurtle lane's existing
  `post_prep_macro` in memory. The original macro runs first with its usual
  `LANE` argument. No AFC files or `load_to_hub` settings are changed.
- A real prep event schedules a scan after AFC releases the lane. The plugin
  waits up to 15 seconds for prep, including TD-1, and other motion to finish.
  It drops stale requests and skips prints, pauses and direct-hub lanes.
  A restart alone does not start a search.
- Movement requires PREP and LOAD, an idle drive, a registered reader endstop,
  an unoccupied physical hub and no tool-loaded lane. A virtual hub or missing
  endstop permits only the stationary check.
- During the move, the PN532 acts as a software endstop. A hit stops the
  search, then the reader checks the tag again. A different UID cancels the
  result. Both a hit and a normal miss cause a return using AFC's reported
  travel. This is open-loop positioning, not a second physical homing cycle.
- If motion fails or a sensor clears, check the filament position before
  continuing. The plugin cannot infer a safe return from an unknown position.

For a stationary test, use `RFID_HUB_READ LANE=lane1`. There is no manual
motion command. See [configuration](CONFIGURATION.md) for lane mappings.
