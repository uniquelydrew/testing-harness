"""CLI-loadable composition for the headless synthetic acceptance domain."""
from automation_harness.core.extensions import RuntimeComposition
from automation_harness.examples.synthetic_domain import (
    SyntheticActionProvider, SyntheticBackendProvider, SyntheticEvidenceProvider,
)


def composition() -> RuntimeComposition:
    return RuntimeComposition(
        backend_providers=(SyntheticBackendProvider(),),
        action_providers=(SyntheticActionProvider(),),
        evidence_providers=(SyntheticEvidenceProvider(),),
    )
