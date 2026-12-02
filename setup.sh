#!/usr/bin/env bash
# Standalone setup entry point. It must not import the harness before setup.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${AUTOMATION_HARNESS_SETUP_PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
    for candidate in python3.12 /usr/bin/python3.12; do
        command -v "$candidate" >/dev/null 2>&1 && { PYTHON="$(command -v "$candidate")"; break; }
    done
fi
[[ -n "$PYTHON" ]] || { echo "setup: Python 3.12 is required; set AUTOMATION_HARNESS_SETUP_PYTHON to its path" >&2; exit 2; }
"$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)' || {
    echo "setup: expected Python 3.12; found $($PYTHON --version 2>&1)" >&2; exit 2;
}
cd "$ROOT"
exec "$PYTHON" -m provisioning.cli "$@"
