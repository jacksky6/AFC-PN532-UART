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
    */extras/AFC.py)
        AFC_DIR=${afc_file%/extras/AFC.py}
        [ -d "$AFC_DIR" ] && [ -f "$AFC_DIR/extras/AFC.py" ] ||
            fail "AFC source directory is missing or incomplete: $AFC_DIR"
        afc_version=$(sed -n 's/^AFC_VERSION="\([^"]*\)".*/\1/p' "$afc_file" | head -n 1)
        afc_revision=
        if command -v git >/dev/null 2>&1 && git -C "$AFC_DIR" rev-parse --git-dir >/dev/null 2>&1; then
            afc_revision=$(git -C "$AFC_DIR" rev-parse --short HEAD 2>/dev/null || true)
        fi
        echo "AFC directory: $AFC_DIR"
        if [ -n "$afc_version" ]; then
            echo "AFC version: $afc_version${afc_revision:+ ($afc_revision)}"
        else
            echo "AFC version: unknown (version constant not found)"
        fi
        ;;
    *)
        echo "AFC module: $afc_file"
        echo "AFC source directory and version could not be identified from this module path."
        ;;
esac

PRINTER_CONFIG_DIR=${PRINTER_CONFIG_DIR:-"$HOME/printer_data/config"}
if [ ! -d "$PRINTER_CONFIG_DIR" ]; then
    echo "Printer config directory not found at $PRINTER_CONFIG_DIR."
    printf 'Enter the printer config directory (empty to exit): '
    IFS= read -r PRINTER_CONFIG_DIR && [ -n "$PRINTER_CONFIG_DIR" ] || exit 1
    case "$PRINTER_CONFIG_DIR" in
        "~/"*) PRINTER_CONFIG_DIR="$HOME/${PRINTER_CONFIG_DIR#\~/}" ;;
    esac
    [ -d "$PRINTER_CONFIG_DIR" ] || fail "Invalid printer config directory: $PRINTER_CONFIG_DIR"
fi
PRINTER_CONFIG_DIR=$(readlink -f "$PRINTER_CONFIG_DIR")
AFC_CONFIG_DIR="$PRINTER_CONFIG_DIR/AFC"
CONFIG_SOURCE="$ROOT/config/afc_pn532.cfg"
CONFIG_TARGET="$AFC_CONFIG_DIR/afc_pn532.cfg"
MERGE_SCRIPT="$ROOT/scripts/merge_config.py"
echo "Printer config: $PRINTER_CONFIG_DIR"
[ -f "$CONFIG_SOURCE" ] || fail "Missing configuration template: $CONFIG_SOURCE"
if [ -e "$AFC_CONFIG_DIR" ] && [ ! -d "$AFC_CONFIG_DIR" ]; then
    fail "AFC config path is not a directory: $AFC_CONFIG_DIR"
fi
read_config_version() {
    sed -n 's/^# AFC-PN532-UART config-version: *//p' "$1" | tr -d '\r' | head -n 1
}
template_config_version=$(read_config_version "$CONFIG_SOURCE")
case "$template_config_version" in
    ''|*[!0-9]*) fail "Invalid config-version in $CONFIG_SOURCE" ;;
esac
if [ -d "$CONFIG_TARGET" ]; then
    fail "Configuration target is a directory: $CONFIG_TARGET"
fi
if [ -L "$CONFIG_TARGET" ] && [ ! -e "$CONFIG_TARGET" ]; then
    fail "Configuration target is a broken symlink: $CONFIG_TARGET"
fi
if [ -e "$CONFIG_TARGET" ] || [ -L "$CONFIG_TARGET" ]; then
    [ -w "$AFC_CONFIG_DIR" ] || fail "Cannot update configuration in $AFC_CONFIG_DIR"
    installed_config_version=$(read_config_version "$CONFIG_TARGET")
    case "$installed_config_version" in
        ''|*[!0-9]*)
            CONFIG_ACTION=OfferUpgrade
            config_version_description=unversioned
            CONFIG_BASELINE="$ROOT/config/history/0.cfg"
            echo "Existing reader configuration has no recognized version marker."
            ;;
        *)
            if [ "$installed_config_version" -lt "$template_config_version" ]; then
                CONFIG_BASELINE="$ROOT/config/history/$installed_config_version.cfg"
                if [ -f "$CONFIG_BASELINE" ]; then
                    CONFIG_ACTION=OfferUpgrade
                    config_version_description="$installed_config_version"
                    echo "Reader configuration update available: $installed_config_version -> $template_config_version"
                else
                    CONFIG_ACTION=Keep
                    echo "No migration baseline for reader config version $installed_config_version; preserving the existing file."
                fi
            elif [ "$installed_config_version" -gt "$template_config_version" ]; then
                CONFIG_ACTION=Keep
                echo "Reader configuration version $installed_config_version is newer than this installer ($template_config_version); preserving it."
            else
                CONFIG_ACTION=Keep
                echo "Reader configuration is current (version $template_config_version); preserving it."
            fi
            ;;
    esac
else
    CONFIG_ACTION=OfferCreate
    [ -w "$AFC_CONFIG_DIR" ] 2>/dev/null || [ -w "$PRINTER_CONFIG_DIR" ] ||
        fail "Cannot create configuration at $CONFIG_TARGET"
    echo "AFC reader configuration is not installed yet."
