// Read-only auction page (/veiling). Every backend value reaches the page through textContent;
// nothing is parsed as markup. The page only reads: one GET per second while the tab is visible.

const ENDPOINT = "/api/auction/v1/state";
const CONTRACT = "netcompute-auction/v1";
const UNKNOWN = "onbekend";
const UNREACHABLE = "De veiling is nu niet bereikbaar.";
const CLEARED = "Geen actuele gegevens.";
const EVERY_MS = 1000, TIMEOUT_MS = 5000;

// ── Dutch labels. A value outside these tables is shown as the text it is, or as unknown. ──
const SIGNATURES = {"ed25519": "Ed25519 (klassiek)", "ed25519+mldsa65": "Ed25519 + ML-DSA-65 (hybride)"};
const BLOCK_STATUS = {ready: ["Actueel", "good"], stale: ["Verouderd", "warn"], starting: ["Start op", "info"]};
const NO_BLOCK_STATUS = ["Niet beschikbaar", "bad"];
const DATA_CLASSES = {openbaar: "Openbaar", intern: "Intern", vertrouwelijk: "Vertrouwelijk", bijzonder: "Bijzonder"};
const PRIORITIES = {batch: "Batch", laag: "Laag", interactief: "Normaal", kritiek: "Spoed", automatic: "Automatisch"};
const SERVICE_ORDER = ["batch", "laag", "interactief", "kritiek"];
const JOB_STATES = {
  SUBMITTED: ["Ingediend", "info"], PENDING: ["In de wachtrij", "info"], RESERVED: ["Gereserveerd", "info"],
  DISPATCHED: ["In uitvoering", "info"], SETTLED: ["Verrekend", "good"], EXPIRED: ["Verlopen", "warn"],
  CANCELLED: ["Geannuleerd"], REJECTED: ["Geweigerd", "bad"], REFUNDED: ["Terugbetaald"], DISPUTED: ["Betwist", "warn"],
  UNKNOWN: ["Onbekend"],
};
const TX_KINDS = {bid: "Bod", allocate: "Toewijzing", dispatch: "Vrijgave voor uitvoering", settle: "Verrekening",
  offer: "Capaciteitsaanbod", delegate: "Delegatie"};
const PROVIDER_STATUS = {available: ["Beschikbaar", "good"], unavailable: ["Niet beschikbaar", "bad"]};
const SOURCES = {configured_mock: "geconfigureerde mock"};
const USAGE = {worker_metered_v1: ["Gemeten en ondertekend", "good"], mock_token_estimate: ["Schatting"]};
const ENGINE_STATUS = {online: ["Bereikbaar", "good"], paused: ["Gepauzeerd na een fout", "warn"], offline: ["Niet bereikbaar", "bad"],
  unknown: ["Nog niet gebruikt", "info"]};
const UNITS = [[86400000, "dag", "dagen"], [3600000, "uur", "uur"], [60000, "minuut", "minuten"], [1000, "seconde", "seconden"]];

// ── Helpers ─────────────────────────────────────────────────────────────────
const $ = id => document.getElementById(id);
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}
function add(parent, ...children) {
  parent.append(...children.filter(child => child !== null && child !== undefined && child !== false));
  return parent;
}
const plain = value => value !== null && typeof value === "object" && !Array.isArray(value);
const count = value => Number.isSafeInteger(value) && value >= 0;
const text = value => typeof value === "string" && value !== "" ? value : null;
// Backend values are used as lookup keys, so only own entries of a label table count.
const pick = (map, key) => typeof key === "string" && Object.hasOwn(map, key) ? map[key] : undefined;
// A whole number or a text is shown unchanged; anything else is unknown, never zero.
const number = value => count(value) ? String(value) : UNKNOWN;
const words = value => text(value) ?? UNKNOWN;
const named = (map, value) => pick(map, value) ?? words(value);
const tag = (label, tone) => el("span", label, "tag" + (tone ? " " + tone : ""));
const two = value => String(value).padStart(2, "0");
const part = (state, name) => plain(state[name]) ? state[name] : {};

