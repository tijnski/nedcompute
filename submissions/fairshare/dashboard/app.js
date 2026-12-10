// Portal entry: read-only data loading, freshness, page navigation.
// The browser only ever issues GET requests to this same loopback origin.
import {$, STATUSES, UNKNOWN, append, dl, el, isStale, labels, num, providerCurrent, reducedMotion, replace, setTag, table, time} from "./lib.js";
import {createNetwork} from "./network.js";
import * as views from "./views.js";

let snapshot = null, source = null, problem = null, loading = false, autoRefresh = true;
let evaluation = null, security = null, portal = null, configProblem = null, freshnessSignature = null;
const modules = {
  market: {status: "loading", data: null, error: null},
  audit: {status: "loading", data: null, error: null},
};
const filter = {origin: "", mode: ""};
const originFilter = $("origin-filter"), modeFilter = $("mode-filter");
const network = createNetwork();

// ── Freshness ───────────────────────────────────────────────────────────────
function freshProvider(p, s) {
  return providerCurrent(p, s, !problem && !isStale(s));
}
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function updateFreshness(force = false) {
  const s = snapshot;
  views.renderRuntimeSecurity(s, Boolean(s && !problem && !isStale(s)));
  setText($("source-name"), source === "fixture" ? "Synthetische fixture" : source === "runtime" ? "Runtimebron" : "Bron onbekend");
  setText($("connection"), problem ? "Storing · " + problem : s ? "Snapshot ontvangen" : loading ? "Verbinding controleren" : "Geen snapshot");
  let msg, cls;
  if (problem) { msg = "STORING · " + (s ? "Laatste bekende snapshot, verouderd. " : "Geen bruikbare snapshot. ") + problem + " · Geen terugval op voorbeelddata."; cls = "bad"; }
  else if (!s && loading) { msg = "LADEN · Snapshot ophalen…"; cls = ""; }
  else if (!s) { msg = "Geen bruikbare snapshot beschikbaar."; cls = "warn"; }
  else if (s.fixture) { msg = "VOORBEELDDATA · Synthetische fixture, geen uitgevoerde run. " + (isStale(s) ? "Verouderde historische snapshot." : "Geen live bewijs."); cls = "warn"; }
  else if (isStale(s)) { msg = "VEROUDERD · Snapshot buiten versheidsgrens of tijdstip ligt in de toekomst. Geen actuele toestand bevestigd."; cls = "warn"; }
  else { msg = "RUNTIME · Actuele snapshot ontvangen. Een afgeronde live providerrespons is alleen gemeld bewijs van de producer, niet onafhankelijk geverifieerd."; cls = ""; }
  const notice = $("notice");
  setText(notice, msg);
  notice.className = "notice" + (cls ? " " + cls : "");
  const sticky = $("top-source");
  setText(sticky, problem ? "Storing · data niet actueel" : !s ? (loading ? "Bron laden…" : "Geen snapshot") : s.fixture ? "Fixture · voorbeelddata" : isStale(s) ? "Runtime · verouderd" : "Runtime · actueel");
  const tone = problem ? "bad" : (!s || s.fixture || isStale(s)) ? "warn" : "ok";
  sticky.className = "top-source " + tone;
  $("sourcebar").dataset.tone = tone;
  if (s) {
    const age = Date.parse(s.generated_at) > Date.now() ? UNKNOWN : num(Math.floor((Date.now() - Date.parse(s.generated_at)) / 1000), " s");
    const meta = $("metadata");
    const pairs = [["Routermodus", s.routing_mode], ["Laatste update", time(s.generated_at)], ["Dataversheid", problem || isStale(s) ? "Verouderd / onbekend" : "Binnen grens"],
      ["Snapshotleeftijd", age], ["Versheidsgrens", num(s.stale_after_s, " s")], ["Meetperiode", "Onbekend (niet geleverd)"], ["Run-ID", s.run_id], ["Commit", labels(s.commit_sha)], ["Beleid", s.policy_version]];
    // Only rewrite the list when a value changed, so screen readers and text selection are left alone.
    const signature = JSON.stringify(pairs);
    if (meta.dataset.signature !== signature) {
      meta.dataset.signature = signature;
      const short = dl(pairs.slice(0, 3), "facts-list tight");
      const rest = document.createElement("details");
      rest.className = "disclosure";
      rest.open = meta.querySelector("details")?.open ?? false;
      const summary = document.createElement("summary");
      summary.textContent = "Alle snapshotgegevens";
      rest.append(summary, dl(pairs.slice(3), "facts-list tight"));
      meta.replaceChildren(short, rest);
    }
    for (const node of document.querySelectorAll("[data-provider-index]")) {
      const p = s.providers[Number(node.dataset.providerIndex)];
      if (!p) continue;
      const fresh = freshProvider(p, s);
      const text = (STATUSES[p.status] || UNKNOWN) + (s.fixture ? " · fixture" : fresh ? "" : " · niet actueel");
      // A "ready" that is not current is shown neutral, never green; trouble keeps its tone.
      const kind = p.status === "unavailable" ? "bad" : p.status === "unconfigured" || p.status === "degraded" ? "warn" : p.status === "ready" && fresh ? "good" : "";
      if (node.dataset.shown !== text + "|" + kind) { setTag(node, text, kind); node.dataset.shown = text + "|" + kind; }
    }
  } else {
    $("metadata").dataset.signature = "";
    replace("metadata", dl([["Routermodus", UNKNOWN], ["Laatste update", UNKNOWN], ["Dataversheid", UNKNOWN], ["Meetperiode", UNKNOWN]], "facts-list tight"));
  }
  // Ageing and an outage must also reach the cards and evidence ladder. Rebuild
  // them only when their state changes, preserving focus during the clock tick.
  const state = JSON.stringify([source, problem, s?.run_id, s?.generated_at, s ? isStale(s) : null,
    s?.providers.map(p => freshProvider(p, s))]);
  if (force || state !== freshnessSignature) {
    freshnessSignature = state;
    if (s) views.renderStatusFacts(s, !problem && !isStale(s));
    renderDerived();
  }
}
function updateAutoRefresh() {
  const button = $("auto-refresh");
  button.disabled = source !== "runtime";
  button.setAttribute("aria-pressed", String(source === "runtime" && autoRefresh));
  setText($("auto-refresh-status"), source === "fixture" ? "Automatisch verversen: niet actief in voorbeeldmodus."
    : source === "runtime" ? (autoRefresh ? "Automatisch verversen: aan · elke 5 seconden" : "Automatisch verversen: gepauzeerd · handmatig verversen blijft mogelijk") : "Bron laden…");
}

