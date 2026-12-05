from pathlib import Path

from provisioning.engine import state_from_manifest


def test_manifest_reconstructs_update_state(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text("""{
      "profile": "core",
      "selected_capabilities": [],
      "excluded_capabilities": [],
      "environment": {
        "python": "/usr/bin/python3.12",
        "venv": "/opt/harness/venv",
        "system_site_packages": false
      }
    }""", encoding="utf-8")

    state = state_from_manifest(manifest)

    assert state.profile == "core"
    assert state.environment.manifest == manifest.resolve()
