# Capability provisioning verification record

This record distinguishes executed evidence from work that still needs a
specific target environment. It is not a dependency lock or a claim that every
future host has been qualified.

## Executed evidence

- Provisioning unit suite: 34 passing tests after the qualification-status
  changes. The suite covers schema and selection validation, dry-run behavior,
  transactions, interruption recovery, agent-build recovery, preflight failure
  paths, incremental agent reuse, and provider command selection.
- Shell syntax: `bash -n setup.sh provisioning/rhel-native.sh bootstrap.sh`.
- RHEL route VM: RHEL 8.10 with Python 3.12.16. Core and desktop updates ran
  successfully from the published feature branch.
- Desktop update selected and qualified `core`, `gtk`, `pytest`, `desktop`,
  `vision`, `swing`, and `javafx`. The desktop reference selftests passed 8
  regression and 3 reference-UI tests.
- A full repository suite on the managed desktop venv passed 932 tests with 14
  explicitly skipped GTK-display tests. The skipped tests require an available
  GTK display, not an importable GTK runtime.
- A second unchanged desktop update reused the verified Swing and JavaFX
  artifacts while requalifying them. The manifest records their hashes,
  installed dependency versions, and observed preflight results.
- `--update --manifest PATH` was exercised against the managed core manifest
  and retained `/home/codex/.automation-harness-core-venv`.

## Outstanding environment evidence

- The supplied route VM is RHEL 8.10, not the requested RHEL 8.9 clean-host
  target. A clean RHEL 8.9 headless and desktop install remains to be run on an
  actual 8.9 host.
- GTK runtime imports are qualified on the VM, but authoring smoke was skipped
  on the noninteractive SSH update because it had no selected display. Desktop
  reference qualification ran using the virtual-display contract. A visible
  authoring smoke run on an available desktop display remains separate evidence.
- A display-backed attempt against the route VM's VNC `:1` session reached the
  GTK authoring smoke but failed the reference UI suite's
  `test_synthetic_track_is_visible_in_real_framebuffer` check (2 passed, 1
  failed). The VNC viewer and its framebuffer screenshot were black at the
  time. The failed transaction restored the prior virtual-display-qualified
  manifest. This is evidence that the VNC framebuffer must be repaired before
  treating that session as a live-vision qualification target.
- The transaction covers managed venvs, manifests, and selected shared agent
  build directories. It does not roll back host RPMs, source checkout changes,
  external caches, or arbitrary build-hook side effects. Power loss and
  unhandled termination may require the documented `--rollback` recovery.
