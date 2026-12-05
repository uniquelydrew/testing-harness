from __future__ import annotations

from pathlib import Path

from automation_harness.core.extensions import compose_step_registry
from automation_harness.core.services import ServiceKey, ServiceRegistry, ServiceResolutionError
from automation_harness.core.step_registry import StepRegistryError, step
from automation_harness.examples.synthetic_domain import SyntheticActionProvider, SyntheticBackend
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


def test_synthetic_assertion_failure_and_cleanup_failure_are_both_reported(tmp_path: Path):
    backend = SyntheticBackend(fail_stop=True)
    result = execute_plan(_plan(expected=99.0), backend, runs_dir=tmp_path, action_providers=(SyntheticActionProvider(),))
    assert result.exit_code == 1
    assert any("step 'assert' failed" in issue for issue in result.validation_errors)
    assert any("backend cleanup failed" in issue for issue in result.validation_errors)
    assert backend.meter is not None and backend.meter.released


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
