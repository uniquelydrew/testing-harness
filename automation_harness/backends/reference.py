from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

from automation_harness.backends.base import ExecutionBackend
from automation_harness.models.run import BackendHealth
from automation_harness.reference.protocol import ReferenceClient


class ReferenceBackend(ExecutionBackend):
    name = "reference"

    def __init__(self, *, gui: bool = True, display_mode: str = "virtual") -> None:
        if display_mode not in {"virtual", "native", "auto"}:
            raise ValueError(f"unsupported reference display mode: {display_mode}")
        self.gui = gui
        self.display_mode = display_mode
        self._process: subprocess.Popen[str] | None = None
        self._xvfb_process: subprocess.Popen[str] | None = None
        self._socket_path: Path | str | None = None
        self._stdout_handle = None
        self._stderr_handle = None
        self._xvfb_stdout_handle = None
        self._xvfb_stderr_handle = None
        self._display: str | None = None

    @property
    def allowed_step_risks(self) -> frozenset[str]:
        return frozenset({"read_only", "synthetic_control", "application_control"})

    @property
    def capabilities(self) -> set[str]:
        capabilities = {"reference", "local-only", "synthetic-events", "tracking", "mosaic", "threat-state", "triangulation"}
        if self.gui:
            capabilities.update({"gui", "components", "synthetic-video"})
            if _pillow_available():
                capabilities.add("screen-capture")
        return capabilities

    def preflight_issues(self) -> list[str]:
        issues: list[str] = []
        if not self.gui:
            return issues
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk  # noqa: F401
        except (ImportError, ValueError):
            issues.append("GUI reference mode requires PyGObject/GTK 3 support")
        if self.display_mode == "virtual" and shutil.which("Xvfb") is None:
            issues.append("virtual GUI reference mode requires Xvfb on PATH")
        if self.display_mode == "native" and not os.environ.get("DISPLAY"):
            issues.append("native GUI reference mode requires DISPLAY to be set")
        if self.display_mode == "auto" and not os.environ.get("DISPLAY") and shutil.which("Xvfb") is None:
            issues.append("auto GUI reference mode requires either DISPLAY or Xvfb")
        return issues

    def start(self, *, run_dir: Path) -> dict[str, str]:
        if self._process is not None:
            raise RuntimeError("reference backend already started")
        socket_path = _reference_endpoint()
        self._socket_path = socket_path
        self._stdout_handle = (run_dir / "logs" / "reference.stdout.log").open("w", encoding="utf-8")
        self._stderr_handle = (run_dir / "logs" / "reference.stderr.log").open("w", encoding="utf-8")
        env = os.environ.copy()
        package_parent = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [package_parent, env.get("PYTHONPATH", "")]))
        if self.gui:
            self._display = self._prepare_display(run_dir, env)
            env["DISPLAY"] = self._display
        command = [sys.executable, "-m", "automation_harness.reference.app", "--socket", str(socket_path)]
        command.append("--gui" if self.gui else "--headless")
        self._process = subprocess.Popen(command, stdout=self._stdout_handle, stderr=self._stderr_handle, text=True, env=env)
        deadline = time.monotonic() + 8.0
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                self._stderr_handle.flush()
                detail = (run_dir / "logs" / "reference.stderr.log").read_text(encoding="utf-8").strip()
                suffix = f": {detail[-2000:]}" if detail else ""
                raise RuntimeError(f"reference backend exited during startup with code {self._process.returncode}{suffix}")
            if isinstance(socket_path, str) or socket_path.exists():
                try:
                    health = ReferenceClient(socket_path).request("health")
                    gui_ready = bool(health.get("ui_ready"))
                    if health.get("status") == "ok" and (not self.gui or gui_ready):
                        result = {"AUTOMATION_HARNESS_BACKEND": self.name, "AUTOMATION_HARNESS_SOCKET": str(socket_path), "AUTOMATION_HARNESS_REFERENCE_MODE": "gui" if self.gui else "headless"}
                        if self._display is not None:
                            result["DISPLAY"] = self._display
                        return result
                except Exception as exc:
                    last_error = exc
            time.sleep(0.05)
        raise RuntimeError(f"reference backend did not become healthy: {last_error}")

    def _prepare_display(self, run_dir: Path, env: dict[str, str]) -> str:
        current = env.get("DISPLAY")
        if self.display_mode == "native":
            if not current:
                raise RuntimeError("reference display mode 'native' requires DISPLAY")
            return current
        if self.display_mode == "auto" and current:
            return current
        return self._start_xvfb(run_dir)

    def _start_xvfb(self, run_dir: Path) -> str:
        executable = shutil.which("Xvfb")
        if not executable:
            raise RuntimeError("Xvfb is required for virtual GUI reference runs but was not found")
        display_number = _choose_display_number()
        display = f":{display_number}"
        self._xvfb_stdout_handle = (run_dir / "logs" / "xvfb.stdout.log").open("w", encoding="utf-8")
        self._xvfb_stderr_handle = (run_dir / "logs" / "xvfb.stderr.log").open("w", encoding="utf-8")
        self._xvfb_process = subprocess.Popen([executable, display, "-screen", "0", "1024x768x24", "-nolisten", "tcp", "-ac"], stdout=self._xvfb_stdout_handle, stderr=self._xvfb_stderr_handle, text=True)
        socket_path = Path(f"/tmp/.X11-unix/X{display_number}")
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if self._xvfb_process.poll() is not None:
                raise RuntimeError(f"Xvfb exited during startup with code {self._xvfb_process.returncode}")
            if socket_path.exists():
                return display
            time.sleep(0.05)
        raise RuntimeError(f"Xvfb did not create display socket for {display}")

    def health_check(self) -> BackendHealth:
        if self._process is None or self._socket_path is None or self._process.poll() is not None:
            return BackendHealth(False, self.name, {"reason": "not running"})
        try:
            result = ReferenceClient(self._socket_path).request("health")
            healthy = result.get("status") == "ok" and (not self.gui or bool(result.get("ui_ready")))
            details = dict(result); details["mode"] = "gui" if self.gui else "headless"; details["display"] = self._display
            return BackendHealth(healthy, self.name, details)
        except Exception as exc:
            return BackendHealth(False, self.name, {"error": str(exc)})

    def stop(self) -> None:
        self._stop_process(self._process); self._process = None
        self._stop_process(self._xvfb_process); self._xvfb_process = None
        for handle_name in ("_stdout_handle", "_stderr_handle", "_xvfb_stdout_handle", "_xvfb_stderr_handle"):
            handle = getattr(self, handle_name)
            if handle is not None:
                handle.close(); setattr(self, handle_name, None)
        if isinstance(self._socket_path, Path):
            try:
                self._socket_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._socket_path = None
        else:
            self._socket_path = None
        self._display = None

    def configure_context(self, context, environment) -> None:
        socket_path = environment.get("AUTOMATION_HARNESS_SOCKET")
        if not socket_path:
            raise RuntimeError("reference backend did not provide AUTOMATION_HARNESS_SOCKET")
        client = ReferenceClient(socket_path)
        context.reference = client
        from automation_harness.reference.services import services_for_reference
        context.services = services_for_reference(client)

    def collect_pre_step_evidence(self, context, node_id, inputs):
        if not self.gui:
            return None
        from automation_harness.runner.pre_step_evidence import collect_pre_step_evidence
        return collect_pre_step_evidence(context, node_id, inputs)

    @staticmethod
    def _stop_process(process: subprocess.Popen[str] | None) -> None:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=3)


def _choose_display_number() -> int:
    for number in range(90, 150):
        if not Path(f"/tmp/.X11-unix/X{number}").exists():
            return number
    raise RuntimeError("no free X display number found in range 90..149")


def _pillow_available() -> bool:
    try:
        from PIL import ImageGrab  # noqa: F401
    except ImportError:
        return False
    return True


def _reference_endpoint() -> Path | str:
    if os.name != "nt":
        return Path("/tmp") / f"automation-run-{os.getpid()}-{uuid.uuid4().hex[:12]}.sock"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return "tcp://127.0.0.1:%d" % probe.getsockname()[1]
