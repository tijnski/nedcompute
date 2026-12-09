// Shared DOM helpers, formatters and Dutch labels. Every value from a snapshot or
// evidence file reaches the page through textContent; nothing is parsed as markup.

export const $ = id => document.getElementById(id);
export const UNKNOWN = "Onbekend";
const SVG_NS = "http://www.w3.org/2000/svg";
const number = new Intl.NumberFormat("nl-NL", {maximumFractionDigits: 6});
const date = new Intl.DateTimeFormat("nl-NL", {dateStyle: "medium", timeStyle: "medium", timeZone: "Europe/Amsterdam"});
const percentFormat = new Intl.NumberFormat("nl-NL", {style: "percent", minimumFractionDigits: 2, maximumFractionDigits: 2});

export const ORG_NAMES = {ministerie: "Ministerie", uitvoering: "Uitvoering", provincie: "Provincie", gemeenten: "Gemeenten"};
export const ORG_IDS = Object.keys(ORG_NAMES);
export const STATES = {reserved: "Gereserveerd", queued: "Wachtrij", running: "In uitvoering", completed: "Afgerond", rejected: "Geweigerd", failed: "Mislukt", cancelled: "Geannuleerd", unknown: "Uitkomst onbekend"};
export const STATUSES = {ready: "Gereed", degraded: "Beperkt", unavailable: "Onbereikbaar", unconfigured: "Niet geconfigureerd", unknown: "Onbekend"};
export const REASONS = {accepted: "Toegelaten", policy_denied: "Beleid verbiedt route", unauthorized: "Niet geautoriseerd", invalid_request: "Ongeldige aanvraag", deadline_expired: "Deadline verstreken", duplicate_attempt: "Dubbele poging", capacity_exhausted: "Capaciteit uitgeput", queue_full: "Wachtrij vol", local_protection: "Eigen dienstverlening beschermd", critical_reserve: "Kritieke reserve beschermd", fair_share_wait: "Wacht op eerlijk aandeel", budget_exhausted: "Budget uitgeput", provider_unavailable: "Provider niet beschikbaar", provider_error: "Providerfout", outcome_unknown: "Uitkomst niet bevestigd", completed: "Afgerond", cancelled: "Geannuleerd"};
export const MEASUREMENTS = {simulator: "Simulator (referentiemodel)", gateway_clock: "Gatewayklok", provider_response: "Providerrespons", gpu_telemetry: "GPU-telemetrie"};
export const USAGE_SOURCES = {estimated: "Geschat", provider_reported: "Provider gerapporteerd", unavailable: "Niet beschikbaar"};
export const TIERS = {kritiek: "Kritiek", interactief: "Interactief", batch: "Batch"};
export const MODES = ["naive", "coordinated", "fair-share"];
export const MODE_LABELS = {naive: "Naive", coordinated: "Coordinated", "fair-share": "Fair-share"};
export const SCENARIOS = {"werkdag": "Werkdag", "drukke-dag": "Drukke dag", "storing-ministerie": "Storing ministerie", "piek-uitvoering": "Piek uitvoering", "netcongestie": "Netcongestie"};

export const labels = v => v == null ? UNKNOWN : String(v);
export function num(v, suffix = "") {
  if (typeof v !== "number" || !Number.isFinite(v)) return UNKNOWN;
  // Do not turn a nonzero sub-micro amount into a displayed zero.
  return (v !== 0 && Math.abs(v) < 0.000001 ? v.toExponential(3).replace(".", ",") : number.format(v)) + suffix;
}
export const money = v => num(v, " EUR");
export const time = v => v == null || !Number.isFinite(Date.parse(v)) ? UNKNOWN : date.format(new Date(v)) + " NL";
export const org = v => ORG_NAMES[v] || labels(v);
export const measurement = v => MEASUREMENTS[v] || UNKNOWN;
export const percent = v => typeof v === "number" && Number.isFinite(v) ? percentFormat.format(v) : UNKNOWN;
const wholePercent = new Intl.NumberFormat("nl-NL", {style: "percent", maximumFractionDigits: 0});
export const percent0 = v => typeof v === "number" && Number.isFinite(v) ? wholePercent.format(v) : UNKNOWN;
export const shortHash = v => typeof v === "string" && v.length > 12 ? v.slice(0, 12) : labels(v);

