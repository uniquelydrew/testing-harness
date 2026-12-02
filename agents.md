# Agent implementation instructions — capability provisioning

## Objective and scope

Complete Phase 1, Part 1: environment setup and provisioning. Deliver an additive, capability-driven installer for the existing automation harness. Preserve existing ERSA functionality and deployment contracts. Manufacturing and Jupyter are anticipated consumers of the eventual domain-independent harness, not requirements to implement their runtime integrations on this branch. Do not refactor the execution core, desktop drivers, authoring workflows, plan formats, or object repository as part of this branch.

## Starting point

The branch contains provisioning/rhel-native.sh, an initial adapter sourcing the existing bootstrap helpers. The complete standalone Python provisioning prototype discussed previously is not committed. Implement or integrate it here; do not assume it already exists. Treat the adapter as unqualified until reviewed against the actual bootstrap and tested. Inspect the repository's existing packaging, build scripts, test conventions and CI before making changes.

## Non-negotiable compatibility requirements

- Keep bootstrap.sh unchanged. It remains the supported ERSA installation and recovery mechanism.
- Retain existing Java agent build paths, artifact names, runtime options and environment-variable contracts. Shared in-tree build artifacts are acceptable; if ERSA is affected, rerun bootstrap.sh. Do not engineer installation-scoped agent artifacts or a second Java build system.
- Preserve existing Python 3.12 and RHEL 8 deployment compatibility, public APIs, CLI commands, test data formats and existing runtime behavior.
- Do not overwrite the existing README or unrelated tests. Add dedicated provisioning documentation and tests. Do not commit generated virtual environments, build artifacts, host manifests, journals, logs or secrets.
- Keep changes additive and proportionate. Avoid speculative frameworks, broad package moves, new platform ports and unnecessary dependencies.

## Intended architecture

- Root setup.sh is a thin executable Bash launcher that locates a supported Python 3.12 interpreter (allow an explicit override), validates it, and delegates to a standalone Python provisioning engine. Provide actionable errors when prerequisites are absent; no harness import is required to launch setup.
- Python engine uses the standard library, including tomllib for TOML, json for observed environment manifests and subprocess for invoking approved platform/build operations.
- Separate configuration parsing, capability resolution, platform/provider execution, qualification, transaction handling, and presentation interfaces. A simple module structure is sufficient.
- GUI, interactive CLI and unattended config mode all use the same engine and configuration model. No installation logic belongs in the GUI.
- Initially qualify Linux/RHEL 8.9. Core-only setup must not depend on GTK, AT-SPI, X11, Java or a display.

## Invocation contract

- ./setup.sh — optional Tkinter component selector when available; provide a clear terminal alternative when Tkinter or a display is unavailable.
- ./setup.sh --cli — interactive terminal configuration and confirmation.
- ./setup.sh --config PATH — fully unattended desired-state provisioning.
- ./setup.sh --config PATH --dry-run — validate and resolve the plan without changing files, installing packages, creating locks or launching a GUI.
- ./setup.sh --update — refresh an existing setup-managed environment using its prior successful manifest; source changes are obtained independently by the user, never by setup.
- ./setup.sh --update --config PATH or --update --manifest PATH — select a specific existing installation; allow dry-run.
- ./setup.sh --rollback --config PATH — recover an interrupted transaction using its original configuration. Document recovery behavior and how to locate a pending journal.
- Validate mutually exclusive flags and configuration errors before mutations. Unattended modes must never prompt, including pip and sudo. Return nonzero exit codes on failed requested qualification.

## Configuration and component selection

Use a versioned TOML schema with selection.profile, selection.include, selection.exclude, and environment settings (Python interpreter, virtual environment path, manifest path, system-site-packages policy). Resolve relative paths consistently against the config directory; document defaults and override precedence. Reject unknown fields, unsupported versions, invalid types, conflicting selections and excluded required dependencies. Resolve dependencies deterministically.

