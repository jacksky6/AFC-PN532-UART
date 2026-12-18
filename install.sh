#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
TARGET="$KLIPPER_DIR/klippy/extras"
[ -d "$TARGET" ] || { echo "Klipper extras directory not found: $TARGET" >&2; exit 1; }
link_one() {
    src=$1; dst=$2
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        echo "Refusing to replace existing path: $dst" >&2; exit 1
    fi
    ln -s "$src" "$dst"
    echo "Linked $dst"
}
link_one "$ROOT/klippy/extras/afc_pn532.py" "$TARGET/afc_pn532.py"
link_one "$ROOT/klippy/extras/afc_pn532_impl" "$TARGET/afc_pn532_impl"
echo "AFC-PN532-UART installed. Include config/afc_pn532.cfg in printer.cfg."
