"""Local secure federation, actual SDK traffic and real Groth16 audit finality."""

from __future__ import annotations

import hashlib
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import openai
import pytest
from confidential_audit_support import ORG, chat, deployment, history
from cryptography.hazmat.primitives.asymmetric import rsa
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.confidential_audit.journal import AuditError
from inferentienet.openai_audit.audit import MandatorySink, verify_receipt
from inferentienet.openai_audit.gateway import Gateway, serve
from inferentienet.openai_audit.identity import Disclosure, Grant, Identity, Issuer

MESSAGES = [
    {"role": "developer", "content": "Use Dutch."},
    {"role": "user", "content": "Fixed synthetic SDK and audit example."},
]


def grant(**options):
    return Grant(
        **{
            "org": ORG,
            "department": "onderzoek",
            "cost_center": "onderzoek-1",
            "application": "voorbeeld",
            "subject": "issuer-owned-service",
            "principal_type": "service",
            "purposes": {"demo": "chat"},
            "default_purpose": "demo",
            "classifications": ("intern", "vertrouwelijk"),
            "tiers": ("interactief",),
            "retention_s": 600,
            "legal_basis": "synthetic-demo",
            **options,
        }
    )


def api_key():
    return "ned_" + secrets.token_urlsafe(32)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def test_delegated_oauth_binds_principal_app_and_tenant():
    signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(signer.public_key(), as_dict=True)
    jwk["kid"] = "active"
    human = grant(principal_type="human")
    issuer = Issuer(
        ORG,
        "https://id.example.invalid/tenant/v2.0",
        "inference-api",
        (jwk,),
        {("client-id", "owned-id", "human"): human},
        subject_claim="oid",
        tenant_id="tenant",
    )
    identity = Identity(
        org=ORG, pseudonym_key=secrets.token_bytes(32), api_keys={}, issuers=(issuer,)
    )
    now = int(time.time())
    claims = {
        "iss": issuer.issuer,
        "aud": issuer.audience,
        "sub": "app-scoped-sub",
        "oid": "owned-id",
        "azp": "client-id",
        "tid": "tenant",
        "exp": now + 60,
        "iat": now,
        "nbf": now,
        "scp": "inference.access",
    }

    def token(**overrides):
        return "Bearer " + jwt.encode(
            {**claims, **overrides},
            signer,
            algorithm="RS256",
            headers={"kid": "active"},
        )

    assert identity.authenticate(token()) == (human, issuer.issuer)
    assert identity.principal(human, issuer.issuer).startswith("usr_")
    for change in (
        {"tid": "another"},
        {"azp": "another"},
        {"oid": "another"},
        {"scp": ""},
        {"exp": now - 1},
        {"aud": "another"},
        {"iss": issuer.issuer + "/other"},
    ):
        assert identity.authenticate(token(**change)) is None


def test_identity_rejects_malformed_roles_and_approval_references():
    with pytest.raises(ValueError, match="invalid_grant"):
        grant(roles="not_inference")
    with pytest.raises(ValueError, match="invalid_disclosure"):
        Disclosure(
            "rec_" + "0" * 36,
            "quality_review",
            "approval-policy",
            "one-reference",
            1,
            2,
        )
    identity = Identity(org=ORG, pseudonym_key=secrets.token_bytes(32), api_keys={})
    first = grant(principal_type="agent", agent_id="first")
    second = grant(principal_type="agent", agent_id="second")
    assert identity.principal(first, "key") != identity.principal(second, "key")


