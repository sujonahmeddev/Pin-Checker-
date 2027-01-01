#!/usr/bin/env bash
# One-command install for PinCracker-Termux. Safe to re-run anytime.
#
# Works in two ways:
#   1. Curl one-liner (no checkout needed): this script clones the repo itself.
#   2. Inside an existing checkout: ./install.sh
set -e

REPO_URL="https://github.com/sujonahmeddev/Pin-Checker-.git"
REPO_DIR="$HOME/Pin-Checker-"

warn() { printf '[WARN] %s\n' "$*"; }
ok()   { printf '[OK]   %s\n' "$*"; }

printf '\n=== PinCracker-Termux installer ===\n\n'

# --- Termux check (mandatory) ---
if ! command -v pkg >/dev/null 2>&1; then
    echo "This installer must be run inside Termux on Android."
    echo "Install Termux from F-Droid (https://f-droid.org/packages/com.termux/)"
    echo "or from https://github.com/termux/termux-app/releases, then re-run the installer."
    exit 1
fi
ok "Termux detected."

# --- Bootstrap: fetch the repo when this script is not inside a checkout ---
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || echo "")"
if [ ! -f "$SCRIPT_DIR/pincracker.py" ]; then
    printf '[STEP] Downloading PinCracker-Termux into %s...\n' "$REPO_DIR"
    pkg install -y git || { echo "Could not install git. Check your network and run again."; exit 1; }
    if [ -d "$REPO_DIR/.git" ]; then
        git -C "$REPO_DIR" pull --ff-only || warn "Could not update the existing checkout; using it as-is."
    else
        git clone --depth 1 "$REPO_URL" "$REPO_DIR"
    fi
    exec bash "$REPO_DIR/install.sh" "$@"
fi
cd "$SCRIPT_DIR"

# --- System packages ---
printf '[STEP] Updating package lists and upgrading installed packages...\n'
pkg update -y && pkg upgrade -y || warn "pkg update/upgrade had an issue; continuing."

printf '[STEP] Installing python, android-tools (adb) and git...\n'
pkg install -y python android-tools git || warn "pkg install had an issue; continuing."

# Cable auto-detect uses termux-usb, which ships in the termux-api package.
printf '[STEP] Installing termux-api (enables automatic cable detection)...\n'
pkg install -y termux-api || warn "termux-api not installed; cable detection falls back to adb and sysfs probes. Also install the Termux:API app from F-Droid."

# --- Python dependencies ---
printf '[STEP] Installing Python dependencies from requirements.txt...\n'
if command -v pip >/dev/null 2>&1; then
    pip install -r requirements.txt || warn "pip install failed — the tool still runs in plain-text mode without rich."
else
    warn "pip not found; skipping Python dependencies (plain-text fallback still works)."
fi

# --- Working folders (state holds progress, logs holds attempts and archives) ---
printf '[STEP] Creating state/ and logs/ folders...\n'
mkdir -p state logs logs/archive
ok "state/, logs/ and logs/archive/ are ready."

# --- Storage permission (optional, non-fatal) ---
printf '[STEP] Requesting shared storage access (optional)...\n'
termux-setup-storage || warn "termux-setup-storage skipped/failed; not required for this tool."

# --- Wake lock (optional, non-fatal) ---
printf '[STEP] Acquiring Termux wake lock so long runs are not killed...\n'
if termux-wake-lock; then
    ok "Termux wake lock acquired — Android will not suspend this session."
else
    warn "termux-wake-lock unavailable; keep the screen on manually during long runs."
fi

# --- Make launchers executable ---
chmod +x install.sh run.sh pincracker.py || warn "Could not chmod scripts; run 'python pincracker.py' directly."

# --- Verify adb (informational; adb is only needed for Mode A) ---
printf '[STEP] Verifying adb...\n'
if adb version; then
    ok "adb is ready."
else
    warn "adb version failed; check 'pkg install android-tools' and see the README."
fi

# --- Self-test (must be the last step) ---
printf '\n[STEP] Running the self-test (8 checks)...\n\n'
if python pincracker.py --self-test; then
    printf '\n\033[1;32m✓ Installation verified — run %s/run.sh\033[0m\n' "$SCRIPT_DIR"
else
    printf '\n[FAIL] Self-test reported a failure. Fix the items above, then run:\n'
    printf '       %s/run.sh --self-test\n' "$SCRIPT_DIR"
    exit 1
fi
