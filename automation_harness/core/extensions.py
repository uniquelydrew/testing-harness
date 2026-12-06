"""Composition contracts for domain extensions.

This module intentionally imports neither desktop drivers nor built-in step
modules.  Applications compose providers at their edge, per execution.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol, Sequence

from automation_harness.core.step_registry import StepRegistry, default_step_registry


class BackendRegistryError(ValueError):
    pass


class BackendRegistry:
    """Caller-owned backend factory catalog used at composition boundaries."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], object]] = {}

    def register(self, identifier: str, factory: Callable[[], object]) -> None:
        if not isinstance(identifier, str) or not identifier.strip():
            raise BackendRegistryError("backend identifiers must be non-empty strings")
        if identifier in self._factories:
            raise BackendRegistryError("backend %r is already registered" % identifier)
        self._factories[identifier] = factory

    def create(self, identifier: str):
        try:
            return self._factories[identifier]()
        except KeyError as exc:
            raise BackendRegistryError("unknown backend %r" % identifier) from exc

    def identifiers(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))


class BackendProvider(Protocol):
    def register_backends(self, registry: BackendRegistry) -> None: ...


class ActionProvider(Protocol):
    """Contributes actions to a caller-owned registry."""

    def register_actions(self, registry: StepRegistry) -> None: ...

    def validate_plan(self, plan, registry: StepRegistry) -> Sequence[str]: ...

    def validate_resources(self, plan, repository, registry: StepRegistry) -> Sequence[str]: ...


class EvidenceProvider(Protocol):
    """Collects domain evidence without coupling the runtime to its format."""

    name: str
    required: bool

    def collect(self, context: Any, node_id: str, inputs: dict[str, Any]) -> Iterable[Any]: ...


@dataclass(frozen=True)
class RuntimeComposition:
    """Explicit application-edge composition for CLI and host integrations."""

    backend_providers: tuple[BackendProvider, ...] = ()
    action_providers: tuple[ActionProvider, ...] = ()
    evidence_providers: tuple[EvidenceProvider, ...] = ()

    def backend_registry(self) -> BackendRegistry:
        registry = BackendRegistry()
        for provider in self.backend_providers:
            provider.register_backends(registry)
        return registry


def load_runtime_compositions(specifications: Iterable[str]) -> RuntimeComposition:
    """Load explicit ``module:factory`` composition specifications.

    Factories are evaluated only at the application edge. Generic execution
    remains independent of module discovery and backend naming.
    """
    backend_providers, action_providers, evidence_providers = [], [], []
    for specification in specifications:
        module_name, separator, attribute = specification.partition(":")
        if not separator or not module_name or not attribute:
            raise ValueError("composition must use module:factory syntax")
        factory = getattr(importlib.import_module(module_name), attribute)
        composition = factory()
        if not isinstance(composition, RuntimeComposition):
            raise TypeError("composition factory %s must return RuntimeComposition" % specification)
        backend_providers.extend(composition.backend_providers)
        action_providers.extend(composition.action_providers)
        evidence_providers.extend(composition.evidence_providers)
    return RuntimeComposition(tuple(backend_providers), tuple(action_providers), tuple(evidence_providers))


class BuiltinActionProvider:
    """Compatibility provider for the historical built-in action catalog."""

    def register_actions(self, registry: StepRegistry) -> None:
        registry.extend(default_step_registry().definitions())

    def validate_plan(self, plan, registry: StepRegistry) -> Sequence[str]:
        return ()

    def validate_resources(self, plan, repository, registry: StepRegistry) -> Sequence[str]:
        # Legacy object repository semantics belong to the desktop provider,
        # not to generic structural plan validation.
        from automation_harness.core.test_plan import validate_plan_components
        return validate_plan_components(plan, repository)


def compose_step_registry(*providers: ActionProvider, include_builtin: bool = True) -> StepRegistry:
    """Create an isolated action catalog.

    Duplicate identifiers fail during composition, before any target resource is
    started.  The compatibility default remains available, but is copied rather
    than shared with this execution.
    """
    registry = StepRegistry()
    if include_builtin:
        BuiltinActionProvider().register_actions(registry)
    for provider in providers:
        provider.register_actions(registry)
    return registry


def provider_validation_issues(plan, registry: StepRegistry, providers: Sequence[ActionProvider], repository=None) -> list[str]:
    issues: list[str] = []
    for provider in providers:
        issues.extend(str(issue) for issue in provider.validate_plan(plan, registry))
        resource_validator = getattr(provider, "validate_resources", None)
        if repository is not None and callable(resource_validator):
            issues.extend(str(issue) for issue in resource_validator(plan, repository, registry))
    return issues