Initial capabilities:
- core: harness package, Python runtime/venv and package consistency checks.
- pytest: optional test integration.
- gtk: GTK3 authoring, Cairo and PyGObject bindings.
- desktop: AT-SPI, D-Bus, X11 and desktop qualification; depends on gtk and core.
- vision: Pillow and screenshot qualification.
- swing: existing Java 8-compatible Swing/JOGL agent.
- javafx: existing JavaFX bridge agent.

Profiles: core/headless, desktop/ERSA-compatible, development and custom. Profiles are collections of capabilities, not distinct installation implementations. Each provider owns its prerequisites, provisioning and qualification. Add example TOML files for core and desktop, using separate setup-managed venvs by default. Support incremental capability expansion through an explicit, validated reconciliation path; until safe, reject changed capability sets on update with actionable guidance. Do not silently remove packages or capabilities. Jupyter and instrumentation providers may be future extensions; do not install them by default or implement speculative device support.

## RHEL native provisioning

Review provisioning/rhel-native.sh and bootstrap.sh together before relying on the adapter. Verify the source guard, variable initialization, helper signatures, working directories, error handling and actual output paths against the branch source. Reuse guarded bootstrap helpers where practical without invoking the legacy main routine; if a helper is too coupled, port only the needed logic with tests.

- GTK: install missing native runtime/build dependencies, verify matching Python 3.12 headers, and compile or repair pinned PyGObject and pycairo bindings as needed. Reuse established bootstrap ABI compatibility logic and package/version constraints. Verify actual GTK3 imports and authoring smoke test when a suitable display is available.
- Desktop: install missing AT-SPI, D-Bus and X11 client dependencies, adapt system pyatspi for Python 3.12 using existing bootstrap logic, verify native imports and X11 utilities; qualify the reference/live accessibility path using the appropriate real or virtual display and existing selftest contracts.
- Vision: reuse Pillow version/compatibility and framebuffer capture qualification; provision Xvfb where required by the selected qualification path.
- Java: use existing agent builders and verify actual output locations, archive contents, target JVM compatibility and runtime behavior where possible. Select Swing and JavaFX independently. Prevent inherited JAVA_TOOL_OPTIONS, JDK_JAVA_OPTIONS or _JAVA_OPTIONS from injecting agents into build JVMs. Preserve existing artifact and environment contracts; no per-installation agent artifact isolation.
- Install only required missing host packages, use approved existing repositories, avoid global Python installation, require root or noninteractive authorized sudo only when needed. Do not execute the entire installer as root merely to gain RPM privileges.
- Distinguish installed, runtime-available and authorized execution capabilities. A missing display, unavailable hardware, skipped check or mere import must not be reported as full live qualification.

## Updates, rollback and hardening

Implement refresh of the current checkout even when the harness package version has not changed. Resolve changed dependencies without indiscriminately upgrading everything. Never pull Git changes automatically. Validate previous successful manifest ownership, venv identity, capability selection and system-site-packages policy before modifying an existing environment.

Use recoverable filesystem transactions for updates and initial provisioning. Snapshot existing managed virtual environments, selected shared agent build directories and prior successful manifests. For initial installation, record absent targets and remove only transaction-created managed paths on failure. Preserve original venv paths to avoid breaking absolute console-script shebangs. Keep backups until commit/restoration is confirmed; preserve symlinks and permissions where practical.

Persist transaction state outside the managed paths with explicit snapshotting, active, committed and restored phases. Atomically write journal and manifest with appropriate flushing. Restore on failure, handled SIGINT/SIGTERM or failed required qualification. Retain failed diagnostics separately from the last successful manifest. Recovery must be retryable after partial restoration; committed transactions only need cleanup, not reversal. Block subsequent mutations while a pending journal exists. Advisory locks must prevent cooperating setup invocations from colliding on shared checkout/build paths, venvs and manifests. Validate target and backup paths, reject overlaps, source-tree destruction, unexpected symlink targets and unrelated venvs. Do not delete arbitrary files. Ensure child processes are stopped before restoring after handled failures.

