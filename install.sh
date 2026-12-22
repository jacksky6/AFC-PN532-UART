#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)

# Keep redirected output and CI logs plain. Set NO_COLOR=1 to disable colors in
# an interactive terminal as well.
if [ -t 1 ] && [ "${TERM:-}" != dumb ] && [ -z "${NO_COLOR:-}" ]; then
    C_RESET=$(printf '\033[0m')
    C_BOLD=$(printf '\033[1m')
    C_DIM=$(printf '\033[2m')
    C_CYAN=$(printf '\033[36m')
    C_BLUE=$(printf '\033[34m')
    C_GREEN=$(printf '\033[32m')
    C_YELLOW=$(printf '\033[33m')
    C_RED=$(printf '\033[31m')
else
    C_RESET=
    C_BOLD=
    C_DIM=
    C_CYAN=
    C_BLUE=
    C_GREEN=
    C_YELLOW=
    C_RED=
fi

print_banner() {
    printf '\n%s%s+------------------------------------------+%s\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
    printf '%s%s|          AFC-PN532-UART INSTALLER        |%s\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
    printf '%s%s+------------------------------------------+%s\n\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
}

section() {
    if [ "$#" -gt 1 ]; then
        printf '\n%s%s[%s]%s %s\n' "$C_BOLD" "$C_BLUE" "$1" "$C_RESET" "$2"
    else
        printf '\n%s%s%s%s\n' "$C_BOLD" "$C_BLUE" "$1" "$C_RESET"
    fi
}

info() {
    printf '%s  -%s %s\n' "$C_DIM" "$C_RESET" "$1"
}

success() {
    printf '%s  [OK]%s %s\n' "$C_GREEN" "$C_RESET" "$1"
}

warning() {
    printf '%s  !%s %s\n' "$C_YELLOW" "$C_RESET" "$1"
}

prompt() {
    printf '%s%s%s ' "$C_BOLD" "$1" "$C_RESET"
}

fail() {
    printf '%s  [ERROR]%s %s\n' "$C_RED" "$C_RESET" "$1" >&2
    exit 1
}

repo_git() {
    git -C "$ROOT" "$@"
}

check_update() {
    if [ ! -e "$ROOT/.git" ] || ! command -v git >/dev/null 2>&1; then
        warning "Git checkout unavailable. Using local files."
        return
    fi
    if ! branch=$(repo_git symbolic-ref --quiet --short HEAD) ||
       ! remote=$(repo_git config --get "branch.$branch.remote") ||
       ! ref=$(repo_git config --get "branch.$branch.merge"); then
        warning "No tracked branch. Using local files."
        return
    fi

    info "Checking for updates on $remote/${ref#refs/heads/}..."
    repo_git fetch --quiet --no-tags "$remote" "$ref" ||
        fail "Update check failed. Run ./install.sh -z to use local files."
    current=$(repo_git rev-parse HEAD)
    latest=$(repo_git rev-parse FETCH_HEAD)
    if [ "$current" = "$latest" ]; then
        success "Already up to date ($(repo_git rev-parse --short HEAD))."
        return
    fi
    if repo_git merge-base --is-ancestor "$latest" "$current"; then
        warning "Local branch is ahead. Keeping local commits."
        return
    fi
    repo_git merge-base --is-ancestor "$current" "$latest" ||
        fail "Branches have diverged. Resolve manually or use ./install.sh -z."
    repo_git diff --quiet HEAD -- ||
        fail "Local changes found. Save them before updating or use ./install.sh -z."
    repo_git merge --ff-only --quiet "$latest"
    success "Updated to $(repo_git rev-parse --short HEAD). Restarting installer."
    exec sh "$ROOT/install.sh" -z
}

case "$*" in
    "") check_update ;;
    -z) ;;
    *) fail "Usage: ./install.sh [-z]" ;;
esac

print_banner
section "Environment"

