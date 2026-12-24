# Tag formats and parser behavior

The reader always obtains a hardware UID first. Rich memory parsing is a
second step and is only required when Spoolman has no unique UID match or when
Spoolman lookup is disabled.

## Supported formats

The PN532 first reads a card UID. Rich parsing is available for these readable
Type A tag formats:

- TigerTag
- OpenSpool
- OpenTag3D
- OpenPrintTag
- Bambu Lab
- QIDI Box and supported QIDI URL records
- Creality, including supported encrypted and CFS layouts
- ELEGOO binary tags
- Anycubic ACE tags
- SimplyPrint URLs
- Generic NDEF JSON records, including an embedded positive `spool_id` or
  `spoolman_id`

The parser may return material, brand, color, filament diameter and weight,
temperatures, SKU, spool identity, and format-specific fields. The exact fields
depend on the tag. UID reading remains available when the memory format is
unrecognized or rich parsing fails.

## Temperature fields

Bambu Lab tags store the nozzle limits in block 6 as `max_temp` and
`min_temp`. The same block can contain `bed_temp`, `drying_temp`, and
`drying_time_h`. Drying values never set a nozzle or bed temperature.

OpenSpool and generic NDEF JSON records can also include an explicit
`extruder_temp` and `bed_temp` in degrees Celsius. The parser accepts whole
numbers and integer strings. It ignores booleans and fractional values.

## AFC lane fields

When `spoolman_lookup: False`, the add-on writes only the parsed fields that AFC
can accept through its existing lane commands:

| Tag data | AFC lane update |
|---|---|
| `color_hex`, `second_color_hex` | Color |
| `material`, `density`, `diameter_mm`, `spool_weight_g` | Material properties |
| `weight_g` | Filament weight |
| `brand`, `material_detail` | Vendor and filament name |
| `extruder_temp` or `min_temp` and `max_temp`, plus `bed_temp` | [Spool temperatures](SPOOLMAN.md#temperature-selection) |

Other format-specific fields may be reported by parsing but are not currently
written to AFC lane data. Missing or invalid fields are left unchanged.

PrusaTag and ISO 15693 / SLIX2 are outside this PN532 Type-A UART project's
scope. A card that is readable but has an unsupported memory format still
produces a valid UID. It is never discarded only because rich parsing failed.

## Optional dependencies

UID detection, Spoolman lookup, TigerTag and ordinary NDEF JSON reads work
without either optional package. The installer checks for both and offers to
install them in the Klipper virtual environment. Declining either package
does not disable the add-on.

- **OpenPrintTag** uses the built-in CBOR decoder when `cbor2` is absent.
  If Klipper already has `cbor2`, the parser uses it first. This applies to
  NDEF data on a readable Type A tag. It does not add SLIX2 support.
- **Bambu Lab and Creality** need an optional Python crypto library for their
  protected data. The parser accepts either `pycryptodomex` or `pycryptodome`
  in Klipper's Python environment. If neither is available, the parser logs
  that these features are disabled. UID lookup still works.

## Read order

The reader releases the PN532 target after each operation. A static read can
perform a second read at the same location after a Spoolman miss. During an
automatic motion scan, the tag is parsed at the PN532 trigger position before
the lane returns to its AFC parking position. This avoids a second movement and
keeps the UID check and rich read tied to the same scan.
