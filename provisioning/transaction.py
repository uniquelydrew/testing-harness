"""Recoverable filesystem transactions for setup-managed paths only."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import os
import shutil
import tempfile
from typing import Any


class TransactionError(RuntimeError):
    pass


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class AdvisoryLock:
    """A cooperative, non-blocking lock held for the setup invocation."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: int | None = None

    def __enter__(self) -> "AdvisoryLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise TransactionError(f"another setup invocation holds lock: {self.path}") from exc
        os.write(self._handle, str(os.getpid()).encode("ascii"))
        return self

    def __exit__(self, *_: object) -> None:
        if self._handle is not None:
            os.close(self._handle)
            self._handle = None
        self.path.unlink(missing_ok=True)


@dataclass
class ManagedTransaction:
    journal: Path
    targets: tuple[Path, ...]
    backups: dict[Path, Path]
    created: set[Path]

    @classmethod
    def begin(cls, journal: Path, targets: tuple[Path, ...]) -> "ManagedTransaction":
        if journal.exists():
            raise TransactionError(f"pending recovery journal exists: {journal}")
        journal.parent.mkdir(parents=True, exist_ok=True)
        backups: dict[Path, Path] = {}
        created: set[Path] = set()
        for index, target in enumerate(targets):
            if target.exists() or target.is_symlink():
                backup = journal.parent / f".{journal.stem}.backup-{index}"
                if backup.exists() or backup.is_symlink():
                    raise TransactionError(f"stale transaction backup exists: {backup}")
                shutil.move(str(target), str(backup))
                backups[target] = backup
            else:
                created.add(target)
        transaction = cls(journal, targets, backups, created)
        transaction._write("active")
        return transaction

    def _write(self, phase: str) -> None:
        atomic_json(self.journal, {
            "schema_version": 1,
            "phase": phase,
            "targets": [str(path) for path in self.targets],
            "backups": {str(target): str(backup) for target, backup in self.backups.items()},
            "created": [str(path) for path in self.created],
        })

    def commit(self) -> None:
        self._write("committed")
        for backup in self.backups.values():
            if backup.is_dir() and not backup.is_symlink():
                shutil.rmtree(backup)
            else:
                backup.unlink(missing_ok=True)
        self.journal.unlink(missing_ok=True)

    def restore(self) -> None:
        self._write("restoring")
        for target in self.created:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        for target, backup in self.backups.items():
            if backup.exists() or backup.is_symlink():
                if target.exists() or target.is_symlink():
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target)
                    else:
                        target.unlink()
                shutil.move(str(backup), str(target))
        self._write("restored")
        self.journal.unlink(missing_ok=True)


def recover(journal: Path) -> None:
    try:
        content = json.loads(journal.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TransactionError(f"cannot read recovery journal: {journal}") from exc
    phase = content.get("phase")
    if phase == "committed":
        journal.unlink(missing_ok=True)
        return
    targets = tuple(Path(item) for item in content.get("targets", []))
    backups = {Path(target): Path(backup) for target, backup in content.get("backups", {}).items()}
    created = {Path(item) for item in content.get("created", [])}
    ManagedTransaction(journal, targets, backups, created).restore()
