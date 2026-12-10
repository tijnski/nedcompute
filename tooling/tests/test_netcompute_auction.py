"""The block-driven market behind the API's priority models and the portal's auction page."""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from dataclasses import replace

import pytest
from confidential_audit_support import toolchain

from inferentienet.block_market.policy import SERVICES
from inferentienet.catalog import DATA_DIR
from inferentienet.httpjson import request_json
from inferentienet.netcompute.api import api_profile
from inferentienet.netcompute.auction import (
    CONTRACT,
    EXPLORER_FIELDS,
    EXPLORER_ROLES,
    MODELS,
    PREFIX,
    Refused,
    auction_profile,
)
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.providers.backends import DEMO_MESSAGES

sys.path.insert(0, str(DATA_DIR.parent / "submissions" / "fairshare" / "dashboard"))
import auction_view  # noqa: E402

QUESTION = [{"role": "user", "content": "Hoe verdeelt de veiling schaarse rekenkracht? (synthetische vraag)"}]


def test_every_priority_is_cleared_in_a_block_and_pays_by_its_multiplier(tmp_path):
    with auction_profile(tmp_path / "market", interval_ms=100) as auction:
        assert [row["id"] for row in auction.models()] == list(MODELS)
        before = auction.account()
        cost = {}
        for priority in MODELS.values():
            completion, job = auction.complete(QUESTION, priority)
            assert completion["choices"][0]["message"]["content"].startswith("[gesimuleerd]")
            assert job["state"] == "SETTLED" and job["requested"] == priority
            assert job["allocation_height"] >= 1 and job["cost"] >= 1 and job["refund"] >= 0
            # The settled class is the one asked for; Automatisch picks one of the four itself.
            assert job["tier"] == priority if priority != "automatic" else job["tier"] in SERVICES
            footer = auction.footer(job)
            assert footer.startswith("Veiling · ") and SERVICES[job["tier"]].label in footer
            assert f"blok {job['allocation_height']}" in footer and "binnen de limiet" in footer
            tx_id = job["settlement_tx_id"]
            assert re.fullmatch(r"[0-9a-f]{64}", tx_id)
            assert auction.transaction(tx_id) == {
                "id": tx_id,
                "height": job["receipt_height"],
                "kind": "settle",
            }
            receipt = auction.chat_footer(job, completion)
            assert f"/veiling/tx/{tx_id}" in receipt and "binnen de limiet" not in receipt
            # When the auction chose the class itself, the receipt says so.
            assert ("Automatisch koos " + SERVICES[job["tier"]].label in receipt) == (priority == "automatic")
            assert auction.transaction("0" * 64) is None
            # The portal's page of that settlement: the digest, the block and the kind, nothing
            # of the job; and no inline style, which the portal's content policy would refuse.
            view = auction_view.AuctionView(auction)
            shown = {"id": tx_id, "kind": "settle", "height": job["receipt_height"]}
            assert view.transaction(tx_id) == (200, shown)
            assert view.transaction("0" * 64) == (404, None) and view.transaction("../state") == (404, None)
            page = auction_view.transaction_page(view.transaction(tx_id)[1]).decode()
            assert tx_id in page and f"<dd>{job['receipt_height']}</dd>" in page and "style=" not in page
            missing = auction_view.transaction_page(None).decode()
            assert "niet beschikbaar" in missing and "herstart" in missing and "<dd>" not in missing
            assert "niet bereikbaar" in auction_view.transaction_page(None, unavailable=True).decode()
            cost[priority] = job["cost"]
        # A faster class pays more for the same work.
        assert cost["batch"] <= cost["laag"] <= cost["interactief"] <= cost["kritiek"]
        assert cost["batch"] < cost["kritiek"]
        after = auction.account()
        assert before["remaining_spendable"] - after["remaining_spendable"] == sum(cost.values())
        assert after["used"] - before["used"] == sum(cost.values())

        view = auction.snapshot()
        assert view["contract"] == CONTRACT and view["block"]["status"] == "ready"
        assert view["block"]["target_ms"] == 100 and view["block"]["height"] > 5
        assert (view["block"]["validators"], view["block"]["quorum"]) == (4, 3)
        assert view["block"]["vote_profile"] == view["block"]["transaction_profile"] == "ed25519+mldsa65"
        assert [(row["label"], row["objective_ms"], row["multiplier"]) for row in view["services"]] == [
            ("Batch", 28_800_000, 25),
            ("Laag", 900_000, 60),
            ("Normaal", 60_000, 100),
            ("Spoed", 5_000, 150),
        ]
        assert view["automatic"] is True and view["totals"]["settled"] == len(MODELS)
        assert view["totals"]["credits"] == sum(cost.values())
        assert view["employee"]["organisation"] == "ministerie"
        assert view["employee"]["period_ms"] == 7 * 86_400_000  # a weekly limit, next to the daily one
        assert view["employee"]["remaining"] == after["remaining_spendable"]
        assert len(view["providers"]) == 4 and {row["source"] for row in view["providers"]} == {
            "configured_mock"
        }
        assert [row["priority"] for row in view["jobs"]] == list(reversed(MODELS.values()))
        assert {row["kind"] for row in view["transactions"]} <= {
            "bid",
            "dispatch",
            "settle",
            "offer",
            "delegate",
        }
        # What the portal gets holds no request content, no account names and no tokens.
        public = json.dumps(view)
        assert QUESTION[0]["content"] not in public and "worker-" not in public
        assert not any(token in public for token in auction.service.profiles)

        # The same ledger in the shape of the portal's explorer: the certified blocks that hold
        # a transaction, with the block of every settlement that a receipt links to.
        ledger = auction.explorer()
        assert ledger["id"] == "auction" and ledger["chain"] == auction.seq.chain
        assert (ledger["quorum"], len(ledger["validators"])) == (3, 4) and ledger["height"] >= view["block"][
            "height"
        ]
        assert ledger["vote_signatures"] == ledger["transaction_signatures"] == "ed25519+mldsa65"
        heights = [block["height"] for block in ledger["blocks"]]
        assert heights == sorted(heights, reverse=True) and len(heights) == len(set(heights)) <= 48
        assert all(block["transactions"] and len(block["signers"]) >= 3 for block in ledger["blocks"])
        settled = {
            block["height"]
            for block in ledger["blocks"]
            for tx in block["transactions"]
            if tx["kind"] == "settle"
        }
        assert {job["terminal_height"] for job in auction.seq.state["jobs"].values()} <= settled
        shown = [tx for block in ledger["blocks"] for tx in block["transactions"]]
        assert {tx["kind"] for tx in shown} >= {"bid", "dispatch", "settle"}
        # A signer is shown as a role. No account name, no prompt digest, no signed receipt.
        assert {tx["actor"] for tx in shown} <= {*EXPLORER_ROLES.values(), "deelnemer"}
        assert all(set(tx["fields"]) <= {*EXPLORER_FIELDS, "tier"} for tx in shown)
        public = json.dumps(ledger)
        assert QUESTION[0]["content"] not in public and "worker-" not in public
        assert not any(
            name in public for name in auction.seq.state["actors"] if name not in ledger["validators"]
        )
        hidden = ("prompt", "submission", "account")
        assert not any(
            job[key] in public for job in auction.seq.state["jobs"].values() for key in hidden if job.get(key)
        )
        assert not any(token in public for token in auction.service.profiles)
        # The portal's explorer answer takes it as it is, and nothing when the market cannot give it.
        assert (
            auction_view.AuctionView(auction).chain() == auction.explorer()
            or ledger["height"] < auction.explorer()["height"]
        )
        assert auction_view.AuctionView(object()).chain() is None


