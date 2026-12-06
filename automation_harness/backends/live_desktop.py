"""Execution backend for the current desktop environment."""
from __future__ import annotations

import os
import platform
from pathlib import Path

from automation_harness.backends.base import ExecutionBackend
from automation_harness.drivers.atspi_driver import AtspiDriver
from automation_harness.drivers.java_accessibility import JavaAccessibilityDriver
from automation_harness.models.run import BackendHealth


class LiveDesktopBackend(ExecutionBackend):
    """Execute against the current desktop without an application target.

    Application/window lineage belongs to each object locator. The backend only
    represents the execution facility and never injects application ownership
    into object resolution.
    """

    name = "live-desktop"

    @property
    def capabilities(self) -> set[str]:
        capabilities = {"local-only", "gui", "components", "java-accessibility"}
        try:
            from PIL import ImageGrab  # noqa: F401
        except ImportError:
            pass
        else:
            capabilities.update({"screen-capture", "vision"})
        return capabilities

    @property
    def allowed_step_risks(self) -> frozenset[str]:
        return frozenset({"read_only", "application_control"})

    def preflight_issues(self) -> list[str]:
        issues: list[str] = []
        if platform.system() not in {"Linux", "Windows"}:
            issues.append("live desktop execution is supported only on Linux or Windows")
        if platform.system() == "Linux":
            if not os.environ.get("DISPLAY"):
                issues.append("live desktop execution requires DISPLAY")
            if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
                issues.append("live desktop execution requires a D-Bus accessibility session")
        if not (AtspiDriver().available or JavaAccessibilityDriver().available):
            issues.append("no supported desktop accessibility driver is available")
        return issues

    def start(self, *, run_dir: Path) -> dict[str, str]:
        issues = self.preflight_issues()
        if issues:
            raise RuntimeError("; ".join(issues))
        environment = {"AUTOMATION_HARNESS_BACKEND": self.name}
        if os.environ.get("DISPLAY"):
            environment["DISPLAY"] = os.environ["DISPLAY"]
        if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            environment["DBUS_SESSION_BUS_ADDRESS"] = os.environ["DBUS_SESSION_BUS_ADDRESS"]
        return environment

    def health_check(self) -> BackendHealth:
        issues = self.preflight_issues()
        return BackendHealth(
            not issues,
            self.name,
            {
                "desktop_session": "current",
                "display": os.environ.get("DISPLAY"),
                "preflight_issues": issues,
            },
        )

    def stop(self) -> None:
        # The desktop session and applications are external to this backend.
        return None

    def configure_context(self, context, environment) -> None:
        # Kept at the desktop composition boundary so the generic context does
        # not import desktop orchestration classes.
        from automation_harness.core.window_orchestration import WindowOrchestrator
        from automation_harness.core.locator_matching import install as install_locator_matching
        install_locator_matching()
        context.window_orchestrator = WindowOrchestrator()

    def prepare_step(self, context, definition, inputs):
        return context.prepare_gui_step(definition.name, inputs)

    def collect_pre_step_evidence(self, context, node_id, inputs):
        from automation_harness.runner.pre_step_evidence import collect_pre_step_evidence
        return collect_pre_step_evidence(context, node_id, inputs)
