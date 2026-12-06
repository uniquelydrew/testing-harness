from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path
from typing import Any, Mapping, TYPE_CHECKING

if TYPE_CHECKING:
    from automation_harness.core.compiler import CompiledTest

from automation_harness.backends.base import ExecutionBackend
from automation_harness.core.completion import await_step_completion
from automation_harness.core.component_repository import ComponentRepository, ComponentRepositoryError
from automation_harness.core.reusable_step_expansion import expand_reusable_steps
from automation_harness.core.reusable_steps import ReusableStepDefinition
from automation_harness.core.extensions import ActionProvider, BuiltinActionProvider, EvidenceProvider, compose_step_registry, provider_validation_issues
from automation_harness.core.step_registry import StepRegistry
from automation_harness.core.test_context import TestContext
from automation_harness.core.test_plan import ManagedExecutionQueue, repository_from_plan, validate_plan, validate_plan_components, validate_plan_execution
from automation_harness.core.variables import VariableRef, VariableStore
from automation_harness.models.plan import PlanVariableRef, StepStatus, TestPlan
from automation_harness.models.run import RunResult, utc_now
from automation_harness.reporting.artifacts import RunArtifacts
from automation_harness.reporting.html_report import render_html_report
from automation_harness.core.repository_preparation import RepositoryQualifier, RepositoryResolver


def compose_execution_repository(
    plan: TestPlan, live_repository: ComponentRepository | None = None,
) -> ComponentRepository:
    """Compatibility facade for canonical linked repository preparation."""
    return RepositoryResolver().resolve(plan, canonical_repository=live_repository).repository


def qualify_plan(plan, *, component_repository=None, reusable_steps=None, registry=None,
                 backend_capabilities=None, allowed_step_risks=None):
    """Shared authoring/runtime plan and repository qualification contract."""
    prepared = RepositoryQualifier().qualify(
        plan, canonical_repository=component_repository, reusable_steps=reusable_steps, registry=registry,
        backend_capabilities=backend_capabilities, allowed_step_risks=allowed_step_risks,
    )
    return prepared.plan, prepared.repository, list(prepared.issues)


