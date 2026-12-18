# Installation

This add-on installs its Klipper extension files as symlinks. It does not edit
AFC files or printer configuration, and it does not install or flash MCU
firmware.

## Prerequisites

- AFC with a BoxTurtle unit.
- Klipper with the `PN532_UART_BRIDGE_VERSION=1`, RX-push, and 40-byte
  fragment protocol constants provided by the RFID-UART-HUB firmware.
- An RFID-UART-HUB running the matching [PN532 UART bridge firmware](https://github.com/jacksky6/klipper/tree/pn532-uart-bridge).
- A PN532 configured for HSU/UART mode and wired to one hub UART port.

The BoxTurtle MMU controller does not need custom firmware for this extension.

## Install

Clone the project on the printer host and run the installer:

```sh
cd ~
git clone https://github.com/jacksky6/AFC-PN532-UART.git
cd AFC-PN532-UART
./install.sh
```

The installer first checks the current branch's configured upstream. Forks,
custom remotes and branches with different local names are supported. When
an update is available, it fast-forwards the checkout and runs the updated
installer once. This step happens before installation confirmation.

Run `./install.sh -z` to skip the check and use local files, including when
offline. A failed fetch, diverged history or tracked changes that block an
update stop the installer. Local commits ahead of the upstream are kept.
An archive, detached checkout or branch without an upstream uses local files.

If Klipper is not in `~/klipper`, set `KLIPPER_DIR` when running the installer:

```sh
KLIPPER_DIR=/path/to/klipper ./install.sh
```

The installer refuses to replace existing files. It creates only the extension
symlinks under `klippy/extras` and never overwrites AFC extras.

## Enable the extension

Copy `config/afc_pn532.cfg` into the printer configuration directory. Edit the
MCU name and reader sections, then include it before AFC loads its lane stepper
sections.

```ini
[include afc_pn532.cfg]
```

The include must be processed before the relevant `[AFC_stepper ...]` section
so Klipper can resolve the virtual endstop pin during configuration.

## Uninstall

Run the project uninstaller from its checkout:

```sh
./uninstall.sh
```

It removes only symlinks that still point to this checkout. It leaves printer
configuration, AFC files, firmware, and unrelated Klipper extras untouched.
