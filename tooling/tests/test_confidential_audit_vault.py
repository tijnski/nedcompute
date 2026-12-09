"""Evidence vault invariants: encryption, 30-day bound, erasure, honest purge, backups. Synthetic data."""

import io
import json
import os
import re
import sqlite3
import stat
import traceback
from contextlib import closing

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCMSIV, ChaCha20Poly1305

from inferentienet.confidential_audit import vault as vault_module
from inferentienet.confidential_audit.vault import (
    FORMAT,
    MAX_RETENTION_S,
    EvidenceVault,
    Item,
    Unavailable,
    VaultError,
)

T0 = 1_700_000_123  # deliberately not on a bucket boundary
HOUR = 3600
MARK = "ZXQ-SYNTHETIC-MARKER-QXZ"
GROUP = "deadbeefcafef00d" * 2
OTHER = "0123456789abcdef" * 2
SECRET = (MARK + " synthetic evidence payload ").encode() * 20
CHUNKS = -(-len(SECRET) // 64)  # the fixtures seal in 64-byte chunks
CODE = re.compile(r"[a-z0-9_]+\Z")


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class Crash(BaseException):
    """Stands in for a process that dies: nothing after it runs, not even cleanup."""


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def root(tmp_path):
    return tmp_path / "vault"


@pytest.fixture
def opened():
    vaults = []
    yield vaults
    for vault in vaults:
        vault.close()


@pytest.fixture
def make(root, clock, opened):
    def factory(path=None, **options):
        options.setdefault("clock", clock)
        options.setdefault("chunk_bytes", 64)
        opened.append(EvidenceVault(path or root, **options))
        return opened[-1]

    return factory


@pytest.fixture
def vault(make):
    return make()


def code(call, *args, **kwargs):
    with pytest.raises(VaultError) as caught:
        call(*args, **kwargs)
    assert CODE.fullmatch(str(caught.value))
    return str(caught.value)


def unavailable(vault, item_id):
    with pytest.raises(Unavailable) as caught:
        vault.get(item_id, purpose="audit_review")
    return str(caught.value)


def query(path, sql, parameters=()):
    with closing(sqlite3.connect(path / "meta.db")) as db, db:
        return db.execute(sql, parameters).fetchall()


def tree(path, *, skip=("meta.db-shm",)):
    """Every managed path with its mode and bytes (the SQLite shared-memory index is transient)."""
    found = {}
    for folder, _, names in os.walk(path):
        found[os.path.relpath(folder, path)] = stat.S_IMODE(os.stat(folder).st_mode)
        for name in names:
            if name not in skip:
                target = os.path.join(folder, name)
                with open(target, "rb") as source:
                    mode = stat.S_IMODE(os.stat(target).st_mode)
                    found[os.path.relpath(target, path)] = (mode, source.read())
    return found


def files(path):
    return sorted(os.listdir(path))


def wipe_index_and_objects(vault, root):
    """Disaster: metadata and ciphertext are lost, the keystore survives."""
    vault.close()
    for name in files(root):
        if name.startswith("meta.db"):
            os.unlink(root / name)
    for name in files(root / "objects"):
        os.unlink(root / "objects" / name)


@pytest.mark.parametrize("size", [0, 1, 63, 64, 65, 128, 560])
def test_round_trip_for_bytes_and_streams_at_chunk_boundaries(vault, size):
    data = SECRET[:size]
    for source in (data, io.BytesIO(data), bytearray(data)):
        item = vault.put("record", source, group=GROUP, aad={"request": "r-1", "attempt": 2})
        assert re.fullmatch(r"[0-9a-f]{32}", item.item_id)
        assert (item.kind, item.group, item.state, item.size) == ("record", GROUP, "retained", size)
        assert vault.get(item.item_id, purpose="audit_review") == data
        assert vault.info(item.item_id) == item
    assert len({item.item_id for item in vault.items(GROUP)}) == 3


def test_ciphertext_hides_plaintext_and_everything_is_owner_only(vault, root):
    first = vault.put("content", SECRET, group=GROUP, aad={"note": MARK})
    second = vault.put("content", SECRET, group=GROUP, aad={"note": MARK})
    stored = tree(root, skip=())
    assert files(root / "objects") == sorted([first.item_id, second.item_id])
    assert files(root / "staging") == []
    for path, entry in stored.items():
        if isinstance(entry, int):
            assert entry == 0o700, path
        else:
            mode, content = entry
            assert mode == 0o600, path
            if not path.startswith("meta.db"):  # the row keeps the caller aad; ciphertext and keys do not
                assert MARK.encode() not in content, path
            assert SECRET[:32] not in content, path
    sealed = [stored[f"objects/{item.item_id}"][1] for item in (first, second)]
    assert all(len(blob) == len(SECRET) + CHUNKS * 16 for blob in sealed)
    assert sealed[0] != sealed[1] and sealed[0][:64] != sealed[1][:64]  # a fresh data key per object
    wrapped = [row[0] for row in query(root, "SELECT wrapped FROM keys")]
    assert len(set(wrapped)) == 2 and all(len(blob) == 32 + 16 for blob in wrapped)


def test_tampered_swapped_truncated_or_reordered_ciphertext_fails_closed(vault, root):
    one = vault.put("record", SECRET, group=GROUP)
    two = vault.put("record", SECRET[::-1], group=GROUP)
    path_one, path_two = root / "objects" / one.item_id, root / "objects" / two.item_id
    original, other = path_one.read_bytes(), path_two.read_bytes()
    block = 64 + 16
    variants = {
        "bit_flip": original[:100] + bytes([original[100] ^ 1]) + original[101:],
        "final_tag_flip": original[:-1] + bytes([original[-1] ^ 1]),
        "truncated_last_chunk": original[:-1],
        "dropped_last_chunk": original[: (CHUNKS - 1) * block],
        "dropped_first_chunk": original[block:],
        "only_first_chunk": original[:block],
        "reordered_chunks": original[block : 2 * block] + original[:block] + original[2 * block :],
        "appended": original + original[-block:],
        "swapped_object": other,
        "empty": b"",
    }
    for name, blob in variants.items():
        path_one.write_bytes(blob)
        assert code(vault.get, one.item_id, purpose="audit_review") == "integrity_failure", name
    path_one.write_bytes(other)
    path_two.write_bytes(original)
    assert code(vault.get, two.item_id, purpose="audit_review") == "integrity_failure"
    path_one.write_bytes(original)
    path_two.write_bytes(other)
    assert vault.get(one.item_id, purpose="audit_review") == SECRET
    path_one.unlink()
    assert code(vault.get, one.item_id, purpose="audit_review") == "object_unavailable"


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE items SET aad='{\"request\":\"r-2\"}' WHERE item_id=?",
        "UPDATE items SET aad='{}' WHERE item_id=?",
        "UPDATE items SET kind='witness' WHERE item_id=?",
        f"UPDATE items SET grp='{OTHER}' WHERE item_id=?",
        "UPDATE items SET deadline=deadline+1 WHERE item_id=?",
        "UPDATE items SET first_persisted_at=first_persisted_at-1 WHERE item_id=?",
        "UPDATE items SET size=size-1 WHERE item_id=?",
        "UPDATE keys SET nonce=randomblob(12) WHERE item_id=?",
        "UPDATE keys SET wrapped=(SELECT k.wrapped FROM keys k WHERE k.item_id!=keys.item_id)"
        " WHERE item_id=?",
    ],
)
def test_changed_aad_or_metadata_fails_closed(vault, root, tamper):
    item = vault.put("record", SECRET, group=GROUP, aad={"request": "r-1"}, retention_s=600)
    vault.put("record", SECRET, group=GROUP, aad={"request": "r-1"}, retention_s=600)
    assert vault.get(item.item_id, purpose="audit_review") == SECRET
    query(root, tamper, (item.item_id,))
    assert code(vault.get, item.item_id, purpose="audit_review") == "integrity_failure"


