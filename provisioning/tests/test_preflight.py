from pathlib import Path

import pytest

from provisioning.preflight import PreflightError, check


class Usage:
    def __init__(self, free: int) -> None:
        self.free = free


def test_preflight_reports_writable_space_without_creating_target(tmp_path: Path) -> None:
    target = tmp_path / "managed" / "venv"

    report = check(targets=(target,), root=tmp_path, resolved=("core",),
                   disk_usage=lambda _: Usage(128 * 1024 * 1024),
                   access=lambda *_: True, which=lambda _: "/bin/tool")

    assert report["required_free_bytes"] == 64 * 1024 * 1024
    assert not target.exists()
    assert report["tools"] == {"bash": True}


def test_preflight_rejects_insufficient_snapshot_space(tmp_path: Path) -> None:
    with pytest.raises(PreflightError, match="insufficient free space"):
        check(targets=(tmp_path / "venv",), root=tmp_path, resolved=("core",),
              disk_usage=lambda _: Usage(1), access=lambda *_: True, which=lambda _: "/bin/tool")


def test_preflight_rejects_nonwritable_target_parent(tmp_path: Path) -> None:
    with pytest.raises(PreflightError, match="not writable"):
        check(targets=(tmp_path / "venv",), root=tmp_path, resolved=("core",),
              disk_usage=lambda _: Usage(128 * 1024 * 1024), access=lambda *_: False,
              which=lambda _: "/bin/tool")
