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

- `pycryptodome` enables encrypted Bambu and Creality memory reads.
- `cbor2` enables OpenPrintTag CBOR payload decoding.

Without either package, the reader continues with UID detection and the other
formats. Install optional packages in the Klipper virtual environment when the
matching tag family is needed.

## Read order

The reader releases the PN532 target after each operation. A static read can
perform a second read at the same location after a Spoolman miss. During an
automatic motion scan, the tag is parsed at the PN532 trigger position before
the lane returns to its AFC parking position. This avoids a second movement and
keeps the UID check and rich read tied to the same scan.
