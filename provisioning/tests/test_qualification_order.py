from pathlib import Path

from provisioning.config import load
from provisioning.engine import execute


def test_engine_applies_every_capability_before_qualification(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "setup.toml"
    config.write_text("""
schema_version = 1
[selection]
profile = "custom"
include = ["desktop", "vision"]
[environment]
python = "python3.12"
venv = "managed/venv"
manifest = "managed/manifest.json"
""", encoding="utf-8")
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text("", encoding="utf-8")
    (root / "setup.py").write_text("", encoding="utf-8")
    calls: list[str] = []
    monkeypatch.setattr("provisioning.engine.apply", lambda capability, **_: calls.append(f"apply:{capability}"))
    monkeypatch.setattr("provisioning.engine.qualify", lambda capability, **_: calls.append(f"qualify:{capability}") or "ok")
    monkeypatch.setattr("provisioning.engine.preflight", lambda **_: {})

    execute(load(config), root=root, runner=lambda *_: None)

    assert calls == ["apply:core", "apply:gtk", "apply:pytest", "apply:desktop", "apply:vision",
                     "qualify:core", "qualify:gtk", "qualify:pytest", "qualify:desktop", "qualify:vision"]
