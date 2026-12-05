"""Small headless extension used to demonstrate the runtime extension contract."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from automation_harness.backends.base import ExecutionBackend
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

    def __init__(self, *, capabilities=frozenset({"synthetic-meter"}), fail_stop=False) -> None:
        self._capabilities = set(capabilities)
        self.fail_stop = fail_stop
        self.meter: SyntheticMeter | None = None

    @property
    def capabilities(self) -> set[str]:
        return set(self._capabilities)

    @property
    def allowed_step_risks(self) -> frozenset[str]:
        return frozenset({"read_only", "synthetic_control"})

    def start(self, *, run_dir: Path) -> dict[str, str]:
        self.meter = SyntheticMeter()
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


class SyntheticActionProvider:
    """Registers only into the supplied registry; no global catalog mutation."""
    def register_actions(self, registry: StepRegistry) -> None:
        @step("synthetic.measure", domain="synthetic", capabilities={"synthetic-meter"},
              risk="synthetic_control", outputs={"value": "value"}, registry=registry)
        def measure(ctx, amount: float):
            value = ctx.require_service(SYNTHETIC_METER).measure(float(amount))
            artifact = EvidenceArtifact("measurement", data={"value": value}, units="synthetic-units",
                                        authoritative=True, required=True)
            ctx.evidence.record("evidence_artifact", **artifact.to_dict())
            return {"value": value}

    def validate_plan(self, plan, registry: StepRegistry):
        return ()
