# Development

## Reference implementation

The sole Happy Hare code baseline for the MCU-UART PN532 implementation is
[`feat/pn532-mcu-uart-pr`](https://github.com/jacksky6/Happy-Hare/tree/feat/pn532-mcu-uart-pr).
The baseline commit recorded during initial extraction is
`978bd76608516575ed7a9a00db11e5f8291288cc`. Do not compare this work against
older UART branches or unrelated upstream branches.

## Boundaries

- Keep PN532 protocol and MCU transport independent from AFC lane state.
- Keep lane selection, motion, and Spoolman assignment in the AFC adapter.
- Apply a completed background Spoolman lookup with AFC's
  `set_spoolID(..., gcmd="callback")` API.
- Keep network requests off the Klipper reactor thread.
- Keep automatic post-prep lane scans bounded and guard shared-hub occupancy.
- Resolve a scan's left neighbor from AFC unit membership and physical lane
  indices. Keep the enable switch, N20 duration, and PWM duty global, and
  preserve motion-free static reads. Neighbor clearance is disabled by default.
- Check both N20 directions before a paired clearance. Queue each pulse's
  stop before yielding and recheck output ownership before reversing. Keep
  the independent motor test forward-only. Never condition neighbor clearance
  on spool weight or inserted filament.
- Chain the configured AFC post-prep macro before the PN532 scan.
- Preserve a successfully read UID when rich tag capture or parsing fails.
- Match native Spoolman tags and legacy UID fields without assigning ambiguous
  or conflicting results.
- Discard delayed Spoolman replies after a newer read or manual lane change.
- Keep UID lookup, rich parsing, and optional record creation as separate stages.
- Keep all Spoolman HTTP work in AFC's background writer queue.
- Do not add EMU, I2C, SPI, USB-serial, or tag-writing support.

## Tests

Run the local unit tests with:

```sh
python3 -m pytest -q
```

Installer tests run on Linux and use temporary directories and local Git
remotes. To run just those tests without pytest, use
`python3 -m unittest discover -s tests -p test_install.py`.

The tests cover MCU command confirmation, RX ordering, buffer isolation,
fragmentation, timeouts, queue limits, shutdown, recovery, exact Spoolman UID
matching, and rich tag parser behavior.
The tests use fake Klipper/AFC objects and do not establish hardware timing,
tag read range, physical return accuracy, Spoolman server behavior, or CAN/USB
load. Those properties must be reported separately from unit-test results.

## Reader configuration

The installer copies the shipped reader configuration only when the target
file is missing. Existing user files are preserved. There are currently no
historical configuration snapshots in this repository, so an older config is
not migrated automatically. If a migration is added later, include a baseline
and tests that cover user values, omissions, custom sections, and lane count.

## Documentation layout

Keep user-facing details in separate documents so configuration changes remain
reviewable. `CONFIGURATION.md` describes keys and commands, `AUTOMATIC_SCANNING.md`
describes lane motion, `SPOOLMAN.md` describes UID lookup and optional record
creation, `TAG_FORMATS.md` describes parser coverage, and `TROUBLESHOOTING.md`
describes diagnosis. Update the matching document in the same commit as a
behavior change.

## Commit practice

Keep commits focused on one implementation layer. Preserve upstream source
notices when adapting Happy Hare NFC code and update `docs/SOURCE_ATTRIBUTION.md`
whenever the extracted source set changes.