def test_only_the_public_chat_profile_sends_its_own_text_and_a_priority_needs_its_grant(tmp_path):
    with auction_profile(tmp_path / "market", organisation="gemeenten", interval_ms=100) as auction:
        service = auction.service
        body = {"model": "auto", "messages": QUESTION, "max_tokens": 64}
        enrolled = next(p for p in service.profiles.values() if p.actor == "worker-gemeenten-public")
        with pytest.raises(MarketRejected, match="only_approved_synthetic_body"):
            service.submit(enrolled, body, {"X-Priority": "interactief"})
        special = next(p for p in service.profiles.values() if p.actor == "worker-gemeenten-local")
        with pytest.raises(MarketRejected, match="only_approved_synthetic_body"):
            service.submit(replace(special, free_text=True), body, {"X-Priority": "interactief"})
        # Spoed is granted to enrolled actors only; this organisation's worker has no such grant.
        assert PREFIX + "spoed" not in [row["id"] for row in auction.models()]
        with pytest.raises(Refused) as refusal:
            auction.complete(QUESTION, "kritiek")
        assert refusal.value.code == "tier_forbidden"
        completion, job = auction.complete(QUESTION, "interactief")
        assert job["state"] == "SETTLED" and completion["choices"][0]["message"]["role"] == "assistant"


