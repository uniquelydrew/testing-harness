from pathlib import Path

import pytest

from provisioning.transaction import AdvisoryLock, ManagedTransaction, TransactionError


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
