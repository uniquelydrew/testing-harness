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
    """A cooperative, non-blocking OS advisory lock.

    The lock file can survive abrupt termination; the operating system releases
    the held lock with the owning process, so a stale pathname never blocks
    recovery.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stream: Any | None = None

    def __enter__(self) -> "AdvisoryLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._stream = self.path.open("a+", encoding="ascii")
            self._stream.seek(0)
            self._stream.write(f"{os.getpid()}\n")
            self._stream.flush()
            if os.name == "nt":
                import msvcrt
                self._stream.seek(0)
                msvcrt.locking(self._stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
            raise TransactionError(f"another setup invocation holds lock: {self.path}") from exc
        return self

    def __exit__(self, *_: object) -> None:
        if self._stream is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    self._stream.seek(0)
                    msvcrt.locking(self._stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._stream.fileno(), fcntl.LOCK_UN)
            finally:
                self._stream.close()
                self._stream = None


@dataclass
class ManagedTransaction:
    journal: Path
    targets: tuple[Path, ...]
    backups: dict[Path, Path]
    created: set[Path]
    committed: bool = False

    @classmethod
    def begin(cls, journal: Path, targets: tuple[Path, ...]) -> "ManagedTransaction":
        if journal.exists():
            raise TransactionError(f"pending recovery journal exists: {journal}")
        if not targets or len(set(targets)) != len(targets):
            raise TransactionError("transaction targets must be non-empty and distinct")
        journal.parent.mkdir(parents=True, exist_ok=True)
        transaction = cls(journal, targets, {}, set())
        # Persist a journal before changing any managed path.  If the process
        # stops while snapshotting, recovery can safely determine whether a
        # backup move completed and retry restoration.
        transaction._write("snapshotting")
        for index, target in enumerate(targets):
            if target.exists() or target.is_symlink():
                backup = journal.parent / f".{journal.stem}.backup-{index}"
                if backup.exists() or backup.is_symlink():
                    raise TransactionError(f"stale transaction backup exists: {backup}")
                transaction.backups[target] = backup
                transaction._write("snapshotting")
                shutil.move(str(target), str(backup))
            else:
                transaction.created.add(target)
                transaction._write("snapshotting")
        transaction._write("active")
        return transaction

    def _cleanup_backups(self) -> None:
        for backup in self.backups.values():
            if backup.is_dir() and not backup.is_symlink():
                shutil.rmtree(backup)
            else:
                backup.unlink(missing_ok=True)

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
        self.committed = True
        self._cleanup_backups()
        self.journal.unlink(missing_ok=True)

    def restore(self) -> None:
        self._write("restoring")
        for target in self.created:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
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


def recover(journal: Path, *, expected_targets: tuple[Path, ...] | None = None) -> None:
    try:
        content = json.loads(journal.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TransactionError(f"cannot read recovery journal: {journal}") from exc
    phase = content.get("phase")
    if phase not in {"snapshotting", "active", "restoring", "restored", "committed"}:
        raise TransactionError(f"unrecognized recovery journal phase: {phase!r}")
    try:
        targets = tuple(Path(item) for item in content["targets"])
        backups = {Path(target): Path(backup) for target, backup in content["backups"].items()}
        created = {Path(item) for item in content["created"]}
    except (KeyError, TypeError) as exc:
        raise TransactionError(f"invalid recovery journal: {journal}") from exc
    if not targets or len(set(targets)) != len(targets):
        raise TransactionError(f"invalid recovery journal targets: {journal}")
    if any(not target.is_absolute() for target in (*targets, *backups, *backups.values(), *created)):
        raise TransactionError(f"recovery journal contains non-absolute paths: {journal}")
    if expected_targets is not None and not set(targets).issubset(set(expected_targets)):
        raise TransactionError("recovery journal targets do not match requested managed paths")
    if not set(backups).issubset(set(targets)) or not created.issubset(set(targets)):
        raise TransactionError("recovery journal contains unmanaged backup or created targets")
    for backup in backups.values():
        if backup.parent != journal.parent or not backup.name.startswith(f".{journal.stem}.backup-"):
            raise TransactionError(f"invalid recovery backup path: {backup}")
    if phase == "committed":
        ManagedTransaction(journal, targets, backups, created)._cleanup_backups()
        journal.unlink(missing_ok=True)
        return
    ManagedTransaction(journal, targets, backups, created).restore()
