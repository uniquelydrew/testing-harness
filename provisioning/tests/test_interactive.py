from pathlib import Path

from provisioning.config import load, write


def test_exported_selection_is_valid_desired_state(tmp_path: Path) -> None:
    destination = tmp_path / "selection.toml"
    write(destination, profile="custom", include=("vision",), venv="venv")

    state = load(destination)

    assert state.profile == "custom"
    assert state.include == ("vision",)
    assert state.environment.venv == (tmp_path / "venv").resolve()
