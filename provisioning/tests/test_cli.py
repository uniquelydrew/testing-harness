from pathlib import Path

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