def test_sdk_full_content_and_proof_survive_managed_pruning(tmp_path):
    service, other, auditor = (api_key() for _ in range(3))
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={
            digest(service): grant(),
            digest(other): grant(subject="another-service"),
        },
    )
    with deployment(tmp_path, sink_factory=MandatorySink) as d:
        audit = d.audits[ORG]
        gateway = Gateway(identity, d.runtime[ORG], d.state, audit, parallel=4)
        assert (
            chat(d, ORG, "intern").status == 403
        )  # native route cannot bypass the mandatory context
        with (
            serve(gateway) as base,
            openai.OpenAI(
                base_url=base + "/v1", api_key=service, max_retries=0
            ) as client,
        ):
            assert any(item.id == "nedcompute-auto" for item in client.models.list())
            request = {
                "model": "nedcompute-auto",
                "messages": MESSAGES,
                "max_completion_tokens": 64,
                "metadata": {"source": "synthetic"},
            }
            raw = client.chat.completions.with_raw_response.create(
                **request,
                extra_headers={"Idempotency-Key": "example-request"},
            )
            receipt_id = raw.headers["x-nedcompute-receipt"]
            assert raw.parse().usage is None
            before = len(d.state.registry.ledger.entries())
            duplicate = client.chat.completions.create(
                **request, extra_headers={"Idempotency-Key": "example-request"}
            )
            assert raw.parse().id == duplicate.id
            assert len(d.state.registry.ledger.entries()) == before
            with pytest.raises(openai.ConflictError):
                client.chat.completions.create(
                    **{**request, "max_completion_tokens": 65},
                    extra_headers={"Idempotency-Key": "example-request"},
                )

            with client.chat.completions.create(
                **request, stream=True, stream_options={"include_usage": True}
            ) as chunks:
                received = list(chunks)
            assert received[0].choices[0].delta.role == "assistant"
            assert (
                received[1].choices[0].delta.content
                == raw.parse().choices[0].message.content
            )
            assert received[-1].choices[0].finish_reason == "stop"

            second = client.with_options(api_key=other)
            with pytest.raises(openai.NotFoundError):
                second.get(f"/network/receipts/{receipt_id}", cast_to=dict)
            with pytest.raises(openai.NotFoundError):
                client.post(
                    f"/network/receipts/{receipt_id}/content", body={}, cast_to=dict
                )
            now = int(time.time())
            identity.api_keys[digest(auditor)] = grant(
                subject="independent-auditor",
                roles=("content_auditor",),
                disclosures=(
                    Disclosure(
                        receipt_id,
                        "quality_review",
                        "approval-policy",
                        ("approval-a",),
                        now - 2,
                        now + 120,
                    ),
                ),
            )
            viewer = client.with_options(api_key=auditor)
            content = viewer.post(
                f"/network/receipts/{receipt_id}/content", body={}, cast_to=dict
            )
            assert content["request"]["original_request"] == request
            assert content["request"]["effective_messages"][0]["role"] == "system"
            assert content["request"]["context"]["principal_id"].startswith("svc_")
            assert content["request"]["context"]["principal_type"] == "service"
            assert content["result"]["response"]["choices"][0]["message"]["content"]
            assert service not in str(content)
            validators = list(d.network.nodes)[-2:]
            for validator in validators:
                d.network.stop(validator)
            assert audit.pipeline.tick(close=True)["error"] == "quorum_unavailable"
            assert audit.pipeline.pending()
            for validator in validators:
                d.network.start(validator)
            assert audit.pipeline.drain()["error"] is None
            detail = client.get(f"/network/receipts/{receipt_id}", cast_to=dict)
            payload = verify_receipt(
                detail["receipt"].encode(),
                d.runtime[ORG].signer.public_key,
                d.state.network,
            )
            assert payload["commitment"] == content["commitment"]
            assert (
                payload["commitment"]
                == detail["audit"][0]["record"]["content"]["manifest_sha256"]
            )
            assert detail["audit"][0]["status"]["proof_verified"]
            assert (
                detail["audit"][0]["status"]["inclusion"]
                == "recomputed_source_commitment_matches"
            )
            assert payload["usage"]["provenance"] == "mock_token_estimate"
            assert payload["inference_latency_ms"] >= 0
            assert payload["latency_source"] == "receiver_clock"
            assert all(
                not attempt.backend_request.messages
                and (attempt.result is None or attempt.result.content is None)
                for runtime in d.runtime.values()
                for site in runtime.local.values()
                for attempt in site.attempts.values()
            )
            assert payload["credits_consumed"] is None
            blocks = history(d)
            assert "Fixed synthetic SDK" not in str(blocks)
            assert payload["principal_id"] not in str(blocks)
            assert receipt_id not in str(blocks)
            d.clock.advance(601)
            audit.pipeline.retain()
            assert gateway.sink.prune(ORG) >= 2
            assert not audit.vault.items(payload["blob_reference"])
            with pytest.raises(openai.NotFoundError):
                client.get(f"/network/receipts/{receipt_id}", cast_to=dict)
            assert history(d) == blocks
            report = export(d.world, d.network)
            assert (
                verify_report(d.world, report, audit.pipeline.ledger.chain)[
                    "proofs_verified"
                ]
                >= 1
            )


