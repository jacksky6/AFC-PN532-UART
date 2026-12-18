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

Any tag parser source brought into this repository must retain its original
copyright and license notices. Optional parser dependencies must remain
optional, and a rich-read failure must not discard a successfully read UID.
