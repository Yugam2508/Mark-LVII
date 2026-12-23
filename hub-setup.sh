#!/usr/bin/env bash
# Makes a Raspberry Pi (or any small Debian or Ubuntu computer that stays on) the JARVIS hub, without a screen.
#
#     curl -fsSL https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/hub-setup.sh | bash
#
# Run it as your normal user, on the Pi itself or over ssh. It asks for your sync passphrase once. What it does:
#   1. Installs git and Python's venv, and downloads JARVIS to ~/jarvis with its own Python packages.
#   2. Signs in to GitHub (a code to type in any browser) and brings settings and AC codes over from your PCs
#      (device sync, encrypted with your passphrase). Without the sign-in it can read them, but your PCs don't hear back.
#   3. Installs the service "jarvis-hub": starts at boot, starts again when it stops or hangs.
#   4. Offers Tailscale, so that your phone reaches the hub from outside.
#   5. Offers to take the home over: the present hub hands over its routines and timers, and stops running them.
# At four in the morning the hub updates itself, and goes back when the new version doesn't load
# (switch: box.auto_update in the settings). Running this again repairs and updates it.
#
#     bash hub-setup.sh --undo      stops the service and takes it off this computer; ~/jarvis stays
#
# Options: --yes (no questions: usual answers, no take-over), --take-over, --no-take-over, --no-sync, --no-tailscale
set -euo pipefail

main() {
REPO="${JARVIS_REPO:-https://github.com/Yugam2508/Mark-LVII.git}"
BRANCH="${JARVIS_BRANCH:-main}"
DIR="${JARVIS_DIR:-$HOME/jarvis}"
UNIT=/etc/systemd/system/jarvis-hub.service
YES=0 UNDO=0 TAKE=ask SYNC=1 TAIL=ask
for a in "$@"; do case "$a" in
    --undo) UNDO=1 ;; --yes) YES=1 ;; --take-over) TAKE=yes ;; --no-take-over) TAKE=no ;;
    --no-sync) SYNC=0 ;; --no-tailscale) TAIL=no ;;
    *) echo "Unknown option $a"; exit 2 ;;
esac; done

say()  { printf '\n>> %s\n' "$*"; }
fail() { printf '\nX  %s\nNothing of yours was deleted. Run the same command again when that is fixed.\n' "$*"; exit 1; }
SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=""
# Under "curl | bash" the script itself is the input, so questions go to the terminal.
TTY=0; { : </dev/tty; } 2>/dev/null && TTY=1
ask() {                      # ask "question" (yes when the answer is empty)
    [ "$YES" = 1 ] || [ "$TTY" = 0 ] && return 1
    local r; read -r -p "   $1 (Y/n) " r </dev/tty; [[ -z "$r" || "$r" =~ ^[Yy] ]]
}

if [ "$UNDO" = 1 ]; then
    say "Taking the hub off this computer"
    $SUDO systemctl disable --now jarvis-hub 2>/dev/null || true
    $SUDO rm -f "$UNIT"; $SUDO systemctl daemon-reload
    if [ -x "$DIR/.venv/bin/python" ]; then (cd "$DIR" && .venv/bin/python -m core.hub_role off) || true; fi
    echo "   Done. $DIR is still here. If it was the hub, say \"this PC is my hub\" on the PC that should run the home."
    exit 0
fi

command -v apt-get >/dev/null || fail "This needs Raspberry Pi OS, Debian or Ubuntu."
command -v systemctl >/dev/null || fail "This system has no systemd, so nothing could start JARVIS at boot."
command -v tailscale >/dev/null && TAIL=no

say "Installing git and Python"
$SUDO apt-get update -qq || fail "The package list could not be read. Is the internet there?"
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git curl python3-venv >/dev/null || fail "git and python3-venv did not install."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "This system's Python is older than 3.11. Install the current Raspberry Pi OS."

say "Downloading JARVIS to $DIR"
if [ -d "$DIR/.git" ]; then
    git -C "$DIR" fetch --quiet origin "$BRANCH" || fail "GitHub did not answer."
    git -C "$DIR" merge --ff-only --quiet FETCH_HEAD || fail "Files in $DIR were changed by hand, so it was not updated."
else
    [ -e "$DIR" ] && fail "$DIR exists already and isn't JARVIS. Move it away, or choose another folder: JARVIS_DIR=~/other"
    git clone --quiet --single-branch --branch "$BRANCH" "$REPO" "$DIR" || fail "The download failed."
fi
cd "$DIR"
[ -x .venv/bin/python ] || python3 -m venv .venv
say "Installing its packages (a few minutes on a Raspberry Pi)"
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements-hub.txt || fail "The packages did not install."
.venv/bin/python -m core.box check || fail "JARVIS does not load here."

if [ "$SYNC" = 1 ]; then
    say "Bringing your settings and AC codes over"
    if [ "$TTY" = 1 ]; then
        if ! git config --global --get-regexp '^credential\.' >/dev/null &&
           ask "Sign in to GitHub, so that changes made here reach your PCs? (a code to type in any browser)"; then
            { $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq gh >/dev/null &&
              gh auth login --hostname github.com --git-protocol https --web </dev/tty && gh auth setup-git; } ||
                echo "   That didn't work. Later: gh auth login, then gh auth setup-git"
        fi
        until .venv/bin/python -m core.box join </dev/tty; do
            ask "Try again?" || { echo "   Left out. Later: cd $DIR && .venv/bin/python -m core.box join"
                                   [ "$TAKE" = ask ] && TAKE=no; break; }
        done
    else
        echo "   Left out, there is nobody to ask. Later: cd $DIR && .venv/bin/python -m core.box join"
        [ "$TAKE" = ask ] && TAKE=no
    fi
fi

if [ "$TAIL" = ask ] && ask "Install Tailscale (free), so that your phone reaches the hub from outside?"; then
    curl -fsSL https://tailscale.com/install.sh | $SUDO sh && $SUDO tailscale up || echo "   That didn't work; go on without it for now."
fi

say "Starting it, now and at every boot"
$SUDO tee "$UNIT" >/dev/null <<UNIT_END
[Unit]
Description=JARVIS home hub
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=0

[Service]
Type=notify
User=$(id -un)
WorkingDirectory=$DIR
ExecStart="$DIR/.venv/bin/python" -u -m core.box
Restart=always
RestartSec=10
TimeoutStartSec=180
TimeoutStopSec=30
WatchdogSec=180
NoNewPrivileges=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
UNIT_END
$SUDO systemctl daemon-reload
$SUDO systemctl enable --quiet jarvis-hub
$SUDO systemctl restart jarvis-hub || fail "It did not start. What it said: journalctl -u jarvis-hub -n 50"

if ! .venv/bin/python -m core.box status | grep -q "This is the hub"; then
    if [ "$TAKE" = yes ] || { [ "$TAKE" = ask ] && ask "Make this the hub now? The present one, if any, hands the home over and has to be on."; }; then
        .venv/bin/python -m core.box take-over || true
    else
        echo "   Not the hub yet. When you want it: cd $DIR && .venv/bin/python -m core.box take-over"
    fi
fi

say "How it stands"
.venv/bin/python -m core.box status
echo
.venv/bin/python -m core.box pair || true
printf '\n   Phones that were linked to the old hub follow by themselves.\n   What it says: journalctl -u jarvis-hub -f\n   To take it off again: bash %s/hub-setup.sh --undo\n' "$DIR"
}

main "$@"
