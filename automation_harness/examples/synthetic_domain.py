"""Small headless extension used to demonstrate the runtime extension contract."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from automation_harness.backends.base import ExecutionBackend
from automation_harness.core.extensions import BackendRegistry
from automation_harness.core.services import ServiceKey
from automation_harness.core.step_registry import StepRegistry, step
from automation_harness.models.evidence_artifact import EvidenceArtifact
from automation_harness.models.run import BackendHealth


SYNTHETIC_METER = ServiceKey["SyntheticMeter"]("synthetic", "meter")


@dataclass
class SyntheticMeter:
    value: float = 0.0
    released: bool = False

    def measure(self, amount: float) -> float:
        if self.released:
            raise RuntimeError("synthetic meter has been released")
        self.value += amount
        return self.value


class SyntheticBackend(ExecutionBackend):
    """A resource-owning, non-desktop acceptance backend."""
    name = "synthetic-measurement"

    def __init__(self, *, capabilities=frozenset({"synthetic-meter"}), fail_stop=False,
                 cancellation_reason: str | None = None, fail_start: bool = False) -> None:
        self._capabilities = set(capabilities)
        self.fail_stop = fail_stop
        self._cancellation_reason = cancellation_reason
        self.fail_start = fail_start
        self.meter: SyntheticMeter | None = None

    @property
    def capabilities(self) -> set[str]:
        return set(self._capabilities)

    @property
    def allowed_step_risks(self) -> frozenset[str]:
        return frozenset({"read_only", "synthetic_control"})

    def start(self, *, run_dir: Path) -> dict[str, str]:
        self.meter = SyntheticMeter()
        if self.fail_start:
            raise RuntimeError("synthetic initialization failure")
        return {"AUTOMATION_HARNESS_BACKEND": self.name}

    def health_check(self) -> BackendHealth:
        return BackendHealth(self.meter is not None, self.name, {"headless": True})

    def configure_context(self, context, environment) -> None:
        assert self.meter is not None
        context.register_service(SYNTHETIC_METER, self.meter)

    def stop(self) -> None:
        if self.meter is not None:
            self.meter.released = True
        if self.fail_stop:
            raise RuntimeError("synthetic cleanup failure")

    def cancellation_reason(self) -> str | None:
        return self._cancellation_reason


class SyntheticBackendProvider:
    """Explicit composition-root registration for the acceptance backend."""

    def register_backends(self, registry: BackendRegistry) -> None:
        registry.register(SyntheticBackend.name, SyntheticBackend)


class SyntheticEvidenceProvider:
    """Small independent collection provider used by headless acceptance tests."""

    name = "synthetic-observation"

    def __init__(self, *, required: bool = False, fail: bool = False) -> None:
        self.required = required
        self.fail = fail

    def collect(self, context, node_id: str, inputs):
        if self.fail:
            raise RuntimeError("synthetic evidence collection failure")
        return (EvidenceArtifact(
            self.name, data={"node_id": node_id, "input_count": len(inputs)},
            required=self.required,
        ),)


class SyntheticActionProvider:
    """Registers only into the supplied registry; no global catalog mutation."""
    def __init__(self, *, evidence_status: str = "available") -> None:
        self.evidence_status = evidence_status

    def register_actions(self, registry: StepRegistry) -> None:
        @step("synthetic.measure", domain="synthetic", capabilities={"synthetic-meter"},
              risk="synthetic_control", outputs={"value": "value"}, registry=registry)
        def measure(ctx, amount: float):
            value = ctx.require_service(SYNTHETIC_METER).measure(float(amount))
            artifact = EvidenceArtifact(
                "measurement", status=self.evidence_status, data={"value": value}, units="synthetic-units",
                authoritative=True, required=True,
                diagnostic="synthetic measurement unavailable" if self.evidence_status != "available" else None,
            )
            ctx.publish_evidence(artifact)
            return {"value": value}

    def validate_plan(self, plan, registry: StepRegistry):
        return ()
