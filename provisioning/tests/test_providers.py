from pathlib import Path

from provisioning.providers import apply, qualify


def test_native_provider_runs_adapter_through_bash(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    apply(
        "gtk",
        python=Path("/usr/bin/python3.12"),
        venv=tmp_path / "venv",
        root=tmp_path,
        system_site_packages=False,
        runner=lambda command, _: commands.append(command),
    )

    assert commands == [[
        "bash", str(tmp_path / "provisioning" / "rhel-native.sh"), "gtk",
        str(tmp_path / "venv"), str(Path("/usr/bin/python3.12")),
    ]]


def test_vision_provider_installs_python_extra_then_runs_native_capture_setup(tmp_path: Path) -> None:
    commands: list[list[str]] = []
    apply("vision", python=Path("/usr/bin/python3.12"), venv=tmp_path / "venv", root=tmp_path,
          system_site_packages=False, runner=lambda command, _: commands.append(command))

    assert commands[1] == ["bash", str(tmp_path / "provisioning" / "rhel-native.sh"), "vision",
                           str(tmp_path / "venv"), str(Path("/usr/bin/python3.12"))]


def test_java_providers_run_build_scripts_through_bash(tmp_path: Path) -> None:
    commands: list[list[str]] = []
    for capability in ("swing", "javafx"):
        apply(
            capability, python=Path("/usr/bin/python3.12"), venv=tmp_path / "venv",
            root=tmp_path, system_site_packages=False,
            runner=lambda command, _: commands.append(command),
        )

    assert commands == [
        ["bash", str(tmp_path / "java-agent" / "build.sh")],
        ["bash", str(tmp_path / "javafx_agent" / "build.sh")],
    ]


def test_qualification_records_display_limitations(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    commands: list[list[str]] = []

    gtk = qualify("gtk", venv=tmp_path / "venv", root=tmp_path,
                  runner=lambda command, _: commands.append(command))
    desktop = qualify("desktop", venv=tmp_path / "venv", root=tmp_path,
                      runner=lambda command, _: commands.append(command))

    assert "not attempted" in gtk
    assert "virtual display" in desktop
    assert commands == [[
        str(tmp_path / "venv" / "bin" / "automation-run"), "selftest", "--require-atspi",
        "--reference-display", "virtual",
    ]]