def test_aad_and_identifier_validation(vault):
    invalid = (
        {"k": 1.5}, {"k": None}, {"k": ["v"]}, {"k": True}, {1: "v"}, {"": "v"}, ["k"], "k", {"k": b"v"},
    )
    for bad in invalid:
        assert code(vault.put, "record", b"x", group=GROUP, aad=bad) == "invalid_aad"
    assert code(vault.put, "Record", b"x", group=GROUP) == "invalid_kind"
    assert code(vault.put, "r" * 33, b"x", group=GROUP) == "invalid_kind"
    assert code(vault.put, "record", b"x", group="short") == "invalid_group"
    assert code(vault.put, "record", "text", group=GROUP) == "invalid_data"
    assert code(vault.put, "record", b"x", group=GROUP, idempotency_key="nope") == "invalid_idempotency_key"
    item = vault.put("record", b"x", group=GROUP)
    for purpose in ("", "Audit", "audit review", "a" * 49, None):
        assert code(vault.get, item.item_id, purpose=purpose) == "invalid_purpose"
    assert code(vault.get, "../" + item.item_id[3:], purpose="audit_review") == "invalid_item_id"
    assert vault.items(GROUP) == [item] and vault.items(OTHER) == []


def test_deadline_is_thirty_days_from_first_persistence_and_never_more(vault, clock):
    item = vault.put("record", b"x", group=GROUP)
    assert MAX_RETENTION_S == 30 * 24 * 3600
    assert item.first_persisted_at == T0
    assert item.deadline == (T0 + MAX_RETENTION_S) // HOUR * HOUR  # the documented floor to the bucket
    assert T0 + MAX_RETENTION_S - HOUR < item.deadline <= T0 + MAX_RETENTION_S
    assert vault.put("record", b"x", group=GROUP, retention_s=600).deadline == T0 + 600
    assert vault.put("record", b"x", group=GROUP, retention_s=MAX_RETENTION_S).deadline == item.deadline
    assert vault.put("record", b"x", group=GROUP, source_deadline=T0 + 90).deadline == T0 + 90
    derived = vault.put("witness", b"x", group=GROUP, retention_s=600, source_deadline=T0 + 90)
    assert derived.deadline == T0 + 90  # a derived item inherits the earliest source deadline
    later = vault.put("record", b"x", group=GROUP, retention_s=600, source_deadline=T0 + 10**9)
    assert later.deadline == T0 + 600  # a later source deadline never extends
    earlier = vault.put("record", b"x", group=GROUP, first_persisted_at=T0 - 5 * HOUR)
    assert earlier.first_persisted_at == T0 - 5 * HOUR
    assert earlier.deadline == (T0 - 5 * HOUR + MAX_RETENTION_S) // HOUR * HOUR == item.deadline - 5 * HOUR
    late = code(vault.put, "record", b"x", group=GROUP, first_persisted_at=T0 + 1)
    assert late == "invalid_first_persistence"
    for bad in (-1, MAX_RETENTION_S + 1, True, 1.5, "600"):
        assert code(vault.put, "record", b"x", group=GROUP, retention_s=bad) == "invalid_retention"
    assert code(vault.put, "record", b"x", group=GROUP, source_deadline=-1) == "invalid_source_deadline"
    for offset in range(0, 2 * HOUR, 421):  # the epoch that holds the key never outlives the bound
        clock.now = T0 + offset
        for retention in (None, 1, 599, HOUR, MAX_RETENTION_S - 1):
            made = vault.put("record", b"x", group=GROUP, retention_s=retention)
            epoch_end = -(-made.deadline // HOUR) * HOUR
            assert made.deadline <= epoch_end <= made.first_persisted_at + MAX_RETENTION_S
            assert made.first_persisted_at == clock.now
    too_long = vault.root.parent / "too-long"
    assert code(EvidenceVault, too_long, max_retention_s=MAX_RETENTION_S + 1) == "invalid_config"


def test_idempotent_retry_and_restart_never_move_the_deadline(make, root, clock):
    vault = make()
    key = "5ca1ab1e" * 4
    original = vault.put("record", SECRET, group=GROUP, retention_s=7200, idempotency_key=key)
    before = tree(root / "objects")
    clock.now += 3000
    again = vault.put("record", b"different bytes", group=GROUP, idempotency_key=key)
    assert again == original and tree(root / "objects") == before  # same id, nothing rewritten
    assert key not in str(query(root, "SELECT * FROM idem")) and len(query(root, "SELECT * FROM idem")) == 1
    assert code(vault.put, "witness", b"x", group=GROUP, idempotency_key=key) == "idempotency_conflict"
    vault.close()
    clock.now += 3000
    reopened = make()
    after_restart = reopened.put("record", SECRET, group=GROUP, retention_s=7200, idempotency_key=key)
    assert after_restart == original and reopened.info(original.item_id) == original
    assert reopened.get(original.item_id, purpose="audit_review") == SECRET
    fresh = reopened.put("record", SECRET, group=GROUP, retention_s=7200, first_persisted_at=T0)
    assert (fresh.first_persisted_at, fresh.deadline) == (T0, T0 + 7200)  # re-encryption keeps the clock
    clock.now = T0 + 7200
    assert reopened.put("record", SECRET, group=GROUP, idempotency_key=key).state == "expired"
    assert unavailable(reopened, original.item_id) == "expired"
    reopened.sweep()
    assert query(root, "SELECT * FROM idem") == []  # the mapping is purged with the item


def test_zero_retention_writes_nothing_at_all(make, root, clock):
    vault = make()
    vault.put("record", b"kept", group=GROUP)
    before = tree(root)
    stream = io.BytesIO(SECRET)
    made = [
        vault.put("content", SECRET, group=GROUP, retention_s=0, aad={"note": MARK}),
        vault.put("content", stream, group=GROUP, retention_s=0, idempotency_key="ab" * 16),
        vault.put("content", SECRET, group=GROUP, source_deadline=T0),
        vault.put("content", SECRET, group=GROUP, source_deadline=T0 - 1),
        vault.put("content", SECRET, group=GROUP, first_persisted_at=T0 - MAX_RETENTION_S),
    ]
    assert tree(root) == before
    assert stream.tell() == 0
    assert {(item.state, item.size) for item in made} == {("not_retained", 0)}
    assert len({item.item_id for item in made}) == len(made)
    assert all(re.fullmatch(r"[0-9a-f]{32}", item.item_id) for item in made)
    assert all(item.deadline <= T0 for item in made)
    for item in made:
        assert code(vault.info, item.item_id) == "unknown_item"
        assert unavailable(vault, item.item_id) == "unknown_item"
    assert len(vault.items(GROUP)) == 1
    never = make(root.parent / "zero", max_retention_s=0)
    assert never.health()["max_retention_s"] == 0  # also lets the clock high-water mark settle
    empty = tree(root.parent / "zero")
    assert never.put("record", SECRET, group=GROUP).state == "not_retained"
    assert tree(root.parent / "zero") == empty and files(root.parent / "zero" / "keystore") == []


def test_expiry_is_enforced_on_read_without_any_sweep_and_after_restart(make, root, clock):
    vault = make()
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    clock.now = item.deadline - 1
    assert vault.get(item.item_id, purpose="audit_review") == SECRET
    clock.now = item.deadline  # exactly the deadline: reads fail although nothing was deleted
    assert unavailable(vault, item.item_id) == "expired"
    assert files(root / "objects") == [item.item_id] and len(files(root / "keystore")) == 1
    assert len(query(root, "SELECT * FROM keys")) == 1
    assert vault.info(item.item_id).state == "expired"
    vault.close()
    reopened = make()
    assert unavailable(reopened, item.item_id) == "expired"
    assert reopened.health()["states"]["expired"] == 1
    report = reopened.sweep()
    assert [report[name] for name in ("expired", "purged", "purge_pending", "missed_bound")] == [1, 1, 0, 0]
    assert files(root / "objects") == [] and files(root / "staging") == []
    for table in ("items", "keys", "idem", "tombstones"):
        assert query(root, f"SELECT * FROM {table}") == [], table
    assert code(reopened.info, item.item_id) == "unknown_item"
    assert unavailable(reopened, item.item_id) == "unknown_item"


def test_expiry_holds_even_when_only_a_stale_process_never_swept(make, root, clock):
    vault = make()
    short = vault.put("content", SECRET, group=GROUP, retention_s=600)
    full = vault.put("content", SECRET, group=GROUP)
    clock.now = short.deadline + 5
    assert unavailable(vault, short.item_id) == "expired"
    assert vault.get(full.item_id, purpose="audit_review") == SECRET
    clock.now = T0 + MAX_RETENTION_S  # the absolute bound, with no sweep ever having run
    assert unavailable(vault, full.item_id) == "expired"
    assert [item.state for item in vault.items(GROUP)] == ["expired", "expired"]
    assert vault.health()["missed_bound"] == 2  # late physical deletion is reported, not hidden


def test_earlier_erasure_revokes_a_whole_group_immediately(vault, root, clock):
    erased = [vault.put(kind, SECRET, group=GROUP) for kind in ("record", "content", "witness")]
    kept = vault.put("record", SECRET, group=OTHER)
    assert vault.request_erasure(group=GROUP, reason="subject_request") == 3
    for item in erased:  # revoked by the request itself, before any sweep
        assert unavailable(vault, item.item_id) == "erased"
        assert vault.info(item.item_id).state == "access_revoked"
    assert [row[0] for row in query(root, "SELECT item_id FROM keys")] == [kept.item_id]
    assert vault.get(kept.item_id, purpose="audit_review") == SECRET
    assert vault.request_erasure(group=GROUP) == 0  # idempotent
    assert vault.request_erasure(item_ids=[item.item_id for item in erased]) == 0
    report = vault.sweep()
    assert [report[name] for name in ("purged", "expired", "purge_pending", "purge_failed")] == [3, 0, 0, 0]
    assert files(root / "objects") == [kept.item_id]
    assert [item.item_id for item in vault.items(GROUP)] == []
    assert code(vault.info, erased[0].item_id) == "unknown_item"
    assert unavailable(vault, erased[0].item_id) == "erased"
    # The deletion journal is bounded and holds nothing but the id and its key epoch.
    assert [row[1] for row in query(root, "PRAGMA table_info(tombstones)")] == ["item_id", "kek_epoch"]
    epoch = erased[0].deadline // HOUR
    assert sorted(query(root, "SELECT * FROM tombstones")) == sorted((item.item_id, epoch) for item in erased)
    assert vault.health()["tombstones"] == 3 and len(files(root / "keystore")) == 1
    clock.now = epoch * HOUR - 1
    assert vault.sweep()["kek_epochs_destroyed"] == 0 and vault.health()["tombstones"] == 3
    clock.now = epoch * HOUR  # the epoch ends: its key is destroyed and the tombstones can go
    report = vault.sweep()
    assert (report["kek_epochs_destroyed"], report["purged"]) == (1, 1)
    assert vault.health()["tombstones"] == 0 and files(root / "keystore") == []
    assert query(root, "SELECT * FROM tombstones") == []
    assert unavailable(vault, erased[0].item_id) == "unknown_item"


def test_erasure_by_item_ids_and_scope_validation(vault, root):
    first, second = (vault.put("record", SECRET, group=GROUP) for _ in range(2))
    assert code(vault.request_erasure) == "invalid_erasure_scope"
    assert code(vault.request_erasure, item_ids=first.item_id) == "invalid_item_id"
    assert code(vault.request_erasure, item_ids=["nope"]) == "invalid_item_id"
    assert code(vault.request_erasure, group=GROUP, reason="Not Valid") == "invalid_reason"
    assert vault.request_erasure(item_ids=[first.item_id, first.item_id, "f" * 32]) == 1
    assert unavailable(vault, first.item_id) == "erased"
    assert vault.get(second.item_id, purpose="audit_review") == SECRET
    assert vault.request_erasure(group=GROUP, item_ids=[first.item_id]) == 1
    assert unavailable(vault, second.item_id) == "erased"
    assert vault.sweep()["purged"] == 2 and files(root / "objects") == []


@pytest.mark.parametrize("step", ["key", "object", "staging", "index"])
def test_partial_purge_failure_stays_visible_and_is_retried(vault, root, clock, step):
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    (root / "staging" / f"{item.item_id}.part").write_bytes(b"remnant")
    seen = []

    def fault(name, item_id):
        seen.append((name, item_id))
        if name == step:
            raise OSError(f"synthetic failure {MARK}")

    vault.fault = fault
    clock.now = item.deadline + 1
    report = vault.sweep()
    assert (report["expired"], report["purged"], report["purge_pending"]) == (1, 0, 1)
    assert (report["purge_failed"], report["missed_bound"]) == (1, 1)
    assert report["oldest_pending_deadline"] == item.deadline
    assert (step, item.item_id) in seen
    info = vault.info(item.item_id)
    assert (info.state, info.failures, info.last_error) == ("purge_pending", 1, f"purge_{step}_failed")
    health = vault.health()
    assert (health["purge_failed"], health["missed_bound"], health["intake_ok"]) == (1, 1, False)
    assert health["states"]["purge_pending"] == 1
    assert unavailable(vault, item.item_id) == "expired"  # a failed purge never reopens access
    receipt = vault.signed_purge_receipt(report, lambda statement: "synthetic-signature")
    assert receipt["statement"]["complete"] is False
    assert vault.sweep()["purge_failed"] == 1 and vault.info(item.item_id).failures == 2
    vault.fault = None
    final = vault.sweep()
    counts = ("purged", "purge_pending", "purge_failed", "missed_bound")
    assert [final[name] for name in counts] == [1, 0, 0, 0]
    assert final["expired"] == 0 and final["oldest_pending_deadline"] is None
    assert vault.signed_purge_receipt(final, lambda statement: "synthetic-signature")["statement"]["complete"]
    assert code(vault.info, item.item_id) == "unknown_item"
    assert files(root / "objects") == [] and files(root / "staging") == []
    assert query(root, "SELECT * FROM keys") == [] and query(root, "SELECT * FROM items") == []
    assert vault.health()["intake_ok"] is True


def test_failed_key_revocation_during_erasure_is_never_reported_as_done(vault, root):
    item = vault.put("content", SECRET, group=GROUP)

    def fault(name, item_id):
        raise OSError("synthetic failure")

    vault.fault = fault
    assert vault.request_erasure(group=GROUP) == 1
    assert unavailable(vault, item.item_id) == "erased"
    info = vault.info(item.item_id)
    assert (info.state, info.failures, info.last_error) == ("purge_pending", 1, "purge_key_failed")
    report = vault.sweep()
    assert (report["purged"], report["purge_pending"], report["purge_failed"]) == (0, 1, 1)
    assert report["missed_bound"] == 0  # failing, but not yet past the deadline
    assert vault.signed_purge_receipt(report, lambda statement: "s")["statement"]["complete"] is False
    vault.fault = None
    assert vault.sweep()["purged"] == 1 and files(root / "objects") == []


def test_receipt_claims_only_the_managed_scope(vault):
    report = vault.sweep()
    signed = []

    def sign(statement):
        signed.append(json.dumps(statement, sort_keys=True))
        return "synthetic-signature"

    receipt = vault.signed_purge_receipt(report, sign)
    statement = receipt["statement"]
    assert receipt["signature"] == "synthetic-signature" and json.loads(signed[0]) == statement
    assert statement["claim"] == "actions_observed_within_managed_scope_only"
    assert statement["scope"] == "local_vault:objects,staging,wrapped_keys,index,keystore"
    assert statement["complete"] is True and statement["format"] == FORMAT
    assert {name: statement[name] for name in report} == report
    assert set(report) == {
        "format", "observed_at", "expired", "purged", "purge_pending", "purge_failed", "missed_bound",
        "orphaned_staging_removed", "kek_epochs_destroyed", "oldest_pending_deadline", "scope",
    }
    for name in ("purge_pending", "purge_failed", "missed_bound"):
        incomplete = vault.signed_purge_receipt({**report, name: 1}, sign)
        assert incomplete["statement"]["complete"] is False
    assert "universal proof of deletion" in EvidenceVault.signed_purge_receipt.__doc__
    for bad in ({}, {**report, "format": "other"}, {**report, "purged": "1"}, {**report, "purged": -1}, None):
        assert code(vault.signed_purge_receipt, bad, sign) == "invalid_report"
    assert code(vault.signed_purge_receipt, report, lambda statement: b"raw") == "invalid_signature"


def test_sweep_limit_reports_the_remaining_backlog(vault, clock):
    made = [vault.put("record", SECRET, group=GROUP, retention_s=600 + index) for index in range(3)]
    clock.now = made[-1].deadline + 1
    report = vault.sweep(limit=1)
    assert [report[name] for name in ("expired", "purged", "purge_pending", "missed_bound")] == [1, 1, 2, 2]
    assert report["oldest_pending_deadline"] == made[1].deadline
    assert vault.signed_purge_receipt(report, lambda statement: "s")["statement"]["complete"] is False
    assert all(unavailable(vault, item.item_id) in ("expired", "unknown_item") for item in made)
    rest = vault.sweep()
    assert (rest["expired"], rest["purged"], rest["purge_pending"], rest["missed_bound"]) == (2, 2, 0, 0)
    assert code(vault.sweep, limit=-1) == "invalid_limit"


def test_epoch_keys_are_destroyed_per_epoch_and_never_recreated(make, root, clock):
    vault = make()
    short = vault.put("record", SECRET, group=GROUP, retention_s=600)
    longer = vault.put("record", SECRET, group=GROUP, retention_s=3 * HOUR)
    short_epoch, long_epoch = -(-short.deadline // HOUR), -(-longer.deadline // HOUR)
    assert files(root / "keystore") == sorted([f"{short_epoch}.kek", f"{long_epoch}.kek"])
    clock.now = short.deadline
    assert vault.sweep()["kek_epochs_destroyed"] == 0  # expired, but its epoch has not ended yet
    assert unavailable(vault, short.item_id) == "unknown_item"
    clock.now = short_epoch * HOUR
    assert vault.sweep()["kek_epochs_destroyed"] == 1
    assert files(root / "keystore") == [f"{long_epoch}.kek"]
    assert vault.get(longer.item_id, purpose="audit_review") == SECRET
    assert query(root, "SELECT value FROM meta WHERE key='destroyed_through'") == [(short_epoch,)]
    assert query(root, "SELECT * FROM destroyed_epochs") == []  # compacted to "all epochs <= N"
    # Even a key file planted for a destroyed epoch is never released again.
    (root / "keystore" / f"{short_epoch}.kek").write_bytes(b"k" * 32)
    os.chmod(root / "keystore" / f"{short_epoch}.kek", 0o600)
    with vault._tx() as db:
        with pytest.raises(Unavailable):
            vault._kek(db, short_epoch, clock.now, create=True)
    clock.now = long_epoch * HOUR
    report = vault.sweep()
    assert (report["kek_epochs_destroyed"], report["purged"]) == (2, 1)
    assert files(root / "keystore") == [] and vault.health()["kek_epochs"] == 0


def test_failed_epoch_key_destruction_is_reported(vault, root, clock):
    item = vault.put("record", SECRET, group=GROUP, retention_s=600)
    clock.now = -(-item.deadline // HOUR) * HOUR

    def fault(name, item_id):
        if name == "keystore":
            raise OSError("synthetic failure")

    vault.fault = fault
    report = vault.sweep()
    assert (report["purged"], report["kek_epochs_destroyed"], report["purge_failed"]) == (1, 0, 1)
    assert vault.signed_purge_receipt(report, lambda statement: "s")["statement"]["complete"] is False
    assert vault.health()["kek_epochs_overdue"] == 1
    vault.fault = None
    report = vault.sweep()
    assert (report["kek_epochs_destroyed"], report["purge_failed"]) == (1, 0)
    assert files(root / "keystore") == []


NOTHING = {
    "restored": 0, "skipped_expired": 0, "skipped_erased": 0, "skipped_key_destroyed": 0,
    "skipped_existing": 0, "rejected": 0,
}


def test_backup_cannot_revive_content_after_the_epoch_key_was_destroyed(make, root, clock, tmp_path):
    vault = make()
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    kek = (root / "keystore" / files(root / "keystore")[0]).read_bytes()
    backup = tmp_path / "backup"
    assert vault.export_backup(backup) == {
        "format": FORMAT, "observed_at": T0, "items": 1, "objects": 1,
        "bytes": len(SECRET) + CHUNKS * 16, "keystore_included": False,
    }
    copied = tree(backup, skip=())
    assert sorted(copied) == [".", "meta.db", "objects", f"objects/{item.item_id}"]  # no keystore
    for path, entry in copied.items():
        if isinstance(entry, int):
            assert entry == 0o700, path
        else:
            assert entry[0] == 0o600, path
            assert kek not in entry[1] and SECRET[:32] not in entry[1], path
    assert code(vault.export_backup, backup) == "backup_destination_exists"
    assert vault.restore_backup(backup) == {**NOTHING, "skipped_existing": 1}
    clock.now = -(-item.deadline // HOUR) * HOUR  # the epoch ends
    assert vault.sweep()["kek_epochs_destroyed"] == 1 and files(root / "keystore") == []
    assert vault.restore_backup(backup) == {**NOTHING, "skipped_expired": 1}
    assert files(root / "objects") == [] and files(root / "staging") == []
    assert unavailable(vault, item.item_id) == "unknown_item"
    # A host whose clock is set back to before the deadline holds the ciphertext and the wrapped
    # key from the backup, but no epoch key: the backup alone is useless.
    rewound = make(tmp_path / "rewound", clock=Clock(T0))
    assert rewound.restore_backup(backup) == {**NOTHING, "skipped_key_destroyed": 1}
    assert files(tmp_path / "rewound" / "objects") == [] and files(tmp_path / "rewound" / "staging") == []
    assert unavailable(rewound, item.item_id) == "unknown_item"
    # Direct attempt: the wrapped data key opens only with the destroyed epoch key, and that key is
    # neither in the backup nor anywhere under the live root any more.
    epoch, nonce, wrapped = query(backup, "SELECT epoch, nonce, wrapped FROM keys")[0]
    associated = vault_module._wrap_ad(item.item_id, epoch)
    assert len(AESGCMSIV(kek).decrypt(nonce, wrapped, associated)) == 32
    with pytest.raises(InvalidTag):
        AESGCMSIV(os.urandom(32)).decrypt(nonce, wrapped, associated)
    for place in (root, backup, tmp_path / "rewound"):
        assert all(kek not in entry[1] for entry in tree(place, skip=()).values() if isinstance(entry, tuple))


def test_backup_cannot_revive_an_item_erased_before_its_deadline(vault, root, tmp_path):
    gone = vault.put("content", SECRET, group=GROUP)
    kept = vault.put("content", SECRET, group=OTHER)
    vault.export_backup(tmp_path / "backup")
    assert vault.request_erasure(group=GROUP) == 1
    expected = {**NOTHING, "skipped_erased": 1, "skipped_existing": 1}
    assert vault.restore_backup(tmp_path / "backup") == expected  # before the purge
    assert vault.sweep()["purged"] == 1
    assert vault.restore_backup(tmp_path / "backup") == expected  # and after it: the tombstone holds
    assert len(files(root / "keystore")) == 1  # the epoch key still exists, so only the tombstone stops it
    assert files(root / "objects") == [kept.item_id] and files(root / "staging") == []
    assert unavailable(vault, gone.item_id) == "erased"
    assert vault.items(GROUP) == [] and vault.get(kept.item_id, purpose="audit_review") == SECRET
    later = vault.export_backup(tmp_path / "later")
    assert later["items"] == 1 and files(tmp_path / "later" / "objects") == [kept.item_id]


def test_newer_backup_carries_tombstones_into_a_rebuilt_index(make, root, clock, tmp_path):
    vault = make()
    gone = vault.put("content", SECRET, group=GROUP)
    kept = vault.put("content", SECRET, group=OTHER)
    vault.export_backup(tmp_path / "older")
    assert vault.request_erasure(group=GROUP) == 1 and vault.sweep()["purged"] == 1
    vault.export_backup(tmp_path / "newer")
    assert query(tmp_path / "newer", "SELECT * FROM tombstones") == [(gone.item_id, gone.deadline // HOUR)]
    wipe_index_and_objects(vault, root)  # the live index, and with it the live tombstone, is lost
    rebuilt = make()
    assert rebuilt.restore_backup(tmp_path / "newer") == {**NOTHING, "restored": 1}
    expected = {**NOTHING, "skipped_erased": 1, "skipped_existing": 1}
    assert rebuilt.restore_backup(tmp_path / "older") == expected
    assert files(root / "objects") == [kept.item_id] and unavailable(rebuilt, gone.item_id) == "erased"
    clock.now = gone.deadline
    rebuilt.sweep()
    assert query(root, "SELECT * FROM tombstones") == [] and rebuilt.health()["tombstones"] == 0


def test_restore_of_a_valid_item_keeps_the_original_clock(make, root, clock, tmp_path):
    vault = make()
    item = vault.put("content", SECRET, group=GROUP, aad={"request": "r-1"}, retention_s=5 * HOUR)
    full = vault.put("record", b"second", group=OTHER)
    vault.export_backup(tmp_path / "backup")
    clock.now += 2 * HOUR
    wipe_index_and_objects(vault, root)
    recovered = make()
    assert code(recovered.info, item.item_id) == "unknown_item"
    assert recovered.restore_backup(tmp_path / "backup") == {**NOTHING, "restored": 2}
    assert recovered.info(item.item_id) == item and recovered.info(full.item_id) == full  # no clock restart
    assert recovered.get(item.item_id, purpose="audit_review") == SECRET
    assert recovered.get(full.item_id, purpose="audit_review") == b"second"
    assert files(root / "staging") == []
    assert recovered.restore_backup(tmp_path / "backup") == {**NOTHING, "skipped_existing": 2}
    clock.now = item.deadline
    assert unavailable(recovered, item.item_id) == "expired"
    expected = {**NOTHING, "skipped_expired": 1, "skipped_existing": 1}
    assert recovered.restore_backup(tmp_path / "backup") == expected


def test_restore_then_retry_does_not_restart_the_clock(vault, root, clock, tmp_path):
    key = "feedface" * 4
    item = vault.put("content", SECRET, group=GROUP, retention_s=5 * HOUR, idempotency_key=key)
    vault.export_backup(tmp_path / "backup")
    for table in ("items", "keys", "idem"):  # the live index and ciphertext of this item are lost
        query(root, f"DELETE FROM {table}")
    os.unlink(root / "objects" / item.item_id)
    clock.now += HOUR
    assert vault.restore_backup(tmp_path / "backup") == {**NOTHING, "restored": 1}
    assert vault.put("content", SECRET, group=GROUP, retention_s=5 * HOUR, idempotency_key=key) == item
    assert len(vault.items(GROUP)) == 1


TAMPERINGS = {
    "beyond_the_bound": [
        f"UPDATE items SET deadline=deadline+{MAX_RETENTION_S}, kek_epoch=kek_epoch+720 WHERE item_id=?",
        "UPDATE keys SET epoch=epoch+720 WHERE item_id=?",
    ],
    "within_the_same_epoch": ["UPDATE items SET deadline=deadline+60 WHERE item_id=?"],
    "into_a_live_epoch": [
        f"UPDATE items SET deadline={(T0 + MAX_RETENTION_S) // HOUR * HOUR},"
        f" kek_epoch={(T0 + MAX_RETENTION_S) // HOUR} WHERE item_id=?",
        f"UPDATE keys SET epoch={(T0 + MAX_RETENTION_S) // HOUR} WHERE item_id=?",
    ],
    "later_first_persistence": ["UPDATE items SET first_persisted_at=first_persisted_at+50 WHERE item_id=?"],
    "first_persistence_in_the_future": [
        "UPDATE items SET first_persisted_at=first_persisted_at+5000 WHERE item_id=?"
    ],
    "epoch_mismatch": ["UPDATE items SET kek_epoch=kek_epoch+1 WHERE item_id=?"],
    "not_yet_complete": ["UPDATE items SET state='staged' WHERE item_id=?"],
    "foreign_wrapped_key": [
        "UPDATE keys SET wrapped=(SELECT k.wrapped FROM keys k WHERE k.item_id!=keys.item_id) WHERE item_id=?"
    ],
}


@pytest.mark.parametrize("name", sorted(TAMPERINGS))
def test_tampered_backup_row_that_extends_retention_is_rejected(make, root, clock, tmp_path, name):
    vault = make()
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    full = vault.put("record", b"second", group=OTHER)
    vault.export_backup(tmp_path / "backup")
    clock.now += 100
    wipe_index_and_objects(vault, root)
    for statement in TAMPERINGS[name]:
        query(tmp_path / "backup", statement, (item.item_id,))
    recovered = make()
    assert recovered.restore_backup(tmp_path / "backup") == {**NOTHING, "restored": 1, "rejected": 1}
    assert files(root / "objects") == [full.item_id] and files(root / "staging") == []
    assert code(recovered.info, item.item_id) == "unknown_item"
    assert unavailable(recovered, item.item_id) == "unknown_item"
    assert recovered.info(full.item_id) == full


def test_backup_with_swapped_ciphertext_or_other_settings_is_refused(make, root, clock, tmp_path):
    vault = make()
    item = vault.put("content", SECRET, group=GROUP)
    full = vault.put("content", SECRET[::-1], group=OTHER)
    backup = tmp_path / "backup"
    vault.export_backup(backup)
    wipe_index_and_objects(vault, root)
    os.replace(backup / "objects" / full.item_id, backup / "objects" / item.item_id)
    recovered = make()
    assert recovered.restore_backup(backup) == {**NOTHING, "rejected": 2}  # one swapped, one missing
    assert files(root / "objects") == [] and files(root / "staging") == []
    other = make(tmp_path / "hourly", bucket_s=60)
    assert code(other.restore_backup, backup) == "backup_incompatible"
    assert code(recovered.restore_backup, tmp_path / "absent") == "backup_unavailable"
    os.chmod(backup, 0o755)
    assert code(recovered.restore_backup, backup) == "backup_not_private"


def test_clock_rollback_keeps_the_high_water_mark(make, root, clock):
    vault = make()
    read = vault.put("content", SECRET, group=GROUP, retention_s=600)
    unread = vault.put("content", SECRET, group=GROUP, retention_s=600)
    assert vault.health()["clock_rollback_detected"] is False
    clock.now = read.deadline + 10
    assert unavailable(vault, read.item_id) == "expired"
    clock.now = T0  # set back to a time at which both items were still valid
    assert unavailable(vault, read.item_id) == "expired"
    assert unavailable(vault, unread.item_id) == "expired"
    health = vault.health()
    assert health["clock_rollback_detected"] is True
    assert (health["clock_behind_s"], health["observed_at"]) == (610, read.deadline + 10)
    late = vault.put("record", b"x", group=GROUP, retention_s=600)
    assert (late.first_persisted_at, late.deadline) == (read.deadline + 10, read.deadline + 610)
    assert code(vault.put, "record", b"x", group=GROUP, first_persisted_at=read.deadline + 11) == (
        "invalid_first_persistence"
    )
    vault.close()
    reopened = make()
    assert unavailable(reopened, unread.item_id) == "expired"
    assert reopened.health()["clock_rollback_detected"] is True
    assert reopened.sweep()["observed_at"] == read.deadline + 10
    clock.now = read.deadline + 20
    health = reopened.health()
    assert (health["clock_rollback_detected"], health["clock_behind_s"]) == (True, 0)  # stays visible
    clock.now = 1.5
    assert code(reopened.health) == "invalid_clock"


class Dying(io.BytesIO):
    def read(self, size=-1):
        if self.tell() >= 128:
            raise Crash
        return super().read(size)


def crash_put(vault, monkeypatch, data, **options):
    """Run put() into a simulated process death: the failure path gets no chance to clean up."""

    def no_cleanup(*args, **kwargs):
        raise Crash

    monkeypatch.setattr(vault, "_purge", no_cleanup)
    with pytest.raises(Crash):
        vault.put("content", data, group=GROUP, **options)
    monkeypatch.undo()


def test_crash_while_staging_leaves_nothing_readable_and_is_swept(make, root, clock, monkeypatch):
    vault = make()
    crash_put(vault, monkeypatch, Dying(SECRET))
    (staged,) = files(root / "staging")
    assert files(root / "objects") == [] and 0 < (root / "staging" / staged).stat().st_size < len(SECRET)
    reopened = make()
    (item,) = reopened.items(GROUP)
    assert staged == f"{item.item_id}.part" and (item.state, item.size) == ("staged", 0)
    assert unavailable(reopened, item.item_id) == "not_ready"
    assert reopened.health()["states"]["staged"] == 1
    clock.now += 899
    report = reopened.sweep()
    assert report["orphaned_staging_removed"] == 0 and files(root / "staging") == [staged]
    clock.now += 1  # the grace period is over
    report = reopened.sweep()
    assert (report["orphaned_staging_removed"], report["purged"], report["purge_pending"]) == (1, 0, 0)
    assert files(root / "staging") == [] and files(root / "objects") == []
    assert query(root, "SELECT * FROM items") == [] and query(root, "SELECT * FROM keys") == []
    assert unavailable(reopened, item.item_id) == "unknown_item"


def test_crash_between_publish_and_index_leaves_an_unreadable_object(make, root, clock, monkeypatch):
    vault = make()
    kept = vault.put("content", SECRET, group=OTHER)  # also creates the epoch key before the crash

    def die(path):
        raise Crash

    monkeypatch.setattr(vault_module, "_sync_dir", die)  # dies right after the rename into objects/
    crash_put(vault, monkeypatch, SECRET)
    (item,) = make().items(GROUP)
    reopened = make()
    assert files(root / "objects") == sorted([kept.item_id, item.item_id]) and files(root / "staging") == []
    assert item.state == "staged" and unavailable(reopened, item.item_id) == "not_ready"
    assert reopened.request_erasure(group=GROUP) == 1  # erasure also covers work in progress
    assert unavailable(reopened, item.item_id) == "erased"
    assert reopened.sweep()["purged"] == 1
    assert files(root / "objects") == [kept.item_id]
    assert reopened.get(kept.item_id, purpose="audit_review") == SECRET


def test_unindexed_files_are_never_readable_and_removed_after_the_grace_period(make, root, clock):
    vault = make()
    real = vault.put("content", SECRET, group=GROUP)
    vault.close()
    names = ("staging/" + "c" * 32 + ".part", "objects/" + "d" * 32, "staging/junk")
    planted = [root / name for name in names]
    for path in planted:  # e.g. an object copied in next to the index, or an interrupted restore
        path.write_bytes((root / "objects" / real.item_id).read_bytes())
        os.utime(path, (clock.now, clock.now))
    reopened = make()
    assert {unavailable(reopened, "c" * 32), unavailable(reopened, "d" * 32)} == {"unknown_item"}
    assert code(reopened.info, "d" * 32) == "unknown_item"
    clock.now += 899
    assert reopened.sweep()["orphaned_staging_removed"] == 0 and all(path.exists() for path in planted)
    clock.now += 1
    report = reopened.sweep()
    assert (report["orphaned_staging_removed"], report["purged"], report["purge_failed"]) == (3, 0, 0)
    assert files(root / "staging") == [] and files(root / "objects") == [real.item_id]
    assert reopened.get(real.item_id, purpose="audit_review") == SECRET


def test_retry_after_a_crash_does_not_restart_the_clock(make, root, clock, monkeypatch):
    vault = make()
    key = "0ddba11" + "0" * 25
    crash_put(vault, monkeypatch, Dying(SECRET), retention_s=600, idempotency_key=key)
    (abandoned,) = files(root / "staging")
    clock.now += 100
    reopened = make()
    item = reopened.put("content", SECRET, group=GROUP, retention_s=600, idempotency_key=key)
    assert (item.state, item.first_persisted_at, item.deadline) == ("retained", T0, T0 + 600)
    assert abandoned != f"{item.item_id}.part" and files(root / "staging") == []
    assert files(root / "objects") == [item.item_id] and reopened.items(GROUP) == [item]
    assert reopened.get(item.item_id, purpose="audit_review") == SECRET


class Endless:
    def __init__(self):
        self.largest = self.total = 0

    def read(self, size):
        self.largest, self.total = max(self.largest, size), self.total + size
        return b"\x55" * size


class Broken(io.BytesIO):
    def read(self, size=-1):
        if self.tell() >= 64:
            raise RuntimeError("synthetic stream failure")
        return super().read(size)


def test_size_limit_for_bytes_and_streams_removes_partial_staging(make, root):
    vault = make(max_object_bytes=200)
    assert vault.put("record", b"x" * 200, group=GROUP).size == 200
    assert vault.put("record", io.BytesIO(b"x" * 200), group=GROUP).size == 200
    before = tree(root / "objects")
    assert code(vault.put, "record", b"x" * 201, group=GROUP) == "object_too_large"
    assert code(vault.put, "record", io.BytesIO(b"x" * 201), group=GROUP, idempotency_key="ab" * 16) == (
        "object_too_large"
    )
    endless = Endless()
    assert code(vault.put, "record", endless, group=GROUP) == "object_too_large"
    assert endless.largest <= 64 and endless.total <= 200 + 64 + 1  # bounded reads, bounded total
    with pytest.raises(RuntimeError):
        vault.put("record", Broken(b"x" * 150), group=GROUP)
    assert code(vault.put, "record", io.StringIO("text"), group=GROUP) == "invalid_data"
    assert files(root / "staging") == [] and tree(root / "objects") == before
    for table, rows in (("items", 2), ("keys", 2), ("idem", 0)):
        assert len(query(root, f"SELECT * FROM {table}")) == rows, table
    assert vault.health()["states"] == {
        "staged": 0, "retained": 2, "erasure_requested": 0, "expired": 0, "access_revoked": 0,
        "purge_pending": 0,
    }


def test_no_sensitive_strings_in_errors_reports_or_repr(make, root, clock, tmp_path):
    vault = make(max_object_bytes=4096)
    item = vault.put("content", SECRET, group=GROUP, aad={MARK: MARK, "n": 7})
    short = vault.put("content", SECRET, group=GROUP, aad={MARK: MARK}, retention_s=600)
    errors, texts = [], [repr(vault), repr(item), str(item), repr(vault.info(item.item_id))]

    def failing(call, *args, **kwargs):
        with pytest.raises(VaultError) as caught:
            call(*args, **kwargs)
        errors.append(caught.value)

    failing(vault.put, MARK, SECRET, group=GROUP)
    failing(vault.put, "content", SECRET, group=MARK)
    failing(vault.put, "content", SECRET, group=GROUP, aad={MARK: object()})
    failing(vault.put, "content", SECRET, group=GROUP, aad={MARK: MARK}, idempotency_key=MARK)
    failing(vault.put, "content", SECRET * 10, group=GROUP, aad={MARK: MARK})
    failing(vault.put, "content", io.BytesIO(SECRET * 10), group=GROUP, aad={MARK: MARK})
    failing(vault.put, "content", MARK, group=GROUP)
    failing(vault.put, "content", SECRET, group=GROUP, retention_s=MARK)
    failing(vault.get, item.item_id, purpose=MARK)
    failing(vault.get, MARK, purpose="audit_review")
    failing(vault.info, "e" * 32)
    failing(vault.items, MARK)
    failing(vault.request_erasure, group=GROUP, reason=MARK)
    failing(vault.request_erasure, item_ids=[MARK])
    (root / "objects" / item.item_id).write_bytes(SECRET)
    failing(vault.get, item.item_id, purpose="audit_review")
    os.unlink(root / "objects" / item.item_id)
    failing(vault.get, item.item_id, purpose="audit_review")
    os.unlink(root / "keystore" / files(root / "keystore")[-1])  # the far epoch key is lost
    failing(vault.get, item.item_id, purpose="audit_review")
    failing(vault.put, "content", SECRET, group=GROUP)  # and is never silently replaced
    clock.now = short.deadline + 1
    failing(vault.get, short.item_id, purpose="audit_review")
    assert vault.request_erasure(group=GROUP) == 1
    failing(vault.get, item.item_id, purpose="audit_review")
    failing(vault.export_backup, tmp_path)
    failing(vault.restore_backup, root / "objects" / item.item_id)
    failing(vault.signed_purge_receipt, {"format": FORMAT, "note": MARK}, lambda statement: MARK)

    def fault(step, item_id):
        raise OSError(f"{MARK} {root}/objects/{item_id}")

    vault.fault = fault
    report = vault.sweep()
    assert report["purge_failed"] == 2
    texts += [json.dumps(report), json.dumps(vault.health()), repr(vault.info(short.item_id))]
    texts.append(json.dumps(vault.signed_purge_receipt(report, lambda statement: "synthetic-signature")))
    vault.fault = None
    texts += [json.dumps(vault.sweep()), json.dumps(vault.export_backup(tmp_path / "backup"))]
    texts.append(json.dumps(vault.restore_backup(tmp_path / "backup")))
    texts.append(str(query(root, "SELECT * FROM access_log")))
    for error in errors:
        assert CODE.fullmatch(str(error)) and error.args == (str(error),)
        assert error.__cause__ is None and error.__suppress_context__ or error.__context__ is None
        texts += [str(error), repr(error), "".join(traceback.format_exception(error))]
    assert {str(error) for error in errors} >= {
        "invalid_kind", "invalid_group", "invalid_aad", "object_too_large", "invalid_purpose",
        "invalid_item_id", "unknown_item", "integrity_failure", "object_unavailable", "expired", "erased",
        "key_unavailable", "invalid_reason", "invalid_retention", "invalid_data", "invalid_report",
        "backup_destination_exists", "backup_unavailable",
    }
    forbidden = [MARK, GROUP, item.item_id, short.item_id, SECRET[:24].decode(), str(root), str(tmp_path)]
    for text in texts:
        for secret in forbidden:
            assert secret not in text


def test_access_log_is_minimal_and_pruned(vault, root, clock):
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    vault.get(item.item_id, purpose="audit_review")
    assert unavailable(vault, "e" * 32) == "unknown_item"
    assert vault.request_erasure(group=GROUP, reason="subject_request") == 1
    assert unavailable(vault, item.item_id) == "erased"
    columns = [row[1] for row in query(root, "PRAGMA table_info(access_log)")]
    assert columns == ["at", "purpose", "kind", "outcome"]
    assert query(root, "SELECT * FROM access_log ORDER BY rowid") == [
        (T0, "audit_review", "content", "released"),
        (T0, "audit_review", "", "unknown_item"),
        (T0, "subject_request", "content", "erasure_requested"),
        (T0, "audit_review", "content", "erased"),
    ]
    clock.now = T0 + MAX_RETENTION_S - 1
    vault.sweep()
    assert len(query(root, "SELECT * FROM access_log")) == 4
    clock.now = T0 + MAX_RETENTION_S
    vault.sweep()
    assert query(root, "SELECT * FROM access_log") == []


def test_root_must_be_private_and_settings_must_match(tmp_path, clock, opened):
    target = tmp_path / "real"
    target.mkdir(mode=0o700)
    (tmp_path / "link").symlink_to(target)
    assert code(EvidenceVault, tmp_path / "link", clock=clock) == "root_symlink"
    for mode in (0o750, 0o705, 0o770, 0o777):
        shared = tmp_path / f"shared-{mode:o}"
        shared.mkdir()
        os.chmod(shared, mode)
        assert code(EvidenceVault, shared, clock=clock) == "root_not_private"
        assert files(shared) == []
    (tmp_path / "file").write_bytes(b"")
    assert code(EvidenceVault, tmp_path / "file", clock=clock) == "root_not_directory"
    EvidenceVault(target, clock=clock).close()
    os.chmod(target / "keystore", 0o750)
    assert code(EvidenceVault, target, clock=clock) == "layout_not_private"
    os.chmod(target / "keystore", 0o700)
    os.chmod(target / "meta.db", 0o640)
    assert code(EvidenceVault, target, clock=clock) == "owner_only_file_required"
    os.chmod(target / "meta.db", 0o600)
    assert code(EvidenceVault, target, clock=clock, bucket_s=60) == "config_mismatch"
    assert code(EvidenceVault, target, clock=clock, max_retention_s=60) == "config_mismatch"
    for options in ({"bucket_s": 0}, {"chunk_bytes": 0}, {"max_object_bytes": -1}, {"staging_grace_s": -1}):
        assert code(EvidenceVault, target, clock=clock, **options) == "invalid_config"
    opened.append(EvidenceVault(tmp_path / "new" / "nested", clock=clock))
    assert stat.S_IMODE(os.stat(tmp_path / "new" / "nested").st_mode) == 0o700
    assert files(tmp_path / "new" / "nested")[:1] == ["keystore"]


def test_destroy_removes_the_whole_managed_footprint(vault, root):
    item = vault.put("content", SECRET, group=GROUP)
    vault.put("content", io.BytesIO(SECRET), group=OTHER, retention_s=600)
    vault.destroy()
    assert not root.exists()
    assert code(vault.get, item.item_id, purpose="audit_review") == "closed"
    assert code(vault.put, "content", SECRET, group=GROUP) == "closed"
    vault.destroy()
    vault.close()


def test_item_is_immutable_and_public_names_are_stable():
    item = Item("a" * 32, "record", GROUP, "retained", T0, T0 + 1, 3)
    with pytest.raises(AttributeError):
        item.deadline = T0 + 2
    assert (item.failures, item.last_error) == (0, None)
    assert issubclass(Unavailable, VaultError) and issubclass(VaultError, ValueError)
    assert FORMAT == "onegov-audit-vault/v1"


def test_key_release_itself_refuses_at_the_deadline(vault, clock):
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    for now, released in ((item.deadline - 1, True), (item.deadline, False), (item.deadline + 1, False)):
        with vault._tx() as db:  # bypass the state update: the key release carries its own check
            row = db.execute("SELECT * FROM items WHERE item_id=?", (item.item_id,)).fetchone()
            assert row["state"] == "retained"
            if released:
                assert len(vault._release(db, row, now)) == 32
            else:
                with pytest.raises(Unavailable) as caught:
                    vault._release(db, row, now)
                assert str(caught.value) == "expired"


def test_erasure_request_and_revocation_are_one_transaction(vault):
    made = [vault.put("content", SECRET, group=GROUP) for _ in range(2)]
    observed = []

    def probe(step, item_id):  # runs before the first deletion step of each item
        observed.append((step, vault.info(item_id).state, unavailable(vault, item_id)))

    vault.fault = probe
    assert vault.request_erasure(group=GROUP) == 2
    assert observed == [("key", "erasure_requested", "erased")] * 2
    assert [vault.info(item.item_id).state for item in made] == ["access_revoked"] * 2


def test_object_format_uses_counter_nonces_under_a_wrapped_per_object_key(vault, root):
    item = vault.put("content", SECRET, group=GROUP, aad={"request": "r-1", "attempt": 2})
    ((epoch, nonce, wrapped),) = query(root, "SELECT epoch, nonce, wrapped FROM keys")
    kek = (root / "keystore" / f"{epoch}.kek").read_bytes()
    assert epoch == -(-item.deadline // HOUR) and len(nonce) == 12 and len(kek) == 32
    key = AESGCMSIV(kek).decrypt(nonce, wrapped, vault_module._wrap_ad(item.item_id, epoch))
    assert len(key) == 32 and key != kek
    canonical_aad = '{"attempt":2,"request":"r-1"}'
    assert query(root, "SELECT aad FROM items") == [(canonical_aad,)]
    digest = vault_module._digest(
        item.item_id, "content", GROUP, canonical_aad, item.first_persisted_at, item.deadline, 64
    )
    sealed, plain = (root / "objects" / item.item_id).read_bytes(), b""
    for index in range(CHUNKS):
        final = index == CHUNKS - 1
        counter_nonce = bytes(7) + index.to_bytes(4, "big") + bytes([final])  # the documented STREAM nonce
        block = sealed[index * 80 : (index + 1) * 80]
        associated = vault_module._chunk_ad(digest, index, final)
        plain += ChaCha20Poly1305(key).decrypt(counter_nonce, block, associated)
    assert plain == SECRET
    variants = {vault_module._chunk_ad(digest, index, final) for index in range(3) for final in (False, True)}
    assert len(variants) == 6 and all(FORMAT.encode() in associated for associated in variants)
    assert vault_module._wrap_ad(item.item_id, epoch) != vault_module._wrap_ad(item.item_id, epoch + 1)
    assert vault_module._wrap_ad(item.item_id, epoch) != vault_module._wrap_ad("0" * 32, epoch)


def test_backup_holds_only_retained_items_and_no_logs(vault, root, clock, tmp_path):
    kept = vault.put("record", SECRET, group=OTHER)
    erased = vault.put("content", SECRET, group=GROUP)
    expired = vault.put("content", SECRET, group=GROUP, retention_s=600)
    wrapped = {item_id: blob for item_id, blob in query(root, "SELECT item_id, wrapped FROM keys")}
    assert vault.get(kept.item_id, purpose="audit_review") == SECRET
    assert vault.request_erasure(item_ids=[erased.item_id]) == 1
    clock.now = expired.deadline
    backup = tmp_path / "backup"
    assert vault.export_backup(backup)["items"] == 1  # nothing was swept yet
    assert files(backup / "objects") == [kept.item_id]
    assert query(backup, "SELECT item_id FROM items") == [(kept.item_id,)]
    assert query(backup, "SELECT item_id FROM keys") == [(kept.item_id,)]
    assert query(backup, "SELECT * FROM access_log") == [] and query(backup, "SELECT * FROM idem") == []
    assert query(backup, "SELECT * FROM tombstones") == [(erased.item_id, erased.deadline // HOUR)]
    names = sorted(row[0] for row in query(backup, "SELECT key FROM meta"))
    assert names == ["bucket_s", "format", "idem_salt", "max_retention_s"]
    raw = (backup / "meta.db").read_bytes()
    assert wrapped[kept.item_id] in raw and expired.item_id.encode() not in raw
    assert wrapped[erased.item_id] not in raw and wrapped[expired.item_id] not in raw
    assert files(backup) == ["meta.db", "objects"]


def test_stray_link_from_an_interrupted_key_creation_never_damages_the_live_key(vault, root, clock):
    item = vault.put("content", SECRET, group=GROUP, retention_s=600)
    (name,) = files(root / "keystore")
    key = (root / "keystore" / name).read_bytes()
    stray = root / "keystore" / (name[:-4] + ".0123456789abcdef.tmp")
    os.link(root / "keystore" / name, stray)  # a crash between publishing the key and dropping the temp
    os.utime(stray, (clock.now, clock.now))
    clock.now += 599
    assert vault.sweep()["purge_failed"] == 0 and stray.exists()
    assert vault.get(item.item_id, purpose="audit_review") == SECRET
    os.utime(stray, (clock.now - 900, clock.now - 900))
    assert vault.sweep()["purge_failed"] == 0 and not stray.exists()
    assert (root / "keystore" / name).read_bytes() == key
    assert vault.get(item.item_id, purpose="audit_review") == SECRET
    os.link(root / "keystore" / name, stray)
    os.utime(stray, (clock.now, clock.now))
    clock.now = int(name[:-4]) * HOUR  # the epoch ends: the key and every stray link of it go
    assert vault.sweep()["kek_epochs_destroyed"] == 1 and files(root / "keystore") == []


def test_health_reports_when_durable_intake_is_not_assured(vault, root):
    assert vault.health()["intake_ok"] is True
    os.chmod(root / "staging", 0o500)
    try:
        assert vault.health()["intake_ok"] is False
        assert code(vault.put, "record", SECRET, group=GROUP, idempotency_key="ab" * 16) == "storage_failure"
    finally:
        os.chmod(root / "staging", 0o700)
    assert vault.health()["intake_ok"] is True
    assert vault.items(GROUP) == [] and files(root / "objects") == [] and files(root / "staging") == []
    for table in ("items", "keys", "idem"):
        assert query(root, f"SELECT * FROM {table}") == [], table
    health = vault.health()
    assert set(health) >= {
        "states", "purge_failed", "missed_bound", "clock_rollback_detected", "intake_ok", "max_retention_s",
        "bucket_s",
    }
    assert (health["max_retention_s"], health["bucket_s"]) == (MAX_RETENTION_S, HOUR)
    assert all(type(value) in (int, bool, str, dict, type(None)) for value in health.values())


def test_failed_put_with_failed_cleanup_stays_visible_and_a_retry_keeps_the_clock(vault, root, clock):
    key = "ab" * 16

    def fault(step, item_id):
        raise OSError("synthetic failure")

    vault.fault = fault
    with pytest.raises(RuntimeError):
        vault.put("record", Broken(SECRET), group=GROUP, retention_s=600, idempotency_key=key)
    (left,) = vault.items(GROUP)
    assert (left.state, left.failures, left.last_error) == ("purge_pending", 1, "purge_key_failed")
    assert unavailable(vault, left.item_id) == "unknown_item"  # never completed, never readable
    clock.now += 100
    retry = code(vault.put, "record", SECRET, group=GROUP, retention_s=600, idempotency_key=key)
    assert retry == "staging_conflict"  # not reported as stored while the remnant cannot be removed
    report = vault.sweep()
    assert (report["purge_failed"], report["purged"], report["orphaned_staging_removed"]) == (1, 0, 0)
    vault.fault = None
    item = vault.put("record", SECRET, group=GROUP, retention_s=600, idempotency_key=key)
    assert (item.state, item.first_persisted_at, item.deadline) == ("retained", T0, T0 + 600)
    assert vault.items(GROUP) == [item] and files(root / "staging") == []
    assert files(root / "objects") == [item.item_id]
    vault.fault = fault
    with pytest.raises(RuntimeError):
        vault.put("record", Broken(SECRET), group=OTHER)
    vault.fault = None
    report = vault.sweep()  # an abandoned upload is counted as removed staging, not as a purged item
    assert (report["orphaned_staging_removed"], report["purged"], report["purge_failed"]) == (1, 0, 0)
    assert vault.items(OTHER) == [] and files(root / "staging") == []
