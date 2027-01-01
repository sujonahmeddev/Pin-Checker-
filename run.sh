#!/usr/bin/env bash
# One-command launch for PinCracker-Termux.
set -e

cd "$(dirname "$0")"

# Keep Android awake while the search runs (non-fatal outside Termux).
if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock >/dev/null 2>&1 || true
fi

exec python pincracker.py "$@"
