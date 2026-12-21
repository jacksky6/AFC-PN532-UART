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

The installer resolves `klippy/extras/AFC.py` in the selected Klipper
installation, checks the AFC source directory when it can be identified, and
reports the AFC version before offering to install. A missing module, broken
link, or incomplete AFC source directory stops installation.

The first installation asks `Install AFC-PN532-UART now? [y/N]`. It creates or
replaces extension symlinks and copies the default reader configuration when it
is missing. When existing symlinks point to an older checkout, the installer
asks `Upgrade AFC-PN532-UART now? [y/N]` and removes the old add-on symlinks
before creating links to the current checkout. A regular file or directory at
either Klipper extension destination stops the installation before any link is
changed. Pressing Enter declines setup or a configuration upgrade. If the
extension and configuration are already current, the installer reports that
state without repeating setup instructions. Any Git update from the first step
remains in place.

## Reader configuration and includes

On first install the script copies `config/afc_pn532.cfg` to
`AFC/afc_pn532.cfg` after you confirm setup. It contains active defaults for
four BoxTurtle lanes on UART channels 0-3. Edit the MCU name and remove or
change reader sections to match your setup.

The template and generated configuration carry a numeric configuration
version. An older or unversioned existing file prompts before upgrade. If you
accept, the installer saves a timestamped backup and merges against the
matching historical template. User-selected values and custom options are
retained. Options that still match an old default adopt a changed default,
while intentionally omitted options and lane sections stay omitted. Removed
managed options are dropped, and new template options are added to existing
sections. Custom sections are retained. A matching version or a newer existing
version is preserved without changes. If a historical baseline is unavailable,
the installer leaves the existing file untouched. Increment `config-version`
when changing the shipped configuration and keep a snapshot in
`config/history/<old-version>.cfg` for future migrations.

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

## Terminal display

The interactive installer uses a compact layout with colors and status markers.
Color is automatically disabled when output is redirected,
when `TERM=dumb`, or when `NO_COLOR=1` is set.

```sh
NO_COLOR=1 ./install.sh
```

## Uninstall

Run the project uninstaller from its checkout. For a custom Klipper path,
set `KLIPPER_DIR` to the same directory you used during installation.

```sh
./uninstall.sh
```

It removes only symlinks that still point to this checkout. It leaves printer
configuration, AFC files, firmware, and unrelated Klipper extras untouched.
