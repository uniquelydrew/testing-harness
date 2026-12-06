from __future__ import annotations

from pathlib import Path

from automation_harness.core.extensions import BackendRegistry, BackendRegistryError, compose_step_registry
from automation_harness.core.services import ServiceKey, ServiceRegistry, ServiceResolutionError
from automation_harness.core.step_registry import StepRegistryError, step
from automation_harness.core.script_steps import register_script_step
from automation_harness.examples.synthetic_domain import SyntheticActionProvider, SyntheticBackend, SyntheticBackendProvider, SyntheticEvidenceProvider
from automation_harness.models.plan import PlanVariableRef, StepCall, TestPlan
from automation_harness.runner.plan_execution import execute_plan


def _plan(*, expected=3.0):
    return TestPlan(
        name="synthetic acceptance",
        steps=(
            StepCall("measure", "synthetic.measure", {"amount": 3.0}, {"value": "reading"}),
            StepCall("assert", "validation.equal", {
                "name": "reading", "actual": PlanVariableRef("reading"), "expected": expected,
            }),
        ),
    )


def test_synthetic_provider_runs_headlessly_and_releases_resource(tmp_path: Path):
    backend = SyntheticBackend()
    result = execute_plan(_plan(), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 0
    assert result.passed == 2
    assert backend.meter is not None and backend.meter.released
    events = (result.artifact_dir / "events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "measurement"' in events
    assert '"units": "synthetic-units"' in events
    report = (result.artifact_dir / "report.html").read_text(encoding="utf-8")
    assert "synthetic-units" in report


def test_synthetic_assertion_failure_and_cleanup_failure_are_both_reported(tmp_path: Path):
    backend = SyntheticBackend(fail_stop=True)
    result = execute_plan(_plan(expected=99.0), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 1
    assert any("step 'assert' failed" in issue for issue in result.validation_errors)
    assert any("backend cleanup failed" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


def test_required_measurement_evidence_cannot_produce_a_passing_run(tmp_path: Path):
    backend = SyntheticBackend()
    result = execute_plan(
        _plan(), backend, runs_dir=tmp_path,
        action_providers=(SyntheticActionProvider(evidence_status="unavailable"),),
    )
    assert result.exit_code == 1
    assert result.failed == 1
    assert any("required evidence is unavailable" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


def test_cancelled_execution_releases_resources_and_reports_cancelled_nodes(tmp_path: Path):
    backend = SyntheticBackend(cancellation_reason="operator requested stop")
    result = execute_plan(_plan(), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 1
    assert result.passed == 0
    assert any("execution cancelled: operator requested stop" in issue for issue in result.validation_errors)
    state = (result.artifact_dir / "execution_state.json").read_text(encoding="utf-8")
    assert '"cancelled"' in state
    assert backend.meter is not None and backend.meter.released


def test_missing_capability_fails_before_synthetic_resource_is_acquired(tmp_path: Path):
    backend = SyntheticBackend(capabilities=frozenset())
    result = execute_plan(_plan(), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 2
    assert backend.meter is None
    assert any("requires backend capabilities: synthetic-meter" in issue for issue in result.validation_errors)


def test_missing_typed_service_fails_through_the_normal_plan_path(tmp_path: Path):
    missing = ServiceKey[object]("synthetic", "missing")

    class RequiresMissingService:
        def register_actions(self, registry):
            @step("synthetic.needs_service", registry=registry)
            def needs_service(ctx):
                ctx.require_service(missing)

        def validate_plan(self, plan, registry):
            return ()

    plan = TestPlan("missing service", steps=(StepCall("need", "synthetic.needs_service"),))
    backend = SyntheticBackend()
    result = execute_plan(plan, backend, runs_dir=tmp_path, action_providers=(RequiresMissingService(),))
    assert result.exit_code == 1
    assert any("service synthetic.missing is unavailable" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


def test_initialization_failure_still_releases_an_acquired_synthetic_resource(tmp_path: Path):
    backend = SyntheticBackend(fail_start=True)
    result = execute_plan(_plan(), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 3
    assert any("synthetic initialization failure" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


def test_required_evidence_provider_collection_failure_fails_without_leaking_resources(tmp_path: Path):
    backend = SyntheticBackend()
    result = execute_plan(
        _plan(), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),),
        evidence_providers=(SyntheticEvidenceProvider(required=True, fail=True),),
    )
    assert result.exit_code == 1
    assert any("synthetic evidence collection failure" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


def test_builtin_desktop_validation_remains_active_when_an_extension_is_composed(tmp_path: Path):
    plan = TestPlan("desktop validation", steps=(StepCall(
        "click", "gui.object.action", {"component_id": "unrecorded", "action": {"type": "click"}},
    ),))
    result = execute_plan(plan, SyntheticBackend(), runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 2
    assert any("unknown component" in issue for issue in result.validation_errors)


def test_provider_catalogs_are_isolated_even_when_identifiers_overlap():
    def provider(value):
        class Provider:
            def register_actions(self, registry):
                @step("isolated.same", registry=registry, outputs={"value": "value"})
                def action(ctx):
                    return {"value": value}

            def validate_plan(self, plan, registry):
                return ()
        return Provider()

    one = compose_step_registry(provider(1), include_builtin=False)
    two = compose_step_registry(provider(2), include_builtin=False)
    assert one.get("isolated.same").function.__automation_step__.name == "isolated.same"
    assert one.get("isolated.same") is not two.get("isolated.same")
    try:
        compose_step_registry(provider(1), provider(2), include_builtin=False)
    except StepRegistryError:
        pass
    else:
        raise AssertionError("duplicate provider actions must be rejected")


def test_service_registry_is_typed_scoped_and_rejects_duplicates():
    key = ServiceKey[dict]("fixture", "service")
    registry = ServiceRegistry()
    registry.register(key, {"value": 1})
    assert registry.require(key) == {"value": 1}
    try:
        registry.register(key, {"value": 2})
    except ServiceResolutionError:
        pass
    else:
        raise AssertionError("duplicate registration must fail")
    try:
        ServiceRegistry().require(key)
    except ServiceResolutionError:
        pass
    else:
        raise AssertionError("missing services must fail explicitly")


def test_script_manifest_can_register_into_two_isolated_catalogs(tmp_path: Path):
    script = tmp_path / "script.py"
    script.write_text("import json, sys\njson.load(sys.stdin)\njson.dump({'protocol': 1, 'outputs': {}}, sys.stdout)\n", encoding="utf-8")
    manifest = tmp_path / "script.yaml"
    manifest.write_text(
        """version: 1
id: isolated.script
inputs: {}
outputs: {}
implementation:
  kind: script
  path: script.py
  interpreter: python
""", encoding="utf-8",
    )
    first, second = compose_step_registry(include_builtin=False), compose_step_registry(include_builtin=False)
    one = register_script_step(manifest, registry=first)
    two = register_script_step(manifest, registry=second)
    assert one is not two
    assert first.contains("isolated.script") and second.contains("isolated.script")


def test_backend_provider_registration_is_explicit_and_scoped():
    registry = BackendRegistry()
    SyntheticBackendProvider().register_backends(registry)
    backend = registry.create("synthetic-measurement")
    assert isinstance(backend, SyntheticBackend)
    try:
        registry.create("missing")
    except BackendRegistryError:
        pass
    else:
        raise AssertionError("unknown backends must not silently fall back")
