"""Domain-neutral evidence artifacts emitted by action and backend providers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class EvidenceArtifact:
    """A serializable observation, measurement, or generated artifact.

    `authoritative` marks evidence used by an authored assertion; availability
    is independent of action success so a required missing observation cannot
    accidentally be rendered as a passing measurement.
    """

    kind: str
    status: str = "available"
    data: Mapping[str, Any] = field(default_factory=dict)
    path: str | None = None
    units: str | None = None
    authoritative: bool = False
    required: bool = False
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"available", "unavailable", "invalid"}:
            raise ValueError("evidence status must be available, unavailable, or invalid")
        if self.required and self.status != "available" and not self.diagnostic:
            raise ValueError("unavailable required evidence requires a diagnostic")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind, "status": self.status, "data": dict(self.data),
            "path": self.path, "units": self.units, "authoritative": self.authoritative,
            "required": self.required, "diagnostic": self.diagnostic,
        }