def test_no_policy_or_storage_bypass_and_parallel_requests(tmp_path, monkeypatch):
    service = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={digest(service): grant()},
    )
    with deployment(tmp_path, sink_factory=MandatorySink) as d:
        gateway = Gateway(identity, d.runtime[ORG], d.state, d.audits[ORG], parallel=4)
        with (
            serve(gateway) as base,
            openai.OpenAI(
                base_url=base + "/v1", api_key=service, max_retries=0
            ) as client,
        ):

            def create(**kwargs):
                return client.chat.completions.create(
                    model="nedcompute-auto", messages=MESSAGES, **kwargs
                )

            with pytest.raises(openai.AuthenticationError):
                client.with_options(api_key=api_key()).models.list()
            for metadata in (
                {"nedcompute.classification": "public"},
                {"nedcompute.priority": "critical"},
            ):
                with pytest.raises(openai.PermissionDeniedError):
                    create(metadata=metadata)
            for field in ("disable_logging", "organisation_id", "tools"):
                with pytest.raises(openai.BadRequestError):
                    create(extra_body={field: []})
            with pytest.raises(openai.BadRequestError):
                create(extra_body={"messages": [{"role": "user", "content": service}]})
            audit = d.audits[ORG]
            before = len(d.state.registry.ledger.entries())
            real = audit.vault.put
            with monkeypatch.context() as patch:

                def failing(kind, data, **kwargs):
                    if kwargs["aad"]["part"] == "request":
                        raise OSError("injected vault input failure")
                    return real(kind, data, **kwargs)

                patch.setattr(audit.vault, "put", failing)
                with pytest.raises(openai.InternalServerError):
                    create()
                assert len(d.state.registry.ledger.entries()) == before
            with monkeypatch.context() as patch:

                def failing_output(kind, data, **kwargs):
                    if kwargs["aad"]["part"] == "result":
                        raise AuditError("injected output failure")
                    return real(kind, data, **kwargs)

                patch.setattr(audit.vault, "put", failing_output)
                with pytest.raises(openai.InternalServerError):
                    create(stream=True)
                assert len(d.state.registry.ledger.entries()) == before
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(
                    pool.map(
                        lambda i: create(metadata={"request": str(i)}).id, range(4)
                    )
                )
            assert len(set(results)) == 4


def test_federated_execution_and_local_only_classification(tmp_path, monkeypatch):
    service, peer_service = api_key(), api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={
            digest(service): grant(classifications=("intern", "bijzonder")),
        },
    )
    with deployment(tmp_path, sink_factory=MandatorySink) as d:
        runtime = d.runtime[ORG]
        snapshots = runtime.snapshots
        monkeypatch.setattr(
            runtime,
            "snapshots",
            lambda: {
                site: value
                for site, value in snapshots().items()
                if site not in runtime.local
            },
        )
        gateway = Gateway(identity, runtime, d.state, d.audits[ORG])
        with (
            serve(gateway) as base,
            openai.OpenAI(
                base_url=base + "/v1", api_key=service, max_retries=0
            ) as client,
        ):
            raw = client.chat.completions.with_raw_response.create(
                model="nedcompute-auto", messages=MESSAGES
            )
            receipt_id = raw.headers["x-nedcompute-receipt"]
            detail = client.get(f"/network/receipts/{receipt_id}", cast_to=dict)
            payload = verify_receipt(
                detail["receipt"].encode(), runtime.signer.public_key, d.state.network
            )
            assert payload["routing"]["outcome"] == "federatie"
            assert payload["compute_provider"] not in runtime.local
            before = len(d.state.registry.ledger.entries())
            with pytest.raises((openai.RateLimitError, openai.PermissionDeniedError)):
                client.chat.completions.create(
                    model="nedcompute-auto",
                    messages=MESSAGES,
                    metadata={"nedcompute.classification": "restricted"},
                )
            assert len(d.state.registry.ledger.entries()) == before

        from confidential_audit_support import OTHER

        peer_identity = Identity(
            org=OTHER,
            pseudonym_key=secrets.token_bytes(32),
            api_keys={
                digest(peer_service): grant(org=OTHER),
            },
        )
        peer = Gateway(peer_identity, d.runtime[OTHER], d.state, d.audits[OTHER])
        with (
            serve(peer) as base,
            openai.OpenAI(
                base_url=base + "/v1", api_key=peer_service, max_retries=0
            ) as client,
            pytest.raises(openai.NotFoundError),
        ):
            client.get(f"/network/receipts/{receipt_id}", cast_to=dict)


