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
`~/printer_data/config/afc_pn532.cfg`. If that printer config directory is
elsewhere, the installer asks for its path. You can also set
`PRINTER_CONFIG_DIR` directly.

```sh
PRINTER_CONFIG_DIR=/path/to/printer_data/config ./install.sh
```

The installer resolves `klippy/extras/AFC.py` in the selected Klipper
installation, checks the AFC source directory when it can be identified, and
reports the AFC version before offering to install. A missing module, broken
link, or incomplete AFC source directory stops installation.

## Optional tag libraries

After the AFC-PN532-UART installation is accepted, the installer checks the
Python virtual environment used by Klipper. It offers to install
`pycryptodome` for encrypted Bambu Lab and Creality tag memory, and
`cbor2` for additional OpenPrintTag CBOR compatibility. Each package is
asked about separately and is never installed without an explicit `y`.

The built-in parser still detects UIDs and handles the supported formats when
these packages are absent. OpenPrintTag also has a built-in CBOR decoder.
Declining an optional package does not cancel the add-on installation. The
installer reports when the Klipper virtual environment cannot be identified.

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
`afc_pn532.cfg` in the printer config directory after you confirm setup. It
contains active defaults for four BoxTurtle lanes on UART channels 0-3, plus
matching `[AFC_stepper laneN]` sections that register the reader virtual
endstops. Klipper merges these sections into AFC's existing lane sections.
Update the bridge MCU connection and remove or change the reader and lane
sections to match your setup. If a lane already defines `homing_endstop_pins`,
combine its existing names and the PN532 endstop in a single comma-separated
option. The `[mcu rfid]` section is active for CAN and contains a UUID
placeholder that must be replaced. For USB, replace its CAN options with a
serial-by-id path.

Automatic scanning is enabled by default after AFC successfully prepares a
lane. Spoolman UID lookup is enabled by default, while persistent auto-create
is disabled by default. The plugin chains any existing lane `post_prep_macro` before scanning.
No user macro edit is required. See [Automatic post-prep scanning](AUTOMATIC_SCANNING.md)
for the empty-Hub guard, forward distance limit, and disable option.

The installer copies the template only when `afc_pn532.cfg` is missing. An
existing configuration is preserved during reinstall. This project currently
ships no configuration history snapshots, so older or unversioned files are
preserved when no matching migration baseline is available. To use the current
template, back up and remove the existing `afc_pn532.cfg` before reinstalling.

The file is outside the AFC-managed directory. Add an explicit include for it:

```ini
[include afc_pn532.cfg]
```

Klipper resolves the merged lane and endstop configuration when loading the
complete printer configuration. AFC's ordinary homing remains on its selected
endstop. The PN532 virtual endstop is selected only by the automatic scan.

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
