from __future__ import annotations

import builtins
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from automation_harness.core.pointer_actions import click_bounds
from automation_harness.core.errors import ComponentResolutionError
from automation_harness.core.interaction_preparation import (
    InteractionPreparation,
    PreparationOutcome,
    preparation_requirement,
    validate_preparation,
)
from automation_harness.drivers.atspi_driver import AtspiDriver
from automation_harness.drivers.java_accessibility import JavaAccessibilityDriver
from automation_harness.drivers.java_agent import JavaAgentDriver
from automation_harness.core.object_resolution import owner_relative_bounds, resolve_live_capture
from automation_harness.core.object_ownership import owning_window_hint
from automation_harness.core.menu_navigation import resolve_navigation, selectors_from_navigation
from automation_harness.drivers.javafx_bridge import JavaFxBridgeDriver
from automation_harness.drivers.anchored_visual import AnchoredVisualDriver
from automation_harness.models.component import ComponentDefinition, ComponentState, ResolvedComponent
from automation_harness.models.gui import ActionType, ExecutionResult, GuiAction, GuiState, ObjectIdentity, ObjectType
from automation_harness.utils.wait import wait_for as wait_for_value


class UnsupportedComponentAction(RuntimeError):
    pass


class UnsupportedGuiAction(UnsupportedComponentAction):
    pass


class ComponentStateTimeout(TimeoutError):
    pass