@pytest.mark.parametrize("output_staged", [False, True])
def test_process_death_preserves_encrypted_staging(tmp_path, output_staged):
    import json
    import subprocess
    import sys

    from inferentienet.openai_audit.protocol import pack

    service = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={digest(service): grant()},
    )
    with deployment(tmp_path, sink_factory=MandatorySink) as d:
        gateway = Gateway(identity, d.runtime[ORG], d.state, d.audits[ORG])
        source = pack({"model": "nedcompute-auto", "messages": MESSAGES}).decode()
        death = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import json, os, sys, time
from pathlib import Path
from inferentienet.confidential_audit.vault import EvidenceVault
from inferentienet.confidential_audit.outbox import Intake
from inferentienet.openai_audit.audit import CURRENT, MandatorySink
from inferentienet.openai_audit.identity import Grant, Identity
from inferentienet.openai_audit.protocol import prepare
from inferentienet.secure_runtime.cluster import ClusterState
org, path, source, output_staged = sys.argv[1:]
state = ClusterState(Path(path) / "runtime")
vault = EvidenceVault(Path(path) / "audit" / org / "vault")
sink = MandatorySink(state.registry, [Intake(org, vault, unavailable=lambda: None)])
grant = Grant(org, "dept", "cost", "app", "subject", "service", {"demo": "chat"},
              "demo", ("intern",), ("interactief",), 600, "synthetic-demo")
identity = Identity(org=org, pseudonym_key=os.urandom(32), api_keys={})
work = prepare(json.loads(source), source.encode(), grant, identity.principal(grant, "key"), identity, "synthetic-policy")
attempt = work.request_id
CURRENT.set((work, None))
parsed = ("intern", "interactief", "chat", work.body["messages"], 8, 256, time.time() + 30, attempt, attempt)
staged = sink.stage_request(org, parsed)
state.registry.start_outgoing(org, attempt, attempt, state.registry.current(org),
                              workload=parsed[:3], audit=staged)
print(attempt, flush=True)
if output_staged == "True":
    # Exit after encrypted output is durable but before stage_result writes its SQLite reference.
    put = vault.put
    def crash_after_output(*args, **kwargs):
        put(*args, **kwargs)
        os._exit(73)
    vault.put = crash_after_output
    sink.stage_result(
        {"origin": org, "executor": org, "attempt": attempt, "site": "gem-dc1", "model": "nl-middel-32b"},
        {"id": "chatcmpl-" + attempt, "object": "chat.completion", "created": int(time.time()),
         "model": "nl-middel-32b", "choices": [{"index": 0, "finish_reason": "stop",
                                                "message": {"role": "assistant", "content": "Observed mock result."}}],
         "usage": {"usage_source": "unavailable"}},
    )
os._exit(73)
""",
                ORG,
                str(tmp_path),
                source,
                str(output_staged),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert death.returncode == 73, death.stderr
        attempt = death.stdout.strip()
        assert gateway.sink.lookup(ORG, attempt)["state"] == "pending"
        assert gateway.sink.recover(ORG) == 1
        assert gateway.sink.recover(ORG) == 0
        row = gateway.sink.lookup(ORG, attempt)
        assert row["state"] == "unknown"
        assert gateway.sink.open(row, "request")[0]["original_request"] == json.loads(
            source
        )
        wire = gateway.sink.finalize(row, d.runtime[ORG])
        signed = verify_receipt(
            wire.encode(), d.runtime[ORG].signer.public_key, d.state.network
        )
        assert (
            signed["status"] == "unknown"
            and signed["provider_attestation"] == "unavailable"
        )
        assert (signed["selected_model"] is not None) == output_staged
        if output_staged:
            output, _ = gateway.sink.open(row, "result")
            assert (
                output["response"]["choices"][0]["message"]["content"]
                == "Observed mock result."
            )
        assert d.state.registry.ledger.entries() == []
        assert gateway.audit.pipeline.drain()["error"] is None
        event = gateway.audit.service.detail(attempt)[0]
        assert event["status"]["proof_verified"]
        assert signed["commitment"] == event["record"]["content"]["manifest_sha256"]