Add preflight checks for interpreter, platform, packages/tools, privileges, write access, dependency conflicts and free space for snapshots. Add conservative fingerprint-based incremental updates for agent sources/build scripts/compiler identity and Python packaging inputs/dependencies. Skip work only when fingerprints and artifact qualification support reuse; support a deliberate refresh path if necessary. Do not mistake unchanged source hashes for successful qualification.

The transaction covers managed filesystem artifacts, not host RPMs, Git checkout changes, external caches or arbitrary build hook effects. Require inactive harness sessions and no concurrent legacy bootstrap or external installers. Do not promise atomic visibility to running consumers, power-loss durability, or rollback after successful commit. ERSA recovery through bootstrap.sh is acceptable. Document limitations, including abrupt termination and manual recovery.

## Manifest and UI

Keep desired TOML separate from generated JSON. Manifest records schema version, selected/resolved capabilities, installation paths, interpreter/platform, source revision or fingerprint, resolved dependency versions, agent artifact hashes, individual qualification outcomes and timestamps. Record actual results, including failed/not attempted/skipped checks and their reasons. Do not claim it is a reproducible dependency lock unless dependency resolution is actually locked. Maintain any existing environment exports needed for selected desktop workflows without changing the legacy bootstrap contract.

Tkinter UI should provide profiles, checkboxes, dependency-aware selection, installation location, resolved-plan review, confirmation, progress/logging and qualification feedback. Allow exporting the chosen TOML for subsequent unattended CI execution. Keep GUI optional and avoid blocking the UI event loop during provisioning; handle cancellation through the same transaction contract. CLI must remain usable without Tkinter.

## Implementation sequence

1. Inspect existing bootstrap, adapter, packaging, agent builds and tests; establish the current regression baseline. Commit the complete setup launcher, engine, config examples, transaction code and documentation rather than leaving an orphaned shell adapter.
2. Implement and test core/headless provisioning and unattended dry-run. Confirm core does not pull desktop dependencies; adjust packaging only where demonstrated necessary without breaking existing installs.
3. Complete and verify RHEL GTK, desktop and vision providers, independent agent providers and pytest selection. Reuse established compatibility logic.
4. Complete initial-install transactions, update/recovery, preflight and incremental refresh. Audit failure paths, concurrency, path safety and qualification semantics.
5. Finish GUI config export, progress and feedback. Add user documentation and reproducible example invocations.
6. Run regression and deployment qualification, fix failures, record exact evidence and remaining blockers. Keep implementation commits focused and publish to this feature branch.

## Verification and completion criteria

Add automated tests for schema validation, deterministic dependency resolution, excluded dependency conflicts, profile selection, path resolution, no-mutation dry-run, noninteractive execution, selected provider invocation, manifest contents, unchanged-version update, fingerprint invalidation, first-install failure cleanup, update failure rollback, interrupted recovery, partial restore retry, committed cleanup, lock contention, symlink/path safety, insufficient disk/privileges and required qualification failures. Include fault injection and mocked host package/build commands; do not require root or actual RPM installation in unit tests. Run shell syntax, Python compilation, repository lint and existing automated regression suite using the supported interpreter when available.

Demonstrate a clean RHEL 8.9/Python 3.12 headless install, a desktop/ERSA-compatible install including both agents, individual capability selection, update following code changes, failed update recovery, and existing authoring/capture/playback/pytest workflows. Compare legacy bootstrap behavior and preserve it unchanged. If real RHEL, Java, display or ERSA environments are unavailable, explicitly report qualification as pending rather than passing. Prior prototype unit tests are not proof of actual environment qualification.

Phase 1, Part 1 is complete only when the complete provisioning implementation is committed, documented, regression-tested and qualified on the intended environments. Do not expand into manufacturing device integration, Jupyter clients or runtime architecture refactoring until this provisioning milestone is established.

## Working and publishing conventions

Work on feature/capability-provisioning. Inspect current branch state before edits; do not reset unrelated work. Keep main untouched. Use small reviewable commits, and publish the feature branch. Report files changed, verification performed, failures, outstanding environmental blockers and any departures from these instructions. Do not merge into main without separate authorization.
