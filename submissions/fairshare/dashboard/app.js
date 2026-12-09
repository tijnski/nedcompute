// Portal entry: read-only data loading, freshness, page navigation.
// The browser only ever issues GET requests to this same loopback origin.
import {$, STATUSES, UNKNOWN, dl, labels, num, reducedMotion, replace, setTag, time} from "./lib.js";
import {createNetwork} from "./network.js";
import * as views from "./views.js";

let snapshot = null, source = null, problem = null, loading = false, autoRefresh = true;
let evaluation = null, security = null;
const filter = {origin: "", mode: ""};
const originFilter = $("origin-filter"), modeFilter = $("mode-filter");
const network = createNetwork();

// ── Freshness ───────────────────────────────────────────────────────────────
function isStale(s, now = Date.now()) {
  const timestamp = Date.parse(s.generated_at);
  return !Number.isFinite(timestamp) || timestamp > now + 5000 || now - timestamp > s.stale_after_s * 1000;
}
function freshProvider(p, s) {
  if (s.fixture || problem || isStale(s) || p.observed_at == null) return false;
  const t = Date.parse(p.observed_at);
  return t <= Date.now() + 5000 && Date.now() - t <= s.stale_after_s * 1000;
}
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function updateFreshness() {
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
}
function updateAutoRefresh() {
  const button = $("auto-refresh");
  button.disabled = source !== "runtime";
  button.setAttribute("aria-pressed", String(source === "runtime" && autoRefresh));
  setText($("auto-refresh-status"), source === "fixture" ? "Automatisch verversen: niet actief in voorbeeldmodus."
    : source === "runtime" ? (autoRefresh ? "Automatisch verversen: aan · elke 5 seconden" : "Automatisch verversen: gepauzeerd · handmatig verversen blijft mogelijk") : "Bron laden…");
}

// ── Rendering ───────────────────────────────────────────────────────────────
const context = () => ({snapshot, source, problem, evaluation, security});
function renderDerived() {
  views.renderLadder(context());
  views.renderSettlementSteps(context());
}
function render(s) {
  network.render(s);
  views.renderRouteOverview(s);
  views.renderStatusFacts(s, !problem && !isStale(s));
  views.renderOrganisations(s);
  views.renderUtilisation(s);
  views.renderShares(s);
  views.renderCounts(s);
  views.renderDetails(s, filter);
  views.renderErrors(s);
  renderDerived();
  updateFreshness();
}
function renderUnknown() {
  network.clear();
  views.renderUnknown();
  renderDerived();
  updateFreshness();
}

// ── Data ────────────────────────────────────────────────────────────────────
async function refresh() {
  if (loading) return;
  loading = true; $("refresh").disabled = true; updateFreshness();
  try {
    if (source === null) {
      const config = await fetch("/api/config", {cache: "no-store"});
      if (!config.ok) throw Error("Bronconfiguratie onbereikbaar");
      source = (await config.json()).source; updateAutoRefresh();
    }
    const response = await fetch("/api/snapshot", {cache: "no-store"});
    const payload = await response.json();
    if (!response.ok) throw Error(payload.error || "Snapshot niet beschikbaar");
    if (payload.source !== source || !payload.snapshot || payload.snapshot.schema_version !== "0.1.0") throw Error("Ongeldige snapshotbron of contractversie");
    const unchanged = snapshot && JSON.stringify(snapshot) === JSON.stringify(payload.snapshot);
    const recovered = Boolean(problem);
    snapshot = payload.snapshot; problem = null;
    if (unchanged && !recovered) updateFreshness(); else render(snapshot);
  } catch (e) {
    const first = !problem;
    problem = e.message || "Onbekende verbindingsfout";
    if (snapshot) { if (first) renderDerived(); updateFreshness(); } else renderUnknown();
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
  document.title = page.dataset.title + " | OneGov Inferentienetwerk";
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
$("refresh").addEventListener("click", refresh);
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
refresh();
loadOptional("/api/evaluation", "saved_simulator_reports", data => { evaluation = data; views.renderEvaluation(data); });
loadOptional("/api/security", "recorded_local_evidence", data => { security = data; views.renderSecurity(data); });
setInterval(updateFreshness, 1000);
setInterval(() => { if (source === "runtime" && autoRefresh) refresh(); }, 5000);