export function isStale(s, now = Date.now()) {
  const timestamp = Date.parse(s.generated_at);
  return !Number.isFinite(timestamp) || timestamp > now + 5000 || now - timestamp > s.stale_after_s * 1000;
}
export function providerCurrent(p, s, fresh, now = Date.now()) {
  if (s.fixture || !fresh || p.observed_at == null) return false;
  const observed = Date.parse(p.observed_at);
  return Number.isFinite(observed) && observed <= now + 5000 && now - observed <= s.stale_after_s * 1000;
}
export const reportedLive = (r, s) => !s.fixture && r.execution_mode === "live" && r.measurement_source === "provider_response" && r.state === "completed";
export const attemptProvenance = (r, s) => s.fixture ? "fixture" : reportedLive(r, s) ? "live" : r.execution_mode === "live" ? "configured" : "mock";

export function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}
export function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}
export function append(parent, ...children) {
  parent.append(...children.filter(child => child !== null && child !== undefined));
  return parent;
}
// Keep the keyboard position of a focused scroll region when its content is replaced by a poll.
export function replace(id, ...nodes) {
  const host = $(id), active = document.activeElement;
  const region = active?.classList.contains("table-wrap") && host.contains(active);
  const x = region ? active.scrollLeft : 0;
  host.replaceChildren(...nodes.filter(Boolean));
  if (region) {
    const next = host.querySelector(".table-wrap");
    if (next) { next.focus({preventScroll: true}); next.scrollLeft = x; }
  }
}
export const empty = text => el("p", text, "empty");

// One icon set, drawn on a 20px grid with a 1.6px stroke, defined once in index.html.
export function icon(name, cls = "") {
  const node = svg("svg", {class: "icon" + (cls ? " " + cls : ""), viewBox: "0 0 20 20", "aria-hidden": "true", focusable: "false"});
  node.append(svg("use", {href: "#i-" + name}));
  return node;
}

const TAG_ICONS = {good: "check", warn: "alert", bad: "block", info: "check"};
export function tag(text, kind = "") {
  const node = el("span", null, "tag" + (kind ? " " + kind : ""));
  if (TAG_ICONS[kind]) node.append(icon(TAG_ICONS[kind]));
  node.append(el("span", text));
  return node;
}

// Evidence classes. The swatch texture repeats in every chart fill so a reader can
// tell what kind of evidence a mark represents without relying on colour.
export const PROVENANCE = {
  fixture: {label: "Fixture", detail: "Synthetische voorbeelddata; geen uitgevoerde run"},
  simulation: {label: "Simulatie", detail: "Opgeslagen offline simulatie met fictief referentiewerk"},
  runtime: {label: "Runtime-snapshot", detail: "Operationele metadata; de uitvoeringsmodus en meetbron staan per poging"},
  mock: {label: "Mock-runtime", detail: "Uitvoering ingesteld als mock; geen echte modeluitvoering"},
  configured: {label: "Live ingesteld", detail: "Live uitvoering ingesteld; geen afgeronde providerrespons bevestigd"},
  live: {label: "Live gemeld", detail: "Door de producer gemelde providerrespons; niet onafhankelijk geverifieerd"},
  recorded: {label: "Opgenomen testbewijs", detail: "Lokaal uitgevoerde test op synthetische gegevens; hashes gecontroleerd"},
  none: {label: "Geen bewijs", detail: "Niets aangeleverd"},
};
export function provenance(kind, text) {
  const meta = PROVENANCE[kind] || PROVENANCE.none;
  const node = el("span", null, "prov prov-" + kind);
  node.title = meta.detail;
  append(node, el("span", null, "prov-swatch"), el("span", text || meta.label));
  return node;
}

export function dl(pairs, cls = "") {
  const list = el("dl", null, cls);
  for (const [key, value] of pairs) {
    const dd = el("dd");
    if (value instanceof Node) dd.append(value); else dd.textContent = value;
    append(list, append(el("div"), el("dt", key), dd));
  }
  return list;
}