// ── Rendering ───────────────────────────────────────────────────────────────
const context = () => ({snapshot, source, problem, fresh: Boolean(snapshot && !problem && !isStale(snapshot)), evaluation, security, portal: recordedPortal(), configProblem, modules});
// ── Live demonstration profile ──────────────────────────────────────────────
// The views name the four recorded profiles and call a module without a recorded summary
// "not started". Under the live profile they receive the recorded profile of the same
// summaries; the profile line and that wording are then corrected here, because both
// ledgers do run in a live session and only their recorded summaries are absent.
const LIVE_MODULES = {
  market: ["market-settlement", "Het marktgrootboek draait in deze live sessie. Er is hier geen vastgelegd marktverslag aangeleverd; volg reserveringen en verrekeningen in de live demo en de verkenner."],
  audit: ["audit-integration", "Het auditgrootboek draait in deze live sessie. Er is hier geen vastgelegd auditverslag aangeleverd; volg registraties en bewijzen in de live demo en de verkenner."],
};
function recordedPortal() {
  if (portal?.profile !== "live_demo") return portal;
  const market = portal.capabilities.market.status !== "not_configured", audit = portal.capabilities.audit.status !== "not_configured";
  return {...portal, profile: market && audit ? "combined" : market ? "market" : audit ? "confidential_audit" : "federation"};
}
function renderLiveProfile() {
  if (portal?.profile !== "live_demo") return;
  setText($("portal-profile"), "Profiel: Live demonstratie");
  for (const [name, [detail, sentence]] of Object.entries(LIVE_MODULES)) {
    if (modules[name].status !== "not_configured") continue;
    for (const [status, host] of [[$(name + "-status"), $(name + "-summary")], [$(detail).querySelector(".module-status"), $(detail)]]) {
      // The views rewrite these parts only when their data changes; redo the correction only then.
      if (!status || host.querySelector('a[href="/demo"]')) continue;
      setText(status, "Draait in deze live sessie");
      status.className = "module-status";
      const links = append(el("p", null, "module-link"), Object.assign(el("a", "Live demo openen"), {href: "/demo"}), " · ",
        Object.assign(el("a", "Verkenner openen"), {href: "/verkenner"}));
      const placeholder = host === status.parentElement ? host.lastElementChild : null;
      if (placeholder) placeholder.replaceWith(el("p", sentence, "sub"), links); else host.replaceChildren(el("p", sentence, "sub"), links);
    }
  }
}
function renderDerived() {
  views.renderLadder(context());
  views.renderSettlementSteps(context());
  views.renderModules(context());
  renderLiveProfile();
}
function render(s) {
  network.render(s);
  views.renderRouteOverview(s);
  views.renderOrganisations(s);
  views.renderUtilisation(s);
  views.renderShares(s);
  views.renderCounts(s);
  views.renderDetails(s, filter);
  views.renderErrors(s);
  updateFreshness(true);
}
function renderUnknown() {
  network.clear();
  views.renderUnknown();
  renderDerived();
  updateFreshness();
}

