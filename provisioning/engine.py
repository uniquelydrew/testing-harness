"""Provisioning plan presentation; mutations are intentionally explicit."""

from __future__ import annotations

from dataclasses import asdict
from contextlib import ExitStack, contextmanager
from pathlib import Path
import json
import platform
import signal
import sys
import hashlib
import subprocess
import tempfile
import threading
from datetime import UTC, datetime
from typing import Callable

from .config import DesiredState, Environment, resolve_capabilities
from .providers import ProviderError, Runner, apply, qualify, run
from .preflight import PreflightError, check as preflight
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


@contextmanager
def _handled_interrupts():
    """Route terminal interrupts through transaction restoration when possible."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {signum: signal.getsignal(signum) for signum in (signal.SIGINT, signal.SIGTERM)}

    def interrupted(signum: int, _frame: object) -> None:
        raise ProvisioningError(f"setup interrupted by {signal.Signals(signum).name}")

    for signum in previous:
        signal.signal(signum, interrupted)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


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


def _resource_lock_path(path: Path) -> Path:
    """Map a managed resource to a stable lock outside that resource."""
    identity = str(path.resolve()).encode("utf-8")
    return Path(tempfile.gettempdir()) / "automation-harness-locks" / (
        hashlib.sha256(identity).hexdigest() + ".lock"
    )


@contextmanager
def _resource_locks(paths: tuple[Path, ...]):
    """Lock every shared mutable resource in deterministic order."""
    lock_paths = sorted({_resource_lock_path(path) for path in paths}, key=str)
    with ExitStack() as stack:
        for lock_path in lock_paths:
            stack.enter_context(AdvisoryLock(lock_path))
        yield


def _shared_build_targets(root: Path, resolved: tuple[str, ...]) -> tuple[Path, ...]:
    """Known shared build directories that Java providers are allowed to replace."""
    locations = {
        "swing": root / "java-agent" / "build",
        "javafx": root / "javafx_agent" / "build",
    }
    targets = tuple(locations[capability] for capability in ("swing", "javafx")
                    if capability in resolved)
    for target in targets:
        if target.is_symlink():
            raise ProvisioningError(f"shared agent build target must not be a symlink: {target}")
    return targets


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
    """Fingerprint provisioning inputs, excluding generated build products."""
    digest = hashlib.sha256()
    inputs = [root / "pyproject.toml", root / "setup.py"]
    for directory in (root / "automation_harness", root / "provisioning", root / "java-agent", root / "javafx_agent"):
        if directory.is_dir():
            inputs.extend(path for path in directory.rglob("*") if path.is_file()
                          and "build" not in path.parts and "__pycache__" not in path.parts)
    for path in sorted(inputs, key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _agent_artifacts(root: Path, resolved: tuple[str, ...]) -> dict[str, dict[str, str]]:
    locations = {
        "swing": root / "java-agent" / "build" / "automation-harness-agent.jar",
        "javafx": root / "javafx_agent" / "build" / "automation-harness-javafx-agent.jar",
    }
    artifacts: dict[str, dict[str, str]] = {}
    for capability in ("swing", "javafx"):
        if capability in resolved:
            path = locations[capability]
            if not path.is_file():
                raise ProvisioningError(f"{capability} artifact is missing after qualification: {path}")
            artifacts[capability] = {
                "path": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
    return artifacts


def _reusable_agent_capabilities(prior: dict[str, object] | None, *, root: Path,
                                 source_fingerprint: str) -> set[str]:
    """Reuse only previously qualified agent artifacts with matching evidence."""
    if not prior or prior.get("source_fingerprint") != source_fingerprint:
        return set()
    recorded = prior.get("agent_artifacts")
    if not isinstance(recorded, dict):
        return set()
    reusable: set[str] = set()
    for capability, path in {
        "swing": root / "java-agent" / "build" / "automation-harness-agent.jar",
        "javafx": root / "javafx_agent" / "build" / "automation-harness-javafx-agent.jar",
    }.items():
        evidence = recorded.get(capability)
        if (isinstance(evidence, dict) and path.is_file()
                and evidence.get("path") == str(path)
                and evidence.get("sha256") == hashlib.sha256(path.read_bytes()).hexdigest()):
            reusable.add(capability)
    return reusable


def _dependency_versions(venv: Path) -> dict[str, str]:
    """Observe installed distributions from the managed interpreter itself."""
    python = venv / "bin" / "python"
    if not python.is_file():
        # Unit runners may model provider effects without creating a venv. A
        # real provisioning run reaches this only after core qualification.
        return {}
    command = [
        str(python), "-c",
        "import importlib.metadata as m, json; "
        "print(json.dumps({d.metadata['Name']: d.version for d in m.distributions() if d.metadata.get('Name')}, sort_keys=True))",
    ]
    try:
        completed = subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True)
        observed = json.loads(completed.stdout)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise ProvisioningError("cannot observe managed dependency versions") from exc
    if not isinstance(observed, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                  for k, v in observed.items()):
        raise ProvisioningError("managed dependency-version observation is invalid")
    return dict(sorted(observed.items()))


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
    journal, _, manifest = _state_paths(state)
    if journal.exists():
        raise ProvisioningError(f"pending transaction exists; use --rollback: {journal}")
    resolved = resolve_capabilities(state)
    source_fingerprint = _fingerprint(root)
    try:
        lock_targets = (root, state.environment.venv, manifest,
                        *_shared_build_targets(root, resolved))
        with _resource_locks(lock_targets), _handled_interrupts():
            report("Checking Python 3.12 interpreter")
            _verify_interpreter(state.environment.python, root, runner)
            prior: dict[str, object] | None = None
            if update:
                prior = _load_managed_manifest(manifest, state, root)
            elif manifest.exists():
                raise ProvisioningError("managed manifest already exists; use --update or select a new environment")
            elif state.environment.venv.exists():
                raise ProvisioningError("managed virtual environment already exists without a manifest")
            reusable_agents = _reusable_agent_capabilities(
                prior, root=root, source_fingerprint=source_fingerprint
            ) & set(resolved)
            shared_build_targets = _shared_build_targets(
                root, tuple(capability for capability in resolved if capability not in reusable_agents)
            )
            transaction_targets = (state.environment.venv, manifest, *shared_build_targets)
            report("Checking writable space and provider prerequisites")
            preflight_result = preflight(targets=transaction_targets, root=root, resolved=resolved)
            transaction = ManagedTransaction.begin(
                journal, transaction_targets
            )
            try:
                outcomes: dict[str, str] = {}
                for capability in resolved:
                    check_cancelled()
                    if capability in reusable_agents:
                        report(f"Reusing qualified capability: {capability}")
                        continue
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
                    "source_fingerprint": source_fingerprint,
                    "agent_artifacts": _agent_artifacts(root, resolved),
                    "resolved_dependency_versions": _dependency_versions(state.environment.venv),
                    "preflight": preflight_result,
                    "reused_capabilities": sorted(reusable_agents),
                })
                check_cancelled()
                report("Writing managed manifest")
                atomic_json(manifest, result)
                transaction.commit()
                report("Setup completed successfully")
                return result
            except BaseException:
                if transaction.committed:
                    # A cleanup failure occurs after a durable commit.  Do not
                    # undo successful provisioning; retain the journal for
                    # idempotent cleanup by --rollback.
                    report("Setup committed; retained journal for backup cleanup")
                else:
                    report("Restoring managed files after incomplete setup")
                    transaction.restore()
                raise
    except (TransactionError, ProviderError, PreflightError) as exc:
        raise ProvisioningError(str(exc)) from exc


def rollback(state: DesiredState, *, root: Path) -> None:
    root = root.resolve()
    _validate_targets(state, root)
    journal, _, manifest = _state_paths(state)
    shared_build_targets = _shared_build_targets(root, resolve_capabilities(state))
    with _resource_locks((root, state.environment.venv, manifest, *shared_build_targets)):
        if not journal.exists():
            raise ProvisioningError(f"no pending transaction journal exists: {journal}")
        try:
            recover(journal, expected_targets=(state.environment.venv, state.environment.manifest,
                                               *shared_build_targets))
        except TransactionError as exc:
            raise ProvisioningError(str(exc)) from exc
