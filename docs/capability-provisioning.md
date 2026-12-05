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

Before a mutating run, setup checks available space for managed snapshots,
writability of each managed target's existing parent, and the host tools needed
by selected native or Java providers. The resulting preflight report is stored
in the successful manifest. Privilege is deliberately deferred to a provider:
core-only setup never requests elevated access, while a selected native
provider requests noninteractive authorized `sudo` only if it needs host RPMs.

Provisioning execution, update/rollback transactions, and optional GUI/CLI
selection share one engine and desired-state model. Core provisioning creates the selected
virtual environment, installs the harness without interactive package input,
qualifies the `automation-run` entry point, and atomically records a manifest.
The optional providers install their own dependencies or build their existing
in-tree agent artifact; Java build processes are protected from inherited Java
agent options.

`--update` uses the interactive default manifest when no selector is supplied;
use `--update --manifest PATH` to select another managed installation, or
`--update --config PATH` to validate the matching desired state. Both manifest
forms support `--dry-run` without mutation. Update requires the prior manifest
to be owned by the current checkout and to agree on the environment, system-site-packages policy, and resolved
capabilities. Capability changes are deliberately rejected during update until
incremental expansion has its own reconciliation path. Failures restore the
managed virtual environment, manifest snapshot, and any selected shared Java
agent build directories. `--rollback --config PATH`
recovers a pending journal stored alongside the manifest; a pending journal
blocks ordinary mutations. Advisory locks cover the checkout, managed venv,
manifest, and selected shared Java build directories; an orphaned lock file
does not block recovery after its owning process exits. A committed journal is
cleanup-only and is never restored.

Each successful manifest records the resolved capability set, observed platform
and interpreter, individual qualification outcomes, a fingerprint of the
packaging, provisioning, and Java-agent source inputs, and SHA-256 hashes of
selected Swing/JavaFX artifacts. It also records the actual installed Python
distribution versions observed from the managed venv. It records observed results; it is not a
reproducible dependency lock.

Qualification entries distinguish runtime import checks from display-backed
checks. Core verifies installed package metadata plus its entry point. Vision
uses the native provider's real Pillow framebuffer capture path. Java entries
record artifact presence, not unperformed target-JVM runtime compatibility.
GTK reports when its authoring smoke test was skipped for lack of a display,
and desktop reports whether its reference path ran using a supplied display or
the virtual-display contract.

## Interactive selection

Run `./setup.sh --cli` (or `./setup.sh` when no config is supplied) to select
a profile, review the resolved plan, and provision immediately after explicit
confirmation. The chosen TOML is exported for later unattended use. By default
interactive configuration is stored under `~/.config/automation-harness` and
managed files under `~/.local/share/automation-harness`, so neither is placed
inside the checkout. Use `./setup.sh --gui` to require the optional Tkinter
selector; without `--gui`, unavailable Tkinter/display support emits a clear
terminal-fallback message. The GUI is intentionally not required for headless
RHEL installations. After confirmation, the GUI runs the same engine on a
worker thread, displays provisioning and qualification progress, and offers
cancellation. Cancellation is honored between provider commands and restores
managed filesystem targets; it cannot safely interrupt an in-progress package
manager or compiler command.

Use the GUI's **Export TOML** action to save the selected profile and optional
capabilities without provisioning. That same TOML can then be passed to
`./setup.sh --config PATH` in unattended CI.

Terminal `SIGINT` and `SIGTERM` are handled through the same restoration path
after a transaction begins. Abrupt process termination or power loss may still
leave a journal; use `--rollback --config PATH` after inspecting its location
next to the configured manifest.

Real RHEL 8.9/Python 3.12 host-package and live-desktop qualification remains
pending; a plan or import check is not reported as live qualification.