def execute_plan(
    plan: TestPlan,
    backend: ExecutionBackend,
    *,
    runs_dir: Path,
    variable_overrides: Mapping[str, object] | None = None,
    component_repository: ComponentRepository | None = None,
    compiled_artifact: "CompiledTest | None" = None,
    reusable_steps: Mapping[str, ReusableStepDefinition] | None = None,
    execution_mode: str | None = None,
    source_plan_path: Path | None = None,
    registry: StepRegistry | None = None,
    action_providers: tuple[ActionProvider, ...] = (),
    evidence_providers: tuple[EvidenceProvider, ...] = (),
) -> RunResult:
    """Execute a validated declarative or compiled TestPlan using installed steps.

    User-authored Registry Steps remain explicit in persisted Test Plans. When their
    definitions are supplied here, they are expanded into deterministic primitive calls
    before structural/runtime validation and queue construction.
    """

    artifacts = RunArtifacts.create(runs_dir, plan.name)
    result = RunResult(
        run_id=artifacts.root.name,
        backend=backend.name,
        bundle=plan.name,
        source_plan_path=str(Path(source_plan_path).resolve()) if source_plan_path is not None else None,
        started_at=utc_now(),
        artifact_dir=artifacts.root,
    )
    recorder = artifacts.recorder()
    recorder.record(
        "plan_run_started",
        plan=plan.name,
        backend=backend.name,
        compiled_artifact_sha256=compiled_artifact.digest if compiled_artifact else None,
    )

    # A caller-supplied catalog is execution-scoped.  The legacy catalog is
    # copied so project execution cannot mutate process-global registrations.
    using_compatibility_catalog = registry is None
    registry = registry or compose_step_registry(*action_providers)
    active_action_providers = ((BuiltinActionProvider(),) if using_compatibility_catalog else ()) + action_providers
    initial_variables = dict(plan.variables)
    if variable_overrides:
        initial_variables.update(variable_overrides)
    runtime_plan = TestPlan(
        name=plan.name,
        version=plan.version,
        variables=initial_variables,
        steps=plan.steps,
        objects=plan.objects,
        step_definitions=plan.step_definitions,
        execution_mode=plan.execution_mode,
    )
    try:
        runtime_plan = expand_reusable_steps(runtime_plan, reusable_steps) if reusable_steps else runtime_plan
        if reusable_steps:
            recorder.record(
                "reusable_steps_expanded",
                authored_step_count=len(plan.steps),
                executable_step_count=len(runtime_plan.steps),
                reusable_step_ids=sorted(reusable_steps),
            )
        if compiled_artifact is None:
            prepared = RepositoryQualifier().qualify(
                runtime_plan,
                canonical_repository=component_repository,
                reusable_steps=None,
                registry=registry,
                backend_capabilities=backend.capabilities,
                allowed_step_risks=backend.allowed_step_risks,
                mode=execution_mode,
                validate_components=False,
            )
            components, issues = prepared.repository, list(prepared.issues)
        else:
            prepared = RepositoryQualifier().qualify(
                runtime_plan, canonical_repository=compiled_artifact.component_repository(), registry=registry,
                backend_capabilities=backend.capabilities, allowed_step_risks=backend.allowed_step_risks,
                mode="portable",
                validate_components=False,
            )
            components, issues = prepared.repository, list(prepared.issues)
        issues.extend(provider_validation_issues(runtime_plan, registry, active_action_providers, components))
    except Exception as exc:
        result.validation_errors = ["plan qualification: %s: %s" % (type(exc).__name__, exc)]
        result.exit_code = 2
        recorder.record("plan_validation_failed", issues=result.validation_errors)
        return _finalize(runtime_plan, backend, result, artifacts, recorder,
                         initial_variables, registry=registry, compiled_artifact=compiled_artifact)

    if compiled_artifact is not None:
        issues.extend(compiled_artifact.validate_runtime(registry))
    preflight = backend.preflight_issues()
    if issues or preflight:
        result.validation_errors = [*issues, *[f"backend preflight: {item}" for item in preflight]]
        result.exit_code = 2
        recorder.record("plan_validation_failed", issues=result.validation_errors)
        return _finalize(
            runtime_plan,
            backend,
            result,
            artifacts,
            recorder,
            initial_variables,
            registry=registry,
            compiled_artifact=compiled_artifact,
        )

    queue = ManagedExecutionQueue(runtime_plan)
    plan_hash = _plan_hash(runtime_plan)
    catalog_hash = _catalog_hash(registry)
    recorder.record("plan_qualified", plan_hash=plan_hash, step_catalog_hash=catalog_hash,
                    repository_mode=("portable" if compiled_artifact is not None else (execution_mode or runtime_plan.execution_mode)),
                    repository_fingerprint=prepared.fingerprint,
                    repository_provenance=prepared.provenance)
    context: TestContext | None = None

    try:
        backend_env = backend.start(run_dir=artifacts.root)
        health = backend.health_check()
        recorder.record("backend_health", healthy=health.healthy, details=health.details)
        if not health.healthy:
            raise RuntimeError(f"backend failed health check: {health.details}")

        variables = VariableStore(recorder, initial_variables)
        context = TestContext(
            backend=backend.name,
            run_dir=artifacts.root,
            evidence=recorder,
            components=components,
            capabilities=backend.capabilities,
            steps=registry,
            globals=variables,
        )
        backend.configure_context(context, backend_env)
        active_evidence_providers = tuple(backend.evidence_providers()) + tuple(evidence_providers)
        _write_catalog(artifacts.root, registry)
        _write_execution_state(artifacts.root, queue)

        while True:
            cancellation = backend.cancellation_reason()
            if cancellation:
                cancelled = queue.cancel_remaining()
                result.exit_code = 1
                result.validation_errors.append("execution cancelled: " + cancellation)
                recorder.record("plan_execution_cancelled", reason=cancellation, nodes=list(cancelled))
                _write_execution_state(artifacts.root, queue)
                break
            ready = queue.ready()
            if not ready:
                break
            node_id = ready[0]
            call = next(item for item in runtime_plan.steps if item.node_id == node_id)
            definition = registry.get(call.step_id)
            resolved_inputs = {
                key: _resolve_plan_value(value, variables)
                for key, value in call.inputs.items()
            }
            queue.start(node_id, resolved_inputs)
            recorder.record(
                "plan_step_started",
                node_id=node_id,
                step=definition.name,
                inputs=resolved_inputs,
            )
            _write_execution_state(artifacts.root, queue)
            setattr(context, "execution_node_id", node_id)
            try:
                with context.execution_scope(call.scope):
                    # The target's owning window must be ready before evidence
                    # capture, otherwise a screenshot may show an occluding
                    # harness window even though dispatch later succeeds.
                    prepared = backend.prepare_step(context, definition, resolved_inputs)
                    if prepared is not None:
                        recorder.record(
                            "step_window_prepared",
                            node_id=node_id,
                            preparation=prepared.to_dict(),
                        )
                    # Evidence is observational: capture before invocation and never
                    # let a collector failure change execution or assertion results.
                    try:
                        pre_evidence = backend.collect_pre_step_evidence(context, node_id, resolved_inputs)
                        if pre_evidence is not None:
                            recorder.record("pre_step_evidence", **pre_evidence.to_dict())
                    except Exception as evidence_error:
                        recorder.record("pre_step_evidence", node_id=node_id,
                                        attempt_id="attempt-001", capture_phase="pre_execution",
                                        evidence_status="unavailable", expected_components=0,
                                        captured_components=0, components=[],
                                        diagnostic="%s: %s" % (type(evidence_error).__name__, evidence_error))
                    _collect_provider_evidence(context, active_evidence_providers, node_id, resolved_inputs)
                    _require_evidence(context, node_id)
                    invocation = context.run_step_detailed(
                        definition.name,
                        **resolved_inputs,
                        bind_outputs=call.outputs,
                    )
                    _require_evidence(context, node_id)
                    await_step_completion(context, call, resolved_inputs)
                    context_effect = call.scope.get("context")
                    if context_effect is not None:
                        if not isinstance(context_effect, Mapping):
                            raise ValueError("step scope.context must be a mapping")
                        applied = context.execution.apply_effect(context_effect)
                        recorder.record(
                            "execution_context_effect_applied",
                            node_id=call.node_id,
                            effect=dict(context_effect),
                            active_window=context.execution.active_window,
                            affected=applied,
                        )
                bound_outputs = {name: invocation.outputs[name] for name in call.outputs}
                queue.complete(node_id, bound_outputs)
                queue.state.variables = variables.snapshot()
                result.passed += 1
                recorder.record(
                    "plan_step_finished",
                    node_id=node_id,
                    step=definition.name,
                    outputs=bound_outputs,
                )
            except Exception as exc:
                failure = f"{type(exc).__name__}: {exc}"
                queue.fail(node_id, failure)
                result.failed += 1
                result.exit_code = 1
                result.validation_errors.append(f"step {node_id!r} failed: {failure}")
                recorder.record(
                    "plan_step_failed",
                    node_id=node_id,
                    step=definition.name,
                    error=failure,
                )
                _write_execution_state(artifacts.root, queue)
                break
            finally:
                setattr(context, "execution_node_id", None)
            _write_execution_state(artifacts.root, queue)

        if result.exit_code is None:
            unfinished = [
                item for item in queue.state.steps.values()
                if item.status not in {StepStatus.PASSED, StepStatus.SKIPPED, StepStatus.CANCELLED}
            ]
            if unfinished:
                result.exit_code = 2
                blocked = [f"{item.node_id}:{item.status.value}" for item in unfinished]
                result.validation_errors.append("execution graph stalled: " + ", ".join(blocked))
                recorder.record("plan_execution_stalled", nodes=blocked)
            else:
                result.exit_code = 0
        if context.globals is not None:
            recorder.record("plan_globals_final", variables=context.globals.snapshot())
    except Exception as exc:
        result.exit_code = 3
        result.validation_errors.append(f"runtime error: {type(exc).__name__}: {exc}")
        recorder.record("plan_run_error", error=result.validation_errors[-1])
    finally:
        try:
            backend.stop()
        except Exception as cleanup_error:
            cleanup = "backend cleanup failed: %s: %s" % (type(cleanup_error).__name__, cleanup_error)
            result.validation_errors.append(cleanup)
            recorder.record("backend_cleanup_failed", error=cleanup)
            # Do not obscure the actionable execution/validation failure.
            if result.exit_code in (None, 0):
                result.exit_code = 3

    return _finalize(
        runtime_plan,
        backend,
        result,
        artifacts,
        recorder,
        initial_variables,
        registry=registry,
        compiled_artifact=compiled_artifact,
    )


