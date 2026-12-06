from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Generic, Protocol, Sequence, TypeVar


T = TypeVar("T")


class ServiceResolutionError(RuntimeError):
    """Raised when an execution-scoped service cannot be resolved."""


@dataclass(frozen=True)
class ServiceKey(Generic[T]):
    """A typed, namespaced service identity.

    Providers own their keys.  This makes a service addition additive and avoids
    accidental collisions between two domains that happen to use the same
    implementation type.
    """

    namespace: str
    name: str

    def __post_init__(self) -> None:
        if not self.namespace or not self.name:
            raise ValueError("service keys require non-empty namespace and name")

    @property
    def identifier(self) -> str:
        return "%s.%s" % (self.namespace, self.name)


class ServiceRegistry:
    """One execution's typed service container.

    Registration is deliberately single-assignment.  A registry is never a
    process-global fallback; callers compose one at their execution boundary.
    """

    def __init__(self) -> None:
        self._services: dict[ServiceKey[Any], Any] = {}

    def register(self, key: ServiceKey[T], service: T) -> None:
        if key in self._services:
            raise ServiceResolutionError("service %s is already registered" % key.identifier)
        self._services[key] = service

    def get(self, key: ServiceKey[T], default: T | None = None) -> T | None:
        return self._services.get(key, default)

    def require(self, key: ServiceKey[T]) -> T:
        try:
            return self._services[key]
        except KeyError as exc:
            raise ServiceResolutionError("service %s is unavailable in this execution" % key.identifier) from exc

    def identifiers(self) -> tuple[str, ...]:
        return tuple(sorted(key.identifier for key in self._services))


class TrackingService(Protocol):
    def create_track(self, track_id: str, *, x: float, y: float, vx: float, vy: float) -> dict[str, Any]: ...
    def get_track(self, track_id: str) -> dict[str, Any]: ...
    def follow_track(self, track_id: str) -> dict[str, Any]: ...
    def set_visibility(self, track_id: str, visible: bool) -> dict[str, Any]: ...


class ThreatService(Protocol):
    def set_level(self, level: str) -> str: ...
    def get_level(self) -> str: ...


class MosaicService(Protocol):
    def add_tile(self, tile: str) -> list[str]: ...
    def remove_tile(self, tile: str) -> list[str]: ...
    def get_tiles(self) -> list[str]: ...


class TriangulationService(Protocol):
    def triangulate(self, points: Sequence[tuple[float, float]]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class AutomationServices:
    """Typed semantic services consumed by reusable steps and drivers.

    These interfaces are deliberately backend-neutral. The reference environment
    supplies one implementation; other environments can provide adapters later
    without changing the semantic step implementations.
    """

    tracking: TrackingService | None = None
    threat: ThreatService | None = None
    mosaic: MosaicService | None = None
    triangulation: TriangulationService | None = None

    def require_tracking(self) -> TrackingService:
        if self.tracking is None:
            raise RuntimeError("tracking service is unavailable in the current backend")
        return self.tracking

    def require_threat(self) -> ThreatService:
        if self.threat is None:
            raise RuntimeError("threat-state service is unavailable in the current backend")
        return self.threat

    def require_mosaic(self) -> MosaicService:
        if self.mosaic is None:
            raise RuntimeError("mosaic service is unavailable in the current backend")
        return self.mosaic

    def require_triangulation(self) -> TriangulationService:
        if self.triangulation is None:
            raise RuntimeError("triangulation service is unavailable in the current backend")
        return self.triangulation
