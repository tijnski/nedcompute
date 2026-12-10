import test from "node:test";
import assert from "node:assert/strict";
import { nedcomputeBody, nedcomputeBlockedPath, nedcomputeBudgetFromCookie, nedcomputeSpeedFromCookie, nedcomputeClassificationFromCookie, nedcomputeClassificationForModel } from "./adapter.ts";

const valid = () => ({
	model: "nedcompute-veiling-automatisch",
	messages: [{ role: "user", content: "Hallo" }],
	stream: true,
	subject: "a".repeat(64),
	conversation: "0123456789abcdef01234567",
});

test("emits only audited gateway keys with per-session attribution", () => {
	const body = nedcomputeBody(valid());
	assert.deepEqual(Object.keys(body), ["model", "messages", "stream", "max_tokens", "metadata"]);
	assert.deepEqual(body.metadata, {
		userID: "nedchat_" + "a".repeat(64),
		"nedcompute.session": "0123456789abcdef01234567",
		"nedcompute.classification": "openbaar",
	});
	assert.equal(body.max_tokens, 128);
	assert.deepEqual(body.messages, [{ role: "user", content: "Hallo" }]);
});

test("refuses missing attribution, tool/media messages and contract limits", () => {
	for (const values of [
		{ subject: undefined },
		{ conversation: undefined },
		{ messages: [{ role: "tool", content: "secret" }] },
		{ messages: [{ role: "user", content: [{ type: "image_url" }] }] },
		{ messages: Array.from({ length: 17 }, () => ({ role: "user", content: "a" })) },
		{ messages: [{ role: "user", content: "é".repeat(8001) }] },
		{ messages: [{ role: "user", content: "\u0001".repeat(5000) }] },
	]) assert.throws(() => nedcomputeBody({ ...valid(), ...values }));
});

test("disabled features stay inaccessible while chat/history routes work", () => {
	for (const path of ["/api/mcp/servers", "/api/fetch-url", "/r/abc", "/conversation/id/share", "/slack/install", "/admin/export", "/api/v2/debug/config"]) {
		assert.equal(nedcomputeBlockedPath(path), true, path);
	}
	for (const path of ["/", "/conversation", "/conversation/id", "/conversation/id/stream", "/api/v2/models", "/api/v2/conversations"]) {
		assert.equal(nedcomputeBlockedPath(path), false, path);
	}
});

test("compute slider changes only the bounded output reservation", () => {
	for (const budget of [64, 128, 256]) {
		const body = nedcomputeBody({ ...valid(), budget });
		assert.equal(body.max_tokens, budget);
		assert.equal(body.model, valid().model);
		assert.equal(nedcomputeBudgetFromCookie("other=1; nedcompute_budget=" + budget), budget);
	}
	for (const budget of [undefined, 0, 999, "256", null]) {
		assert.equal(nedcomputeBody({ ...valid(), budget }).max_tokens, 128);
	}
	for (const cookie of [null, "", "nedcompute_budget=999", "nedcompute_budget=64; nedcompute_budget=256"]) {
		assert.equal(nedcomputeBudgetFromCookie(cookie), 128);
	}
});

test("speed and compute are independent; only the automatic auction model takes a speed preference", () => {
	const model = "nedcompute-veiling-automatisch";
	const named = ["nedcompute-veiling-batch", "nedcompute-veiling-laag", "nedcompute-veiling-normaal", "nedcompute-veiling-spoed"];
	for (const speed of ["batch", "laag", "normaal", "spoed"]) {
		assert.equal(nedcomputeSpeedFromCookie("other=1; nedcompute_speed=" + speed), speed);
		for (const budget of [64, 128, 256]) {
			const body = nedcomputeBody({ ...valid(), model, speed, budget });
			assert.equal(body.model, model);
			assert.equal(body.max_tokens, budget);
			assert.equal(body.metadata["nedcompute.auction_speed"], speed);
			// A model that is named after a priority keeps it, whatever the slider was left on.
			for (const fixed of named) {
				const kept = nedcomputeBody({ ...valid(), model: fixed, speed, budget });
				assert.equal(kept.model, fixed);
				assert.equal(kept.max_tokens, budget);
				assert.equal(kept.metadata["nedcompute.auction_speed"], undefined);
			}
		}
	}
	// Without a preference the automatic model lets the auction choose the class.
	assert.equal(nedcomputeBody({ ...valid(), model }).metadata["nedcompute.auction_speed"], undefined);
	assert.equal(nedcomputeBody({ ...valid(), model, speed: "auto" }).metadata["nedcompute.auction_speed"], undefined);
	assert.equal(nedcomputeBody({ ...valid(), model, speed: "arbitrary" }).metadata["nedcompute.auction_speed"], undefined);
	for (const cookie of [null, "", "nedcompute_speed=auto", "nedcompute_speed=arbitrary", "nedcompute_speed=batch; nedcompute_speed=spoed"]) {
		assert.equal(nedcomputeSpeedFromCookie(cookie), undefined);
	}
});

test("classification is declared explicitly and incompatible public chat classes are refused", () => {
	const publicModel = "nedcompute-veiling-automatisch";
	for (const classification of ["openbaar", "intern", "vertrouwelijk", "bijzonder"]) {
		assert.equal(nedcomputeClassificationFromCookie("nedcompute_classification=" + classification), classification);
	}
	assert.equal(nedcomputeClassificationFromCookie(null), undefined);
	for (const cookie of ["nedcompute_classification=wrong", "nedcompute_classification=openbaar; nedcompute_classification=intern"]) {
		assert.throws(() => nedcomputeClassificationFromCookie(cookie));
	}
	assert.equal(nedcomputeBody({ ...valid(), model: publicModel }).metadata["nedcompute.classification"], "openbaar");
	// Every class of the demo goes through the auction, with the class in the request.
	for (const classification of ["openbaar", "intern", "vertrouwelijk", "bijzonder"]) {
		assert.equal(nedcomputeBody({ ...valid(), model: publicModel, classification }).metadata["nedcompute.classification"], classification);
	}
	for (const classification of ["wrong", null]) {
		assert.throws(() => nedcomputeBody({ ...valid(), model: publicModel, classification }));
	}
	// A model that is not one of the auction's is not part of this chat.
	for (const classification of ["openbaar", "intern"]) {
		assert.throws(() => nedcomputeClassificationForModel("nedcompute-auto", classification));
	}
});
