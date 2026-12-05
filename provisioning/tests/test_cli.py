from pathlib import Path
import re

import pytest

from provisioning.cli import main


def test_dry_run_prints_plan_without_creating_targets(tmp_path: Path, capsys) -> None:
    config = tmp_path / "desired.toml"
    config.write_text("""
schema_version = 1
[selection]
profile = "core"
[environment]
venv = "managed-venv"
manifest = "managed-manifest.json"
""", encoding="utf-8")

    assert main(["--config", str(config), "--dry-run"]) == 0
    assert '"resolved_capabilities": [' in capsys.readouterr().out
    assert not (tmp_path / "managed-venv").exists()
    assert not (tmp_path / "managed-manifest.json").exists()


def test_bare_update_uses_the_default_manifest(monkeypatch, tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    monkeypatch.setattr("provisioning.cli._default_manifest", lambda: manifest)
    monkeypatch.setattr("provisioning.cli.state_from_manifest", lambda path: (_ for _ in ()).throw(RuntimeError(path)))

    with pytest.raises(RuntimeError, match=re.escape(str(manifest))):
        main(["--update"])


def test_update_manifest_dry_run_does_not_execute(monkeypatch, tmp_path: Path, capsys) -> None:
    manifest = tmp_path / "manifest.json"
    config = tmp_path / "desired.toml"
    config.write_text("""schema_version = 1
[selection]
profile = "core"
[environment]
venv = "venv"
manifest = "manifest.json"
""", encoding="utf-8")
    monkeypatch.setattr("provisioning.cli.state_from_manifest", lambda _: __import__("provisioning.config", fromlist=["load"]).load(config))
    monkeypatch.setattr("provisioning.cli.execute", lambda *_, **__: pytest.fail("must not execute"))

    assert main(["--update", "--manifest", str(manifest), "--dry-run"]) == 0
    assert '"resolved_capabilities"' in capsys.readouterr().out


def test_dry_run_requires_config_and_cannot_enter_gui(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--dry-run"])

    assert error.value.code == 2
    assert "--dry-run requires --config, or --update with a manifest" in capsys.readouterr().err


def test_interactive_modes_reject_update_and_manifest(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--cli", "--update", "--manifest", "managed.json"])

    assert error.value.code == 2
    assert "cannot be combined" in capsys.readouterr().err
