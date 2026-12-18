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

KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
TARGET="$KLIPPER_DIR/klippy/extras"
[ -d "$TARGET" ] || { echo "Klipper extras directory not found: $TARGET" >&2; exit 1; }
for dst in "$TARGET/afc_pn532.py" "$TARGET/afc_pn532_impl"; do
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        echo "Refusing to replace existing path: $dst" >&2
        exit 1
    fi
done
link_one() {
    src=$1; dst=$2
    ln -s "$src" "$dst"
    echo "Linked $dst"
}
link_one "$ROOT/klippy/extras/afc_pn532.py" "$TARGET/afc_pn532.py"
link_one "$ROOT/klippy/extras/afc_pn532_impl" "$TARGET/afc_pn532_impl"
echo "AFC-PN532-UART installed. Include config/afc_pn532.cfg in printer.cfg."