// ── Data ────────────────────────────────────────────────────────────────────
const MODULE_ROUTES = {market: ["/markt", "/api/market/v1", "onegov-market/v1"], audit: ["/audit", "/api/audit/v1", "onegov-confidential-audit/v1"]};
// Pages of the live demonstration profile; they exist only when the server mounts that backend.
const LIVE_ROUTES = {live: ["/demo", "/api/live/v1/state"], explorer: ["/verkenner", "/api/live/v1/explorer"]};
const plainObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
const safeInteger = value => Number.isSafeInteger(value) && value >= 0;
function validateConfig(config) {
  if (!plainObject(config) || !["fixture", "runtime"].includes(config.source)
      || !["federation", "market", "confidential_audit", "combined", "live_demo"].includes(config.profile)
      || !plainObject(config.capabilities)) throw Error("Ongeldige profielconfiguratie");
  // The live capabilities come as a pair, exactly with the live profile, or not at all.
  for (const [name, [page, endpoint]] of Object.entries(LIVE_ROUTES)) {
    const cap = config.capabilities[name];
    if (config.profile !== "live_demo" ? cap !== undefined : !plainObject(cap) || cap.available !== true || cap.status !== "available"
        || cap.page !== page || cap.endpoint !== endpoint || cap.data_mode !== "live_demo" || cap.execution !== "secure_loopback_mock") throw Error("Ongeldige profielconfiguratie");
  }
  for (const [name, [page, endpoint]] of Object.entries(MODULE_ROUTES)) {
    const cap = config.capabilities[name];
    if (!plainObject(cap) || typeof cap.available !== "boolean"
        || !["available", "not_configured", "error"].includes(cap.status)
        || cap.available !== (cap.status === "available") || cap.page !== page || cap.endpoint !== endpoint
        || cap.data_mode !== "recorded_demo"
        || !(cap.as_of_ms === null || safeInteger(cap.as_of_ms))
        || ![null, "secure_loopback_mock"].includes(cap.execution)
        || cap.available && (cap.as_of_ms === null || cap.execution !== "secure_loopback_mock")
        || name === "audit" && ![null, "injected_demo"].includes(cap.retention_clock)) throw Error("Ongeldige profielconfiguratie");
  }
  return config;
}
function validateModule(name, data, cap) {
  if (!plainObject(data) || data.schema_version !== MODULE_ROUTES[name][2] || data.execution !== "secure_loopback_mock"
      || !safeInteger(data.as_of_ms) || data.as_of_ms !== cap.as_of_ms) throw Error("Ongeldige profielsamenvatting");
  if (name === "market") {
    if (!safeInteger(data.issued) || !safeInteger(data.height) || !plainObject(data.balances)
        || !Object.values(data.balances).every(safeInteger) || !Array.isArray(data.jobs)
        || !data.jobs.every(job => plainObject(job) && typeof job.state === "string")) throw Error("Ongeldige marktsamenvatting");
  } else if (!plainObject(data.ledger) || !safeInteger(data.ledger.height) || !Array.isArray(data.envelopes)
      || !data.envelopes.every(envelope => plainObject(envelope) && typeof envelope.verified === "boolean")
      || !Array.isArray(data.streams) || !data.streams.every(stream => plainObject(stream) && Object.hasOwn(stream, "disclosure")
        && (stream.disclosure === null || plainObject(stream.disclosure)))) throw Error("Ongeldige auditsamenvatting");
  return data;
}
async function loadConfig() {
  try {
    const response = await fetch("/api/config", {cache: "no-store"});
    if (!response.ok) throw Error("Profielconfiguratie onbereikbaar");
    const config = validateConfig(await response.json());
    if (source !== null && source !== config.source) { snapshot = null; renderUnknown(); }
    portal = config; source = config.source; configProblem = null;
    for (const name of Object.keys(MODULE_ROUTES)) {
      const cap = portal.capabilities[name];
      if (!cap.available) modules[name] = {status: cap.status, data: null, error: cap.status === "error" ? "profielbron geweigerd" : null};
      else if (modules[name].status !== "available" || modules[name].data?.as_of_ms !== cap.as_of_ms) modules[name] = {status: "loading", data: null, error: null};
    }
  } catch (error) {
    portal = null; configProblem = "Profielconfiguratie niet beschikbaar";
    for (const name of Object.keys(MODULE_ROUTES)) modules[name] = {status: "error", data: null, error: configProblem};
    throw error;
  } finally {
    for (const link of document.querySelectorAll("a[data-capability]")) link.hidden = !portal?.capabilities[link.dataset.capability]?.available;
    updateAutoRefresh();
    renderDerived();
    startQuick();
  }
}
// ── Home: the auction and the ledgers at a glance, read from those pages' own endpoints ──
const QUICK_KINDS = {bid: "Bod", dispatch: "Vrijgave", settle: "Verrekening", offer: "Aanbod", cancel: "Annulering", delegate: "Delegatie"};
const quickHeight = v => Number.isSafeInteger(v) && v >= 0 ? "blok " + num(v) : UNKNOWN;
const QUICK_SIGNATURES = {"ed25519": "Ed25519 (klassiek)", "ed25519+mldsa65": "Ed25519 + ML-DSA-65 (hybride)"};
const QUICK_STATUS = {ready: "Actueel", starting: "Start op"};
const quickMs = v => Number.isSafeInteger(v) && v >= 0 ? `${num(v)} ms` : UNKNOWN;
const two = v => String(v).padStart(2, "0");
function quickAgo(now, then) {
  if (!Number.isSafeInteger(now) || !Number.isSafeInteger(then) || then > now) return UNKNOWN;
  const ms = now - then;
  return ms < 1000 ? `${ms} ms geleden` : ms < 60000 ? `${String(Math.floor(ms / 100) / 10).replace(".", ",")} s geleden` : `${Math.floor(ms / 60000)} min geleden`;
}
function quickClock(ms) {
  const date = new Date(Number.isSafeInteger(ms) ? ms : NaN);
  return Number.isNaN(date.getTime()) ? UNKNOWN : `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`;
}
function quickSigning(block) {
  const label = value => typeof value === "string" && value ? QUICK_SIGNATURES[value] ?? value : UNKNOWN;
  return block.vote_profile === block.transaction_profile || !block.transaction_profile ? label(block.vote_profile)
    : `Stemmen: ${label(block.vote_profile)} · Transacties: ${label(block.transaction_profile)}`;
}
let quickTimer = null, quickBusy = false, quickAuctionHeight = null, quickTicks = 0, quickBlocksKey = null;
async function quickRead(path) {
  const response = await fetch(path, {cache: "no-store"});
  if (!response.ok) throw Error("niet bereikbaar");
  const data = await response.json();
  if (!plainObject(data)) throw Error("onleesbaar");
  return data;
}
function quickFailed(name, text) {
  const status = $(`quick-${name}-status`);
  setText(status, text); status.classList.add("bad");
  replace(`quick-${name}-summary`);
}
async function quickAuction() {
  const status = $("quick-auction-status");
  try {
    const data = await quickRead(portal.capabilities.auction.endpoint);
    const part = name => plainObject(data[name]) ? data[name] : {};
    const block = part("block"), totals = part("totals"), queue = part("queue");
    const last = Array.isArray(data.transactions) && plainObject(data.transactions[0]) ? data.transactions[0] : null;
    quickAuctionHeight = block.height;
    setText(status, Number.isSafeInteger(block.height) ? `Blok ${num(block.height)} · elke ${num(block.target_ms)} ms een blok` : "Blokhoogte onbekend");
    status.classList.remove("bad");
    // The block status of the auction page, here as well: the height counts up with every block.
    const figure = append(el("p", null, "auction-height"), el("span", "Blokhoogte", "auction-height-label"), el("strong", num(block.height)));
    replace("quick-block", figure, dl([
      ["Status", typeof block.status === "string" ? QUICK_STATUS[block.status] ?? block.status : UNKNOWN],
      ["Laatste blok", quickAgo(data.as_of_ms, block.as_of_ms)],
      ["Doelinterval", quickMs(block.target_ms)],
      ["Gemeten interval", quickMs(block.interval_ms)],
      ["Quorum van validators", Number.isSafeInteger(block.quorum) && Number.isSafeInteger(block.validators) ? `${block.quorum} van ${block.validators}` : UNKNOWN],
      ["Handtekeningprofiel", quickSigning(block)],
    ], "facts-list"));
    replace("quick-auction-summary", dl([
      ["Afgeronde opdrachten", num(totals.settled)],
      ["Verrekende credits", num(totals.credits)],
      ["In de wachtrij", num(queue.pending)],
      ["Laatste transactie", last ? `${QUICK_KINDS[last.kind] ?? "Transactie"} in ${quickHeight(last.height)}` : "Nog geen"],
    ], "facts-list tight"));
  } catch {
    quickAuctionHeight = null;
    quickFailed("auction", "De veiling is nu niet bereikbaar");
    replace("quick-block", el("p", "De veiling is nu niet bereikbaar.", "empty"));
  }
}
// The newest blocks of the auction's ledger that hold a transaction, as the Verkenner lists them.
async function quickBlocks() {
  try {
    const data = await quickRead(portal.capabilities.explorer.endpoint);
    const chain = (Array.isArray(data.chains) ? data.chains : []).find(item => plainObject(item) && item.id === "auction");
    if (!chain) { $("quick-blocks-panel").hidden = true; return; }
    $("quick-blocks-panel").hidden = false;
    const validators = Array.isArray(chain.validators) ? chain.validators.length : null;
    const blocks = (Array.isArray(chain.blocks) ? chain.blocks : []).filter(block => plainObject(block) && Number.isSafeInteger(block.height)).slice(0, 8);
    const key = blocks.map(block => block.height).join(",");
    if (key === quickBlocksKey) return;
    quickBlocksKey = key;
    const short = value => typeof value === "string" && value.length > 18 ? value.slice(0, 12) + "…" + value.slice(-6) : labels(value);
    replace("quick-blocks", table("Blokken van het veilinggrootboek, nieuwste eerst", ["Hoogte", "Tijd", "Transacties", "Ondertekenaars", "Transactiewortel"],
      blocks.map(block => {
        const link = el("a", String(block.height));
        link.href = `/verkenner#auction-${block.height}`;
        const signers = Array.isArray(block.signers) ? block.signers.length : null;
        return [link, quickClock(block.time_ms), num(Array.isArray(block.transactions) ? block.transactions.length : null),
          signers === null ? UNKNOWN : `${signers}${validators ? " van " + validators : ""}`, el("code", short(block.tx_root))];
      }), {emptyMessage: "Nog geen blokken met transacties in deze sessie."}));
  } catch {
    quickBlocksKey = null;
    replace("quick-blocks", el("p", "De grootboeken zijn nu niet bereikbaar.", "empty"));
  }
}
async function quickExplorer() {
  const status = $("quick-explorer-status");
  try {
    const data = await quickRead(portal.capabilities.live.endpoint);
    const chains = plainObject(data.chains) ? data.chains : {};
    const rows = [["Marktgrootboek", quickHeight(chains.market?.height)], ["Auditgrootboek", quickHeight(chains.audit?.height)]];
    if (portal.capabilities.auction?.available) rows.unshift(["Veilinggrootboek", quickHeight(quickAuctionHeight)]);
    setText(status, `${rows.length} besloten grootboeken in deze sessie`);
    status.classList.remove("bad");
    replace("quick-explorer-summary", dl(rows, "facts-list tight"));
  } catch {
    quickFailed("explorer", "De grootboeken zijn nu niet bereikbaar");
  }
}
async function quickTick() {
  if (quickBusy || document.hidden || $("page-overzicht").hidden || !portal) return;
  quickBusy = true;
  try {
    // The block status every second, the ledgers every third second.
    if (!$("quick-auction").hidden) await quickAuction();
    if (quickTicks % 3 === 0) {
      if (!$("quick-explorer").hidden) await quickExplorer();
      if (!$("quick-auction").hidden && !$("quick-explorer").hidden) await quickBlocks();
    }
    quickTicks += 1;
  } finally { quickBusy = false; }
}
function startQuick() {
  const caps = portal?.capabilities ?? {};
  const auction = Boolean(caps.auction?.available), explorer = Boolean(caps.explorer?.available && caps.live?.available);
  $("quick-auction").hidden = !auction; $("quick-explorer").hidden = !explorer;
  $("quick-block-panel").hidden = !auction;
  $("quick-body").hidden = !(auction || explorer);
  if ((auction || explorer) && quickTimer === null) quickTimer = setInterval(quickTick, 1000);
  if (auction || explorer) quickTick();
}
async function loadModule(name) {
  const cap = portal?.capabilities[name];
  if (!cap?.available) return;
  try {
    const response = await fetch(cap.endpoint, {cache: "no-store"});
    if (!response.ok) throw Error("profielbron onbereikbaar");
    const data = validateModule(name, await response.json(), cap);
    modules[name] = {status: "available", data, error: null};
  } catch (error) {
    // Never preserve old totals as successful output after the module read failed.
    modules[name] = {status: "error", data: null, error: error instanceof SyntaxError ? "onleesbare profielsamenvatting" : error.message || "profielbron onbereikbaar"};
  }
  renderDerived();
}
async function refresh({reloadModules = false} = {}) {
  if (loading) return;
  loading = true; $("refresh").disabled = true; updateFreshness();
  try {
    const discoverModules = reloadModules || portal === null;
    if (discoverModules) await loadConfig();
    // Only advertised endpoints are read. Runtime polling does not touch the
    // immutable market/audit reports or replace their as_of with a poll time.
    const results = await Promise.allSettled([
      ...(discoverModules ? Object.keys(MODULE_ROUTES).map(loadModule) : []),
      (async () => {
        const response = await fetch("/api/snapshot", {cache: "no-store"});
        const payload = await response.json();
        if (!response.ok) throw Error(payload.error || "Snapshot niet beschikbaar");
        if (payload.source !== source || !payload.snapshot || payload.snapshot.schema_version !== "0.1.0") throw Error("Ongeldige snapshotbron of contractversie");
        const unchanged = snapshot && JSON.stringify(snapshot) === JSON.stringify(payload.snapshot);
        const recovered = Boolean(problem);
        snapshot = payload.snapshot; problem = null;
        if (unchanged && !recovered) updateFreshness(); else render(snapshot);
      })(),
    ]);
    const failed = results.find(result => result.status === "rejected");
    if (failed) throw failed.reason;
  } catch (error) {
    problem = error.message || "Onbekende verbindingsfout";
    if (snapshot) updateFreshness(true); else renderUnknown();
  } finally { loading = false; $("refresh").disabled = false; updateFreshness(); }
}
async function loadOptional(path, accepted, apply) {
  let data;
  try {
    const response = await fetch(path, {cache: "no-store"});
    data = await response.json();
    if (!response.ok) throw Error(data.error || "Bron onleesbaar");
    if (data.source !== "not_configured" && (data.source !== accepted || data.schema_version !== "0.1.0")) throw Error("Onbekende bron");
  } catch (e) {
    data = {source: accepted, error: e.message || "Onbekende fout"};
  }
  apply(data);
  renderDerived();
}

