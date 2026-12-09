"use strict";

const byId = id => document.getElementById(id);
const number = new Intl.NumberFormat("nl-NL", { maximumFractionDigits: 2 });
const value = item => item == null ? "Onbekend" : typeof item === "number" ? number.format(item) : item;
const priorities = { batch: "Batch", laag: "Laag", interactief: "Normaal", kritiek: "Spoed", automatic: "Automatisch" };
const states = {
  SUBMITTED: "Ingediend", PENDING: "Wacht op toewijzing", RESERVED: "Gecertificeerd toegewezen",
  DISPATCHED: "Verzonden naar uitvoerder", SETTLED: "Verrekend", REJECTED: "Geweigerd",
  EXPIRED: "Verlopen", CANCELLED: "Geannuleerd", UNKNOWN: "Uitvoering onzeker",
  DISPUTED: "In onderzoek", REFUNDED: "Terugbetaald"
};
const exercise = {
  model: "auto", max_tokens: 80, messages: [{
    role: "user", content: "OneGov openbare oefenvraag over openbare dienstverlening."
  }]
};
let token = "";
let selected;
let refreshId;
let submitKey;

async function request(path, headers = {}, body) {
  const response = await fetch(path, {
    headers: { Authorization: "Bearer " + token, ...headers, ...(body ? { "Content-Type": "application/json" } : {}) },
    ...(body ? { method: "POST", body: JSON.stringify(body) } : {})
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error?.code || "gegevens_onbeschikbaar");
  return result;
}

function describe(id, rows) {
  const dl = byId(id);
  dl.replaceChildren(...rows.flatMap(([label, amount]) => {
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value(amount);
    return [term, detail];
  }));
}

function list(id, rows) {
  byId(id).replaceChildren(...rows.map(text => {
    const entry = document.createElement("li");
    entry.textContent = text;
    return entry;
  }));
}

function millisecondDuration(start, end) {
  return start == null || end == null ? null : number.format(end - start) + " ms";
}

async function refresh(version) {
  const summary = await request("/v1/market/summary");
  if (version !== refreshId) return;
  const { block, account, clearing } = summary;
  byId("connection").textContent = "Verbonden · " + summary.classification;
  byId("market-status").textContent = block.status === "ready" && block.height
    ? "Bron · gecertificeerde blokken. Capaciteit uit geconfigureerde mock-aanbiedingen."
    : "Actuele ketengegevens niet beschikbaar of verouderd.";
  for (const id of ["priority", "credits", "deadline", "estimate", "send"]) byId(id).disabled = false;
  for (const option of byId("priority").options) option.disabled = !summary.priorities.includes(option.value);
  describe("account", [
    ["Toewijzing", account.allocation], ["Gebruikt", account.used], ["In behandeling", account.pending],
    ["Gereserveerd", account.reserved], ["Besteedbaar saldo", account.remaining_spendable],
    ["Uitgavenlimiet per aanvraag", account.per_request],
    ["Periode eindigt", new Date(account.period_end_ms).toLocaleString("nl-NL")]
  ]);
  describe("ledger", [
    ["Blokhoogte", block.height || null], ["Streefinterval", value(block.target_ms) + " ms"],
    ["Laatste interval", block.interval_ms == null ? null : value(block.interval_ms) + " ms"],
    ["Finalisatie", block.finality_ms == null ? null : value(block.finality_ms) + " ms"],
    ["Validatoren", block.votes == null ? null : block.votes + " / 4"],
    ["Blokondertekening", block.vote_profile], ["Openstaande biedingen", summary.pending],
    ["Toegewezen (laatste blok)", clearing.allocated || 0], ["Uitgesteld (laatste blok)", clearing.deferred],
    ["Verlopen (totaal)", summary.totals.expired], ["Actieve reserveringen", summary.reservations],
    ["Gereserveerde credits", summary.reserved_credits], ["Verrekende credits", summary.totals.credits]
  ]);
  list("providers", summary.providers.map(row =>
    row.site + " · " + value(row.reserved) + " / " + value(row.capacity) + " milli-RWU · "
    + ({ available: "beschikbaar", unavailable: "niet beschikbaar", stale: "verlopen" }[row.status] || row.status)));
  list("transactions", summary.transactions.map(row => "Blok " + row.height + " · " + row.kind + " · " + row.id.slice(0, 12)));

  if (selected) {
    const job = await request("/v1/market/jobs/" + selected);
    if (version !== refreshId || job.id !== selected) return;
    const label = states[job.state] || job.state;
    const confirmed = job.state === "SETTLED";
    const phases = [true, !!job.submitted_ms, !!job.allocation_height,
      !!job.dispatched_ms, !!job.receipt, confirmed, !!job.audit];
    byId("progress").querySelectorAll("li").forEach((item, index) => {
      item.dataset.done = phases[index];
      if (phases[index] && !phases[index + 1]) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
    });
    if (byId("job-note").textContent !== label) byId("job-note").textContent = label;
    describe("job", [
      ["Aanvraag", job.id], ["Gewenste prioriteit", priorities[job.requested || job.priority]],
      ["Effectieve prioriteit", priorities[job.tier]], ["Uitvoerder", job.site],
      ["Tot eerste certificering", millisecondDuration(job.intake_ms, job.submitted_ms)],
      ["Wachttijd toewijzing", millisecondDuration(job.submitted_ms, job.allocated_ms)],
      ["Tot toelating uitvoerder", millisecondDuration(job.dispatched_ms, job.admitted_ms)],
      ["Tot start uitvoering", millisecondDuration(job.submitted_ms, job.started_ms)],
      ["Eerste token", job.first_token_ms == null ? "Niet gemeten" : value(job.first_token_ms)],
      ["Tot voltooiing", millisecondDuration(job.submitted_ms, job.completed_ms)],
      ["Tot verrekening", millisecondDuration(job.completed_ms, job.terminal_ms)],
      ["Werkelijke credits", job.cost], ["Teruggegeven escrow", job.refund],
      ["Ontvangstbewijs", job.receipt], ["Audit", job.audit ? "Hybride ontvangstbewijs geregistreerd" : null]
    ]);
  }
}

async function poll(version) {
  try {
    await refresh(version);
  } catch (error) {
    if (version === refreshId) byId("market-status").textContent = "Gegevens niet beschikbaar (" + error.message + ").";
  } finally {
    if (version === refreshId) window.setTimeout(() => poll(version), 1000);
  }
}

function bidHeaders() {
  const headers = { "X-Priority": byId("priority").value, "X-Max-Credits": byId("credits").value };
  if (byId("deadline").value) headers["X-Deadline-Ms"] =
    String(Date.now() + Math.ceil(60000 * Number(byId("deadline").value)));
  return headers;
}

byId("login").addEventListener("submit", async event => {
  event.preventDefault();
  token = byId("credential").value.trim();
  byId("credential").value = "";
  selected = undefined;
  submitKey = undefined;
  const version = refreshId = Symbol();
  for (const id of ["priority", "credits", "deadline", "estimate", "send"]) byId(id).disabled = true;
  for (const id of ["account", "ledger", "job", "providers", "transactions"]) byId(id).replaceChildren();
  byId("progress").querySelectorAll("li").forEach(item => {
    item.dataset.done = "false";
    item.removeAttribute("aria-current");
  });
  byId("job-note").textContent = "Er is nog geen aanvraag geselecteerd.";
  byId("connection").textContent = "Verbinding controleren";
  try {
    await refresh(version);
    if (version === refreshId) window.setTimeout(() => poll(version), 1000);
  } catch {
    if (version === refreshId) byId("connection").textContent = "Verbinding geweigerd of niet beschikbaar.";
  }
});

byId("estimate").addEventListener("click", async () => {
  const version = refreshId;
  if (!byId("request").reportValidity()) return;
  try {
    const quote = await request("/v1/market/quote", bidHeaders(), exercise);
    if (version !== refreshId) return;
    byId("estimate-result").textContent = quote.estimated_credits == null
      ? "Op dit moment geen passende aanbieding."
      : "Geschat " + value(quote.estimated_credits) + " credits bij de huidige aanbiedingen.";
  } catch (error) {
    if (version === refreshId) byId("estimate-result").textContent = "Schatting niet beschikbaar (" + error.message + ").";
  }
});

byId("request").addEventListener("change", () => { submitKey = undefined; });
byId("request").addEventListener("submit", async event => {
  event.preventDefault();
  if (byId("request").dataset.sending) return;
  byId("request").dataset.sending = "true";
  const version = refreshId;
  if (!submitKey) submitKey = { ...bidHeaders(), "Idempotency-Key": crypto.randomUUID() };
  try {
    const job = await request("/v1/market/jobs", submitKey, exercise);
    if (version !== refreshId) return;
    submitKey = undefined;
    selected = job.id;
    await refresh(version);
  } catch (error) {
    if (version === refreshId) byId("job-note").textContent = "Aanvraag niet bevestigd (" + error.message + ").";
  } finally {
    delete byId("request").dataset.sending;
  }
});
