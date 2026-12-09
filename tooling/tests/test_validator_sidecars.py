"""The validator-side sidecar store on its own: what it accepts and what it never rewrites."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager

import pytest

from inferentienet.confidential_audit import pipeline
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import STORAGE_UNAVAILABLE, Network
from inferentienet.onchain_market.demo import provision
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.onchain_market.sidecars import Sidecars

NOW = 1_000_000


def store():
    db = sqlite3.connect(":memory:", isolation_level=None)

    @contextmanager
    def transaction():
        db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            db.rollback()
            raise
        db.commit()

    return db, transaction, Sidecars(db, transaction)


def item(data, expires_ms, prefix=b""):
    return {"digest": hashlib.sha256(data).hexdigest(), "size": len(data), "expires_ms": expires_ms,
            "prefix": prefix.hex()}  # fmt: skip


def row(db, digest):
    return db.execute("SELECT data, expires_ms, height FROM sidecars WHERE digest=?", (digest,)).fetchone()


def test_a_committed_blob_keeps_its_expiry_whatever_is_prepared_afterwards():
    db, transaction, sidecars = store()
    data = b"label" + bytes(64)
    first = item(data, NOW + 60_000, b"label")
    with transaction():
        sidecars.prepare([first], {first["digest"]: data}, 1, NOW)
        sidecars.commit([first], 1, NOW)
    assert row(db, first["digest"]) == (data, NOW + 60_000, 1)

    longer = {**first, "expires_ms": NOW + 600_000}
    for staged in ({longer["digest"]: data}, None):
        with pytest.raises(MarketRejected, match="duplicate_sidecar"), transaction():
            sidecars.prepare([longer], staged, 2, NOW)
    assert row(db, first["digest"]) == (data, NOW + 60_000, 1)


def test_a_prepared_blob_that_was_never_committed_can_be_offered_again():
    db, transaction, sidecars = store()
    data = b"label" + bytes(64)
    first = item(data, NOW + 60_000, b"label")
    with transaction():
        sidecars.prepare([first], {first["digest"]: data}, 1, NOW)
    # The round failed; the same bytes come back in another block, which is then certified.
    with transaction():
        sidecars.prepare([first], None, 2, NOW)
        sidecars.commit([first], 2, NOW)
    assert row(db, first["digest"]) == (data, NOW + 60_000, 2)


def test_bytes_must_match_the_commitment_and_carry_its_label():
    _, transaction, sidecars = store()
    data = b"label" + bytes(64)
    good = item(data, NOW + 60_000, b"label")
    for entry, staged in (
        (good, {}),  # not supplied and not held
        (good, {good["digest"]: data + b"x"}),  # other bytes
        ({**good, "size": len(data) + 1}, {good["digest"]: data}),  # other size
        (item(data, NOW + 60_000, b"other"), {good["digest"]: data}),  # sealed for something else
    ):
        with pytest.raises(MarketRejected, match="sidecar_unavailable"), transaction():
            sidecars.prepare([entry], staged, 1, NOW)
    with pytest.raises(MarketRejected, match="sidecar_expired"), transaction():
        sidecars.prepare([{**good, "expires_ms": NOW}], {good["digest"]: data}, 1, NOW)
    with pytest.raises(MarketRejected, match="duplicate_sidecar"), transaction():
        sidecars.prepare([good, good], {good["digest"]: data}, 1, NOW)


def test_a_validator_that_missed_a_round_keeps_the_blob_for_the_certified_time():
    data = b"label" + bytes(64)
    first = item(data, NOW + 600_000, b"label")
    for expires_ms in (NOW + 60_000, NOW - 1):
        db, transaction, sidecars = store()
        with transaction():
            # This validator voted for a proposal that never got its quorum ...
            sidecars.prepare([first], {first["digest"]: data}, 1, NOW)
        with transaction():
            # ... and the others certified the same bytes with another expiry.
            sidecars.commit([{**first, "expires_ms": expires_ms}], 1, NOW)
        assert row(db, first["digest"]) == (data, expires_ms, 1)
        sidecars.prune(NOW)
        assert (row(db, first["digest"]) is None) == (expires_ms <= NOW)


def test_a_validator_names_a_storage_refusal_with_the_code_the_pipeline_tries_again_on(tmp_path):
    world = load_world()
    genesis, _, validators = provision(world)
    with Network(tmp_path, world, genesis, validators) as network:
        node = next(iter(network.nodes))
        with pytest.raises(MarketRejected) as refused:
            network.call(node, "history", {})  # a value SQLite cannot bind
        assert str(refused.value) == STORAGE_UNAVAILABLE
        assert str(refused.value) in pipeline.RECOVERABLE
        assert str(refused.value) in pipeline.RETRY_REPLICA
        # The validator refused one request and keeps serving the others.
        assert network.call(node, "history", 0) == []
