# Runtime architectural isolation

## Baseline and migration

The original declarative runner selected the reference client by backend name,
created the process-global built-in step registry, and unconditionally imported
desktop pre-step screenshot collection. `TestContext` also installed JavaFX and
component retry integrations during import. These made a headless domain depend
on desktop implementation modules.

The runtime now composes a registry per `execute_plan` call (or accepts an
explicit one), invokes backend hooks for context configuration, preconditions,
and observational evidence, and has typed execution-scoped services. Legacy
`default_step_registry`, `AutomationServices`, `TestContext.reference`, and
desktop context accessors remain compatibility adapters.

## Extension contract

An extension supplies an `ExecutionBackend` (optionally through a
`BackendRegistry`/`BackendProvider`), one or more `ActionProvider`s, and
optional `ServiceKey`s. Providers register into the supplied `StepRegistry`;
duplicate action IDs fail deterministically. Services are single-assignment and
scoped to a single context. Backend `stop` always runs; a cleanup failure is
recorded separately and never replaces an earlier execution error.

`EvidenceProvider` is independently composable. Its collection failures are
published as unavailable artifacts; required failures stop the step. The legacy
desktop pre-step screenshot collector stays behind its backend compatibility
hook. Built-in desktop object validation is owned by `BuiltinActionProvider`,
whereas generic qualification performs only structural validation.

`automation_harness.examples.synthetic_domain` is the headless acceptance
fixture. It owns a synthetic resource, exposes it through a typed service,
registers a measurement action in an isolated catalog, and emits structured
measurement evidence without importing GTK, AT-SPI, X11, or Java agents.

Required `EvidenceArtifact`s are enforced by the common execution path and are
rendered by the normal HTML report. Cooperative backend cancellation is also
recorded and transitions unstarted nodes to `cancelled` before cleanup.

The CLI composition boundary accepts repeatable `--composition MODULE:FACTORY`
options. A factory returns `RuntimeComposition`, allowing an additive backend,
action provider, and evidence provider to execute through the ordinary
`automation-run test run` path. The synthetic fixture exposes
`automation_harness.examples.synthetic_composition:composition` as a headless
example. The pytest adapter accepts the matching repeatable
`--ah-composition MODULE:FACTORY` option, and the same synthetic domain is
exercised through both public execution interfaces.

Bundle manifests may declare an extension `backend.kind` when they also declare
`backend.composition` using the same `MODULE:FACTORY` syntax. Undeclared
application-launch backend kinds remain rejected, preserving the legacy safety
boundary.

## Qualification evidence and remaining limitation

The headless acceptance and regression suite is exercised in the current
environment. GTK authoring/viewer tests are skipped when PyGObject is absent;
live desktop/Swing/JOGL/JavaFX qualification requires a display, AT-SPI or Java
accessibility session, and the target applications, none of which are available
in this environment. `bootstrap.sh` is unchanged. Those target-environment
checks remain a release qualification activity, not an asserted success here.
