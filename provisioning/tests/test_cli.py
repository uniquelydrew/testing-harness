from pathlib import Path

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


def test_update_requires_explicit_existing_installation_selector(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--update"])

    assert error.value.code == 2
    assert "--update requires --config or --manifest" in capsys.readouterr().err


def test_dry_run_requires_config_and_cannot_enter_gui(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--dry-run"])

    assert error.value.code == 2
    assert "--dry-run requires --config" in capsys.readouterr().err