def test_a_public_demonstration_gives_its_one_employee_room_for_a_day_of_visitors(tmp_path):
    with auction_profile(tmp_path / "market", interval_ms=100, budget=20_000) as auction:
        account = auction.account()
        assert account["allocation"] == 20_000 and account["remaining_spendable"] == 20_000
        _, job = auction.complete(QUESTION, "laag")
        assert job["state"] == "SETTLED" and auction.snapshot()["employee"]["limit"] == 20_000


def test_the_api_offers_a_model_per_priority_next_to_the_audited_one(tmp_path):
    zk = toolchain()
    with (
        auction_profile(tmp_path / "market", interval_ms=100) as auction,
        api_profile(tmp_path / "api", zk.binary, zk.artifacts, auction=auction) as (_, api, key),
    ):
        auth = {"Authorization": "Bearer " + key}
        assert request_json(api + "/v1/models")[0] == 401
        status, models, _ = request_json(api + "/v1/models", headers=auth)
        listed = {row["id"]: row for row in models["data"]}
        assert status == 200 and "nedcompute-auto" in listed and set(MODELS) <= set(listed)
        # A chat client defaults to the first model: Automatisch, which shows the auction.
        assert models["data"][0]["id"] == PREFIX + "automatisch"
        spoed = listed[PREFIX + "spoed"]["nedcompute"]["auction"]
        assert (spoed["label"], spoed["objective_ms"], spoed["multiplier"]) == ("Spoed", 5_000, 150)

        # A priority model is a bid: answered after its block, with what the auction decided.
        body = {"model": PREFIX + "spoed", "messages": QUESTION, "max_tokens": 64}
        status, completion, headers = request_json(api + "/v1/chat/completions", body, auth, timeout=60)
        assert status == 200 and completion["object"] == "chat.completion"
        assert completion["model"] == PREFIX + "spoed"
        assert completion["simulated"] is True  # no demonstration engine: the mock sentence
        text = completion["choices"][0]["message"]["content"]
        assert text.startswith("[gesimuleerd]") and "\n\nVeiling · prioriteit Spoed (1,5×)" in text
        assert headers["x-nedcompute-provenance"] == "secure_mock"
        assert int(headers["x-nedcompute-auction-block"]) >= 1

        # A chat client asks for a stream and gets the same answer as server-sent events.
        chat = {
            "userID": "nedchat_test",
            "nedcompute.auction_speed": "normaal",
            "nedcompute.classification": "openbaar",
        }
        # The speed preference belongs to the automatic model. A model named after a priority
        # keeps it: its own speed is accepted, another one is refused, not guessed at.
        named = {**body, "model": PREFIX + "batch", "metadata": chat}
        status, refused, _ = request_json(api + "/v1/chat/completions", named, auth, timeout=60)
        assert status == 400 and refused["error"]["code"] == "auction_speed_conflicts_with_model"
        own = {**named, "metadata": {**chat, "nedcompute.auction_speed": "batch"}}
        status, kept, _ = request_json(api + "/v1/chat/completions", own, auth, timeout=60)
        assert status == 200 and "Batch (0,25×)" in kept["choices"][0]["message"]["content"]
        # Without a preference the automatic model lets the auction choose, and the receipt says so.
        free = {**body, "model": PREFIX + "automatisch", "metadata": {"userID": "nedchat_test"}}
        status, chosen, _ = request_json(api + "/v1/chat/completions", free, auth, timeout=60)
        assert status == 200 and "Automatisch koos " in chosen["choices"][0]["message"]["content"]
        stream = json.dumps(
            {**body, "model": PREFIX + "automatisch", "stream": True, "metadata": chat}
        ).encode()
        request = urllib.request.Request(
            api + "/v1/chat/completions", stream, {**auth, "Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            assert response.headers["Content-Type"] == "text/event-stream"
            events = [line[6:] for line in response.read().decode().splitlines() if line.startswith("data: ")]
        assert events[-1] == "[DONE]"
        chunks = [json.loads(event) for event in events[:-1]]
        assert {chunk["object"] for chunk in chunks} == {"chat.completion.chunk"}
        said = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in chunks)
        match = re.search(r"/veiling/tx/([0-9a-f]{64})", said)
        assert match and auction.transaction(match.group(1))
        assert "**NEDcompute · Afgerond**" in said and "Gesimuleerd" in said
        assert "Normaal (1×)" in said and "Openbaar" in said
        assert auction.snapshot()["jobs"][0]["priority"] == "interactief"
        assert "binnen de limiet" not in said and chunks[-1]["choices"][0]["finish_reason"]

        # The front keeps the gateway's own checks, and refuses what the market cannot take.
        wrong = {"Authorization": "Bearer ned_" + "x" * 43}
        assert request_json(api + "/v1/chat/completions", body, wrong)[0] == 401
        status, error, _ = request_json(api + "/v1/chat/completions", {**body, "tools": []}, auth)
        assert status == 400 and error["error"]["code"] == "unsupported_parameter"
        status, error, _ = request_json(api + "/v1/chat/completions", {**body, "messages": []}, auth)
        assert status == 400 and error["error"]["code"] == "invalid_messages"

        for invalid in ["arbitrary", {}, None]:
            status, error, _ = request_json(
                api + "/v1/chat/completions",
                {
                    **body,
                    "metadata": {"nedcompute.auction_speed": invalid},
                },
                auth,
            )
            assert status == 400 and error["error"]["code"] == "invalid_auction_speed"

        # Every class of the policy goes through the auction. The declared class is in the
        # bid on the ledger and in the receipt under the answer; an unknown one is refused.
        labels = {"intern": "Intern", "vertrouwelijk": "Vertrouwelijk", "bijzonder": "Bijzonder"}
        names = {"internal": "intern", "confidential": "vertrouwelijk", "restricted": "bijzonder"}
        for classification in [*labels, *names]:
            chat = {"userID": "nedchat_test", "nedcompute.classification": classification}
            status, answer, _ = request_json(api + "/v1/chat/completions", {**body, "metadata": chat}, auth)
            declared = names.get(classification, classification)
            assert status == 200 and f" · {labels[declared]} · " in answer["choices"][0]["message"]["content"]
            assert auction.snapshot()["jobs"][0]["class"] == declared
        bids = [
            tx["fields"]["class"]
            for block in auction.explorer()["blocks"]
            for tx in block["transactions"]
            if tx["kind"] == "bid"
        ]
        assert set(bids) >= {"openbaar", *labels}
        unknown = {"nedcompute.classification": "geheim"}
        status, error, _ = request_json(api + "/v1/chat/completions", {**body, "metadata": unknown}, auth)
        assert status == 400 and error["error"]["code"] == "invalid_classification"
        for classification in ["unknown", None, {}]:
            status, error, _ = request_json(
                api + "/v1/chat/completions",
                {
                    **body,
                    "metadata": {"nedcompute.classification": classification},
                },
                auth,
            )
            assert status == 400 and error["error"]["code"] == "invalid_classification"
        # Ten answered requests so far, six of them in the other classes; no refusal reached the market.
        assert auction.snapshot()["totals"]["settled"] == 10

        # The audited model is still the gateway's: registered for proof, not a bid.
        audited = {
            "model": "nedcompute-auto",
            "messages": DEMO_MESSAGES,
            "max_tokens": 64,
            "metadata": {"nedcompute.classification": "intern"},
        }
        status, completion, headers = request_json(api + "/v1/chat/completions", audited, auth, timeout=60)
        assert status == 200 and "Veiling" not in completion["choices"][0]["message"]["content"]
        assert headers["x-nedcompute-receipt"].startswith("rec_")
        for classification in ["openbaar", "vertrouwelijk", "bijzonder"]:
            status, error, _ = request_json(
                api + "/v1/chat/completions",
                {
                    **audited,
                    "metadata": {"nedcompute.classification": classification},
                },
                auth,
            )
            assert status == 403 and error["error"]["code"] == "workload_policy_denied"
        assert auction.snapshot()["totals"]["settled"] == 10
