from pathlib import Path
import signal

import pytest

from provisioning.config import load
from provisioning.engine import ProvisioningError, _fingerprint, _handled_interrupts, execute
from provisioning.transaction import ManagedTransaction


def desired(tmp_path: Path, profile: str = "core"):
    config = tmp_path / "desired.toml"
    config.write_text(f"""
schema_version = 1
[selection]
profile = "{profile}"
[environment]
python = "python3.12"
venv = "managed/venv"
manifest = "managed/manifest.json"
system_site_packages = true
""", encoding="utf-8")
    return load(config)


def source_root(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text("", encoding="utf-8")
    (root / "setup.py").write_text("", encoding="utf-8")
    return root


def test_execution_writes_manifest_and_uses_noninteractive_commands(tmp_path: Path) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)
    commands: list[list[str]] = []

    def runner(command: list[str], _: Path) -> None:
        commands.append(command)

    result = execute(state, root=root, runner=runner)

    assert result["resolved_capabilities"] == ["core"]
    assert result["resolved_dependency_versions"] == {}
    assert state.environment.manifest.is_file()
    assert any("--system-site-packages" in command for command in commands)
    assert not state.environment.manifest.with_suffix(".json.journal.json").exists()


def test_execution_restores_existing_files_after_provider_failure(tmp_path: Path) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)
    execute(state, root=root, runner=lambda *_: None)
    state.environment.venv.mkdir(parents=True)
    prior = state.environment.venv / "prior.txt"
    prior.write_text("keep", encoding="utf-8")
    prior_manifest = state.environment.manifest.read_text(encoding="utf-8")

    def runner(command: list[str], _: Path) -> None:
        if "pip" in command:
            raise RuntimeError("simulated install failure")

    with pytest.raises(RuntimeError, match="simulated install failure"):
        execute(state, root=root, update=True, runner=runner)

    assert prior.read_text(encoding="utf-8") == "keep"
    assert state.environment.manifest.read_text(encoding="utf-8") == prior_manifest


def test_committed_cleanup_failure_does_not_restore_successful_setup(tmp_path: Path, monkeypatch) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)

    monkeypatch.setattr(ManagedTransaction, "_cleanup_backups",
                        lambda _: (_ for _ in ()).throw(OSError("cleanup failed")))
    with pytest.raises(OSError, match="cleanup failed"):
        execute(state, root=root, runner=lambda *_: None)

    journal = state.environment.manifest.with_suffix(".json.journal.json")
    assert state.environment.manifest.exists()
    assert '"phase": "committed"' in journal.read_text(encoding="utf-8")


def test_refuses_managed_paths_within_source_tree(tmp_path: Path) -> None:
    root = source_root(tmp_path)
    config = root / "desired.toml"
    config.write_text("""
schema_version = 1
[selection]
profile = "core"
[environment]
venv = "venv"
manifest = "manifest.json"
""", encoding="utf-8")

    with pytest.raises(ProvisioningError, match="source tree"):
        execute(load(config), root=root, runner=lambda *_: None)


def test_update_rejects_changed_capabilities(tmp_path: Path) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)
    execute(state, root=root, runner=lambda *_: None)
    changed = desired(tmp_path, profile="development")

    with pytest.raises(ProvisioningError, match="capability selection changes"):
        execute(changed, root=root, update=True, runner=lambda *_: None)


def test_cancelled_execution_restores_initial_install_and_reports_progress(tmp_path: Path) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)
    progress: list[str] = []

    with pytest.raises(ProvisioningError, match="cancelled"):
        execute(state, root=root, runner=lambda *_: None, progress=progress.append,
                cancelled=lambda: True)

    assert not state.environment.venv.exists()
    assert not state.environment.manifest.exists()
    assert any("Checking Python" in message for message in progress)
    assert any("Restoring" in message for message in progress)


def test_fingerprint_covers_provisioning_source_inputs(tmp_path: Path) -> None:
    root = source_root(tmp_path)
    before = _fingerprint(root)
    provider = root / "provisioning" / "provider.py"
    provider.parent.mkdir()
    provider.write_text("first", encoding="utf-8")
    after_addition = _fingerprint(root)
    provider.write_text("second", encoding="utf-8")

    assert before != after_addition
    assert after_addition != _fingerprint(root)


def test_failed_java_provider_restores_shared_build_directory(tmp_path: Path) -> None:
    root = source_root(tmp_path)
    build = root / "java-agent" / "build"
    build.mkdir(parents=True)
    artifact = build / "automation-harness-agent.jar"
    artifact.write_bytes(b"original-agent")
    config = tmp_path / "swing.toml"
    config.write_text("""
schema_version = 1
[selection]
profile = "custom"
include = ["swing"]
[environment]
python = "python3.12"
venv = "managed/venv"
manifest = "managed/manifest.json"
""", encoding="utf-8")

    def runner(command: list[str], _: Path) -> None:
        if command[0] == "bash":
            raise RuntimeError("simulated Java build failure")

    with pytest.raises(RuntimeError, match="simulated Java build failure"):
        execute(load(config), root=root, runner=runner)

    assert artifact.read_bytes() == b"original-agent"


def test_unchanged_qualified_java_agent_is_reused_on_update(tmp_path: Path) -> None:
    root = source_root(tmp_path)
    config = tmp_path / "swing.toml"
    config.write_text("""
schema_version = 1
[selection]
profile = "custom"
include = ["swing"]
[environment]
python = "python3.12"
venv = "managed/venv"
manifest = "managed/manifest.json"
""", encoding="utf-8")
    state = load(config)
    artifact = root / "java-agent" / "build" / "automation-harness-agent.jar"

    def initial_runner(command: list[str], _: Path) -> None:
        if command[0] == "bash":
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_bytes(b"agent")

    execute(state, root=root, runner=initial_runner)
    commands: list[list[str]] = []
    result = execute(state, root=root, update=True,
                     runner=lambda command, _: commands.append(command))

    assert "swing" in result["reused_capabilities"]
    assert not any(command[0] == "bash" for command in commands)


def test_handled_signal_becomes_recoverable_provisioning_error() -> None:
    with pytest.raises(ProvisioningError, match="SIGINT"):
        with _handled_interrupts():
            signal.raise_signal(signal.SIGINT)


def test_signal_during_transaction_restores_initial_targets(tmp_path: Path) -> None:
    state = desired(tmp_path)
    root = source_root(tmp_path)

    with pytest.raises(ProvisioningError, match="SIGINT"):
        execute(state, root=root, runner=lambda *_: None,
                fault=lambda _: signal.raise_signal(signal.SIGINT))

    assert not state.environment.venv.exists()
    assert not state.environment.manifest.exists()