is_klipper() {
    [ -f "$1/klippy/klippy.py" ] && [ -d "$1/klippy/extras" ]
}

KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
if ! is_klipper "$KLIPPER_DIR"; then
    warning "Klipper not found at $KLIPPER_DIR."
    prompt 'Enter the Klipper directory (empty to exit):'
    IFS= read -r KLIPPER_DIR && [ -n "$KLIPPER_DIR" ] || exit 1
    case "$KLIPPER_DIR" in
        "~/"*) KLIPPER_DIR="$HOME/${KLIPPER_DIR#\~/}" ;;
    esac
    is_klipper "$KLIPPER_DIR" || fail "Invalid Klipper directory: $KLIPPER_DIR"
fi
KLIPPER_DIR=$(readlink -f "$KLIPPER_DIR")
TARGET="$KLIPPER_DIR/klippy/extras"
info "Klipper: $KLIPPER_DIR"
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
        info "AFC directory: $AFC_DIR"
        if [ -n "$afc_version" ]; then
            success "AFC version: $afc_version${afc_revision:+ ($afc_revision)}"
        else
            warning "AFC version: unknown (version constant not found)"
        fi
        ;;
    *)
        info "AFC module: $afc_file"
        warning "AFC source directory and version could not be identified from this module path."
        ;;
esac

PRINTER_CONFIG_DIR=${PRINTER_CONFIG_DIR:-"$HOME/printer_data/config"}
if [ ! -d "$PRINTER_CONFIG_DIR" ]; then
    warning "Printer config directory not found at $PRINTER_CONFIG_DIR."
    prompt 'Enter the printer config directory (empty to exit):'
    IFS= read -r PRINTER_CONFIG_DIR && [ -n "$PRINTER_CONFIG_DIR" ] || exit 1
    case "$PRINTER_CONFIG_DIR" in
        "~/"*) PRINTER_CONFIG_DIR="$HOME/${PRINTER_CONFIG_DIR#\~/}" ;;
    esac
    [ -d "$PRINTER_CONFIG_DIR" ] || fail "Invalid printer config directory: $PRINTER_CONFIG_DIR"
fi
PRINTER_CONFIG_DIR=$(readlink -f "$PRINTER_CONFIG_DIR")
CONFIG_SOURCE="$ROOT/config/afc_pn532.cfg"
CONFIG_TARGET="$PRINTER_CONFIG_DIR/afc_pn532.cfg"
MERGE_SCRIPT="$ROOT/scripts/merge_config.py"
info "Printer config: $PRINTER_CONFIG_DIR"
[ -f "$CONFIG_SOURCE" ] || fail "Missing configuration template: $CONFIG_SOURCE"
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
    [ -w "$PRINTER_CONFIG_DIR" ] || fail "Cannot update configuration in $PRINTER_CONFIG_DIR"
    installed_config_version=$(read_config_version "$CONFIG_TARGET")
    case "$installed_config_version" in
        ''|*[!0-9]*)
            CONFIG_ACTION=OfferUpgrade
            config_version_description=unversioned
            CONFIG_BASELINE="$ROOT/config/history/0.cfg"
            warning "Existing reader configuration has no recognized version marker."
            ;;
        *)
            if [ "$installed_config_version" -lt "$template_config_version" ]; then
                CONFIG_BASELINE="$ROOT/config/history/$installed_config_version.cfg"
                if [ -f "$CONFIG_BASELINE" ]; then
                    CONFIG_ACTION=OfferUpgrade
                    config_version_description="$installed_config_version"
                    warning "Reader configuration update available: $installed_config_version -> $template_config_version"
                else
                    CONFIG_ACTION=Keep
                    warning "No migration baseline for reader config version $installed_config_version; preserving the existing file."
                fi
            elif [ "$installed_config_version" -gt "$template_config_version" ]; then
                CONFIG_ACTION=Keep
                warning "Reader configuration version $installed_config_version is newer than this installer ($template_config_version); preserving it."
            else
                CONFIG_ACTION=Keep
                success "Reader configuration is current (version $template_config_version); preserving it."
            fi
            ;;
    esac
