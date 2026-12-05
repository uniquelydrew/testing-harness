from pathlib import Path

import pytest

from provisioning.config import ConfigurationError, load, resolve_capabilities


def write_config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "setup.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_resolves_desktop_dependencies_in_stable_order(tmp_path: Path) -> None:
    state = load(write_config(tmp_path, """
schema_version = 1
[selection]
profile = "custom"
include = ["desktop", "vision"]
exclude = []
[environment]
python = "python3.12"
venv = "venv"
manifest = "manifest.json"
system_site_packages = false
"""))

    assert resolve_capabilities(state) == ("core", "gtk", "pytest", "desktop", "vision")
    assert state.environment.venv == (tmp_path / "venv").resolve()


def test_rejects_excluded_dependency(tmp_path: Path) -> None:
    state = load(write_config(tmp_path, """
schema_version = 1
[selection]
profile = "custom"
include = ["desktop"]
exclude = ["gtk"]
[environment]
"""))

    with pytest.raises(ConfigurationError, match="gtk is required but excluded"):
        resolve_capabilities(state)


def test_rejects_unknown_fields(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="unknown selection field"):
        load(write_config(tmp_path, """
schema_version = 1
[selection]
profile = "core"
unexpected = true
[environment]
"""))


def test_rejects_managed_path_through_symlink(tmp_path: Path) -> None:
    target = tmp_path / "actual"
    target.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable on this test host")
    with pytest.raises(ConfigurationError, match="must not traverse a symlink"):
        load(write_config(tmp_path, """
schema_version = 1
[selection]
profile = "core"
[environment]
venv = "linked/venv"
manifest = "manifest.json"
"""))
