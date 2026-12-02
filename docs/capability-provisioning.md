# Capability provisioning

`setup.sh` is the additive capability-driven installer. It does not replace
`bootstrap.sh`, which remains the supported ERSA installation and recovery
path.

The launcher requires Python 3.12 and can be directed to a specific
interpreter with `AUTOMATION_HARNESS_SETUP_PYTHON`. It is deliberately able to
start before the harness package is installed.

## Desired state

Configuration is versioned TOML. Start with
`provisioning/examples/core.toml` for headless work or
`provisioning/examples/desktop.toml` for the RHEL desktop profile. Relative
environment paths are resolved from the configuration file's directory. The
included examples intentionally place their managed venv and manifest beside
(not inside) a normal checkout, preserving source-tree safety.

The initial profiles are `core`/`headless`, `desktop`/`ersa-compatible`,
`development`, and `custom`. Capabilities are resolved in dependency order:
`desktop` requires `gtk`, and all optional capabilities require `core`.
Unknown fields, unsupported schema versions, unknown capabilities, direct
include/exclude conflicts, and excluded required dependencies are rejected.

## Plan review and provisioning

Use dry-run to validate the configuration and render the complete resolved
plan without creating files, locks, environments, or launching a GUI:

```bash
./setup.sh --config provisioning/examples/core.toml --dry-run
```

Provisioning execution, update/rollback transactions, and optional GUI/CLI
selection are being added incrementally. Core provisioning creates the selected
virtual environment, installs the harness without interactive package input,
qualifies the `automation-run` entry point, and atomically records a manifest.
The optional providers install their own dependencies or build their existing
in-tree agent artifact; Java build processes are protected from inherited Java
agent options.

`--update` requires the prior manifest to be owned by the current checkout and
to agree on the environment, system-site-packages policy, and resolved
capabilities. Capability changes are deliberately rejected during update until
incremental expansion has its own reconciliation path. Failures restore the
managed virtual environment and manifest snapshot. `--rollback --config PATH`
recovers a pending journal stored alongside the manifest; a pending journal
blocks ordinary mutations.

## Interactive selection

Run `./setup.sh --cli` (or `./setup.sh` when no config is supplied) to select
a profile, review the resolved plan, and provision immediately after explicit
confirmation. The chosen TOML is exported for later unattended use. By default
interactive configuration is stored under `~/.config/automation-harness` and
managed files under `~/.local/share/automation-harness`, so neither is placed
inside the checkout. Use `./setup.sh --gui` to require the optional Tkinter
selector; without `--gui`, unavailable Tkinter/display support emits a clear
terminal-fallback message. The GUI is intentionally not required for headless
RHEL installations.

Real RHEL 8.9/Python 3.12 host-package and live-desktop qualification remains
pending; a plan or import check is not reported as live qualification.
