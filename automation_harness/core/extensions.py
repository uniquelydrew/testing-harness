"""Composition contracts for domain extensions.

This module intentionally imports neither desktop drivers nor built-in step
modules.  Applications compose providers at their edge, per execution.
"""
from __future__ import annotations

from typing import Callable, Protocol, Sequence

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


class BuiltinActionProvider:
    """Compatibility provider for the historical built-in action catalog."""

    def register_actions(self, registry: StepRegistry) -> None:
        registry.extend(default_step_registry().definitions())

    def validate_plan(self, plan, registry: StepRegistry) -> Sequence[str]:
        return ()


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


def provider_validation_issues(plan, registry: StepRegistry, providers: Sequence[ActionProvider]) -> list[str]:
    issues: list[str] = []
    for provider in providers:
        issues.extend(str(issue) for issue in provider.validate_plan(plan, registry))
    return issues