else
    CONFIG_ACTION=OfferCreate
    [ -w "$PRINTER_CONFIG_DIR" ] ||
        fail "Cannot create configuration at $CONFIG_TARGET"
    warning "AFC reader configuration is not installed yet."
fi
if [ "$CONFIG_ACTION" = OfferUpgrade ]; then
    if [ ! -f "$CONFIG_BASELINE" ]; then
        CONFIG_ACTION=Keep
        warning "No migration baseline for the existing reader config; preserving it."
    else
        [ -f "$MERGE_SCRIPT" ] || fail "Missing reader config merge tool: $MERGE_SCRIPT"
        command -v python3 >/dev/null 2>&1 || fail "python3 is required to merge an existing reader configuration"
    fi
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
            warning "Existing link will be upgraded: $dst -> $old_target"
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

INSTALL_ALLOWED=1
if [ "$LINK_ACTION" = Replace ]; then
    INSTALL_MODE=Upgrade
    section "Upgrade"
    prompt 'Upgrade AFC-PN532-UART now? [y/N]'
elif [ "$LINK_ACTION" = Create ] || [ "$CONFIG_ACTION" = OfferCreate ]; then
    INSTALL_MODE=Install
    section "Install"
    prompt 'Install AFC-PN532-UART now? [y/N]'
elif [ "$CONFIG_ACTION" = OfferUpgrade ]; then
    INSTALL_MODE=Upgrade
    section "Upgrade"
else
    INSTALL_MODE=Current
    section "Status"
fi
if [ "$INSTALL_MODE" = Install ] || {
    [ "$INSTALL_MODE" = Upgrade ] && [ "$LINK_ACTION" != Current ]
}; then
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
            warning "AFC-PN532-UART setup was cancelled."
            exit 0
            ;;
    esac
fi

if [ "$INSTALL_ALLOWED" -eq 1 ] && [ "$CONFIG_ACTION" = OfferUpgrade ]; then
    prompt "Upgrade reader configuration $config_version_description -> $template_config_version and keep a backup? [y/N]"
    IFS= read -r answer || answer=
    case "$answer" in
        [yY]|[yY][eE][sS]) CONFIG_ACTION=Upgrade ;;
        *) CONFIG_ACTION=Keep; warning "Existing reader configuration will be preserved." ;;
    esac
fi

if [ "$INSTALL_MODE" != Current ]; then
section "Applying changes"
fi
if [ "$INSTALL_MODE" != Current ] && { [ "$LINK_ACTION" = Create ] || [ "$LINK_ACTION" = Replace ]; }; then
    for name in afc_pn532.py afc_pn532_impl; do
        dst="$TARGET/$name"
        if [ -L "$dst" ]; then
            rm -f "$dst"
        fi
        ln -s "$SOURCE/$name" "$dst"
        success "Linked $dst"
    done
fi

if [ "$CONFIG_ACTION" = Create ]; then
    mkdir -p "$PRINTER_CONFIG_DIR"
    if [ -e "$CONFIG_TARGET" ] || [ -L "$CONFIG_TARGET" ]; then
        warning "Configuration appeared during installation; preserving $CONFIG_TARGET"
    else
        cp "$CONFIG_SOURCE" "$CONFIG_TARGET"
        success "Created $CONFIG_TARGET"
    fi