def _resolve_plan_value(value: Any, variables: VariableStore) -> Any:
    if isinstance(value, PlanVariableRef):
        return variables.resolve(VariableRef(value.path))
    if isinstance(value, list):
        return [_resolve_plan_value(item, variables) for item in value]
    if isinstance(value, tuple):
        return tuple(_resolve_plan_value(item, variables) for item in value)
    if isinstance(value, dict):
        return {key: _resolve_plan_value(item, variables) for key, item in value.items()}
    return value


def _require_evidence(context: TestContext, node_id: str) -> None:
    """Fail a step when its provider marks an observation as required."""
    missing = [artifact for artifact_node, artifact in context.evidence_artifacts
               if artifact_node == node_id and artifact.required and artifact.status != "available"]
    if missing:
        details = "; ".join(
            "%s (%s)" % (artifact.kind, artifact.diagnostic or artifact.status)
            for artifact in missing
        )
        raise RuntimeError("required evidence is unavailable or invalid: " + details)


def _collect_provider_evidence(context: TestContext, providers, node_id: str, inputs: Mapping[str, Any]) -> None:
    """Collect each provider independently; required failures become artifacts."""
    from automation_harness.models.evidence_artifact import EvidenceArtifact
    for provider in providers:
        name = str(getattr(provider, "name", type(provider).__name__))
        required = bool(getattr(provider, "required", False))
        try:
            artifacts = provider.collect(context, node_id, dict(inputs))
            for artifact in artifacts:
                context.publish_evidence(artifact)
        except Exception as exc:
            context.publish_evidence(EvidenceArtifact(
                kind=name, status="unavailable", required=required,
                diagnostic="%s: %s" % (type(exc).__name__, exc),
            ))


