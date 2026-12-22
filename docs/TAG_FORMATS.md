# Tag formats and parser behavior

The reader always obtains a hardware UID first. Rich memory parsing is a
second step and is only required when Spoolman has no unique UID match or when
Spoolman lookup is disabled.

## Supported paths

The parser can recognize UID-only cards, TigerTag, OpenSpool, OpenTag3D,
OpenPrintTag, Bambu Lab, QIDI, Creality, SimplyPrint URL, and generic NDEF
JSON records. Parsed fields may include material, brand, color, diameter,
weight, temperatures, SKU, and an embedded positive `spool_id` or
`spoolman_id`.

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