// 28800000 → "8 uur", 60000 → "1 minuut", 1500 → "1500 ms": the largest unit that fits exactly.
function duration(ms) {
  if (!count(ms)) return null;
  for (const [size, one, many] of UNITS) if (ms >= size && ms % size === 0) return `${ms / size} ${ms === size ? one : many}`;
  return `${ms} ms`;
}
const within = ms => count(ms) ? "binnen " + duration(ms) : UNKNOWN;
const millis = ms => count(ms) ? `${ms} ms` : UNKNOWN;
// 25 of 100 → "0,25 ×": at most two decimals, a decimal comma, no trailing zeros.
function factor(multiplier, denominator) {
  if (!count(multiplier) || !count(denominator) || denominator === 0) return UNKNOWN;
  const hundredths = Math.round(multiplier * 100 / denominator);
  if (!Number.isSafeInteger(hundredths)) return UNKNOWN;
  const rest = hundredths % 100;
  return `${Math.floor(hundredths / 100)}${rest ? "," + two(rest).replace(/0$/, "") : ""} ×`;
}
// The age of the last block at the moment of the snapshot, on the backend's own clock.
function ago(now, then) {
  if (!count(now) || !count(then) || then > now) return UNKNOWN;
  const ms = now - then;
  if (ms < 1000) return `${ms} ms geleden`;
  if (ms < 60000) return `${String(Math.floor(ms / 100) / 10).replace(".", ",")} s geleden`;
  return `${Math.floor(ms / 60000)} min geleden`;
}
// Local date and time; the machine-readable value stays UTC.
function moment(ms) {
  const date = new Date(count(ms) ? ms : NaN);
  if (Number.isNaN(date.getTime())) return UNKNOWN;
  const node = el("time", `${two(date.getDate())}-${two(date.getMonth() + 1)}-${date.getFullYear()} ${two(date.getHours())}:${two(date.getMinutes())}`);
  node.dateTime = date.toISOString();
  return node;
}
const shorten = value => { const id = text(value); return id === null ? UNKNOWN : id.length > 10 ? id.slice(0, 8) + "…" : id; };
function signing(block) {
  const label = value => text(value) ? pick(SIGNATURES, value) ?? value : UNKNOWN;
  const votes = text(block.vote_profile), transactions = text(block.transaction_profile);
  if (votes === transactions || transactions === null) return label(votes);
  return `Stemmen: ${label(votes)} · Transacties: ${label(transactions)}`;
}

function facts(pairs, cls = "facts-list") {
  const node = el("dl", null, cls);
  for (const [term, value] of pairs) {
    const detail = el("dd");
    if (value instanceof Node) detail.append(value); else detail.textContent = value;
    add(node, add(el("div"), el("dt", term), detail));
  }
  return node;
}
// A table inside its own focusable, labelled scroll region; the first cell of a row is its header.
function table(caption, headings, rows) {
  const wrap = el("div", null, "table-wrap");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", caption);
  wrap.tabIndex = 0;
  wrap.dataset.key = "region";
  const head = el("tr"), body = el("tbody");
  for (const heading of headings) add(head, el("th", heading)).lastChild.scope = "col";
  for (const cells of rows) {
    const row = el("tr");
    cells.forEach((cell, index) => {
      const node = el(index ? "td" : "th");
      if (!index) node.scope = "row";
      if (cell instanceof Node) node.append(cell); else if (Array.isArray(cell)) { node.textContent = cell[0]; node.colSpan = cell[1]; } else node.textContent = cell;
      row.append(node);
    });
    body.append(row);
  }
  add(wrap, add(el("table"), el("caption", caption), add(el("thead"), head), body));
  return wrap;
}
// Replace a part of the page only when its data changed; keep the keyboard and the scroll position.
const signatures = new WeakMap();
function rebuild(host, data, build) {
  const signature = JSON.stringify(data);
  if (signatures.get(host) === signature) return;
  signatures.set(host, signature);
  const active = document.activeElement, key = host.contains(active) ? active.dataset.key : null;
  const scrolled = host.querySelector(".table-wrap")?.scrollLeft ?? 0;
  host.replaceChildren(...[build()].flat().filter(Boolean));
  const region = host.querySelector(".table-wrap");
  if (region && scrolled) region.scrollLeft = scrolled;
  if (key) [...host.querySelectorAll("[data-key]")].find(node => node.dataset.key === key)?.focus({preventScroll: true});
}
// A list that is null is unknown; an empty list is a fact of its own.
function rows(host, value, empty, build) {
  const items = Array.isArray(value) ? value.filter(plain) : null;
  rebuild(host, items, () => items === null ? el("p", UNKNOWN, "empty") : items.length ? build(items) : el("p", empty, "empty"));
}