// ── Navigation between pages ────────────────────────────────────────────────
const pages = [...document.querySelectorAll(".page")];
const navLinks = [...document.querySelectorAll(".navigation a")];
const pageFor = path => pages.find(p => p.dataset.path === path) || pages[0];
function placeFilters(page) {
  const slot = page.querySelector(".filter-slot"), panel = $("filters");
  if (slot) { slot.append(panel); panel.hidden = false; } else panel.hidden = true;
}
function showPage(path, {focus = false, hash = ""} = {}) {
  const page = pageFor(path);
  for (const p of pages) p.hidden = p !== page;
  for (const a of navLinks) {
    if (a.getAttribute("href") === page.dataset.path) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  document.title = page.dataset.title + " | NEDcompute";
  placeFilters(page);
  setMenu(false);
  network.layout();
  const target = hash && hash !== "#main" ? document.getElementById(hash.slice(1)) : null;
  if (target && page.contains(target)) target.scrollIntoView({block: "start"});
  else if (focus) window.scrollTo(0, 0);
  if (focus) {
    // Announce the new page by moving focus to its heading.
    const heading = page.querySelector("h1");
    heading.tabIndex = -1;
    heading.focus({preventScroll: true});
  }
}
function navigate(url, push = true) {
  // The address changes at once; only the swap of the content area is animated.
  if (push) history.pushState(null, "", url.pathname + url.hash);
  const change = () => showPage(url.pathname, {focus: true, hash: url.hash});
  // A short cross-fade of the page area where the browser supports it; skipped for reduced motion.
  if (document.startViewTransition && !reducedMotion.matches) document.startViewTransition(change); else change();
}
document.addEventListener("click", event => {
  const a = event.target.closest("a[href]");
  if (!a || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const url = new URL(a.href, location.href);
  if (url.origin !== location.origin || !pages.some(p => p.dataset.path === url.pathname)) return;
  if (url.pathname === location.pathname && url.hash) return; // in-page anchors keep native behaviour
  event.preventDefault();
  navigate(url);
});
window.addEventListener("popstate", () => showPage(location.pathname, {hash: location.hash}));

function setMenu(open) {
  $("menu-button").setAttribute("aria-expanded", String(open));
  $("navigation").classList.toggle("is-open", open);
}
$("menu-button").addEventListener("click", () => setMenu($("menu-button").getAttribute("aria-expanded") !== "true"));
document.addEventListener("keydown", event => { if (event.key === "Escape") setMenu(false); });
// The skip link and "Naar boven" target <main tabindex="-1">, so the browser moves focus with the scroll position.

// ── Controls ────────────────────────────────────────────────────────────────
$("refresh").addEventListener("click", () => refresh({reloadModules: true}));
$("auto-refresh").addEventListener("click", () => {
  autoRefresh = !autoRefresh;
  updateAutoRefresh();
  if (autoRefresh) refresh();
});
for (const control of [originFilter, modeFilter]) {
  control.addEventListener("change", () => {
    filter.origin = originFilter.value; filter.mode = modeFilter.value;
    if (snapshot) views.renderDetails(snapshot, filter);
  });
}

document.documentElement.classList.add("js");
showPage(location.pathname, {hash: location.hash});
renderUnknown();
views.renderEvaluation(null);
views.renderSecurity(null);
refresh({reloadModules: true});
loadOptional("/api/evaluation", "saved_simulator_reports", data => { evaluation = data; views.renderEvaluation(data); });
loadOptional("/api/security", "recorded_local_evidence", data => { security = data; views.renderSecurity(data); });
setInterval(updateFreshness, 1000);
setInterval(() => { if (source === "runtime" && autoRefresh) refresh(); }, 5000);
