"""Append-only receipt proofs and a pinned hybrid checkpoint roster."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from submissions.fairshare.trust.ledger import AuditLedger

from ..post_quantum import merkle
from ..post_quantum.agent5_adapter import Agent5Context
from ..post_quantum.audit_quorum import AuditNode, AuditRoster
from ..post_quantum.signing import HybridPublicKey, canonical, verify_signature
from .registry import LEDGER_ID, require


@dataclass(frozen=True)
class Prefix:
    network_id: str
    ledger_id: str
    leaves: tuple

    def entries(self):
        return list(self.leaves)


class RuntimeAudit:
    def __init__(self, path, registry, signers):
        self.registry = registry
        self.primary = registry.ledger
        network = registry.network
        context = Agent5Context(network, LEDGER_ID, "runtime-audit")
        anchor = context.bridge_from_entries(self.primary, [])
        self.roster = AuditRoster.configure(
            network,
            LEDGER_ID,
            "runtime-audit-1",
            {s.organisation: s.public_key for s in signers},
            anchor,
        )
        with registry._transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO meta VALUES ('runtime_audit_roster', ?)", (self.roster.roster_id,)
            )
            require(
                db.execute("SELECT value FROM meta WHERE name='runtime_audit_roster'").fetchone()[0]
                == self.roster.roster_id,
                "audit_roster_changed",
            )
        self.nodes = {}
        for signer in signers:
            name = signer.organisation
            replica = AuditLedger(path / f"{name}-replica.db", network, LEDGER_ID, role="replica")
            self.nodes[name] = AuditNode(path / f"{name}-votes.db", signer, self.roster, replica)

    def verify_entries(self, entries):
        """Check committed hybrid receipt claims on each replica using historical keys."""
        seen = set()
        with self.registry._transaction() as db:
            for index, raw in enumerate(entries):
                event = json.loads(raw)
                envelope = event["envelope"]
                p = envelope["payload"]
                require(event["kind"] == "runtime_receipt", "unexpected_audit_event")
                issuer, origin = p["executor"], p["origin"]
                key = db.execute(
                    "SELECT ed,pq FROM key_records WHERE org=? AND key_id=?",
                    (issuer, envelope["key_id"]),
                ).fetchone()
                require(key is not None, "unknown_audit_receipt_key")
                body = verify_signature(
                    canonical(envelope),
                    HybridPublicKey(issuer, *key),
                    expected_kind="inference_receipt",
                    expected_issuer=issuer,
                    expected_audience=self.registry.audience(origin, p["attempt"]),
                )
                when = event["accepted_at"]
                require(
                    body["issued_at"] <= when + 5 and when < body["expires_at"], "stale_committed_receipt"
                )
                require((origin, p["job"]) not in seen, "duplicate_audit_job")
                seen.add((origin, p["job"]))
                row = db.execute(
                    "SELECT leaf FROM runtime_receipts WHERE origin=? AND job=? AND attempt=?",
                    (origin, p["job"], p["attempt"]),
                ).fetchone()
                require(row == (index,), "unindexed_audit_receipt")
                if "workload" in p:
                    self.registry.require_workload_authorization(db, p)

    def verify_certificate(self, bundle):
        return self.roster.verify_certificate(
            bundle["checkpoint"],
            [vote.encode("ascii") for vote in bundle["votes"]],
            anchor_proof=bundle["anchor_proof"],
            now=bundle["verified_at"],
        )

    def checkpoint(self, voters=None):
        voters = list(self.nodes) if voters is None else list(voters)
        require(3 <= len(voters) <= 4 and len(set(voters)) == len(voters), "three_distinct_auditors_required")
        entries = self.primary.entries()
        cp = self.roster.context.bridge_from_entries(self.primary, entries)
        source = Prefix(self.primary.network_id, self.primary.ledger_id, tuple(entries))
        votes = []
        for name in voters:
            node = self.nodes[name]
            node.ledger.replicate_from(source)
            self.verify_entries(node.ledger.entries())
            votes.append(node.attest(now=int(time.time())).decode("ascii"))
        bundle = {
            "checkpoint": cp,
            "votes": votes,
            "anchor_proof": merkle.consistency(entries, self.roster.anchor["size"]),
            "verified_at": int(time.time()),
        }
        require(self.verify_certificate(bundle), "invalid_checkpoint_certificate")
        with self.registry._transaction() as db:
            row = db.execute(
                "SELECT bundle FROM runtime_checkpoints ORDER BY tree_size DESC LIMIT 1"
            ).fetchone()
            if row:
                previous = json.loads(row[0])
                require(
                    self.verify_certificate(previous) and previous["verified_at"] <= bundle["verified_at"],
                    "invalid_previous_checkpoint",
                )
                prior = previous["checkpoint"]
                require(
                    prior["size"] <= cp["size"]
                    and self.roster.context.bridge_from_entries(self.primary, entries[: prior["size"]])
                    == prior,
                    "checkpoint_does_not_extend_retained_prefix",
                )
            db.execute(
                "INSERT OR IGNORE INTO runtime_checkpoints VALUES (?,?)",
                (cp["size"], canonical(bundle)),
            )
        return bundle

    def proof(self, index, bundle):
        checkpoint = bundle["checkpoint"]
        entries = self.primary.entries()[: checkpoint["size"]]
        require(
            self.verify_certificate(bundle)
            and checkpoint == self.roster.context.bridge_from_entries(self.primary, entries),
            "unverified_checkpoint",
        )
        proof = merkle.inclusion(entries, index)
        require(
            merkle.verify_inclusion(
                entries[index],
                index,
                len(entries),
                proof,
                checkpoint["root"],
                root_profile=merkle.ROOT_PROFILE,
            ),
            "invalid_receipt_inclusion",
        )
        return {"entry": json.loads(entries[index]), "index": index, "proof": proof, **bundle}
