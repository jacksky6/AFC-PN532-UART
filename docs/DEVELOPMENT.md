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
- Keep network requests off the Klipper reactor thread.
- Keep all scan moves bounded and opt-in.
- Preserve a successfully read UID when rich tag capture or parsing fails.
- Match native Spoolman tags and legacy UID fields without assigning ambiguous
  or conflicting results.
- Discard delayed Spoolman replies after a newer read or manual lane change.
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
tag read range, physical return accuracy, or CAN/USB load. Those properties
must be reported separately from unit-test results.

## Reader configuration migrations

When changing the shipped reader configuration, increment its
`config-version` comment. Before editing the template, save the previous
version unchanged as `config/history/<old-version>.cfg`. The installer uses
that snapshot to distinguish user edits and omissions from template defaults.
Keep the merge rules covered by `tests/test_config_merge.py`, especially
preservation of user values, removed options, custom sections, and lane count.

## Commit practice

Keep commits focused on one implementation layer. Preserve upstream source
notices when adapting Happy Hare NFC code and update `docs/SOURCE_ATTRIBUTION.md`
whenever the extracted source set changes.
