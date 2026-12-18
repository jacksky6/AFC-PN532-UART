#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
TARGET="$KLIPPER_DIR/klippy/extras"
remove_one() {
    dst=$1; expected=$2
    if [ -L "$dst" ] && [ "$(readlink -f "$dst")" = "$expected" ]; then
        rm "$dst"; echo "Removed $dst"
    elif [ -e "$dst" ] || [ -L "$dst" ]; then
        echo "Kept unrelated path: $dst"
    fi
}
remove_one "$TARGET/afc_pn532.py" "$ROOT/klippy/extras/afc_pn532.py"
remove_one "$TARGET/afc_pn532_impl" "$ROOT/klippy/extras/afc_pn532_impl"
echo "AFC-PN532-UART uninstalled."