fi
if [ "$CONFIG_ACTION" = OfferUpgrade ]; then
    [ -f "$CONFIG_BASELINE" ] || fail "Missing reader config migration baseline: $CONFIG_BASELINE"
    [ -f "$MERGE_SCRIPT" ] || fail "Missing reader config merge tool: $MERGE_SCRIPT"
    command -v python3 >/dev/null 2>&1 || fail "python3 is required to merge an existing reader configuration"
fi

SOURCE="$ROOT/klippy/extras"
[ -f "$SOURCE/afc_pn532.py" ] && [ -f "$SOURCE/afc_pn532_impl/__init__.py" ] ||
    fail "Incomplete AFC-PN532-UART checkout: $SOURCE"
[ -w "$TARGET" ] || fail "Cannot write to $TARGET"
has_link=0
needs_replace=0
has_missing=0
for name in afc_pn532.py afc_pn532_impl; do
    dst="$TARGET/$name"
    if [ -L "$dst" ]; then
        has_link=1
        old_target=$(readlink -f "$dst" 2>/dev/null || readlink "$dst")
        if [ "$old_target" != "$SOURCE/$name" ]; then
            needs_replace=1
            echo "Existing link will be upgraded: $dst -> $old_target"
        fi
    elif [ -e "$dst" ]; then
        fail "Refusing to overwrite a file or directory: $dst"
    else
        has_missing=1
    fi
done
if [ "$needs_replace" -eq 1 ] || { [ "$has_link" -eq 1 ] && [ "$has_missing" -eq 1 ]; }; then
    LINK_ACTION=Replace
elif [ "$has_link" -eq 1 ]; then
    LINK_ACTION=Current
else
    LINK_ACTION=Create
fi

echo "AFC-PN532-UART: $ROOT"
INSTALL_ALLOWED=1
if [ "$LINK_ACTION" != Current ] || [ "$CONFIG_ACTION" = OfferCreate ]; then
    printf 'Proceed with AFC-PN532-UART setup (extension links and any missing reader config)? [y/N] '
    IFS= read -r answer || answer=
    case "$answer" in
        [yY]|[yY][eE][sS])
            if [ "$CONFIG_ACTION" = OfferCreate ]; then
                CONFIG_ACTION=Create
            fi
            ;;
        *)
            LINK_ACTION=Skip
            CONFIG_ACTION=Keep
            INSTALL_ALLOWED=0
            echo "AFC-PN532-UART setup was cancelled."
            ;;
    esac
fi

if [ "$INSTALL_ALLOWED" -eq 1 ] && [ "$CONFIG_ACTION" = OfferUpgrade ]; then
    printf 'Upgrade reader configuration %s -> %s and keep a backup? [y/N] ' \
        "$config_version_description" "$template_config_version"
    IFS= read -r answer || answer=
    case "$answer" in
        [yY]|[yY][eE][sS]) CONFIG_ACTION=Upgrade ;;
        *) CONFIG_ACTION=Keep; echo "Existing reader configuration will be preserved." ;;
    esac
fi

if [ "$LINK_ACTION" = Create ] || [ "$LINK_ACTION" = Replace ]; then
    for name in afc_pn532.py afc_pn532_impl; do
        dst="$TARGET/$name"
        if [ -L "$dst" ]; then
            rm -f "$dst"
        fi
        ln -s "$SOURCE/$name" "$dst"
        echo "Linked $dst"
    done
elif [ "$LINK_ACTION" = Current ]; then
    echo "Extension symlinks already point to this checkout."
fi

if [ "$CONFIG_ACTION" = Create ]; then
    mkdir -p "$AFC_CONFIG_DIR"
    if [ -e "$CONFIG_TARGET" ] || [ -L "$CONFIG_TARGET" ]; then
        echo "Configuration appeared during installation; preserving $CONFIG_TARGET"
    else
        cp "$CONFIG_SOURCE" "$CONFIG_TARGET"
        echo "Created $CONFIG_TARGET"
    fi
elif [ "$CONFIG_ACTION" = Upgrade ]; then
    backup="$CONFIG_TARGET.backup.$(date +%Y%m%d-%H%M%S)"
    suffix=1
    while [ -e "$backup" ] || [ -L "$backup" ]; do
        backup="$CONFIG_TARGET.backup.$(date +%Y%m%d-%H%M%S)-$suffix"
        suffix=$((suffix + 1))
    done
    cp -p "$CONFIG_TARGET" "$backup"
    tmp_config=$(mktemp "$AFC_CONFIG_DIR/.afc_pn532.cfg.XXXXXX")
    if ! python3 "$MERGE_SCRIPT" "$CONFIG_TARGET" "$CONFIG_SOURCE" "$CONFIG_BASELINE" "$tmp_config"; then
        rm -f "$tmp_config"
        fail "Could not merge the reader configuration; original file and backup were kept."
    fi
    mv -f "$tmp_config" "$CONFIG_TARGET"
    echo "Backed up previous configuration to $backup"
    echo "Upgraded $CONFIG_TARGET to version $template_config_version"
fi

echo "AFC-PN532-UART installed."
if [ -f "$CONFIG_TARGET" ]; then
    echo "Edit $CONFIG_TARGET to match your MCU name and lane setup."
fi
echo "Ensure printer.cfg includes AFC/*.cfg or explicitly includes AFC/afc_pn532.cfg."
echo "Restart Klipper manually when the printer is idle."