// ── Sections ────────────────────────────────────────────────────────────────
function render(state) {
  const block = part(state, "block"), status = pick(BLOCK_STATUS, block.status) ?? NO_BLOCK_STATUS;
  const age = ago(state.as_of_ms, block.as_of_ms);
  const quorum = count(block.quorum) || count(block.validators) ? `${number(block.quorum)} van ${number(block.validators)}` : UNKNOWN;
  rebuild($("auction-block"), [block, age], () => [
    add(el("p", null, "auction-height"), el("span", "Blokhoogte", "auction-height-label"), el("strong", number(block.height))),
    facts([["Status", tag(...status)], ["Laatste blok", age], ["Doelinterval", millis(block.target_ms)],
      ["Gemeten interval", millis(block.interval_ms)], ["Quorum van validators", quorum], ["Handtekeningprofiel", signing(block)]])]);

  const denominator = state.multiplier_denominator, automatic = state.automatic === true;
  const order = service => { const index = SERVICE_ORDER.indexOf(service.id); return index < 0 ? SERVICE_ORDER.length : index; };
  rebuild($("auction-services"), [state.services, denominator, automatic], () => {
    if (!Array.isArray(state.services)) return el("p", UNKNOWN, "empty");
    const services = state.services.filter(plain).map((service, index) => [order(service), index, service]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const lines = services.map(([, , service]) => [text(service.label) ?? named(PRIORITIES, service.id), within(service.objective_ms), factor(service.multiplier, denominator)]);
    if (automatic) lines.push(["Automatisch", ["Kiest het beste moment", 2]]);
    return lines.length ? table("Prioriteiten met doeltijd en prijsfactor", ["Prioriteit", "Doel", "Prijsfactor"], lines)
      : el("p", "Geen prioriteiten in deze momentopname.", "empty");
  });

  const queue = part(state, "queue"), totals = part(state, "totals");
  rebuild($("auction-queue"), [queue, totals], () => add(el("div", null, "auction-pair"),
    add(el("div", null, "source"), el("h3", "Nu"), facts([["Wachtende aanvragen", number(queue.pending)],
      ["Reserveringen", number(queue.reserved)], ["Gereserveerde credits", number(queue.reserved_credits)]], "facts-list tight")),
    add(el("div", null, "source"), el("h3", "Totalen"), facts([["Verrekende opdrachten", number(totals.settled)],
      ["Verrekende credits", number(totals.credits)], ["Verlopen", number(totals.expired)]], "facts-list tight"))));

  const employee = part(state, "employee");
  rebuild($("auction-employee"), employee, () => facts([["Limiet per periode", number(employee.limit)], ["Gebruikt", number(employee.used)],
    ["In behandeling", number(employee.pending)], ["Gereserveerd", number(employee.reserved)], ["Resterend", number(employee.remaining)],
    ["Maximum per aanvraag", number(employee.per_request)], ["Einde van de periode", moment(employee.period_end_ms)]]));

  rows($("auction-providers"), state.providers, "Geen aanbieders in deze momentopname.", providers => table("Aanbieders van rekenkracht",
    ["Organisatie", "Locatie", "Capaciteit", "Gereserveerd", "Status", "Basisprijs", "Bron"], providers.map(provider => {
      const known = pick(PROVIDER_STATUS, provider.status);
      return [words(provider.organisation), words(provider.site), number(provider.capacity), number(provider.reserved),
        known ? tag(...known) : words(provider.status), number(provider.base_price), named(SOURCES, provider.source)];
    })));

  rows($("auction-engines"), state.engines, "Geen demo-engine in deze sessie: alle antwoorden zijn gesimuleerd.", engines => table("Demo-engines achter de antwoorden",
    ["Model", "GPU", "Waar", "Staat in voor", "Status", "Antwoorden", "Mislukt", "Laatste antwoord", "Meter"], engines.map(engine => {
      const known = pick(ENGINE_STATUS, engine.status);
      const last = typeof engine.last_ms === "number" ? `${String(Math.round(engine.last_ms / 10) / 100).replace(".", ",")} s` : UNKNOWN;
      return [words(engine.label), words(engine.gpu), words(engine.location), text(engine.sites) ?? "reserve", known ? tag(...known) : words(engine.status),
        number(engine.served), number(engine.failed), last, text(engine.meter) ? el("code", engine.meter) : "geen"];
    })));

  rows($("auction-jobs"), state.jobs, "Geen opdrachten in de laatste halve minuut. Een afgeronde opdracht blijft 64 blokken in deze lijst.", jobs => table("Recente opdrachten, nieuwste eerst",
    ["Dataklasse", "Gevraagde prioriteit", "Bediende klasse", "Status", "Blok van toewijzing", "Kosten (credits)", "Terug (credits)", "Locatie", "Afrekening"], jobs.map(job => {
      const known = pick(JOB_STATES, job.state), raw = text(job.state), usage = pick(USAGE, job.usage);
      const state = raw === null ? UNKNOWN : add(el("span", null, "auction-state"), tag(...(known ?? JOB_STATES.UNKNOWN)), el("code", raw, "auction-raw"));
      return [named(DATA_CLASSES, job.class), named(PRIORITIES, job.priority), named(PRIORITIES, job.tier), state, number(job.allocation_height), number(job.cost),
        number(job.refund), words(job.site), usage ? tag(...usage) : words(job.usage)];
    })));

  rows($("auction-transactions"), state.transactions, "Nog geen transacties in deze sessie.", transactions => table("Laatste transacties op het marktgrootboek",
    ["Soort", "Blokhoogte", "Kenmerk (ingekort)"], transactions.map(tx => [
      pick(TX_KINDS, tx.kind) ?? (text(tx.kind) ? el("code", tx.kind) : UNKNOWN), number(tx.height), el("code", shorten(tx.id))])));
}
const HOSTS = ["block", "services", "queue", "employee", "providers", "engines", "jobs", "transactions"];
// On a failure nothing of the last answer stays on the page.
function clear() {
  for (const name of HOSTS) rebuild($("auction-" + name), "cleared", () => el("p", CLEARED, "empty"));
}
// One status line, written only when it changes so it is announced once.
function reachable(ok) {
  const host = $("auction-status");
  if (ok === !host.firstChild) return;
  host.replaceChildren(...(ok ? [] : [el("p", UNREACHABLE, "notice block bad")]));
}

// ── Polling: one request at a time, none while the tab is hidden ────────────
async function read() {
  const control = new AbortController(), limit = setTimeout(() => control.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(ENDPOINT, {cache: "no-store", headers: {Accept: "application/json"}, signal: control.signal});
    const data = response.ok ? await response.json() : null;
    if (!plain(data) || data.contract !== CONTRACT) throw Error("auction");
    return data;
  } finally {
    clearTimeout(limit);
  }
}
let timer = null, busy = false;
async function poll() {
  clearTimeout(timer);
  timer = null;
  if (busy || document.hidden) return;
  busy = true;
  try {
    render(await read());
    reachable(true);
  } catch {
    clear();
    reachable(false);
  } finally {
    busy = false;
    if (!document.hidden) timer = setTimeout(poll, EVERY_MS);
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { clearTimeout(timer); timer = null; } else poll();
});
poll();
