import test from "node:test";
import assert from "node:assert/strict";
import { nedcomputeBody, nedcomputeBlockedPath, nedcomputeBudgetFromCookie } from "./adapter.ts";

const valid = () => ({
	model: "nedcompute-auto",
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
