# Installation

This add-on installs its Klipper extension files as symlinks and creates the
default four-lane reader configuration if it does not already exist. It does
not edit `printer.cfg`, existing AFC files, or an existing reader configuration,
and it does not install or flash MCU firmware.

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

The installer looks for `klippy/klippy.py` and `klippy/extras` under
`~/klipper`. If it cannot find them, enter the Klipper directory at the
prompt. For a custom installation, you can also set `KLIPPER_DIR` directly.

```sh
KLIPPER_DIR=/path/to/klipper ./install.sh
```

The reader configuration is created at
`~/printer_data/config/AFC/afc_pn532.cfg`. If that printer config directory is
elsewhere, the installer asks for its path. You can also set
`PRINTER_CONFIG_DIR` directly.

```sh
PRINTER_CONFIG_DIR=/path/to/printer_data/config ./install.sh
```

Check the displayed Klipper and AFC paths before answering `y`. The installer
resolves `klippy/extras/AFC.py` in the selected Klipper installation. A missing
module or broken link means you need to install or repair AFC there first.

Run the same command to reinstall. After confirmation the installer recreates
both `afc_pn532.py` and `afc_pn532_impl` symlinks, including broken links and
links to an older checkout. A regular file or directory at either destination
stops installation before either link changes. Pressing Enter cancels the
link changes. Any Git update from the first step remains in place, so existing
links to this checkout will already point to the updated code.

## Reader configuration and includes

On first install the script copies `config/afc_pn532.cfg` to
`AFC/afc_pn532.cfg`. It contains active defaults for four BoxTurtle lanes on
UART channels 0-3. Edit the MCU name and remove or change reader sections to
match your setup. The installer keeps this file unchanged on reinstall.

The installer does not define or modify an `[mcu ...]` section. Point each
reader's `uart_mcu` at the MCU name already used by your printer configuration.
If `printer.cfg` already includes `AFC/*.cfg`, the new file is loaded
automatically. Otherwise add an include for it:

```ini
[include AFC/afc_pn532.cfg]
```

If using the optional virtual endstop, process the include before the relevant
`[AFC_stepper ...]` section so Klipper can resolve the pin during configuration.

Restart the Klipper service manually when the printer is idle and your
configuration is ready. The installer never prompts for or performs a restart.

## Uninstall

Run the project uninstaller from its checkout. For a custom Klipper path,
set `KLIPPER_DIR` to the same directory you used during installation.

```sh
./uninstall.sh
```

It removes only symlinks that still point to this checkout. It leaves printer
configuration, AFC files, firmware, and unrelated Klipper extras untouched.
