"""Read-only checks performed before provisioning mutates managed targets."""

from __future__ import annotations

from pathlib import Path
import os
import platform
import shutil
from typing import Callable


class PreflightError(RuntimeError):
    pass


DiskUsage = Callable[[str | Path], object]
Access = Callable[[str | Path, int], bool]
Which = Callable[[str], str | None]


def _existing_parent(path: Path) -> Path:
    candidate = path
    while not candidate.exists():
        if candidate == candidate.parent:
            raise PreflightError(f"cannot locate existing parent for managed target: {path}")
        candidate = candidate.parent
    return candidate


def _size(path: Path) -> int:
    if not path.exists() or path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file() and not item.is_symlink())


def check(*, targets: tuple[Path, ...], root: Path, resolved: tuple[str, ...],
          disk_usage: DiskUsage = shutil.disk_usage, access: Access = os.access,
          which: Which = shutil.which) -> dict[str, object]:
    """Validate mutation prerequisites without creating files or invoking sudo."""
    if not targets:
        raise PreflightError("no managed targets were supplied for preflight")
    writable: list[str] = []
    free_space: dict[str, int] = {}
    snapshot_bytes = sum(_size(target) for target in targets)
    # Snapshot restoration needs existing data plus a conservative working
    # margin; this is intentionally a guard, not a storage reservation.
    required_bytes = snapshot_bytes + 64 * 1024 * 1024
    for target in targets:
        parent = _existing_parent(target.parent)
        if not access(parent, os.W_OK):
            raise PreflightError(f"managed target parent is not writable: {parent}")
        free = int(getattr(disk_usage(parent), "free"))
        if free < required_bytes:
            raise PreflightError(
                f"insufficient free space near {target}: need {required_bytes} bytes, found {free}"
            )
        writable.append(str(parent))
        free_space[str(parent)] = free

    tools: dict[str, bool] = {"bash": bool(which("bash"))}
    if {"swing", "javafx"} & set(resolved):
        tools["javac"] = bool(which("javac"))
        tools["jar"] = bool(which("jar"))
    if {"gtk", "desktop", "vision"} & set(resolved):
        tools["dnf"] = bool(which("dnf"))
    if platform.system() == "Linux":
        missing = sorted(name for name, available in tools.items() if not available)
        if missing:
            raise PreflightError("required host tools are unavailable: " + ", ".join(missing))

    return {
        "platform": platform.platform(),
        "managed_target_parents": writable,
        "free_bytes": free_space,
        "required_free_bytes": required_bytes,
        "snapshot_bytes": snapshot_bytes,
        "tools": tools,
        "privilege_note": "host package privileges are requested only by selected providers when needed",
        "source_root": str(root),
    }