@dataclass
class ComponentHandle:
    context: "TestContext"
    definition: ComponentDefinition

    def resolve(self) -> ResolvedComponent:
        errors: list[str] = []
        for strategy in self.definition.strategies:
            try:
                result = self._resolve_strategy(strategy.type, strategy.options)
                self.context.evidence.record(
                    "component_resolved",
                    component_id=self.definition.component_id,
                    strategy=result.strategy,
                    metadata=result.metadata,
                )
                return result
            except Exception as exc:
                errors.append(f"{strategy.type}: {type(exc).__name__}: {exc}")
                self.context.evidence.record(
                    "component_resolution_attempt_failed",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    error=f"{type(exc).__name__}: {exc}",
                )
        raise ComponentResolutionError(
            f"unable to resolve {self.definition.component_id!r}; " + "; ".join(errors)
        )

    def state(self) -> ComponentState:
        errors: list[str] = []
        for strategy in self.definition.strategies:
            try:
                result = self._state_strategy(strategy.type, strategy.options)
                self.context.evidence.record(
                    "component_state_observed",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    state=result.to_dict(),
                )
                return result
            except Exception as exc:
                errors.append(f"{strategy.type}: {type(exc).__name__}: {exc}")
                self.context.evidence.record(
                    "component_state_attempt_failed",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    error=f"{type(exc).__name__}: {exc}",
                )
        raise ComponentResolutionError(
            f"unable to inspect state for {self.definition.component_id!r}; " + "; ".join(errors)
        )

    def property(self, name: str) -> Any:
        if name in self.definition.properties:
            return self.definition.properties[name]
        return self.state().get(name)

    @builtins.property
    def identity(self) -> ObjectIdentity:
        return ObjectIdentity(
            self.definition.object_id,
            name=self.definition.component_id,
            framework_id=self.definition.framework,
        )

    @builtins.property
    def object_type(self):
        return self.definition.object_type

    def supports(self, action: ActionType | str) -> bool:
        return self.definition.supports(ActionType(action))

    def gui_state(self) -> GuiState:
        state = self.state()
        return GuiState(state.present, state.visible, state.enabled, state.focused, state.properties)

    def execute(self, action: GuiAction | ActionType | str | dict, *, strategy: str | None = None) -> ExecutionResult:
        """Execute one validated semantic action through the configured strategies."""
        semantic = GuiAction.from_value(action)
        if not self.supports(semantic.type):
            available = ", ".join(sorted(item.value for item in self.definition.semantic_actions)) or "none"
            raise UnsupportedGuiAction(
                f"object {self.definition.component_id!r} type {self.definition.object_type.value} does not support "
                f"{semantic.type.value}; supported actions: {available}"
            )
        if strategy not in {None, "pointer", "accessibility", "atspi", "java_accessibility", "javafx", "java_agent"}:
            raise ComponentResolutionError(f"execution strategy {strategy!r} is not available for this object")

        execution_strategy = strategy or "accessibility"
        preparation = None
        try:
            preparation = self.prepare_for_interaction(semantic, strategy=strategy)
            if preparation.strategy != "none":
                execution_strategy = preparation.strategy
            if semantic.type in {ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.RIGHT_CLICK}:
                if strategy not in {None, "pointer"}:
                    raise ComponentResolutionError(
                        f"{semantic.type.value} is a pointer action and cannot use strategy {strategy!r}"
                    )
                resolved = self.resolve()
                bounds = resolved.metadata.get("bounds")
                if bounds is None:
                    raise ComponentResolutionError(
                        f"resolved object {self.definition.component_id!r} has no screen bounds for pointer interaction"
                    )
                payload = click_bounds(bounds, semantic.type)
                payload["resolved_strategy"] = resolved.strategy
                execution_strategy = "pointer"
            elif semantic.type == ActionType.FOCUS:
                if preparation is None:
                    raise ComponentResolutionError("focus preparation produced no result")
                payload = dict(preparation.component_focus.details)
                payload["focused"] = preparation.component_focus.success
            elif semantic.type == ActionType.ACTIVATE:
                payload = self.activate()
            elif semantic.type == ActionType.CLOSE:
                if self.definition.object_type not in {ObjectType.WINDOW, ObjectType.DIALOG}:
                    raise UnsupportedGuiAction("close applies only to windows and dialogs")
                # Close has side effects even when the native caller reports
                # failure (for example, an application's handler can veto the
                # request). Never dispatch a second close through a fallback
                # backend after the first native attempt.
                payload = self._accessibility_operation(
                    "close window", "close_window", fail_closed=True,
                )
            elif semantic.type == ActionType.SET_TEXT:
                if not isinstance(semantic.value, str):
                    raise ValueError("set_text requires a string value")
                payload = self.set_text(semantic.value)
            elif semantic.type == ActionType.CLEAR_TEXT:
                payload = self.set_text("")
            elif semantic.type == ActionType.APPEND_TEXT:
                if not isinstance(semantic.value, str):
                    raise ValueError("append_text requires a string value")
                payload = self.set_text(self.get_text() + semantic.value)
            elif semantic.type == ActionType.SELECT_ITEM and self.definition.object_type is ObjectType.TAB_CONTAINER and (
                isinstance(semantic.value, str)
                or semantic.options.get("path") is not None
                or (
                    semantic.selector is not None
                    and any(key in semantic.selector.criteria for key in ("id", "text", "name"))
                )
            ):
                # Logical Tabs do not live in the JavaFX scene graph. Select
                # within the resolved TabPane model rather than clicking skins
                # or trusting a stale global tab index.
                if semantic.selector is not None:
                    criteria = dict(semantic.selector.criteria)
                elif semantic.options.get("path") is not None:
                    path = resolve_navigation(self.definition.subobjects, semantic.options["path"])
                    selectors = self._menu_path_selectors(path)
                    if len(selectors) != 1:
                        raise ValueError("tab selection path must resolve to one logical child")
                    criteria = dict(selectors[0].get("criteria") or {})
                else:
                    criteria = {"text": semantic.value}
                if "name" in criteria and "text" not in criteria:
                    criteria["text"] = criteria.pop("name")
                payload = self._accessibility_operation("select tab", "select_tab", criteria)
            elif semantic.type == ActionType.SELECT_ITEM and (
                semantic.options.get("path") is not None
                or isinstance(semantic.value, str)
                or (self.definition.object_type is ObjectType.COMBO_BOX and semantic.selector is not None)
            ):
                navigation = semantic.options.get("path", semantic.value)
                if self.definition.object_type is ObjectType.COMBO_BOX:
                    if navigation is None and semantic.selector is not None:
                        criteria = dict(semantic.selector.criteria)
                        if "name" in criteria and "text" not in criteria:
                            criteria["text"] = criteria.pop("name")
                        if not criteria:
                            raise ValueError("popup item selector requires criteria")
                        selectors = [{"kind": "popup_item", "criteria": criteria}]
                    elif isinstance(navigation, str):
                        selectors = [{"kind": "popup_item", "criteria": {"text": navigation}}]
                    else:
                        path = resolve_navigation(self.definition.subobjects, navigation)
                        selectors = self._menu_path_selectors(path)
                else:
                    path = resolve_navigation(self.definition.subobjects, navigation)
                    selectors = self._menu_path_selectors(path)
                operation = "select_popup_path" if self.definition.object_type is ObjectType.COMBO_BOX else "select_menu_path"
                payload = self._accessibility_operation("select popup item", operation, selectors)
            elif semantic.type in {ActionType.SELECT, ActionType.SELECT_ITEM, ActionType.SELECT_ROW, ActionType.SELECT_CELL}:
                index = semantic.value
                if index is None and semantic.selector is not None:
                    index = semantic.selector.criteria.get("index")
                if not isinstance(index, int):
                    raise ValueError(f"{semantic.type.value} currently requires selector.criteria.index")
                payload = self.select_child(index)
            elif semantic.type == ActionType.SELECT_MENU_ITEM:
                navigation = semantic.options.get("path", semantic.value)
                selectors = selectors_from_navigation(self.definition.subobjects, navigation)
                payload = self._accessibility_operation(
                    "select menu item", "select_menu_path", selectors,
                )
            elif semantic.type == ActionType.SET_VALUE:
                if not isinstance(semantic.value, (int, float)) or isinstance(semantic.value, bool):
                    raise ValueError("set_value requires a numeric value")
                payload = self.set_value(float(semantic.value))
            else:
                raise ComponentResolutionError(
                    f"semantic action {semantic.type.value!r} is declared but has no executor for the current strategy chain"
                )
        except Exception as exc:
            self.context.evidence.record(
                "gui_action_attempt_failed",
                component_id=self.definition.component_id,
                action=semantic.to_dict(),
                strategy=execution_strategy,
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        result = ExecutionResult(
            semantic.type,
            execution_strategy,
            payload,
            ({"strategy": execution_strategy, "success": True},),
        )
        self.context.evidence.record(
            "gui_action_executed",
            component_id=self.definition.component_id,
            action=semantic.to_dict(),
            strategy=result.strategy,
            result=dict(payload),
            preparation=preparation.to_dict() if preparation is not None else None,
        )
        return result

    def _owning_javafx_window(self) -> str | None:
        """Derive a Stage from canonical ownership, never from a child label."""
        explicit = owning_window_hint(
            self.definition, getattr(self.context, "components", None),
        )
        if explicit is not None:
            return explicit
        # Older canonical window proxies were captured with only the exact
        # Stage caption as mandatory accessible_text and window_proxy=True.
        # This is a safe title hint ONLY for a true Window/Dialog proxy, not
        # for TabPane roots or any arbitrary descendant's visible text.
        if (
            self.definition.object_type not in {ObjectType.WINDOW, ObjectType.DIALOG}
            or dict(self.definition.properties or {}).get("window_proxy") is not True
        ):
            return None
        candidates = set()
        for strategy in self.definition.strategies:
            if strategy.type != "javafx":
                continue
            identity = strategy.options.get("identification")
            if not isinstance(identity, Mapping):
                continue
            mandatory = identity.get("mandatory")
            if not isinstance(mandatory, Mapping):
                continue
            caption = mandatory.get("accessible_text")
            if isinstance(caption, str) and caption.strip():
                candidates.add(caption.strip())
        if len(candidates) > 1:
            raise ComponentResolutionError(
                "conflicting JavaFX Stage captions on canonical window proxy %r"
                % self.definition.component_id
            )
        return next(iter(candidates), None)

    def _scoped_identification(
        self, strategy_type: str, identification: Mapping[str, Any] | None,
    ) -> Mapping[str, Any] | None:
        """Apply persisted owning-window scope without mutating a canonical OR.

        The same scoped identity is used for preparation and *all* JavaFX
        actions, assertions and direct resolution. A duplicated control ID in
        a different Stage must never silently satisfy a repository reference.
        """
        if strategy_type != "javafx":
            return identification
        window = self._owning_javafx_window()
        if window is None or not identification:
            return identification
        identity = dict(identification)
        if "mandatory" not in identity:
            # Preserve legacy flat locators by normalizing the container
            # before adding assistive ownership evidence.
            legacy = {key: value for key, value in identity.items()
                      if key not in {"assistive", "ordinal"}}
            identity = {"mandatory": legacy, "assistive": identity.get("assistive", {})}
        mandatory = identity.get("mandatory")
        assistive = identity.get("assistive")
        if isinstance(mandatory, Mapping) and mandatory.get("window") not in (None, window):
            raise ComponentResolutionError("conflicting JavaFX window identity and ownership scope")
        scoped = dict(assistive) if isinstance(assistive, Mapping) else {}
        if scoped.get("window") not in (None, window):
            raise ComponentResolutionError("conflicting JavaFX window locator and ownership scope")
        scoped["window"] = window
        identity["assistive"] = scoped
        return identity

    def prepare_for_interaction(
        self,
        action: GuiAction | ActionType | str | dict,
        *,
        strategy: str | None = None,
    ) -> InteractionPreparation:
        """Establish live-desktop interaction preconditions without firing the object."""
        semantic = GuiAction.from_value(action)
        requirement = preparation_requirement(
            semantic,
            object_type=self.definition.object_type,
        )
        if getattr(self.context, "backend", None) != "live-desktop":
            preparation = InteractionPreparation(
                "none",
                PreparationOutcome.skipped("activate_window", "not a live-desktop execution"),
                PreparationOutcome.skipped("focus", "not a live-desktop execution"),
            )
            self.context.evidence.record(
                "interaction_prepared",
                component_id=self.definition.component_id,
                action=semantic.to_dict(),
                preparation=preparation.to_dict(),
            )
            return preparation

        candidates = [
            item for item in self.definition.strategies
            if item.type in {"atspi", "java_accessibility", "javafx", "java_agent"}
            and strategy in {None, "accessibility", item.type}
        ]
        if not candidates:
            # Visual targets are actionable only after their canonical owner
            # has established foreground. A stale coordinate alone cannot
            # authorize interaction with an arbitrary desktop window.
            visual = next(
                (item for item in self.definition.strategies
                 if item.type == "anchored_visual"), None,
            )
            if visual is not None and requirement.activate_window:
                visited = {self.definition.object_id}
                owner_id = self.definition.owner_object_id
                while owner_id:
                    if owner_id in visited:
                        raise ComponentResolutionError("cyclic visual object ownership")
                    visited.add(owner_id)
                    owner = self.context.components.get(owner_id)
                    if any(item.type in {
                        "atspi", "java_accessibility", "javafx", "java_agent",
                    } for item in owner.strategies):
                        outcome = ComponentHandle(self.context, owner).prepare_for_interaction(
                            ActionType.SELECT_MENU_ITEM,
                        )
                        preparation = InteractionPreparation(
                            "visual-owner:" + outcome.strategy,
                            outcome.window_activation,
                            PreparationOutcome.skipped("focus", "pointer action on visual child"),
                        )
                        self.context.evidence.record(
                            "interaction_prepared",
                            component_id=self.definition.component_id,
                            action=semantic.to_dict(),
                            preparation=preparation.to_dict(),
                            owner_object_id=owner.object_id,
                        )
                        validate_preparation(requirement, preparation)
                        return preparation
                    owner_id = owner.owner_object_id
                anchor = visual.options.get("anchor_identification")
                if anchor:
                    driver = AtspiDriver(self.context)
                    try:
                        orchestrator = getattr(self.context, "window_orchestrator", None)
                        details = (
                            orchestrator.ensure_foreground(
                                component_id=self.definition.component_id,
                                object_id=self.definition.object_id,
                                driver=driver,
                                strategy="atspi-anchor",
                                arguments={"identification": anchor},
                            )
                            if orchestrator is not None
                            else driver.activate_window(identification=anchor)
                        )
                        activation = PreparationOutcome(
                            "activate_window", True, True, details=details,
                        )
                    except Exception as exc:
                        activation = PreparationOutcome(
                            "activate_window", True, False,
                            error="%s: %s" % (type(exc).__name__, exc),
                        )
                else:
                    activation = PreparationOutcome(
                        "activate_window", False, False, supported=False,
                        error="visual object has no canonical accessibility owner or anchor locator",
                    )
                preparation = InteractionPreparation(
                    "visual-anchor", activation,
                    PreparationOutcome.skipped("focus", "visual target"),
                )
                self.context.evidence.record(
                    "interaction_prepared",
                    component_id=self.definition.component_id,
                    action=semantic.to_dict(),
                    preparation=preparation.to_dict(),
                )
                validate_preparation(requirement, preparation)
                return preparation
            preparation = InteractionPreparation(
                "none",
                PreparationOutcome.skipped("activate_window", "no accessibility-backed strategy"),
                PreparationOutcome.skipped("focus", "no accessibility-backed strategy"),
            )
            self.context.evidence.record(
                "interaction_prepared",
                component_id=self.definition.component_id,
                action=semantic.to_dict(),
                preparation=preparation.to_dict(),
            )
            return preparation

        selected = candidates[0]
        identification = selected.options.get("identification")
        if selected.type == "atspi":
            driver = AtspiDriver(self.context)
            kwargs = {
                "identification": identification,
                "name": _optional_str(selected.options.get("name")),
                "role": _optional_str(selected.options.get("role")),
                "accessible_id": _optional_str(selected.options.get("accessible_id")),
            }
        else:
            if selected.type == "java_accessibility":
                driver = JavaAccessibilityDriver(self.context)
            elif selected.type == "java_agent":
                driver = JavaAgentDriver(self.context)
            else:
                driver = JavaFxBridgeDriver(self.context)
            kwargs = {"identification": self._scoped_identification(selected.type, identification)}
            if selected.type == "javafx":
                # Authored ownership is independent of target locator details.
                # This covers every JavaFX control type, including logical menus
                # and dialog controls whose locators omit the window qualifier.
                owner_window = self._owning_javafx_window()
                if owner_window is not None:
                    kwargs["window"] = owner_window

        window = PreparationOutcome.skipped("activate_window", "not required")
        focus = PreparationOutcome.skipped("focus", "not required")
        if requirement.activate_window:
            method = getattr(driver, "activate_window", None)
            if method is None:
                window = PreparationOutcome(
                    "activate_window", False, not requirement.require_window_activation,
                    supported=False, error=f"{selected.type} does not yet implement window activation",
                )
            else:
                try:
                    orchestrator = getattr(self.context, "window_orchestrator", None)
                    if orchestrator is None:
                        details = method(**kwargs)
                    else:
                        details = orchestrator.ensure_foreground(
                            component_id=self.definition.component_id,
                            object_id=self.definition.object_id,
                            driver=driver,
                            strategy=selected.type,
                            arguments=kwargs,
                        )
                    window = PreparationOutcome("activate_window", True, True, details=details)
                except Exception as exc:
                    window = PreparationOutcome(
                        "activate_window", True, False,
                        error=f"{type(exc).__name__}: {exc}",
                    )
        if requirement.request_focus:
            method = getattr(driver, "focus", None)
            if method is None:
                focus = PreparationOutcome(
                    "focus", False, not requirement.require_focus,
                    supported=False, error=f"{selected.type} does not yet implement component focus",
                )
            else:
                try:
                    details = method(**kwargs)
                    focus = PreparationOutcome("focus", True, True, details=details)
                except Exception as exc:
                    focus = PreparationOutcome(
                        "focus", True, False,
                        error=f"{type(exc).__name__}: {exc}",
                    )

        preparation = InteractionPreparation(selected.type, window, focus)
        self.context.evidence.record(
            "interaction_prepared",
            component_id=self.definition.component_id,
            action=semantic.to_dict(),
            preparation=preparation.to_dict(),
        )
        validate_preparation(requirement, preparation)
        return preparation

    def assert_state(self, **expected: Any) -> ComponentState:
        observed = self.state()
        mismatches = {
            name: (value, observed.get(name))
            for name, value in expected.items()
            if observed.get(name) != value
        }
        if mismatches:
            details = ", ".join(
                f"{name}: expected {wanted!r}, actual {actual!r}"
                for name, (wanted, actual) in mismatches.items()
            )
            raise AssertionError(f"component {self.definition.component_id!r} state mismatch: {details}")
        return observed

    def assert_visual(self, *, profile=None):
        """Assert this component's framebuffer bounds match its approved visual gold."""
        from automation_harness.drivers.vision_driver import VisionDriver
        return VisionDriver(self.context).compare_component_baseline(self, profile=profile)

    def wait_for(self, *, timeout: float = 5.0, interval: float = 0.1, **expected: Any) -> ComponentState:
        last: ComponentState | None = None

        def predicate() -> bool:
            nonlocal last
            last = self.state()
            return all(last.get(name) == value for name, value in expected.items())

        try:
            wait_for_value(lambda: predicate(), timeout=timeout, interval=interval, description=f"{self.definition.component_id} state {expected}")
        except TimeoutError as exc:
            actual = last.to_dict() if last is not None else None
            raise ComponentStateTimeout(
                f"component {self.definition.component_id!r} did not reach {expected!r} within {timeout}s; "
                f"last observed state={actual!r}"
            ) from exc
        assert last is not None
        return last

    def activate(self) -> dict[str, Any]:
        if "activate" not in self.definition.actions and not self.supports(ActionType.ACTIVATE):
            raise UnsupportedComponentAction(
                f"component {self.definition.component_id!r} does not support activation"
            )

        errors: list[str] = []
        for strategy in self.definition.strategies:
            try:
                result = self._activate_strategy(strategy.type, strategy.options)
                self.context.evidence.record(
                    "component_activated",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    result=result,
                )
                return result
            except Exception as exc:
                errors.append(f"{strategy.type}: {type(exc).__name__}: {exc}")
                self.context.evidence.record(
                    "component_activation_attempt_failed",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    error=f"{type(exc).__name__}: {exc}",
                )
        raise ComponentResolutionError(
            f"unable to activate {self.definition.component_id!r}; " + "; ".join(errors)
        )

    def get_text(self) -> str:
        return self._accessibility_operation("read text", "get_text")

    def set_text(self, value: str) -> dict[str, Any]:
        return self._accessibility_operation("set text", "set_text", value)

    def get_selection(self) -> list[str]:
        return self._accessibility_operation("read selection", "get_selection")

    def select_child(self, child_index: int) -> dict[str, Any]:
        return self._accessibility_operation("select child", "select_child", child_index)

    def _menu_path_selectors(self, path: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        current = self.definition.subobjects
        selectors: list[dict[str, Any]] = []
        walked: list[str] = []
        for segment in path:
            walked.append(segment)
            raw = current.get(segment)
            if not isinstance(raw, dict):
                raise ValueError(
                    "menu path %r is not defined under %r"
                    % (segment, ".".join(walked[:-1]) or self.definition.component_id)
                )
            selector = {
                key: value for key, value in raw.items()
                if key in {"kind", "criteria", "ordinal", "relative_offset"}
            }
            criteria = selector.get("criteria")
            if not isinstance(selector.get("kind"), str) or not isinstance(criteria, dict):
                raise ValueError("menu path %r has an invalid persisted selector" % ".".join(walked))
            selectors.append(selector)
            nested = raw.get("subobjects", {})
            current = nested if isinstance(nested, dict) else {}
        return selectors

    def get_value(self) -> float:
        return self._accessibility_operation("read value", "get_value")

    def set_value(self, value: float) -> dict[str, Any]:
        return self._accessibility_operation("set value", "set_value", value)

    def _accessibility_operation(
        self, label: str, method: str, *args: Any, fail_closed: bool = False,
    ):
        errors: list[str] = []
        for strategy in self.definition.strategies:
            if strategy.type not in {"atspi", "java_accessibility", "javafx", "java_agent"}:
                continue
            try:
                if strategy.type == "atspi":
                    driver = AtspiDriver(self.context)
                elif strategy.type == "java_accessibility":
                    driver = JavaAccessibilityDriver(self.context)
                elif strategy.type == "java_agent":
                    driver = JavaAgentDriver(self.context)
                else:
                    driver = JavaFxBridgeDriver(self.context)
                identification = self._scoped_identification(
                    strategy.type, strategy.options.get("identification"),
                )
                result = getattr(driver, method)(*args, identification=identification)
                self.context.evidence.record(
                    "component_accessibility_operation",
                    component_id=self.definition.component_id,
                    strategy=strategy.type,
                    operation=method,
                    result=result,
                )
                return result
            except Exception as exc:
                errors.append(f"{strategy.type}: {type(exc).__name__}: {exc}")
                if fail_closed:
                    raise ComponentResolutionError(
                        f"unable to {label} for {self.definition.component_id!r}; "
                        f"native close attempted once via {strategy.type}; "
                        f"no fallback close dispatched; {type(exc).__name__}: {exc}"
                    ) from exc
        raise ComponentResolutionError(
            f"unable to {label} for {self.definition.component_id!r}; "
            + "; ".join(errors or ["no compatible accessibility strategy"])
        )

    def _resolve_strategy(self, strategy_type: str, options: dict[str, Any]) -> ResolvedComponent:
        if strategy_type in {"atspi", "java_accessibility", "java_agent", "javafx"}:
            if strategy_type == "javafx":
                options = dict(options)
                options["identification"] = self._scoped_identification(
                    strategy_type, options.get("identification"),
                )
            captured = resolve_live_capture(strategy_type, options, context=self.context)
            metadata = captured.to_dict()
            metadata["bounds"] = list(captured.bounds) if captured.bounds else None
            return ResolvedComponent(self.definition.component_id, strategy_type, metadata)
        if strategy_type == "anchored_visual":
            if self.definition.owner_object_id:
                status = str(dict(self.definition.properties or {}).get("locator_status") or "ready")
                if status == "needs_recapture":
                    raise ComponentResolutionError(
                        f"visual object {self.definition.component_id!r} requires recapture after reparenting"
                    )
                owner = self.context.components.get(self.definition.owner_object_id)
                owner_result = ComponentHandle(self.context, owner).resolve()
                owner_bounds = owner_result.metadata.get("bounds")
                relative = options.get("relative_bounds")
                bounds = owner_relative_bounds(owner_bounds, relative)
                return ResolvedComponent(
                    self.definition.component_id,
                    "anchored_visual",
                    {
                        "bounds": list(bounds),
                        "anchor_bounds": list(owner_bounds),
                        "owner_object_id": self.definition.owner_object_id,
                        "coordinate_space": "normalized-owner",
                    },
                )
            return AnchoredVisualDriver(self.context).resolve(
                self.definition.component_id,
                anchor_identification=options.get("anchor_identification"),
                relative_bounds=options.get("relative_bounds"),
            )
        if strategy_type == "reference_inspection":
            reference = self.context.require_reference()
            component_id = str(options.get("component_id", self.definition.component_id))
            result = reference.request("ui_component", component_id=component_id)
            if not result.get("present", False):
                raise LookupError(f"reference UI component not present: {component_id}")
            return ResolvedComponent(
                component_id=self.definition.component_id,
                strategy="reference_inspection",
                metadata=dict(result),
            )
        raise ValueError(f"unsupported component strategy: {strategy_type}")

    def _state_strategy(self, strategy_type: str, options: dict[str, Any]) -> ComponentState:
        if strategy_type == "atspi":
            return AtspiDriver(self.context).state(
                identification=options.get("identification"),
                name=_optional_str(options.get("name")),
                role=_optional_str(options.get("role")),
                accessible_id=_optional_str(options.get("accessible_id")),
            )
        if strategy_type == "java_accessibility":
            return JavaAccessibilityDriver(self.context).state(identification=options.get("identification"))
        if strategy_type == "java_agent":
            return JavaAgentDriver(self.context).state(identification=options.get("identification"))
        if strategy_type == "javafx":
            return JavaFxBridgeDriver(self.context).state(
                identification=self._scoped_identification(strategy_type, options.get("identification")),
            )
        if strategy_type == "anchored_visual":
            if self.definition.owner_object_id:
                resolved = self._resolve_strategy(strategy_type, options)
                return ComponentState(
                    present=True, visible=True, showing=True,
                    properties=dict(resolved.metadata),
                )
            return AnchoredVisualDriver(self.context).state(
                anchor_identification=options.get("anchor_identification"),
                relative_bounds=options.get("relative_bounds"),
            )
        if strategy_type == "reference_inspection":
            reference = self.context.require_reference()
            component_id = str(options.get("component_id", self.definition.component_id))
            result = reference.request("ui_component", component_id=component_id)
            return ComponentState(
                present=bool(result.get("present", False)),
                visible=_optional_bool(result.get("visible")),
                showing=_optional_bool(result.get("showing")),
                enabled=_optional_bool(result.get("enabled")),
                focused=_optional_bool(result.get("focused")),
                selected=_optional_bool(result.get("selected")),
                checked=_optional_bool(result.get("checked")),
                pressed=_optional_bool(result.get("pressed")),
                expanded=_optional_bool(result.get("expanded")),
                editable=_optional_bool(result.get("editable")),
                readonly=_optional_bool(result.get("readonly")),
                active=_optional_bool(result.get("active")),
                sensitive=_optional_bool(result.get("sensitive")),
                properties={
                    key: value
                    for key, value in result.items()
                    if key not in {
                        "present", "visible", "showing", "enabled", "focused", "selected",
                        "checked", "pressed", "expanded", "editable", "readonly", "active", "sensitive",
                    }
                },
            )
        raise ValueError(f"unsupported component strategy: {strategy_type}")

    def _activate_strategy(self, strategy_type: str, options: dict[str, Any]) -> dict[str, Any]:
        if strategy_type == "atspi":
            return AtspiDriver(self.context).activate(
                identification=options.get("identification"),
                name=_optional_str(options.get("name")),
                role=_optional_str(options.get("role")),
                accessible_id=_optional_str(options.get("accessible_id")),
            )
        if strategy_type == "java_accessibility":
            return JavaAccessibilityDriver(self.context).activate(identification=options.get("identification"))
        if strategy_type == "java_agent":
            return JavaAgentDriver(self.context).activate(identification=options.get("identification"))
        if strategy_type == "javafx":
            return JavaFxBridgeDriver(self.context).activate(
                identification=self._scoped_identification(strategy_type, options.get("identification")),
            )
        if strategy_type == "reference_inspection":
            raise UnsupportedComponentAction(
                "reference_inspection is read-only and cannot activate UI components"
            )
        raise ValueError(f"unsupported component strategy: {strategy_type}")


def _optional_str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _optional_bool(value: Any) -> bool | None:
    return bool(value) if value is not None else None


if TYPE_CHECKING:
    from automation_harness.core.test_context import TestContext