export function table(title, columns, rows, {rowHeaders = false, numeric = [], emptyMessage = "Geen records in deze snapshot. Volledig aanbod of verbruik blijft onbekend.", cls = ""} = {}) {
  if (!rows.length) return empty(emptyMessage);
  const wrap = el("div", null, "table-wrap");
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", title + "; horizontaal scrollbaar indien nodig");
  const t = el("table", null, cls), header = el("tr");
  columns.forEach((column, i) => {
    const th = el("th", column);
    th.scope = "col";
    if (numeric.includes(i)) th.className = "num";
    header.append(th);
  });
  append(t, append(el("thead"), header));
  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    row.forEach((value, i) => {
      const cell = el(rowHeaders && i === 0 ? "th" : "td");
      if (rowHeaders && i === 0) cell.scope = "row";
      if (numeric.includes(i)) cell.className = "num";
      if (value instanceof Node) cell.append(value); else cell.textContent = value;
      tr.append(cell);
    });
    body.append(tr);
  }
  return append(wrap, append(t, body));
}

// A horizontal measure on a shared scale. Width is set through the CSSOM (allowed by
// the strict style-src policy) so a changed value animates from its previous width.
export function bar({value, max, label, kind = "", fill = ""}) {
  const track = el("div", null, "bar" + (kind ? " " + kind : ""));
  const known = typeof value === "number" && typeof max === "number" && max > 0;
  // A meter needs a value; an unknown measure is announced as an image with its text label.
  track.setAttribute("role", known ? "meter" : "img");
  track.setAttribute("aria-label", label);
  if (known) {
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", String(max));
    track.setAttribute("aria-valuenow", String(Math.min(value, max)));
    const inner = el("span", null, "bar-fill" + (fill ? " " + fill : ""));
    inner.style.inlineSize = Math.max(0, Math.min(100, value / max * 100)) + "%";
    track.append(inner);
    if (value > max) track.classList.add("over");
  } else {
    track.classList.add("unknown");
  }
  return track;
}

// Carry bar widths across a re-render so capacity changes are seen as movement.
export function carryBars(host, build) {
  const previous = new Map();
  for (const node of host.querySelectorAll("[data-bar-key]")) {
    const fill = node.querySelector(".bar-fill");
    if (fill) previous.set(node.dataset.barKey, fill.style.inlineSize);
  }
  build();
  for (const node of host.querySelectorAll("[data-bar-key]")) {
    const fill = node.querySelector(".bar-fill"), before = previous.get(node.dataset.barKey);
    if (!fill || before === undefined || before === fill.style.inlineSize) continue;
    const target = fill.style.inlineSize;
    fill.style.inlineSize = before;
    void fill.offsetWidth;
    fill.style.inlineSize = target;
  }
}

export const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

// A small shared tooltip for chart marks; content is also available as text or in a table.
let tip;
export function tooltip(target, lines) {
  target.addEventListener("pointerenter", () => showTip(target, lines));
  target.addEventListener("pointerleave", hideTip);
  target.addEventListener("focus", () => showTip(target, lines));
  target.addEventListener("blur", hideTip);
}
function showTip(target, lines) {
  if (!tip) { tip = el("div", null, "tooltip"); tip.setAttribute("role", "presentation"); document.body.append(tip); }
  tip.replaceChildren(...(typeof lines === "function" ? lines() : lines).map((line, i) => el("span", line, i ? "" : "tooltip-title")));
  tip.hidden = false;
  const box = target.getBoundingClientRect(), own = tip.getBoundingClientRect();
  const left = Math.max(8, Math.min(window.innerWidth - own.width - 8, box.left + box.width / 2 - own.width / 2));
  const above = box.top - own.height - 8;
  tip.style.left = left + window.scrollX + "px";
  tip.style.top = (above < 8 ? box.bottom + 8 : above) + window.scrollY + "px";
}
function hideTip() { if (tip) tip.hidden = true; }

// Replace a tag's text and tone in place (used by the freshness clock for provider status).
export function setTag(node, text, kind = "") {
  const keep = Object.entries(node.dataset);
  node.className = "tag" + (kind ? " " + kind : "");
  node.replaceChildren(...(TAG_ICONS[kind] ? [icon(TAG_ICONS[kind])] : []), el("span", text));
  for (const [key, value] of keep) node.dataset[key] = value;
}