def _write_execution_state(run_dir: Path, queue: ManagedExecutionQueue) -> None:
    temporary = run_dir / "execution_state.tmp"
    target = run_dir / "execution_state.json"
    temporary.write_text(json.dumps(queue.state.to_dict(), indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    temporary.replace(target)


def _write_catalog(run_dir: Path, registry) -> None:
    (run_dir / "registered_steps.json").write_text(
        json.dumps(
            {"domains": list(registry.domains()), "steps": [item.to_dict() for item in registry.definitions()]},
            indent=2,
            sort_keys=True,
            default=str,
        ) + "\n",
        encoding="utf-8",
    )


def _plan_hash(plan: TestPlan) -> str:
    payload = json.dumps(plan.to_dict(), sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _catalog_hash(registry) -> str:
    payload = json.dumps(
        [definition.to_dict() for definition in registry.definitions()],
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _finalize(plan, backend, result, artifacts, recorder, initial_variables, *, registry, compiled_artifact=None):
    result.finished_at = utc_now()
    recorder.record("plan_run_finished", exit_code=result.exit_code)
    artifacts.write_run_json(result.to_dict())
    # Snapshot labels at execution time: later edits must not rewrite historic reports.
    labels = {
        step.node_id: {"name": step.name or step.description or step.step_id, "step_id": step.step_id}
        for step in plan.steps
    }
    (artifacts.root / "step_labels.json").write_text(
        json.dumps(labels, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    mode = "compiled-test" if compiled_artifact is not None else "declarative-plan"
    artifacts.environment.write_text(
        json.dumps(
            {
                "execution_mode": mode,
                "backend": backend.name,
                "capabilities": sorted(backend.capabilities),
                "platform": platform.platform(),
                "initial_globals": initial_variables,
                "plan_hash": _plan_hash(plan),
                "step_catalog_hash": _catalog_hash(registry),
                "allowed_step_risks": sorted(backend.allowed_step_risks),
                "compiled_artifact_sha256": compiled_artifact.digest if compiled_artifact else None,
                "repository_execution_mode": getattr(plan, "execution_mode", "linked"),
            },
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )
    status = "PASS" if result.exit_code == 0 else "FAIL"
    lines = [
        f"{status}: {plan.name}",
        f"Execution mode: {mode}",
        f"Backend: {backend.name}",
        f"Passed: {result.passed}",
        f"Failed: {result.failed}",
        f"Exit code: {result.exit_code}",
        f"HTML report: {artifacts.report.name}",
    ]
    if result.validation_errors:
        lines.append("Errors:")
        lines.extend(f"- {item}" for item in result.validation_errors)
    artifacts.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    render_html_report(artifacts.report, artifacts.events, plan, result)
    return result