elif [ "$CONFIG_ACTION" = Upgrade ]; then
    backup="$CONFIG_TARGET.backup.$(date +%Y%m%d-%H%M%S)"
    suffix=1
    while [ -e "$backup" ] || [ -L "$backup" ]; do
        backup="$CONFIG_TARGET.backup.$(date +%Y%m%d-%H%M%S)-$suffix"
        suffix=$((suffix + 1))
    done
    cp -p "$CONFIG_TARGET" "$backup"
    tmp_config=$(mktemp "$PRINTER_CONFIG_DIR/.afc_pn532.cfg.XXXXXX")
    if ! python3 "$MERGE_SCRIPT" "$CONFIG_TARGET" "$CONFIG_SOURCE" "$CONFIG_BASELINE" "$tmp_config"; then
        rm -f "$tmp_config"
        fail "Could not merge the reader configuration; original file and backup were kept."
    fi
    mv -f "$tmp_config" "$CONFIG_TARGET"
    success "Backed up previous configuration to $backup"
    success "Upgraded $CONFIG_TARGET to version $template_config_version"
fi

# Keep the virtualenv executable path intact. Resolving its symlink can
# accidentally select the system interpreter.
find_klipper_python() {
    parent=$(dirname "$KLIPPER_DIR")
    if [ -n "${KLIPPER_VENV:-}" ]; then
        set -- "$KLIPPER_VENV"
    else
        set -- "$parent/klippy-env" "$parent/klipper-env" \
            "$KLIPPER_DIR/venv" "$KLIPPER_DIR/.venv" \
            "$HOME/klippy-env" "$HOME/klipper-env"
    fi
    for env_dir do
        for exe in "$env_dir/bin/python" "$env_dir/bin/python3"; do
            [ -x "$exe" ] || continue
            if "$exe" -I -B -c 'import sys; sys.exit(sys.prefix == sys.base_prefix)' 2>/dev/null; then
                printf '%s\n' "$exe"
                return 0
            fi
        done
    done
    return 1
}

has_tag_library() {
    "$klipper_python" -I -B - "$1" 2>/dev/null <<'PY'
import sys
if sys.argv[1] == "cbor2":
    from cbor2 import CBORDecoder
else:
    try:
        from Cryptodome.Protocol.KDF import HKDF
        from Cryptodome.Hash import SHA256
        from Cryptodome.Cipher import AES
    except ImportError:
        from Crypto.Protocol.KDF import HKDF
        from Crypto.Hash import SHA256
        from Crypto.Cipher import AES
PY
}

offer_tag_library() {
    if has_tag_library "$1"; then
        success "$1 support available."
        return
    fi
    info "$2"
    prompt "Install $1? [y/N]"
    IFS= read -r answer || answer=
    case "$answer" in
        [yY]|[yY][eE][sS]) ;;
        *) return 0 ;;
    esac
    if "$klipper_python" -I -m pip --require-virtualenv install --disable-pip-version-check --no-input "$1" &&
        has_tag_library "$1"; then
        success "$1 installed."
        packages_changed=1
    else
        warning "Could not install $1 or verify its import. Continuing without it."
    fi
}

packages_changed=0
if klipper_python=$(find_klipper_python); then
    section "Optional tag support"
    info "Klipper Python: $klipper_python"
    offer_tag_library pycryptodome "Bambu Lab and Creality tag data. UID lookup works without it."
    offer_tag_library cbor2 "Extended OpenPrintTag CBOR support. A built-in decoder is included."
else
    warning "Skipping optional packages. Set KLIPPER_VENV to your Klipper virtual environment."
fi

if [ "$INSTALL_MODE" = Upgrade ]; then
    success "AFC-PN532-UART upgraded."
elif [ "$INSTALL_MODE" = Install ]; then
    success "AFC-PN532-UART installed."
    if [ -f "$CONFIG_TARGET" ]; then
        info "Edit $CONFIG_TARGET to match your MCU name and lane setup."
    fi
    info "Add '[include afc_pn532.cfg]' to printer.cfg if it is not already included."
else
    success "AFC-PN532-UART is already up to date."
fi
if [ "$INSTALL_MODE" != Current ] || [ "$packages_changed" -eq 1 ]; then
    info "Restart Klipper manually when the printer is idle."
fi
