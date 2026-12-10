/** NEDcompute's intentionally small, audited demo request contract. */
type PlainMessage = { role: "system" | "developer" | "user" | "assistant"; content: string };

// A bounded output/work reservation, not a claim about a model's internal reasoning effort.
export const NEDCOMPUTE_BUDGETS = [64, 128, 256] as const;
export function nedcomputeBudgetFromCookie(cookie: string | null): number {
	const entries = (cookie ?? "").split(";").map((part) => part.trim()).filter((part) => part.startsWith("nedcompute_budget="));
	if (entries.length !== 1) return 128;
	const value = entries[0].slice("nedcompute_budget=".length);
	return value === "64" ? 64 : value === "256" ? 256 : 128;
}

// Auction speed is a scheduling preference, independent of the output reservation.
// Only the automatic model takes it. A model named after a priority keeps that priority,
// and without a preference the automatic model lets the auction choose the class itself.
const SPEEDS = ["batch", "laag", "normaal", "spoed"] as const;
type Speed = (typeof SPEEDS)[number];
const AUTOMATIC_MODEL = "nedcompute-veiling-automatisch";
const AUCTION_MODELS: ReadonlySet<string> = new Set([
	AUTOMATIC_MODEL,
	"nedcompute-veiling-batch",
	"nedcompute-veiling-laag",
	"nedcompute-veiling-normaal",
	"nedcompute-veiling-spoed",
]);
function validSpeed(value: unknown): value is Speed {
	return typeof value === "string" && SPEEDS.some(speed => speed === value);
}
export function nedcomputeSpeedFromCookie(cookie: string | null): Speed | undefined {
	const entries = (cookie ?? "").split(";").map(part => part.trim()).filter(part => part.startsWith("nedcompute_speed="));
	if (entries.length !== 1) return undefined;
	const value = entries[0].slice("nedcompute_speed=".length);
	return validSpeed(value) ? value : undefined;
}

// The four simplified classes in data/policy.yaml, not official BIO2 classifications.
const DATA_CLASSES = ["openbaar", "intern", "vertrouwelijk", "bijzonder"] as const;
type DataClass = (typeof DATA_CLASSES)[number];
function validClassification(value: unknown): value is DataClass {
	return typeof value === "string" && DATA_CLASSES.some(item => item === value);
}
export function nedcomputeClassificationFromCookie(cookie: string | null): DataClass | undefined {
	const entries = (cookie ?? "").split(";").map(part => part.trim()).filter(part => part.startsWith("nedcompute_classification="));
	if (entries.length === 0) return undefined;
	const value = entries.length === 1 ? entries[0].slice("nedcompute_classification=".length) : null;
	if (!validClassification(value)) throw new Error("Ongeldige dataclassificatie. Kies opnieuw.");
	return value;
}
export function nedcomputeClassificationForModel(model: string, requested?: unknown): DataClass {
	const permitted = AUCTION_MODELS.has(model) ? "openbaar" : "intern";
	const value = requested === undefined ? permitted : requested;
	if (!validClassification(value)) throw new Error("Ongeldige dataclassificatie. Kies opnieuw.");
	if (value === "vertrouwelijk" || value === "bijzonder") {
		throw new Error("Deze openbare chat verwerkt geen gevoelige gegevens. Gebruik de vaste synthetische opdracht op /demo.");
	}
	if (value !== permitted) {
		throw new Error(value === "intern"
			? "Deze chat loopt via de veiling en neemt alleen openbare tekst aan. Zet de dataclassificatie op Openbaar, of volg de link onder het tekstveld naar het interne mockmodel."
			: "Deze chat loopt via het interne mockmodel. Zet de dataclassificatie op Intern, of volg de link onder het tekstveld naar de veiling.");
	}
	return value;
}

export function nedcomputeBody(input: {
	model: string;
	messages: unknown[];
	stream: boolean;
	subject?: string;
	conversation?: string;
	budget?: unknown;
	speed?: unknown;
	classification?: unknown;
}) {
	if (!input.subject || !/^[A-Za-z0-9_-]{1,128}$/.test(input.subject)) {
		throw new Error("Chat session missing. Reload the page before sending a message.");
	}
	if (!input.conversation || !/^[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}$/.test(input.conversation)) {
		throw new Error("Chat conversation missing. Start a new conversation.");
	}
	if (input.messages.length < 1 || input.messages.length > 16) {
		throw new Error("This demo allows 16 messages per request. Start a new conversation.");
	}
	let bytes = 0;
	const messages: PlainMessage[] = input.messages.map((value) => {
		const message = value as Record<string, unknown> | null;
		if (
			!message || typeof message !== "object" ||
			!["system", "developer", "user", "assistant"].includes(String(message.role)) ||
			typeof message.content !== "string"
		) {
			throw new Error("This demo accepts text messages only.");
		}
		bytes += Buffer.byteLength(message.content, "utf8");
		return { role: message.role as PlainMessage["role"], content: message.content };
	});
	if (bytes > 16000) {
		throw new Error("This demo allows 16,000 UTF-8 bytes of conversation. Start a new conversation or shorten your message.");
	}
	const classification = nedcomputeClassificationForModel(input.model, input.classification);
	const speed = input.model === AUTOMATIC_MODEL && validSpeed(input.speed) ? input.speed : undefined;
	const body = {
		model: input.model,
		messages,
		stream: input.stream,
		max_tokens: input.budget === 64 || input.budget === 256 ? input.budget : 128,
		metadata: {
			userID: `nedchat_${input.subject}`,
			"nedcompute.session": input.conversation,
			"nedcompute.classification": classification,
			...(speed ? { "nedcompute.auction_speed": speed } : {}),
		},
	};
	if (Buffer.byteLength(JSON.stringify(body), "utf8") > 24 * 1024) {
		throw new Error("This demo request is too large. Shorten your message.");
	}
	return body;
}

/** Feature boundary for the public text-only hackathon deployment. */
export function nedcomputeBlockedPath(path: string): boolean {
	return [
		/^\/r(?:\/|$)/,
		/^\/conversation\/[^/]+\/(?:share|output|elicitation|btw|wake|queue)(?:\/|$)/,
		/^\/api\/(?:mcp|fetch-url|transcribe)(?:\/|$)/,
		/^\/api\/v2\/(?:spaces|trackio|debug|files|uploads)(?:\/|$)/,
		/^\/api\/v2\/conversations\/import-share(?:\/|$)/,
		/^\/(?:slack|admin|__debug)(?:\/|$)/,
	].some((rule) => rule.test(path));
}
