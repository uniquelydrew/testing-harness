# Agent implementation instructions — runtime architectural isolation

## Objective

Complete Phase 1, Part 2 of the harness evolution: isolate the runtime execution architecture from desktop-specific dependencies. The result must be a general-purpose test automation core with backward-compatible desktop and reference implementations. Phase 1, Part 1 (capability provisioning) is the foundation inherited from main. Do not redesign that subsystem or implement manufacturing integrations on this branch.

The defining acceptance criterion is that a developer can introduce a new automation domain additively, without modifying the core execution engine, context implementation, built-in action registry, or existing domain implementations.

## Scope and constraints

- Work on feature/runtime-architectural-isolation, based on main. Inspect the actual baseline and existing test results before changes.
- Preserve existing ERSA behavior, CLI entry points, plan/project/registry/object repository formats, public import paths, authoring, capture, recording, playback, Swing/JOGL and JavaFX integration, pytest integration, reference fixtures, and reporting. Existing test data must not need migration.
- Keep bootstrap.sh unchanged and retain the capability provisioning contracts from main. The core/headless profile must operate without GTK, AT-SPI, X11, Java agents or a graphical session.
- Prefer composition, explicit dependency injection and small interfaces to inheritance hierarchies, global state or speculative frameworks. Preserve compatibility through narrow adapters rather than maintaining duplicate execution engines.
- Do not implement real manufacturing equipment drivers, MES integration, Jupyter integration, instrument resource repositories, new authoring GUIs, or device-specific protocols. Requirements for those integrations are not yet established.
- Do not perform broad unrelated refactors or change existing desktop behavior merely to simplify the new architecture.

## Baseline investigation

Inspect the current implementation before designing changes; file names below are starting points, not assumptions that the baseline has remained unchanged:

- automation_harness/backends/base.py and concrete backend implementations.
- automation_harness/core/test_context.py, services.py, step_registry.py, script_steps.py and test_plan.py.
- automation_harness/runner/plan_execution.py and pre_step_evidence.py.
- automation_harness/models/step_evidence.py, reporting, result models, CLI, pytest adapter, authoring and object repository consumers.
- Packaging and provisioning core/headless profile, existing tests, and CI.

Trace the actual execution lifecycle, backend selection, imports, service acquisition, action registration, validation, resource ownership, evidence creation, reporting, and termination. Identify backend-name conditionals, desktop dependencies imported by the generic path, mutable global registry state, domain-specific validation, and compatibility boundaries. Record the baseline and a concise migration strategy in dedicated documentation.

## 1. Domain-independent execution

Establish a single generic plan execution path. Sequencing, parameter resolution, variable/state handling, assertions, cancellation, error propagation, lifecycle orchestration and result aggregation belong to the common runtime.

Backend-specific capabilities, initialization, connection checks, preflight, health checks, execution resources, risk authorization, evidence collection and cleanup belong behind explicit extension contracts. Reuse and evolve the existing ExecutionBackend abstraction rather than inventing a parallel backend architecture.

Move backend-specific dispatch out of the core runner into backend implementations or a composition root. Core execution must not branch on reference, gtk-demo, live-desktop, synthetic or any future backend name. Built-in backend registration belongs outside generic execution; support explicit registration of additional providers. Preserve existing backend identifiers and entry points through compatibility adapters.

Define lifecycle ordering and ownership. Resources acquired for an execution must be released on successful execution, validation failure, initialization failure, action failure, assertion failure, cancellation and cleanup failure. Preserve the original failure when cleanup also fails; report cleanup failures separately. Do not initialize unnecessary desktop resources during headless execution.

Preserve existing capability/risk enforcement. No domain may bypass authorization or required preflight merely by using a custom provider.

## 2. Composable execution context and services

Evolve TestContext into a domain-independent execution context or a backward-compatible facade over a generic composed context. Explicitly distinguish execution-scoped state, backend resources, project-scoped configuration and shared dependencies.

Provide a typed, extensible service resolution mechanism through which a backend or action provider can expose its own interfaces and implementations without adding fields or conditional logic to the generic context. Avoid untyped arbitrary attribute injection and service-name collisions. Define missing-service and duplicate-registration behavior and ownership/lifetime rules.

Retain existing desktop/reference service contracts through adapters or legacy accessors. New providers must not require importing desktop service implementations or adding their service types to a fixed core dataclass.

Ensure isolation between concurrent or sequential executions, projects, and long-lived host processes. Do not leak per-run resources, state, or provider registrations across execution boundaries.

## 3. Extensible action registration and validation

Provide explicit, independently composable action providers. Each provider should be able to register actions, parameter schemas, required capabilities, validation rules, and execution handlers without modifying core registry code.

Separate built-in action registration from registry infrastructure. Define registry scope and lifetime (provider/project/execution as appropriate), deterministic resolution, duplicate identifier handling, and script-backed action registration isolation. Avoid implicit mutation of a process-global registry when loading a project or executing a plan. Retain a compatibility default for existing callers where necessary, without allowing it to contaminate independently scoped executions.

