#!/bin/sh
# Install sotoo for the current user (safe to re-run after `git pull`):
#   - ~/.local/bin/sotoo -> this repo's bin/sotoo
#   - ~/.config/sotoo/config.toml from config.example.toml (only if missing)
#   - Firefox native messaging host manifest
#   - a "sotoo settings" entry for Rofi (~/.local/share/applications)
#   - systemd user service, started with the graphical session
#
#   ./install.sh               install, or update and restart the service
#   ./install.sh --uninstall   remove all of the above except your config and log
#
# Doesn't touch your Rofi/Hyprland config: see README.md for the launcher bind.
set -eu

REPO=$(cd "$(dirname "$0")" && pwd -P)
BIN="$REPO/bin/sotoo"
UNIT="$REPO/systemd/sotoo.service"
LINK="$HOME/.local/bin/sotoo"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/sotoo"
DESKTOP="${XDG_DATA_HOME:-$HOME/.local/share}/applications/sotoo-settings.desktop"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"

say() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

service_active() { "$SYSTEMCTL" --user is-active --quiet sotoo.service; }

uninstall() {
    "$SYSTEMCTL" --user disable --now sotoo.service || true
    python3 "$BIN" firefox-host uninstall
    if [ -L "$LINK" ]; then
        rm "$LINK"
        say "removed $LINK"
    fi
    if [ -e "$DESKTOP" ]; then
        rm "$DESKTOP"
        say "removed $DESKTOP"
    fi
    say "kept $CONFIG_DIR and ~/.local/share/sotoo (delete them yourself if you want)"
}

check_deps() {
    python3 -c 'import gi; gi.require_version("Gtk", "4.0"); from gi.repository import Gtk' 2>/dev/null ||
        warn "GTK 4 for Python missing (pacman -S python-gobject gtk4): the daemon can't show prompts"
    [ -e /usr/lib/libgtk4-layer-shell.so ] ||
        warn "gtk4-layer-shell missing: the prompt will be a normal window instead of an overlay"
    command -v notify-send >/dev/null || warn "notify-send missing (libnotify): no time-budget reminders"
}

install_link() {
    mkdir -p "$(dirname "$LINK")"
    if [ -e "$LINK" ] && [ ! -L "$LINK" ]; then
        die "$LINK exists and isn't a symlink; move it away and re-run"
    fi
    ln -sfn "$BIN" "$LINK"
    say "linked $LINK -> $BIN"
}

install_config() {
    if [ -e "$CONFIG_DIR/config.toml" ]; then
        say "kept existing $CONFIG_DIR/config.toml"
    else
        mkdir -p "$CONFIG_DIR"
        cp "$REPO/config.example.toml" "$CONFIG_DIR/config.toml"
        say "wrote $CONFIG_DIR/config.toml"
    fi
}

install_desktop_entry() {
    mkdir -p "$(dirname "$DESKTOP")"
    cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Sotoo
Comment=Choose which apps and websites ask what you're opening them for
Exec=$LINK settings
Icon=preferences-system
Terminal=false
Categories=Settings;
EOF
    say "wrote $DESKTOP"
}

install_service() {
    if service_active; then
        "$SYSTEMCTL" --user daemon-reload
        "$SYSTEMCTL" --user restart sotoo.service
        say "restarted sotoo.service"
        return
    fi
    # A daemon started by hand (`sotoo daemon &`) owns the socket: hand over to systemd.
    if python3 "$BIN" status >/dev/null 2>&1; then
        pkill -x -f "/usr/bin/python3 $LINK daemon" || true
        say "stopped the sotoo daemon you started by hand"
    fi
    "$SYSTEMCTL" --user enable --now "$UNIT"
    say "enabled and started sotoo.service"
}

case "${1:-}" in
    --uninstall) uninstall ;;
    "")
        check_deps
        install_link
        install_config
        python3 "$BIN" firefox-host install
        install_desktop_entry
        install_service
        say "done. Status: sotoo status · logs: journalctl --user -u sotoo"
        ;;
    *) die "usage: $0 [--uninstall]" ;;
esac
