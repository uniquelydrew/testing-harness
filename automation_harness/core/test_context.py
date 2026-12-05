from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, TYPE_CHECKING

from automation_harness.core.component_repository import ComponentRepository
from automation_harness.core.execution_context import ExecutionContextStack, bind_component_lineage
from automation_harness.core.services import AutomationServices, ServiceKey, ServiceRegistry
from automation_harness.core.step_registry import StepInvocationResult, StepRegistry, load_step_libraries
from automation_harness.core.variables import VariableRef, VariableStore
from automation_harness.utils.evidence import EvidenceRecorder

if TYPE_CHECKING:
    from automation_harness.core.component_handle import ComponentHandle


@dataclass
class TestContext:
    __test__ = False
    backend: str
    run_dir: Path
    evidence: EvidenceRecorder
    components: ComponentRepository
    capabilities: frozenset[str]
    steps: StepRegistry
    globals: VariableStore | None = None
    reference: Any | None = None
    services: AutomationServices | None = None
    service_registry: ServiceRegistry | None = None
    execution: ExecutionContextStack = field(default_factory=ExecutionContextStack)
    window_orchestrator: Any | None = None
    evidence_artifacts: list[Any] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.globals is None:
            self.globals = VariableStore(self.evidence)
        if self.service_registry is None:
            self.service_registry = ServiceRegistry()
        if self.services is None:
            if self.reference is not None:
                from automation_harness.reference.services import services_for_reference
                self.services = services_for_reference(self.reference)
            else:
                self.services = AutomationServices()

    @classmethod
    def from_environment(cls) -> "TestContext":
        import os

        backend = os.environ.get("AUTOMATION_HARNESS_BACKEND", "")
        run_dir_raw = os.environ.get("AUTOMATION_HARNESS_RUN_DIR")
        if not run_dir_raw:
            raise RuntimeError("AUTOMATION_HARNESS_RUN_DIR is not set; tests must be launched through automation-run")
        run_dir = Path(run_dir_raw)
        evidence = EvidenceRecorder(run_dir / "events.jsonl")

        capabilities_raw = os.environ.get("AUTOMATION_HARNESS_CAPABILITIES", "[]")
        try:
            capabilities_value = json.loads(capabilities_raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("AUTOMATION_HARNESS_CAPABILITIES is not valid JSON") from exc
        if not isinstance(capabilities_value, list) or not all(isinstance(item, str) for item in capabilities_value):
            raise RuntimeError("AUTOMATION_HARNESS_CAPABILITIES must encode a list of strings")
        capabilities = frozenset(capabilities_value)

        globals_raw = os.environ.get("AUTOMATION_HARNESS_GLOBALS", "{}")
        try:
            globals_value = json.loads(globals_raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("AUTOMATION_HARNESS_GLOBALS is not valid JSON") from exc
        if not isinstance(globals_value, dict):
            raise RuntimeError("AUTOMATION_HARNESS_GLOBALS must encode a mapping")
        global_variables = VariableStore(evidence, globals_value)

        package_components = Path(__file__).resolve().parents[1] / "resources" / "components.yaml"
        component_paths = [package_components]
        bundle_components = os.environ.get("AUTOMATION_HARNESS_COMPONENTS")
        if bundle_components:
            component_paths.append(Path(bundle_components))
        components = ComponentRepository.load(component_paths)

        step_libraries_raw = os.environ.get("AUTOMATION_HARNESS_STEP_LIBRARIES", "[]")
        try:
            step_library_values = json.loads(step_libraries_raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("AUTOMATION_HARNESS_STEP_LIBRARIES is not valid JSON") from exc
        if not isinstance(step_library_values, list) or not all(isinstance(item, str) for item in step_library_values):
            raise RuntimeError("AUTOMATION_HARNESS_STEP_LIBRARIES must encode a list of paths")
        steps = load_step_libraries(step_library_values)
        _write_step_catalog(run_dir, steps)

        context = cls(
            backend=backend,
            run_dir=run_dir,
            evidence=evidence,
            components=components,
            capabilities=capabilities,
            steps=steps,
            globals=global_variables,
        )
        # Backend-specific environment contracts are retained as a narrow
        # compatibility adapter rather than a generic context branch.
        from automation_harness.compat.context_environment import configure_legacy_environment_context
        configure_legacy_environment_context(context, os.environ)
        return context

    def component(self, component_id: str) -> ComponentHandle:
        # Historical component behavior is installed only when component work is
        # actually requested, not when the generic runtime is imported.
        from automation_harness.core.component_handle import ComponentHandle
        from automation_harness.core.locator_matching import install as install_locator_matching
        from automation_harness.core.javafx_menu_execution import install_javafx_menu_execution
        from automation_harness.core.resolution_retry import install_component_handle_retry
        install_locator_matching()
        install_component_handle_retry(ComponentHandle)
        install_javafx_menu_execution()
        definition = self.components.get(component_id)
        scoped = bind_component_lineage(
            definition,
            self.execution.effective_scope(definition),
            self.components,
            self.execution.active_window,
        )
        return ComponentHandle(self, scoped)

    def execution_scope(self, scope: Mapping[str, Any] | None):
        return self.execution.scope(scope)

    def prepare_gui_step(self, step_name: str, inputs: Mapping[str, Any]):
        """Establish the window precondition before pre-step image capture.

        Non-mutating assertions remain observational; their own evidence
        contracts handle any necessary window activation. Actions are still
        rechecked immediately before dispatch by ComponentHandle.execute().
        """
        # Compatibility-only legacy helper.  New runtime code calls the
        # backend hook instead, so importing TestContext remains headless.
        if getattr(self, "backend", None) != "live-desktop":
            return None
        from automation_harness.models.gui import ActionType
        actions = {
            "gui.button.click": ActionType.CLICK,
            "gui.text.set": ActionType.SET_TEXT,
            "gui.selection.select": ActionType.SELECT_ITEM,
        }
        if step_name != "gui.object.action" and step_name not in actions:
            return None
        component_id = inputs.get("component_id")
        if not isinstance(component_id, str) or not component_id:
            return None
        action = inputs.get("action") if step_name == "gui.object.action" else actions[step_name]
        return self.component(component_id).prepare_for_interaction(
            action, strategy=inputs.get("strategy"),
        )

    def run_step(
        self,
        step_name: str,
        /,
        *args: Any,
        bind_outputs: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        return self.steps.invoke(
            self,
            step_name,
            *args,
            bind_outputs=bind_outputs,
            **kwargs,
        )

    def run_step_detailed(
        self,
        step_name: str,
        /,
        *args: Any,
        bind_outputs: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> StepInvocationResult:
        return self.steps.invoke_detailed(
            self,
            step_name,
            *args,
            bind_outputs=bind_outputs,
            **kwargs,
        )

    def ref(self, path: str) -> VariableRef:
        assert self.globals is not None
        return self.globals.ref(path)

    def require_services(self) -> AutomationServices:
        assert self.services is not None
        return self.services

    def require_reference(self) -> Any:
        if self.reference is None:
            raise RuntimeError("operation requires the synthetic reference backend")
        return self.reference

    def register_service(self, key: ServiceKey[Any], service: Any) -> None:
        assert self.service_registry is not None
        self.service_registry.register(key, service)

    def require_service(self, key: ServiceKey[Any]) -> Any:
        assert self.service_registry is not None
        return self.service_registry.require(key)

    def publish_evidence(self, artifact: Any) -> None:
        """Publish domain evidence for the currently executing action.

        Evidence remains append-only in the run event log while this small
        execution-scoped collection lets the common runtime enforce required
        evidence without knowing the provider's artifact type.
        """
        from automation_harness.models.evidence_artifact import EvidenceArtifact
        if not isinstance(artifact, EvidenceArtifact):
            raise TypeError("published evidence must be an EvidenceArtifact")
        node_id = getattr(self, "execution_node_id", None)
        self.evidence_artifacts.append((node_id, artifact))
        self.evidence.record("evidence_artifact", node_id=node_id, **artifact.to_dict())


def _write_step_catalog(run_dir: Path, registry: StepRegistry) -> None:
    path = run_dir / "registered_steps.json"
    if path.exists():
        return
    payload = {
        "domains": list(registry.domains()),
        "steps": [definition.to_dict() for definition in registry.definitions()],
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    try:
        temporary.replace(path)
    except FileNotFoundError:
        pass