Separate generic structural plan validation from domain-specific semantic validation. Generic validation must not assume desktop objects, windows or actions. Domain-specific validation should be provided by the relevant action/resource/provider contracts. Preserve existing validation behavior for existing plans.

Keep existing action identifiers, serialization and script manifest contracts. Verify script input/output resolution, capability checks, timeouts, risk metadata and error handling continue to work.

## 4. Generalized evidence and results

Define a common evidence contract that can represent screenshots, accessibility metadata, numerical measurements, structured data, generated files and other domain-specific artifacts without forcing them through desktop-specific fields.

Distinguish action execution status, assertion or evaluation outcome, evidence availability, and whether the evidence is observational or authoritative for an assertion. A required measurement or required evidence that is missing or invalid must not silently produce a passing result.

Provide extensible evidence collection and rendering through provider interfaces. Core reporting should aggregate common metadata and outcomes without understanding every domain-specific evidence type. Preserve existing screenshot/pre-step evidence behavior, report formats and existing report consumers through compatible representations or adapters.

Avoid collecting screenshots or importing desktop evidence collectors unless the selected provider explicitly requests them. Test structured measurement results, units/metadata where appropriate, required-evidence failure, collection failure, and compatibility with existing reports. Do not build a manufacturing-specific measurement system.

## 5. Demonstrate architectural independence

Implement a deliberately small synthetic non-desktop domain as an acceptance fixture, not a production manufacturing backend.

It must register a backend, at least one independently defined service and action provider, acquire and release a synthetic resource, execute a normal test plan through the same public execution path as existing domains, resolve parameters and assertions, produce structured measurement evidence, and generate a normal report. Include a passing test and failing assertions, missing capabilities/services, and failure/cleanup paths.

Run this fixture in a core/headless environment without GTK, AT-SPI, X11, Java agents or a display. Verify that those dependencies are not imported by the generic execution path. The fixture must be additively implemented outside the generic execution engine, generic context, built-in action registration and existing domain implementations. Registration may occur at an explicit composition boundary or through a supplied registry, not via a hard-coded synthetic branch in core.

Demonstrate two independently scoped providers or executions in the same Python process, including overlapping action identifiers in isolated registries, with no state or registration leakage. The synthetic example should remain sufficiently simple that it demonstrates the extension contract rather than imposing a design for future manufacturing equipment.

## 6. Compatibility and regression requirements

Maintain existing desktop and reference execution paths using the same generic runtime. Use adapters for old TestContext accessors, registry APIs and evidence models as needed. Preserve existing import paths and serialized artifacts; do not require test data migration.

Run existing regression tests and add focused contract tests for backend registration and lifecycle, service resolution and scope, independent action registration, structural/domain validation, capability/risk enforcement, cancellation, cleanup, required evidence, reporting, and headless imports. Exercise CLI and pytest execution through the common path. Verify existing desktop authoring, capture, recording, playback, agents and reports in a qualified target environment where available.

Do not remove, weaken or skip existing tests merely to achieve a passing suite. If a test must be corrected because its existing assumptions are invalid, document the reason and provide equivalent or stronger coverage. Distinguish unit, synthetic, reference and live ERSA evidence. If a live environment is unavailable, record the qualification blocker instead of asserting success.

## Implementation sequence

1. Establish baseline, inventory dependency boundaries and document compatibility contracts.
2. Extract generic execution lifecycle and backend registration/composition while preserving existing backend behavior.
3. Introduce scoped service composition and action registration with legacy adapters; separate structural and provider validation.
4. Generalize evidence and evaluation contracts; preserve existing reporting and desktop evidence behavior.
5. Add the independently implemented synthetic domain and demonstrate end-to-end headless execution, failure handling and scope isolation.
6. Run regression and target-environment qualification, remediate defects, document extension contracts and acceptance evidence, and audit generic runtime imports and backend-specific conditionals.

Use focused, reviewable commits and keep main untouched. The implementation order can be adjusted to maintain a functioning baseline, but do not leave duplicate permanent execution paths or half-migrated compatibility contracts.

## Completion gate

Phase 1, Part 2 is complete when:

- A new backend, service, action and evidence provider can be added without modifying the generic runtime or existing domain implementations.
- The synthetic domain passes end-to-end headless acceptance tests using the normal execution and reporting interfaces.
- Generic execution has no built-in backend-name dispatch and no mandatory desktop imports.
- Services, registries and execution resources have explicit lifetimes and demonstrated isolation and cleanup.
- Existing plans and workflows remain compatible and regression/qualification evidence is documented.
- Remaining limitations and any unavailable environmental qualification are explicitly reported.

Publish the feature branch and prepare it for review. Do not merge into main or commence manufacturing/MES/Jupyter integration without separate authorization.
