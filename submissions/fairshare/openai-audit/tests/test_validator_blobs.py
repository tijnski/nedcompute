"""Full retained MVIA evidence survives in a quorum sidecar and is pruned at expiry."""

import secrets
import sqlite3
import time
from contextlib import closing

import pytest
from confidential_audit_support import ORG, deployment, history
from inferentienet.confidential_audit.journal import AuditError
from inferentienet.confidential_audit.vault import Unavailable
from inferentienet.onchain_market.chain import audit_chain, clock_ms
from inferentienet.onchain_market.protocol import MarketRejected, digest
from inferentienet.openai_audit.audit import MandatorySink
from inferentienet.openai_audit.gateway import Gateway, serve
from inferentienet.openai_audit.identity import Identity
from inferentienet.openai_audit.replicas import BlobPublisher, blob_ledger
from openai import OpenAI
from test_openai_audit import MESSAGES, api_key, grant
from test_openai_audit import digest as key_digest


def test_replicated_full_output_expires_without_losing_chain_history(tmp_path):
    token = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={key_digest(token): grant()},
    )
    # A retention this short states its own minimum lifetime; the default is a minute.
    config = {**blob_ledger(rows=8, retention_ms=5_000), "min_lifetime_ms": 500}
    with deployment(
        tmp_path, genesis_options={"blob_ledger": config}, sink_factory=MandatorySink
    ) as d:
        audit = d.audits[ORG]
        gateway = Gateway(identity, d.runtime[ORG], d.state, audit)
        publisher = BlobPublisher(gateway)
        with (
            serve(gateway) as base,
            OpenAI(base_url=base + "/v1", api_key=token) as client,
        ):
            response = client.chat.completions.create(
                model="nedcompute-auto", messages=MESSAGES
            )
        assert audit.pipeline.drain()["error"] is None
        published = publisher.sync()
        assert published["validators_holding"] == 4
        (recovered,) = publisher.recover(published["epoch"])
        assert recovered["request"]["original_request"]["messages"] == MESSAGES
        assert recovered["result"]["response"]["id"] == response.id
        assert recovered["receipt"]["status"] == "completed"

        permanent_history = history(d)
        assert MESSAGES[-1]["content"] not in str(permanent_history)
        blob = d.network.call(
            next(iter(d.network.nodes)), "sidecar", published["digest"]
        )
        assert MESSAGES[-1]["content"].encode() not in blob
        assert len(blob) == config["size"]

        def pruned(node):
            # Read-only SQLite observes idle worker pruning without requesting it over RPC.
            with closing(sqlite3.connect(tmp_path / f"{node}.db")) as db:
                rows = db.execute("SELECT COUNT(*) FROM sidecars").fetchone()[0]
                pending = db.execute("SELECT pending FROM sidecar_checkpoint WHERE id=1").fetchone()[0]
            return rows == 0 and not pending

        # Each validator prunes on its own idle pass, up to half a second apart. Wait for all
        # four within the same bound, not for the first one only.
        until = published["expires_ms"] + 2_500
        while clock_ms() < until and not all(pruned(node) for node in d.network.nodes):
            time.sleep(0.1)
        with pytest.raises(Unavailable):
            publisher.recover(published["epoch"])
        for node in d.network.nodes:
            stat = d.network.call(node, "sidecar_status")
            assert stat["held"] == stat["expired_pending"] == 0
            assert not stat["checkpoint_pending"]
            with pytest.raises(MarketRejected, match="sidecar_unknown_or_expired"):
                d.network.call(node, "store_sidecar", published["digest"], blob)
            with sqlite3.connect(tmp_path / f"{node}.db") as db:
                assert db.execute("SELECT COUNT(*) FROM sidecars").fetchone()[0] == 0
            marker = blob[1024:1056]
            for file in tmp_path.glob(f"{node}.db*"):
                assert marker not in file.read_bytes()
        assert history(d) == permanent_history
        assert (
            audit_chain(d.world, d.genesis, permanent_history, digest(d.genesis))[0][0]
            > 0
        )


def test_quorum_requires_ciphertext_repairs_online_and_revokes_key_on_erasure(
    tmp_path, monkeypatch
):
    token = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={key_digest(token): grant()},
    )
    config = blob_ledger(rows=8)
    with deployment(
        tmp_path, genesis_options={"blob_ledger": config}, sink_factory=MandatorySink
    ) as d:
        audit = d.audits[ORG]
        gateway = Gateway(identity, d.runtime[ORG], d.state, audit)
        publisher = BlobPublisher(gateway)
        with (
            serve(gateway) as base,
            OpenAI(base_url=base + "/v1", api_key=token) as client,
        ):
            response = client.chat.completions.create(
                model="nedcompute-auto", messages=MESSAGES
            )
        assert audit.pipeline.drain()["error"] is None
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            audit.pipeline.ledger.send(
                f"registrar-{ORG}",
                "blob",
                {
                    "stream": ORG,
                    "epoch": 0,
                    "digest": "a" * 64,
                    "size": config["size"],
                    # Beyond the ledger's minimum lifetime of a replica, so that this refusal
                    # is the missing ciphertext and not the expiry.
                    "expires_ms": clock_ms() + 120_000,
                },
            )
        assert d.network.state()["streams"][ORG]["blobs"] == 0
        offline = next(iter(d.network.nodes))
        d.network.stop(offline)
        ledger_send = audit.pipeline.ledger.send

        def lose_ack(*args, **kwargs):
            ledger_send(*args, **kwargs)
            raise MarketRejected("validator_unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(audit.pipeline.ledger, "send", lose_ack)
            with pytest.raises(MarketRejected, match="validator_unavailable"):
                publisher.sync()
        published = publisher.sync()
        assert published["validators_holding"] == 3
        assert d.network.state()["streams"][ORG]["blobs"] == 1
        d.network.start(offline)
        publisher.sync()
        assert d.network.call(offline, "sidecar_held", published["digest"])
        # Erasure revokes the origin's replica key before authorizing a response.
        audit.registrar.erase(response.id.removeprefix("chatcmpl-"))
        with pytest.raises(Unavailable):
            publisher.recover(published["epoch"])
        assert d.network.call(offline, "sidecar_held", published["digest"])


def test_a_second_replica_publisher_on_one_chain_is_refused():
    """The pipeline replicates in the default profile; the gateway's publisher must not join it."""
    from types import SimpleNamespace

    registrar = SimpleNamespace(replicating=True)
    audit = SimpleNamespace(vault=None, registrar=registrar, pipeline=SimpleNamespace(ledger=None))
    with pytest.raises(AuditError, match="replica_publisher_conflict"):
        BlobPublisher(SimpleNamespace(audit=audit, org=ORG, sink=None))
