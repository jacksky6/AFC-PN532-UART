#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)

fail() {
    echo "$1" >&2
    exit 1
}

repo_git() {
    git -C "$ROOT" "$@"
}

check_update() {
    if [ ! -e "$ROOT/.git" ] || ! command -v git >/dev/null 2>&1; then
        echo "Git checkout unavailable. Using local files."
        return
    fi
    if ! branch=$(repo_git symbolic-ref --quiet --short HEAD) ||
       ! remote=$(repo_git config --get "branch.$branch.remote") ||
       ! ref=$(repo_git config --get "branch.$branch.merge"); then
        echo "No tracked branch. Using local files."
        return
    fi

    echo "Checking for updates on $remote/${ref#refs/heads/}..."
    repo_git fetch --quiet --no-tags "$remote" "$ref" ||
        fail "Update check failed. Run ./install.sh -z to use local files."
    current=$(repo_git rev-parse HEAD)
    latest=$(repo_git rev-parse FETCH_HEAD)
    if [ "$current" = "$latest" ]; then
        echo "Already up to date ($(repo_git rev-parse --short HEAD))."
        return
    fi
    if repo_git merge-base --is-ancestor "$latest" "$current"; then
        echo "Local branch is ahead. Keeping local commits."
        return
    fi
    repo_git merge-base --is-ancestor "$current" "$latest" ||
        fail "Branches have diverged. Resolve manually or use ./install.sh -z."
    repo_git diff --quiet HEAD -- ||
        fail "Local changes found. Save them before updating or use ./install.sh -z."
    repo_git merge --ff-only --quiet "$latest"
    echo "Updated to $(repo_git rev-parse --short HEAD). Restarting installer."
    exec sh "$ROOT/install.sh" -z
}

case "$*" in
    "") check_update ;;
    -z) ;;
    *) fail "Usage: ./install.sh [-z]" ;;
esac

is_klipper() {
    [ -f "$1/klippy/klippy.py" ] && [ -d "$1/klippy/extras" ]
}

KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
if ! is_klipper "$KLIPPER_DIR"; then
    echo "Klipper not found at $KLIPPER_DIR."
    printf 'Enter the Klipper directory (empty to exit): '
    IFS= read -r KLIPPER_DIR && [ -n "$KLIPPER_DIR" ] || exit 1
    case "$KLIPPER_DIR" in
        "~/"*) KLIPPER_DIR="$HOME/${KLIPPER_DIR#\~/}" ;;
    esac
    is_klipper "$KLIPPER_DIR" || fail "Invalid Klipper directory: $KLIPPER_DIR"
fi
KLIPPER_DIR=$(readlink -f "$KLIPPER_DIR")
TARGET="$KLIPPER_DIR/klippy/extras"
echo "Klipper: $KLIPPER_DIR"
[ -f "$TARGET/AFC.py" ] ||
    fail "Missing or broken $TARGET/AFC.py. Install AFC for this Klipper first."
afc_file=$(readlink -f "$TARGET/AFC.py")
case "$afc_file" in
    "$TARGET/AFC.py") echo "AFC module: $afc_file" ;;
    */extras/AFC.py) echo "AFC: ${afc_file%/extras/AFC.py}" ;;
    *) echo "AFC module: $afc_file" ;;
esac

SOURCE="$ROOT/klippy/extras"
[ -f "$SOURCE/afc_pn532.py" ] && [ -f "$SOURCE/afc_pn532_impl/__init__.py" ] ||
    fail "Incomplete AFC-PN532-UART checkout: $SOURCE"
[ -w "$TARGET" ] || fail "Cannot write to $TARGET"
action=Install
for name in afc_pn532.py afc_pn532_impl; do
    dst="$TARGET/$name"
    if [ -L "$dst" ]; then
        action=Reinstall
        echo "Will replace link: $dst -> $(readlink "$dst")"
    elif [ -e "$dst" ]; then
        fail "Refusing to overwrite a file or directory: $dst"
    fi
done

echo "AFC-PN532-UART: $ROOT"
printf '%s AFC-PN532-UART? [y/N] ' "$action"
IFS= read -r answer || answer=
case "$answer" in
    [yY]|[yY][eE][sS]) ;;
    *) echo "Installation cancelled."; exit 0 ;;
esac

for name in afc_pn532.py afc_pn532_impl; do
    # Treat the package link as a path even when it points to a directory.
    ln -sfT "$SOURCE/$name" "$TARGET/$name"
    echo "Linked $TARGET/$name"
done

echo "AFC-PN532-UART installed."
echo "For first-time setup, copy and edit $ROOT/config/afc_pn532.cfg and include it in printer.cfg."
echo "Restart Klipper manually when the printer is idle."
