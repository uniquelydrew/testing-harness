from pathlib import Path
import json

import pytest

from provisioning.transaction import AdvisoryLock, ManagedTransaction, TransactionError, recover


def test_transaction_restores_replaced_and_created_targets(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.write_text("before", encoding="utf-8")
    created = tmp_path / "created"
    journal = tmp_path / "state.journal.json"
    transaction = ManagedTransaction.begin(journal, (existing, created))
    existing.write_text("after", encoding="utf-8")
    created.write_text("new", encoding="utf-8")

    transaction.restore()

    assert existing.read_text(encoding="utf-8") == "before"
    assert not created.exists()
    assert not journal.exists()


def test_advisory_lock_rejects_concurrent_holder(tmp_path: Path) -> None:
    lock = tmp_path / "setup.lock"
    with AdvisoryLock(lock):
        with pytest.raises(TransactionError, match="another setup invocation"):
            with AdvisoryLock(lock):
                pass


def test_advisory_lock_allows_recovery_after_stale_path(tmp_path: Path) -> None:
    lock = tmp_path / "setup.lock"
    lock.write_text("terminated-process\n", encoding="ascii")

    with AdvisoryLock(lock):
        pass


def test_snapshot_interruption_is_recoverable_before_move(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "managed"
    target.write_text("before", encoding="utf-8")
    journal = tmp_path / "state.journal.json"

    def interrupted(*_: object) -> None:
        raise OSError("simulated interruption")

    monkeypatch.setattr("provisioning.transaction.shutil.move", interrupted)
    with pytest.raises(OSError, match="simulated interruption"):
        ManagedTransaction.begin(journal, (target,))

    assert journal.exists()
    assert target.read_text(encoding="utf-8") == "before"
    recover(journal, expected_targets=(target,))
    assert target.read_text(encoding="utf-8") == "before"
    assert not journal.exists()


def test_committed_recovery_only_cleans_retained_backups(tmp_path: Path) -> None:
    target = tmp_path / "managed"
    target.write_text("before", encoding="utf-8")
    journal = tmp_path / "state.journal.json"
    transaction = ManagedTransaction.begin(journal, (target,))
    target.write_text("after", encoding="utf-8")
    transaction._write("committed")

    backup = next(iter(transaction.backups.values()))
    assert backup.exists()
    recover(journal, expected_targets=(target,))

    assert target.read_text(encoding="utf-8") == "after"
    assert not backup.exists()
    assert not journal.exists()


def test_recovery_rejects_unmanaged_backup_target(tmp_path: Path) -> None:
    target = tmp_path / "managed"
    unrelated = tmp_path / "unrelated"
    journal = tmp_path / "state.journal.json"
    journal.write_text(json.dumps({
        "schema_version": 1,
        "phase": "active",
        "targets": [str(target)],
        "backups": {str(unrelated): str(tmp_path / ".state.journal.backup-0")},
        "created": [],
    }), encoding="utf-8")

    with pytest.raises(TransactionError, match="unmanaged"):
        recover(journal, expected_targets=(target,))


def test_recovery_rejects_unexpected_targets(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    journal = tmp_path / "state.journal.json"
    transaction = ManagedTransaction.begin(journal, (first,))

    with pytest.raises(TransactionError, match="do not match"):
        recover(journal, expected_targets=(second,))

    transaction.restore()


def test_partial_restore_can_be_retried(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "managed"
    target.write_text("before", encoding="utf-8")
    journal = tmp_path / "state.journal.json"
    transaction = ManagedTransaction.begin(journal, (target,))
    target.write_text("after", encoding="utf-8")
    original_move = __import__("shutil").move
    calls = [0]

    def fail_once(source: str, destination: str) -> str:
        if ".backup-" in source and calls[0] == 0:
            calls[0] += 1
            raise OSError("simulated partial restore")
        return original_move(source, destination)

    monkeypatch.setattr("provisioning.transaction.shutil.move", fail_once)
    with pytest.raises(OSError, match="partial restore"):
        transaction.restore()

    assert journal.exists()
    monkeypatch.setattr("provisioning.transaction.shutil.move", original_move)
    recover(journal, expected_targets=(target,))
    assert target.read_text(encoding="utf-8") == "before"
    assert not journal.exists()


def test_recovery_rejects_relative_journal_paths(tmp_path: Path) -> None:
    journal = tmp_path / "state.journal.json"
    journal.write_text(json.dumps({
        "schema_version": 1,
        "phase": "active",
        "targets": ["relative-target"],
        "backups": {},
        "created": [],
    }), encoding="utf-8")

    with pytest.raises(TransactionError, match="non-absolute"):
        recover(journal)
