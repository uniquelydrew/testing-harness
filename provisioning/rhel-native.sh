#!/usr/bin/env bash
# Capability adapter. Reuse the guarded legacy bootstrap helpers without running main.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $# == 3 ]] || { echo 'usage: rhel-native.sh CAPABILITY VENV SYSTEM_PYTHON' >&2; exit 2; }
export AUTOMATION_HARNESS_VENV="$2" AUTOMATION_HARNESS_PYTHON="$3"
source "$ROOT/bootstrap.sh"
# Never prompt for privilege escalation in unattended provisioning.
as_root() { if [[ "$EUID" == 0 ]]; then "$@"; else sudo -n "$@"; fi; }
install_missing() {
    local missing=() p
    for p in "$@"; do rpm -q "$p" >/dev/null 2>&1 || missing+=("$p"); done
    if ((${#missing[@]})); then dnf_install "${missing[@]}" || die 'Required RPM installation failed; check approved repositories and privileges'; fi
    for p in "$@"; do rpm -q "$p" >/dev/null 2>&1 || die "Missing required RPM: $p"; done
}
load_host
verify_python
case "$1" in
    gtk)
        install_missing gtk3
        py="$VENV_DIR/bin/python"
        if ! "$py" -c 'import cairo, gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' >/dev/null 2>&1; then
            install_missing gcc pkgconf-pkg-config cairo-devel cairo-gobject-devel gobject-introspection-devel glib2-devel libffi-devel
            python_headers_available "$py" || install_missing python3.12-devel
            python_headers_available "$py" || die 'Matching Python development headers unavailable'
            native_binding_build_prerequisites_available || die 'Native build prerequisites unavailable'
            "$py" -m pip --isolated --no-input install setuptools wheel
            "$py" -c 'import cairo' >/dev/null 2>&1 || "$py" -m pip --isolated --no-input install "pycairo==$PYCAIRO_VERSION"
            "$py" -c 'import gi' >/dev/null 2>&1 || "$py" -m pip --isolated --no-input install --no-build-isolation "PyGObject==$PYGOBJECT_VERSION"
        fi
        "$py" -c 'import cairo, gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk'
        if [[ -n "${DISPLAY:-}" ]]; then "$VENV_DIR/bin/automation-author" --smoke-test; fi
        ;;
    desktop)
        install_missing python3-pyatspi at-spi2-core at-spi2-atk dbus-x11 xorg-x11-xauth xorg-x11-utils
        install_pyatspi_from_system || die 'Python 3.12 AT-SPI compatibility preparation failed'
        native_python_bindings_available || die 'GTK/AT-SPI import qualification failed'
        verify_x11_client_tools
        if [[ -z "${DISPLAY:-}" ]]; then install_missing xorg-x11-server-Xvfb; fi
        ;;
    vision)
        install_required_pillow
        if [[ -z "${DISPLAY:-}" ]]; then install_missing xorg-x11-server-Xvfb; fi
        verify_pillow_screen_capture
        ;;
    *) die "Unknown native capability: $1" ;;
esac
