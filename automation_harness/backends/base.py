from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Mapping

from automation_harness.models.run import BackendHealth


class ExecutionBackend(ABC):
    name: str

    @property
    @abstractmethod
    def capabilities(self) -> set[str]:
        raise NotImplementedError

    @property
    def allowed_step_risks(self) -> frozenset[str]:
        """Step risk classes this backend permits in declarative execution."""
        return frozenset({"read_only"})

    def preflight_issues(self) -> list[str]:
        """Return host/environment blockers without starting the target."""
        return []

    def configure_context(self, context: Any, environment: Mapping[str, str]) -> None:
        """Install backend-owned resources/services into one context.

        The runner deliberately knows no backend names.  Implementations may
        expose services, reference clients, or resource handles here.
        """
        return None

    def prepare_step(self, context: Any, definition: Any, inputs: Mapping[str, Any]) -> Any:
        """Establish backend-specific preconditions before a step."""
        return None

    def collect_pre_step_evidence(self, context: Any, node_id: str, inputs: Mapping[str, Any]) -> Any:
        """Return optional observational evidence for a step."""
        return None

    def evidence_providers(self) -> tuple[Any, ...]:
        """Return provider-owned evidence collectors for one execution."""
        return ()

    def cancellation_reason(self) -> str | None:
        """Return a cooperative cancellation reason, if execution must stop."""
        return None

    @abstractmethod
    def start(self, *, run_dir: Path) -> dict[str, str]:
        """Start the backend and return environment variables required by tests."""
        raise NotImplementedError

    @abstractmethod
    def health_check(self) -> BackendHealth:
        raise NotImplementedError

    @abstractmethod
    def stop(self) -> None:
        raise NotImplementedError
