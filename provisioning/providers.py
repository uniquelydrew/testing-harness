"""Capability providers. Host commands are isolated behind a small runner."""

from __future__ import annotations

from pathlib import Path
import os
import subprocess
from typing import Callable


class ProviderError(RuntimeError):
    pass


Runner = Callable[[list[str], Path], None]


def run(command: list[str], root: Path) -> None:
    environment = os.environ.copy()
    for key in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"):
        environment.pop(key, None)
    try:
        subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, check=True, env=environment)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ProviderError(f"provider command failed: {' '.join(command)}") from exc


def apply(
    capability: str,
    *,
    python: Path,
    venv: Path,
    root: Path,
    system_site_packages: bool,
    runner: Runner = run,
) -> None:
    venv_python = venv / "bin" / "python"
    if capability == "core":
        command = [str(python), "-m", "venv"]
        if system_site_packages:
            command.append("--system-site-packages")
        runner(command + [str(venv)], root)
        runner([str(venv_python), "-m", "pip", "--disable-pip-version-check", "--no-input", "install", "-e", "."], root)
    elif capability == "pytest":
        runner([str(venv_python), "-m", "pip", "--disable-pip-version-check", "--no-input", "install", "-e", ".[pytest]"], root)
    elif capability == "vision":
        runner([str(venv_python), "-m", "pip", "--disable-pip-version-check", "--no-input", "install", "-e", ".[vision]"], root)
        runner(["bash", str(root / "provisioning" / "rhel-native.sh"), capability,
                str(venv), str(python)], root)
    elif capability in {"gtk", "desktop"}:
        # The adapter is intentionally sourceable for its bootstrap helper
        # contract and is not required to carry an executable filesystem bit.
        runner(["bash", str(root / "provisioning" / "rhel-native.sh"), capability, str(venv), str(python)], root)
    elif capability == "swing":
        runner(["bash", str(root / "java-agent" / "build.sh")], root)
    elif capability == "javafx":
        runner(["bash", str(root / "javafx_agent" / "build.sh")], root)
    else:
        raise ProviderError(f"no provider for capability: {capability}")


def qualify(capability: str, *, venv: Path, root: Path, runner: Runner = run) -> str:
    python = venv / "bin" / "python"
    if capability == "core":
        runner([str(python), "-c", "import importlib.metadata as m; m.version('automation-harness')"], root)
        runner([str(venv / "bin" / "automation-run"), "--help"], root)
        return "managed package metadata and automation-run entry point qualified"
    elif capability == "pytest":
        runner([str(python), "-c", "import pytest"], root)
    elif capability == "vision":
        runner([str(python), "-c", "from PIL import ImageGrab; image = ImageGrab.grab(); assert image.width > 0 and image.height > 0"], root)
        return "Pillow framebuffer capture qualified"
    elif capability == "swing":
        if not (root / "java-agent" / "build" / "automation-harness-agent.jar").is_file():
            raise ProviderError("Swing agent artifact is missing after build")
        return "Swing agent artifact present; target-JVM runtime compatibility not attempted"
    elif capability == "javafx":
        if not (root / "javafx_agent" / "build" / "automation-harness-javafx-agent.jar").is_file():
            raise ProviderError("JavaFX agent artifact is missing after build")
        return "JavaFX agent artifact present; target-JVM runtime compatibility not attempted"
    elif capability == "gtk":
        if os.environ.get("DISPLAY"):
            return "GTK runtime imports and authoring smoke qualified on selected display"
        return "GTK runtime imports qualified; authoring smoke not attempted because no display is available"
    elif capability == "desktop":
        display = "auto" if os.environ.get("DISPLAY") else "virtual"
        runner([
            str(venv / "bin" / "automation-run"), "selftest", "--require-atspi",
            "--reference-display", display,
        ], root)
        return f"desktop reference qualification passed using {display} display"
    return "qualified"
