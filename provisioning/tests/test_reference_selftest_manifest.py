from pathlib import Path

import yaml


def test_reference_ui_manifest_declares_existing_tests() -> None:
    suite = Path(__file__).resolve().parents[2] / "automation_harness" / "examples" / "reference_ui"
    manifest = yaml.safe_load((suite / "manifest.yaml").read_text(encoding="utf-8"))

    assert all((suite / relative).is_file() for relative in manifest["tests"])
