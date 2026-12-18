# Source Attribution

## Happy Hare PN532 MCU UART implementation

The MCU UART transport, PN532 HSU framing, common PN532 command handling, and
receiver-gain handling are adapted from Happy Hare at:

- Repository: <https://github.com/jacksky6/Happy-Hare>
- Branch: `feat/pn532-mcu-uart-pr`
- Baseline commit: `978bd76608516575ed7a9a00db11e5f8291288cc`
- License: GNU GPL version 3, or (at your option) any later version

Copyright notices in adapted source files are retained. AFC-specific
registration, lane integration, motion handling, and Spoolman lookup are new
code for this project.

## Tag parser

`tag_parser.py` and `tigertag_registry.py` are adapted from Happy Hare's NFC
tag parser at the baseline above. Their original copyright and GPL notices are
retained. The parser's TigerTag registry data is identified in its source as
CC0 and originates from the TigerTag-RFID-Guide project.

The parser's optional dependencies remain optional. A rich-read failure must
not discard a successfully read UID.

The Bambu key-derivation algorithm is reimplemented from the published
procedure in [MrBambuSpoolPal](https://github.com/MrBambuSpoolPal/MrBambuSpoolPal-BambuSpoolPal_AndroidApp),
which is licensed under GPLv3. No source code from that project is copied.
The referenced revision is recorded in `tag_parser.py`.
