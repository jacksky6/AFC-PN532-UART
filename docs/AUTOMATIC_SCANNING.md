# Automatic scanning after BoxTurtle prep

Insert filament as usual. After AFC completes the lane preparation, the plugin
first tries a stationary UID read. A detected UID ends the search. Only a miss
can start a forward motion scan.

## Hub and scan direction

The scan always moves **forward from the lane's current AFC position**. It may
cross the shared Hub switch, matching Happy Hare's NFC scan behavior. Motion is
allowed only when the physical Hub reports empty. A virtual Hub cannot prove
that condition, so it permits a stationary read but disables motion scanning.

`load_to_hub: True` does not disable this scan. In BoxTurtle, AFC calibrates
`dist_hub` from the lane drive to the Hub sensor and parks the filament short
of that sensor by `hub_clear_move_dis`. Its `loaded_to_hub` flag describes this
staged parking position. It does not prove that the shared Hub path is
occupied. The plugin therefore uses the physical Hub switch (`hub.state`) as
the occupancy guard. No `load_to_hub` override is required.

`load_to_hub: False` remains an AFC behavior choice. It leaves the filament at
the load-sensor position and changes the normal BoxTurtle staging workflow.
Use it only when that altered AFC behavior is wanted for a separate reason.

## Motion and return

`scan_distance` is the maximum forward movement. It defaults to 400 mm and is
capped at 400 mm. Set it to a smaller measured value for a shorter path. Set
`scan_distance: 0` for the stationary check only. The PN532 virtual endstop
stops the forward move when it detects a tag. Both a hit and a normal full
travel miss return by AFC's reported distance, so the lane is restored to its
starting position. Return movement uses AFC's rewind assist.

At the default 5 mm/s, a full 400 mm search and return takes about 160 seconds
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
  `LANE` argument. No AFC files or `load_to_hub` settings are changed.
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
  position so a later return cannot move the tag out of reading range.
- If motion fails, a sensor clears, or return fails, check the filament
  position before continuing. The plugin cannot infer a safe return from an
  unknown position.

For a stationary test, use `RFID_HUB_READ LANE=lane1`. There is no manual
motion command. See [configuration](CONFIGURATION.md) for lane mappings.
