"""Provisioning plan presentation; mutations are intentionally explicit."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import json
import platform
import sys
import hashlib
from datetime import UTC, datetime
from typing import Callable

from .config import DesiredState, Environment, resolve_capabilities
from .providers import ProviderError, Runner, apply, qualify, run
from .transaction import AdvisoryLock, ManagedTransaction, TransactionError, atomic_json, recover


def plan(state: DesiredState) -> dict[str, object]:
    """Return a serializable, side-effect-free plan for a desired state."""
    resolved = resolve_capabilities(state)
    return {
        "schema_version": 1,
        "source": str(state.source),
        "profile": state.profile,
        "selected_capabilities": list(state.include),
        "excluded_capabilities": list(state.exclude),
        "resolved_capabilities": list(resolved),
        "environment": {key: str(value) if isinstance(value, Path) else value
                        for key, value in asdict(state.environment).items()},
        "observed": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
    }


def render_plan(state: DesiredState) -> str:
    return json.dumps(plan(state), indent=2, sort_keys=True) + "\n"


class ProvisioningError(RuntimeError):
    pass


def state_from_manifest(path: Path) -> DesiredState:
    """Reconstruct desired state from a successful, setup-managed manifest."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        environment = content["environment"]
        return DesiredState(
            path.resolve(),
            content["profile"],
            tuple(content.get("selected_capabilities", [])),
            tuple(content.get("excluded_capabilities", [])),
            Environment(Path(environment["python"]), Path(environment["venv"]), path.resolve(),
                        environment["system_site_packages"]),
        )
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ProvisioningError(f"cannot reconstruct desired state from manifest: {path}") from exc


def _state_paths(state: DesiredState) -> tuple[Path, Path, Path]:
    manifest = state.environment.manifest
    return (manifest.with_suffix(manifest.suffix + ".journal.json"),
            manifest.with_suffix(manifest.suffix + ".lock"), manifest)


def _validate_targets(state: DesiredState, root: Path) -> None:
    venv = state.environment.venv
    manifest = state.environment.manifest
    for target in (venv, manifest):
        if target == root or root in target.parents:
            raise ProvisioningError(f"managed target must not be inside the source tree: {target}")
        if target.is_symlink():
            raise ProvisioningError(f"managed target must not be a symlink: {target}")
    if venv == manifest or venv in manifest.parents or manifest in venv.parents:
        raise ProvisioningError("virtual environment and manifest paths must not overlap")


def _verify_interpreter(python: Path, root: Path, runner: Runner) -> None:
    runner([str(python), "-c", "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))"], root)


def _fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for relative in ("pyproject.toml", "setup.py"):
        path = root / relative
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _load_managed_manifest(manifest: Path, state: DesiredState, root: Path) -> dict[str, object]:
    try:
        prior = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProvisioningError(f"cannot read existing managed manifest: {manifest}") from exc
    environment = prior.get("environment")
    if not isinstance(environment, dict) or prior.get("source_root") != str(root):
        raise ProvisioningError("existing manifest is not owned by this checkout")
    if environment.get("venv") != str(state.environment.venv):
        raise ProvisioningError("existing manifest virtual environment does not match configuration")
    if environment.get("system_site_packages") != state.environment.system_site_packages:
        raise ProvisioningError("system_site_packages cannot change during update")
    prior_capabilities = tuple(prior.get("resolved_capabilities", []))
    if prior_capabilities != resolve_capabilities(state):
        raise ProvisioningError(
            "capability selection changes are not yet safe during --update; use a new managed environment"
        )
    return prior


def execute(
    state: DesiredState,
    *,
    root: Path,
    update: bool = False,
    runner: Runner = run,
    fault: Callable[[str], None] | None = None,
    progress: Callable[[str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, object]:
    """Apply a desired state, restoring managed files if application fails."""
    def report(message: str) -> None:
        if progress:
            progress(message)

    def check_cancelled() -> None:
        if cancelled and cancelled():
            raise ProvisioningError("setup was cancelled")

    root = root.resolve()
    _validate_targets(state, root)
    journal, lock, manifest = _state_paths(state)
    if journal.exists():
        raise ProvisioningError(f"pending transaction exists; use --rollback: {journal}")
    resolved = resolve_capabilities(state)
    try:
        with AdvisoryLock(lock):
            report("Checking Python 3.12 interpreter")
            _verify_interpreter(state.environment.python, root, runner)
            if update:
                _load_managed_manifest(manifest, state, root)
            elif manifest.exists():
                raise ProvisioningError("managed manifest already exists; use --update or select a new environment")
            elif state.environment.venv.exists():
                raise ProvisioningError("managed virtual environment already exists without a manifest")
            transaction = ManagedTransaction.begin(journal, (state.environment.venv, manifest))
            try:
                outcomes: dict[str, str] = {}
                for capability in resolved:
                    check_cancelled()
                    report(f"Provisioning capability: {capability}")
                    apply(capability, python=state.environment.python, venv=state.environment.venv,
                          root=root, system_site_packages=state.environment.system_site_packages,
                          runner=runner)
                    if fault:
                        fault(capability)
                # A qualification may depend on a separately selected provider
                # (for example desktop selftest needs vision's framebuffer
                # support). Do not report partial installation as qualification.
                for capability in resolved:
                    check_cancelled()
                    report(f"Qualifying capability: {capability}")
                    outcomes[capability] = qualify(capability, venv=state.environment.venv,
                                                   root=root, runner=runner)
                result = plan(state)
                result.update({
                    "completed_at": datetime.now(UTC).isoformat(),
                    "qualification": outcomes,
                    "source_root": str(root),
                    "source_fingerprint": _fingerprint(root),
                })
                check_cancelled()
                report("Writing managed manifest")
                atomic_json(manifest, result)
                transaction.commit()
                report("Setup completed successfully")
                return result
            except BaseException:
                report("Restoring managed files after incomplete setup")
                transaction.restore()
                raise
    except (TransactionError, ProviderError) as exc:
        raise ProvisioningError(str(exc)) from exc


def rollback(state: DesiredState, *, root: Path) -> None:
    _validate_targets(state, root.resolve())
    journal, lock, _ = _state_paths(state)
    with AdvisoryLock(lock):
        if not journal.exists():
            raise ProvisioningError(f"no pending transaction journal exists: {journal}")
        try:
            recover(journal)
        except TransactionError as exc:
            raise ProvisioningError(str(exc)) from exc
