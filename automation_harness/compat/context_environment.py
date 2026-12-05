"""Legacy environment-to-context adaptation kept outside the generic core."""
from __future__ import annotations


def configure_legacy_environment_context(context, environment) -> None:
    """Preserve subprocess reference execution without core backend dispatch."""
    if environment.get("AUTOMATION_HARNESS_BACKEND") != "reference":
        return
    socket_path = environment.get("AUTOMATION_HARNESS_SOCKET")
    if not socket_path:
        raise RuntimeError("reference backend selected without AUTOMATION_HARNESS_SOCKET")
    from automation_harness.reference.protocol import ReferenceClient
    from automation_harness.reference.services import services_for_reference
    context.reference = ReferenceClient(socket_path)
    context.services = services_for_reference(context.reference)
