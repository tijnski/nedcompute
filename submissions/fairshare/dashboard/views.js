// Page renderers. Each takes validated data and writes text nodes; derived numbers are
// limited to counting visible records and simple ratios of reported values.
import {$, MEASUREMENTS, MODES, MODE_LABELS, ORG_IDS, ORG_NAMES, REASONS, SCENARIOS, STATES, STATUSES, TIERS, UNKNOWN,
  USAGE_SOURCES, append, attemptProvenance, bar, carryBars, dl, el, empty, icon, labels, measurement, money, num, org, percent, percent0,
  provenance, providerCurrent, replace, reportedLive, shortHash, table, tag, time, tooltip} from "./lib.js";

const STATE_TONE = {completed: "good", running: "run", queued: "queue", reserved: "reserve", rejected: "bad", failed: "bad", cancelled: "muted", unknown: "warn"};
const sourceOf = s => s.fixture ? "fixture" : "runtime";
const fillOf = (s, mode) => s.fixture ? "fill-fixture" : mode === "live" ? "fill-live" : "fill-mock";
const plural = (n, one, many) => num(n) + " " + (n === 1 ? one : many);

const requestsText = n => typeof n === "number" ? plural(n, "aanvraag", "aanvragen") : UNKNOWN;

export function providerName(id, s) {
  if (id == null) return UNKNOWN;
  if (id === "greenpt-eu") return "GreenPT EU";
  const p = s.providers.find(x => x.id === id);
  return p?.owner_org ? org(p.owner_org) + " · " + id : id;
}
export const matchingRequest = (d, s) => s.requests.find(x => x.attempt_id === d.attempt_id && x.request_id === d.request_id && x.origin_org === d.origin_org);
export const attemptLabel = (r, s) => s.fixture ? "Fixture · " + r.execution_mode : reportedLive(r, s) ? "Live gemeld" : r.execution_mode === "live" ? "Live ingesteld" : "Mock-runtime";
export {reportedLive};

function statusTag(p, s) {
  const node = tag(STATUSES[p.status] || UNKNOWN);
  node.dataset.providerIndex = s.providers.indexOf(p);
  return node;
}
function chartHead(title, unit, mark) {
  return append(el("div", null, "chart-head"), append(el("div"), el("h3", title), unit ? el("p", unit, "chart-unit") : null), mark);
}
function fact(label, value, sub) {
  return append(el("div", null, "fact"), el("p", label, "fact-label"), el("p", value, "fact-value"), sub ? el("p", sub, "fact-sub") : null);
}
function link(text, href) {
  const a = el("a", text);
  a.href = href;
  return a;
}

// ── Session profiles and separately recorded module results ───────────────
const PROFILE_LABELS = {federation: "Gatewayfederatie", market: "Computemarkt", confidential_audit: "Audit & privacy", combined: "Meerdere profielen · afzonderlijke grootboeken"};
function recordedTime(milliseconds) {
  const date = milliseconds == null ? null : new Date(milliseconds);
  const iso = date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
  // The summary contract permits every safe integer, beyond JavaScript Date's
  // calendar range. Preserve the exact milliseconds without inventing a date.
  const label = iso ? time(iso) : milliseconds == null ? UNKNOWN : String(milliseconds) + " ms (Unix-tijd)";
  const node = el("time", label, "recorded-at");
  if (iso) node.dateTime = iso;
  return node;
}
function recordedSource(data) {
  return append(el("p", null, "module-time"), el("span", "Vastgelegd demomoment · "), recordedTime(data.as_of_ms));
}
function renderOnce(id, signature, build) {
  const host = $(id), key = JSON.stringify(signature);
  if (host.dataset.renderKey === key) return;
  host.dataset.renderKey = key;
  build(host);
}
const moduleStateText = state => state.status === "available" ? "Vastgelegde mockrun"
  : state.status === "loading" ? "Samenvatting laden…"
  : state.status === "not_configured" ? "Niet gestart in deze sessie"
  : "Niet beschikbaar · " + (state.error || "samenvatting kon niet worden gelezen");
function modulePlaceholder(state, name) {
  return el("p", state.status === "not_configured" ? name + " is een afzonderlijk profiel en is hier niet gestart."
    : state.status === "loading" ? "De serverbron wordt gelezen."
    : "Geen bruikbare samenvatting. Vernieuwen probeert de bron opnieuw.", "sub");
}
function moduleLink(name, page) {
  return append(el("p", null, "module-link"), link(name, page));
}

export function renderModules({snapshot: s, source, problem, fresh, portal, configProblem, modules}) {
  const profile = $("portal-profile");
  const profileLabel = portal ? "Profiel: " + PROFILE_LABELS[portal.profile] : configProblem ? "Profiel niet beschikbaar" : "Profiel laden…";
  if (profile.textContent !== profileLabel) profile.textContent = profileLabel;
  renderOnce("module-federation", [s?.run_id, s?.generated_at, s?.organisations.length, s?.requests.length, source, problem, fresh], () => {
    const status = $("federation-status");
    status.textContent = !s ? (problem ? "Niet beschikbaar · gatewaybron onbereikbaar" : "Snapshot laden…")
      : s.fixture ? "Fixture · voorbeelddata" : fresh && !problem ? "Actuele gatewaysnapshot" : "Laatste gatewaysnapshot · verouderd";
    status.className = "module-status" + (!s || s.fixture || !fresh || problem ? " warn" : "");
    replace("federation-summary", ...(s ? [dl([["Organisaties", num(s.organisations.length)], ["Zichtbare pogingen", num(s.requests.length)]], "facts-list tight"),
      append(el("p", null, "module-time"), el("span", "Snapshot · "), recordedTime(Date.parse(s.generated_at)))]
      : [el("p", "Operationele routes en capaciteit zijn nog onbekend.", "sub")]));
  });
  for (const name of ["market", "audit"]) {
    const state = modules[name], capability = portal?.capabilities[name];
    renderOnce("module-" + name, [state, capability], () => {
      const status = $(name + "-status"), at = $(name + "-as-of"), data = state.data;
      status.textContent = moduleStateText(state);
      status.className = "module-status" + (state.status === "error" ? " bad" : state.status === "available" ? "" : " warn");
      at.replaceChildren();
      if (state.status !== "available" || !data) {
        replace(name + "-summary", modulePlaceholder(state, name === "market" ? "De computemarkt" : "Audit & privacy"));
        return;
      }
      at.append(el("span", "Vastgelegd demomoment · "), recordedTime(data.as_of_ms));
      const facts = name === "market"
        ? [["Uitgegeven credits", num(data.issued)], ["Blokhoogte", num(data.height)], ["Afgewikkelde opdrachten", num(data.jobs.filter(job => job.state === "SETTLED").length) + " van " + num(data.jobs.length)]]
        : [["Blokhoogte", num(data.ledger.height)], ["Geverifieerde bewijzen", num(data.envelopes.filter(envelope => envelope.verified).length) + " van " + num(data.envelopes.length)],
          ["Vrijgegeven organisaties", num(data.streams.filter(stream => stream.disclosure !== null).length) + " van " + num(data.streams.length)]];
      replace(name + "-summary", dl(facts, "facts-list tight"),
        capability?.retention_clock === "injected_demo" ? el("p", "Bewaarstatus met gesimuleerde klok.", "sub") : null,
        moduleLink(name === "market" ? "Computemarkt bekijken" : "Audit & privacy bekijken", capability.page));
    });
  }
  const market = modules.market;
  renderOnce("market-settlement", [market, portal?.capabilities.market], host => {
    const heading = el("h3", "Computemarkt · fictieve credits");
    if (market.status !== "available" || !market.data) {
      host.replaceChildren(heading, el("p", moduleStateText(market), "module-status"), modulePlaceholder(market, "De computemarkt"));
      return;
    }
    const data = market.data;
    host.replaceChildren(heading, recordedSource(data),
      el("p", "De afzonderlijke marktadministratie meldt " + num(data.issued) + " uitgegeven credits en " + num(data.jobs.filter(job => job.state === "SETTLED").length) + " afgewikkelde opdrachten van " + num(data.jobs.length) + ". Credits zijn fictieve rekeneenheden; deze saldi worden niet opgeteld bij de EUR-kosten hierboven.", "sub"),
      table("Creditposities in het vastgelegde marktresultaat", ["Organisatie", "Beschikbare credits"], Object.entries(data.balances).map(([id, balance]) => [org(id), num(balance)]), {rowHeaders: true, numeric: [1]}),
      moduleLink("Computemarkt bekijken", portal.capabilities.market.page));
  });
  const audit = modules.audit;
  renderOnce("audit-integration", [audit, portal?.capabilities.audit], host => {
    const intro = el("p", "Dit profiel gebruikt zero-knowledge-bewijzen voor verbruiksadministratie op een eigen grootboek. Het staat los van de native receiptcheckpoints hierboven.", "sub");
    if (audit.status !== "available" || !audit.data) {
      host.replaceChildren(el("p", moduleStateText(audit), "module-status"), intro, modulePlaceholder(audit, "Audit & privacy"));
      return;
    }
    const data = audit.data;
    host.replaceChildren(recordedSource(data), intro,
      dl([["Blokhoogte", num(data.ledger.height)], ["Geverifieerde bewijzen", num(data.envelopes.filter(envelope => envelope.verified).length) + " van " + num(data.envelopes.length)]], "facts-list"),
      portal.capabilities.audit.retention_clock === "injected_demo" ? el("p", "De bewaartermijn is gedemonstreerd met een gesimuleerde klok. De vastgelegde bewaarmelding is geen actuele acceptatie- of verwijderstatus.", "note") : null,
      el("p", "Versleutelde gegevens per opdracht staan in de beheerde auditkluis en registraradministratie. De bewaartermijn wist niet automatisch runtimekopieën of exports. Optioneel legt het auditgrootboek een commitment vast op een versleutelde kopie per afgesloten periode; de validators bewaren die kopie naast het grootboek en wissen haar op de vervaldatum. Er staat geen versleutelde inhoud in een blok.", "note"),
      moduleLink("Audit & privacy bekijken", portal.capabilities.audit.page));
  });
}

// ── Overzicht ──────────────────────────────────────────────────────────────
export function renderStatusFacts(s, fresh) {
  const local = s.providers.filter(p => p.kind === "organisation");
  const gp = s.providers.find(p => p.id === "greenpt-eu");
  const observed = local.filter(p => providerCurrent(p, s, fresh));
  const unique = new Set(s.requests.map(r => JSON.stringify([r.origin_org, r.request_id])));
  const qualifier = s.fixture ? " · fixture" : fresh ? "" : " · niet actueel";
  replace("status-facts",
    fact("Routeermodus", s.routing_mode, "Beleid " + s.policy_version),
    fact("Organisaties met record", num(s.organisations.length) + " van " + num(ORG_IDS.length), "Elk met een eigen gateway"),
    fact("Actueel als gereed gemeld", s.fixture ? "Niet van toepassing" : !fresh || !observed.length ? "Niet bevestigd" : num(observed.filter(p => p.status === "ready").length),
      s.fixture || !fresh ? "Lokale aanbieders" + qualifier : num(observed.length) + " van " + num(local.length) + " lokale aanbieders recent waargenomen; overige onbekend"),
    fact("GreenPT EU", gp ? STATUSES[gp.status] || UNKNOWN : UNKNOWN,
      gp ? "Modus " + gp.execution_mode + (s.fixture ? " · fixture" : providerCurrent(gp, s, fresh) ? " · actueel gemeld" : " · niet actueel bevestigd") : "Geen providerrecord"),
    fact("Zichtbare pogingen", num(s.requests.length), plural(unique.size, "unieke aanvraag", "unieke aanvragen")),
    fact("Beslisrecords", num(s.decisions.length), plural(s.decisions.filter(d => !d.allowed).length, "weigering", "weigeringen")));
}

export function renderLadder({snapshot: s, source, problem, fresh, evaluation, security}) {
  const rows = [];
  const item = (kind, title, meaning, state, on, href, linkText) => {
    const li = el("li", null, "rung" + (on ? " is-on" : ""));
    append(li, append(el("div", null, "rung-level"), provenance(kind, title)),
      el("p", meaning, "rung-meaning"),
      append(el("p", null, "rung-state"), on ? icon("check") : icon("info"), el("span", state)),
      link(linkText, href));
    rows.push(li);
  };
  item("fixture", "Fixture", "Synthetische voorbeelddata. Laat zien hoe het portaal werkt.",
    source === "fixture" ? (s ? "Geladen. Dit is wat u nu ziet." : "Gekozen bron, maar nog geen snapshot.") : source === "runtime" ? "Niet in gebruik. Het portaal leest de runtime." : "Bron nog niet vastgesteld.",
    source === "fixture" && Boolean(s), "/", "Netwerk bekijken");
  const evalOk = evaluation?.source === "saved_simulator_reports" && !evaluation.error;
  item("simulation", "Simulatie", "Opgeslagen offline simulaties van drie routeermodi op dezelfde workload.",
    evalOk ? plural(evaluation.scenarios.length, "scenario", "scenario's") + " ingeladen, uitgevoerde code " + shortHash(evaluation.commit_sha) + "."
      : evaluation?.error ? "Rapporten geweigerd: " + evaluation.error + "."
      : "Geen rapporten ingeladen. Zichtbaar is een vaste overname van een eerdere basislijn.",
    evalOk, "/capaciteit#comparison", "Scenario's vergelijken");
  const mock = s && source === "runtime" ? s.requests.filter(r => r.execution_mode === "mock").length : 0;
  item("mock", "Mock-runtime", "Echte gateways en echte toelating; de modeluitvoering is nagebootst.",
    source !== "runtime" ? "Niet verbonden. Start het portaal met een runtime-URL."
      : !s ? "Runtime gekozen, maar geen bruikbare snapshot."
      : problem || !fresh ? "Laatste snapshot is verouderd; " + plural(mock, "poging", "pogingen") + " in mock-modus."
      : "Actuele snapshot. " + plural(mock, "poging", "pogingen") + " in mock-modus.",
    source === "runtime" && Boolean(s) && fresh && !problem && mock > 0, "/routering", "Routebeslissingen bekijken");
  const live = s && source === "runtime" ? s.requests.filter(r => reportedLive(r, s)).length : 0;
  item("live", "Live gemeld", "Een afgeronde poging met een door de producer gemelde providerrespons.",
    source !== "runtime" ? "Geen. Een fixture kan geen live bewijs bevatten."
      : live ? plural(live, "afgeronde poging", "afgeronde pogingen") + " met gemelde providerrespons" + (fresh && !problem ? " in deze snapshot. " : " in de laatste, verouderde snapshot. ") + "Niet onafhankelijk geverifieerd."
      : "Geen live providerrespons gemeld.",
    live > 0, "/verrekening", "Tokens en kosten bekijken");
  const secOk = security?.source === "recorded_local_evidence" && !security.error;
  const side = el("li", null, "rung rung-side" + (secOk ? " is-on" : ""));
  append(side, append(el("div", null, "rung-level"), provenance("recorded", "Opgenomen testbewijs")),
    el("p", "Naast de ladder: beveiligingstests die los van de runtime zijn uitgevoerd.", "rung-meaning"),
    append(el("p", null, "rung-state"), secOk ? icon("check") : icon("info"),
      el("span", secOk ? "Ingeladen; hashes komen overeen met het manifest." : security?.error ? "Geweigerd: " + security.error + "." : "Niet ingeladen.")),
    link("Bewijs bekijken", "/veiligheid#security-evidence"));
  replace("evidence-ladder", ...rows, side);
}

export function renderRouteOverview(s) {
  if (!s.decisions.length) { replace("route-overview", empty("Geen beslisrecords ontvangen; toegestane routes onbekend.")); return; }
  const destinations = [...ORG_IDS, "greenpt-eu", "other", "none"];
  const destLabel = {...ORG_NAMES, "greenpt-eu": "GreenPT EU", other: "Overig / onbekend", none: "Geen bestemming"};
  const destination = id => {
    if (id === null) return "none";
    if (id === "greenpt-eu") return id;
    const owner = s.providers.find(p => p.id === id)?.owner_org;
    return Object.hasOwn(ORG_NAMES, owner) ? owner : "other";
  };
  const matrix = new Map();
  const record = (origin, dest, type) => {
    const key = origin + "|" + dest;
    if (!matrix.has(key)) matrix.set(key, {chosen: 0, excluded: 0, denied: 0});
    matrix.get(key)[type]++;
  };
  for (const d of s.decisions) {
    if (d.allowed && d.selected_provider_id !== null) record(d.origin_org, destination(d.selected_provider_id), "chosen");
    if (!d.allowed) record(d.origin_org, destination(d.selected_provider_id), "denied");
    // Deduplicate repeated destination groups within one decision. A group represents decision records, not provider counts.
    for (const dest of new Set(d.excluded_provider_ids.map(destination))) record(d.origin_org, dest, "excluded");
  }
  const visibleDest = destinations.filter(d => d !== "other" && d !== "none" || [...matrix.keys()].some(k => k.endsWith("|" + d)));
  const rows = ORG_IDS.map(origin => [ORG_NAMES[origin], ...visibleDest.map(dest => {
    const v = matrix.get(origin + "|" + dest);
    if (!v) return el("span", "Niet gemeld", "matrix-empty");
    const cell = el("div", null, "matrix-cell");
    if (v.chosen) cell.append(tag(num(v.chosen) + " gekozen", "info"));
    if (v.excluded) cell.append(tag(num(v.excluded) + " uitgesloten", "bad"));
    if (v.denied) cell.append(tag(num(v.denied) + " geweigerd", "bad"));
    return cell;
  })]);
  replace("route-overview", table("Gemelde routes", ["Herkomst → bestemming", ...visibleDest.map(d => destLabel[d])], rows, {rowHeaders: true}));
}

// ── Organisaties ───────────────────────────────────────────────────────────
function providerDetail(p, s) {
  const c = p.capacity, v = c.outstanding_work_units, max = c.limit_work_units;
  const box = el("div", null, "provider");
  const meter = bar({value: v, max, label: "Uitstaand werk " + num(v) + " van " + num(max) + " referentiewerkeenheden bij " + p.id, fill: fillOf(s, p.execution_mode)});
  meter.dataset.barKey = "org:" + p.id;
  append(box,
    append(el("div", null, "provider-head"), append(el("h4"), icon(p.kind === "commercial" ? "cloud" : "chip"), el("span", p.id)), statusTag(p, s)),
    meter,
    append(el("p", null, "provider-value"), el("strong", num(v) + " / " + num(max) + " RWU"), el("span", "uitstaand / limiet · " + measurement(c.measurement_source))),
    typeof v === "number" && typeof max === "number" && v > max ? el("p", "Boven gemelde limiet", "sub") : null,
    dl([["Wachtrij", requestsText(p.queued_requests)], ["In uitvoering", requestsText(p.in_flight_requests)]], "inline-facts"));
  const more = el("details", null, "disclosure");
  append(more, el("summary", "Technische details"),
    dl([["Fysieke GPU's", num(c.physical_gpu_count)], ["Budget resterend", money(p.budget_remaining_eur)], ["Regio", labels(p.region)],
      ["Modus", p.execution_mode + (s.fixture ? " · fixture" : "")], ["Model", labels(p.model_id)], ["Waargenomen", time(p.observed_at)]], "facts-list"));
  box.append(more);
  return box;
}
function routeCounts(id, s) {
  const count = {local: 0, fed: 0, eu: 0, other: 0, denied: 0, received: 0};
  for (const d of s.decisions) {
    const provider = s.providers.find(p => p.id === d.selected_provider_id);
    const owner = d.selected_provider_id === "greenpt-eu" ? "eu" : provider?.owner_org ?? null;
    if (d.origin_org === id) {
      if (!d.allowed) count.denied++;
      else if (d.selected_provider_id !== null) count[owner === "eu" ? "eu" : owner === id ? "local" : owner ? "fed" : "other"]++;
    } else if (d.allowed && owner === id) count.received++;
  }
  return count;
}
export function renderOrganisations(s) {
  carryBars($("page-organisaties"), () => {
    const profiles = ORG_IDS.map(id => {
      const record = s.organisations.find(o => o.id === id);
      const article = el("article", null, "profile");
      article.id = "org-" + id;
      const head = append(el("div", null, "profile-head"), el("h3", record ? record.label : ORG_NAMES[id] + " · onbekend"),
        append(el("p", null, "gateway"), icon("gateway"), el("span", "Eigen gateway beslist over toelating")));
      const c = routeCounts(id, s);
      const routes = append(el("div", null, "profile-routes"), el("h4", "Gemelde routes"),
        dl([["Lokale route gekozen", num(c.local)], ["Naar een andere organisatie", num(c.fed)], ["Naar de EU-cloud", num(c.eu)],
          ...(c.other ? [["Overige bestemming", num(c.other)]] : []), ["Geweigerd als herkomst", num(c.denied)], ["Gekozen door anderen", num(c.received)]], "facts-list tight"),
        el("p", "Beslisrecords in deze snapshot, geen verkeersvolume.", "sub"));
      const providers = el("div", null, "profile-providers");
      if (record) {
        const local = s.providers.filter(p => record.local_provider_ids.includes(p.id) && p.owner_org === id);
        for (const p of local) providers.append(providerDetail(p, s));
        if (!local.length) providers.append(empty("Lokale capaciteit onbekend; geen providerrecord."));
      } else providers.append(empty("Geen organisatierecord ontvangen."));
      return append(article, head, routes, providers);
    });
    replace("org-profiles", ...profiles);
    const external = [];
    const gp = s.providers.find(p => p.id === "greenpt-eu");
    const cloud = (p, name, note) => {
      const article = el("article", null, "profile");
      const head = append(el("div", null, "profile-head"), el("h3", name),
        append(el("p", null, "gateway"), icon("cloud"), el("span", note)));
      const received = s.decisions.filter(d => d.allowed && d.selected_provider_id === (p?.id ?? "greenpt-eu")).length;
      const excluded = s.decisions.filter(d => d.excluded_provider_ids.includes(p?.id ?? "greenpt-eu")).length;
      const routes = append(el("div", null, "profile-routes"), el("h4", "Gemelde routes"),
        dl([["Gekozen als bestemming", num(received)], ["Uitgesloten als bestemming", num(excluded)]], "facts-list tight"),
        el("p", name === "GreenPT EU" ? (s.fixture ? "Geen live connectiviteit geverifieerd." : "Een live modus alleen bewijst geen geslaagde provideroproep.") : "Beslisrecords in deze snapshot.", "sub"));
      const providers = el("div", null, "profile-providers");
      providers.append(p ? providerDetail(p, s) : empty("Geen GreenPT-providerrecord. Verbinding onbekend."));
      return append(article, head, routes, providers);
    };
    external.push(cloud(gp, "GreenPT EU", "EU-cloud · verplichte adapter"));
    for (const p of s.providers.filter(x => x.kind === "commercial" && x.id !== "greenpt-eu")) external.push(cloud(p, p.id, "Commerciële aanbieder"));
    replace("external-profiles", ...external);
  });
}

// ── Capaciteit ─────────────────────────────────────────────────────────────
export function renderUtilisation(s) {
  const host = $("utilisation-chart");
  carryBars(host, () => {
    if (!s.providers.length) { host.replaceChildren(empty("Geen providerrecords; benutting onbekend.")); return; }
    const limits = s.providers.map(p => p.capacity.limit_work_units).filter(v => typeof v === "number");
    const scale = Math.max(...limits, 0);
    const rows = el("div", null, "bar-rows");
    for (const p of s.providers) {
      const c = p.capacity, v = c.outstanding_work_units, max = c.limit_work_units;
      const known = typeof v === "number" && typeof max === "number" && max > 0;
      const meter = bar({value: v, max, label: "Uitstaand werk " + num(v) + " van " + num(max) + " referentiewerkeenheden bij " + p.id, fill: fillOf(s, p.execution_mode)});
      meter.dataset.barKey = "util:" + p.id;
      // The track is as long as the provider's limit relative to the largest limit.
      const track = el("div", null, "bar-scale");
      track.style.inlineSize = (known && scale ? Math.max(4, max / scale * 100) : 100) + "%";
      track.append(meter);
      rows.append(append(el("div", null, "bar-row"),
        append(el("p", null, "bar-label"), el("strong", p.owner_org ? org(p.owner_org) : p.id === "greenpt-eu" ? "GreenPT EU" : p.id), el("span", p.id)),
        track,
        append(el("p", null, "bar-value"), el("strong", known ? percent0(v / max) : UNKNOWN), el("span", num(v) + " / " + num(max) + " RWU"))));
    }
    host.replaceChildren(
      chartHead("Uitstaand werk ten opzichte van de limiet", "Referentiewerkeenheden (RWU)", provenance(sourceOf(s), s.fixture ? "Fixture" : "Runtime-snapshot")),
      rows,
      el("p", "Bron: snapshot " + s.run_id + ". De lengte van elke balk is de gemelde limiet; de vulling is het uitstaande werk. Geen gemeten GPU-bezetting.", "chart-source"));
  });
}

export function renderShares(s) {
  const columns = ["Organisatie", "Klasse", "Gewicht", "Gereserveerd (RWU)", "Waarvan actief geleend (RWU)", "Afgerond in rekenvenster (RWU)", "Herkomst"];
  replace("share-data", table("Fair-sharegegevens", columns, s.shares.map(x => [org(x.org_id), x.tier, num(x.weight), num(x.reserved_work_units), num(x.borrowed_work_units), num(x.served_work_units), measurement(x.measurement_source) + (s.fixture ? " · fixture" : " · uitvoeringsmodus onbekend")]), {numeric: [2, 3, 4, 5]}));
  const host = $("share-chart");
  if (!s.shares.length) { host.replaceChildren(empty("Geen fair-sharerecords in deze snapshot.")); return; }
  // Borrowed work counts active reservations; served work counts completed work in
  // the gateway's accounting window. They are separate measures, never a stack.
  const fields = [
    ["reserved_work_units", "Gereserveerd", "share-reserved"],
    ["borrowed_work_units", "Waarvan actief geleend", "share-borrowed"],
    ["served_work_units", "Afgerond in rekenvenster", "share-served"],
  ];
  const scale = Math.max(1, ...s.shares.flatMap(x => fields.map(([field]) => x[field] ?? 0)));
  const body = el("div", null, "share-groups");
  for (const tier of Object.keys(TIERS)) {
    const group = s.shares.filter(x => x.tier === tier);
    if (!group.length) continue;
    const total = group.reduce((n, x) => n + x.weight, 0);
    const organisations = el("div", null, "share-measures");
    for (const x of group) {
      const rows = el("div", null, "bar-rows compact");
      for (const [field, label, fill] of fields) {
        rows.append(append(el("div", null, "bar-row"), el("p", label, "bar-label"),
          bar({value: x[field], max: scale, label: org(x.org_id) + ": " + label.toLowerCase() + " " + num(x[field]) + " RWU", fill: s.fixture ? "fill-fixture" : fill}),
          append(el("p", null, "bar-value"), el("strong", num(x[field]) + " RWU"))));
      }
      organisations.append(append(el("div", null, "share-organisation"),
        append(el("div", null, "chart-head"), el("h5", org(x.org_id)), el("p", "Gewicht " + num(x.weight) + " · " + percent0(x.weight / total) + " van de gewichten in deze klasse", "sub")), rows));
    }
    body.append(append(el("div", null, "share-group"), el("h4", "Serviceklasse " + TIERS[tier].toLowerCase()), organisations));
  }
  host.replaceChildren(
    chartHead("Reserveringen en afgerond werk per organisatie", "Afzonderlijke waarden in referentiewerkeenheden (RWU)", provenance(sourceOf(s))),
    body,
    el("p", "Bron: snapshot " + s.run_id + ". Actief geleend werk is onderdeel van gereserveerd werk. Afgerond werk is de teller van het rekenvenster; de venstergrenzen worden niet geleverd. De drie waarden worden niet opgeteld.", "chart-source"));
}

export function renderCounts(s) {
  const unique = new Set(s.requests.map(r => JSON.stringify([r.origin_org, r.request_id])));
  const total = s.requests.length;
  const strip = el("div", null, "state-strip");
  strip.setAttribute("role", "img");
  const parts = [];
  for (const [state, title] of Object.entries(STATES)) {
    const n = s.requests.filter(r => r.state === state).length;
    if (!n) continue;
    const part = el("span", null, "state-part tone-" + STATE_TONE[state] + (s.fixture ? " fill-fixture" : ""));
    part.style.flexGrow = String(n);
    tooltip(part, [title, plural(n, "poging", "pogingen") + " van " + num(total)]);
    strip.append(part);
    parts.push(num(n) + " " + title.toLowerCase());
  }
  strip.setAttribute("aria-label", total ? "Pogingen naar toestand: " + parts.join(", ") : "Geen pogingrecords");
  const list = el("div", null, "count-list");
  const count = (value, label, tone) => append(el("div", null, "count" + (tone ? "" : " total")), tone ? el("span", null, "key tone-" + tone) : null, el("strong", value), el("span", label));
  list.append(count(num(unique.size), "Zichtbare unieke aanvragen"), count(num(total), "Zichtbare pogingrecords"));
  for (const [state, title] of Object.entries(STATES)) list.append(count(num(s.requests.filter(r => r.state === state).length), title + " · pogingen", STATE_TONE[state]));
  replace("counts",
    chartHead("Pogingen naar toestand", total ? plural(total, "pogingrecord", "pogingrecords") + " in deze snapshot" : "Geen pogingrecords in deze snapshot", provenance(sourceOf(s), s.fixture ? "Fixture" : "Runtime-snapshot")),
    total ? strip : null, list);
  $("work-note").textContent = "Tellers betreffen uitsluitend zichtbare records (geen volledig aangeboden workload). Aangeboden referentiewerk, resterend totaal en tijdigheid: onbekend. Onbekende uitkomsten kunnen nog reserveringen vasthouden.";
}

// ── Routering, pogingen, verrekening ───────────────────────────────────────
function record(summaryParts, body, cls = "") {
  const article = el("article", null, "record" + (cls ? " " + cls : ""));
  const details = el("details");
  const summary = el("summary");
  append(summary, ...summaryParts, icon("chevron", "record-chevron"));
  append(details, summary, append(el("div", null, "record-body"), ...body));
  article.append(details);
  return article;
}
function lifecycle(r) {
  const steps = [["Gereserveerd", r.reserved_at], ["Gestart", r.started_at], ["Geëindigd", r.finished_at]];
  const list = el("ol", null, "lifecycle");
  for (const [name, at] of steps) list.append(append(el("li", null, at == null ? "is-open" : "is-done"), el("strong", name), el("span", at == null ? "Geen tijdstip" : time(at))));
  return list;
}
export function renderDetails(s, filter) {
  const passesOrigin = id => !filter.origin || filter.origin === id;
  const passesMode = mode => !filter.mode || filter.mode === (mode || "unknown");
  const requests = s.requests.filter(r => passesOrigin(r.origin_org) && passesMode(r.execution_mode));
  const decisions = s.decisions.filter(d => passesOrigin(d.origin_org) && passesMode(matchingRequest(d, s)?.execution_mode));
  const label = filter.origin ? org(filter.origin) : "Alle organisaties";
  const mode = filter.mode === "unknown" ? "onbekende modus" : filter.mode || "alle modi";
  $("filter-summary").textContent = label + " · " + mode + " · " + requests.length + " van " + s.requests.length + " pogingrecords";
  $("route-filter-summary").textContent = label + " · " + mode + " · " + decisions.length + " van " + s.decisions.length + " beslisrecords";

  const decisionRows = decisions.map(d => {
    const p = s.providers.find(x => x.id === d.selected_provider_id), r = matchingRequest(d, s);
    let kind = UNKNOWN, key = "other";
    if (d.selected_provider_id === "greenpt-eu") { kind = "EU-cloud"; key = "eu"; }
    else if (p?.owner_org) { const local = p.owner_org === d.origin_org; kind = local ? "Lokaal" : "Rechtstreekse federatie"; key = local ? "local" : "fed"; }
    const to = d.selected_provider_id == null ? "Geen bestemming bevestigd" : providerName(d.selected_provider_id, s);
    const route = append(el("span", null, "record-route"), el("span", null, "key key-" + (d.allowed ? key : "denied")),
      append(el("span", null, "route-line"), el("strong", org(d.origin_org)), icon(d.allowed ? "arrow" : "block"), el("strong", to)));
    route.setAttribute("role", "group");
    route.setAttribute("aria-label", "Van " + org(d.origin_org) + " naar " + to);
    return record([route,
      append(el("span", null, "record-meta"), el("span", d.allowed ? kind : "Niet toegelaten"), el("span", REASONS[d.reason_code] || d.reason_code)),
      tag(d.allowed ? "Toegestaan" : "Geweigerd", d.allowed ? "info" : "bad")],
    [el("p", "Routeruitleg (eventuele verwachtingen en kosten zijn schattingen, geen TTFT of factuur): " + d.explanation, "record-explanation"),
      dl([["Aanvraag", d.request_id], ["Poging", d.attempt_id], ["Redencode", (REASONS[d.reason_code] || d.reason_code) + " (" + d.reason_code + ")"],
        ["Modus", r ? attemptLabel(r, s) : UNKNOWN],
        ["Uitgesloten", d.excluded_provider_ids.length ? d.excluded_provider_ids.map(id => providerName(id, s)).join(", ") : "Geen gemeld"],
        ["Overige toegelaten bestemmingen", "Onbekend (niet geleverd)"]], "facts-list")]);
  });
  replace("decisions", ...(decisionRows.length ? decisionRows : [empty(s.decisions.length ? "Geen routingbeslissingen voor dit filter." : "Geen routingbeslissingen gemeld.")]));

  const requestRows = requests.map(r => {
    const live = reportedLive(r, s);
    const tone = r.state === "rejected" || r.state === "failed" ? "bad" : r.state === "unknown" ? "warn" : r.state === "completed" ? "info" : "";
    return record([
      append(el("span", null, "record-route"), append(el("span", null, "route-line"), el("strong", r.request_id))),
      append(el("span", null, "record-meta"), el("span", org(r.origin_org) + " → " + providerName(r.provider_id, s)), el("span", r.data_class + " / " + r.tier)),
      tag(STATES[r.state] || UNKNOWN, tone)],
    [append(el("p", null, "record-explanation"), provenance(attemptProvenance(r, s), attemptLabel(r, s)),
        el("span", measurement(r.measurement_source) + (live ? " · live providerrespons gemeld (producer)" : ""), "sub")),
      lifecycle(r),
      dl([["Poging", r.attempt_id], ["Reden", REASONS[r.reason_code] || r.reason_code], ["Beleid", r.policy_version], ["Modelprofiel", r.model_profile], ["Model", labels(r.model_id)],
        ["Reservering", num(r.reserved_work_units, " RWU")], ["Geschatte input", num(r.input_tokens_estimate, " tokens")], ["Max. output", num(r.max_output_tokens, " tokens")], ["Deadline", time(r.deadline)]], "facts-list")]);
  });
  replace("requests", ...(requestRows.length ? requestRows : [empty(s.requests.length ? "Geen pogingrecords voor dit filter." : "Geen pogingrecords ontvangen.")]));

  replace("usage-summary",
    fact("Pogingen in dit filter", num(requests.length), "van " + num(s.requests.length) + " in de snapshot"),
    fact("Met gemeld kostbedrag", num(requests.filter(r => typeof r.usage.cost_eur === "number").length), "Onbekend is geen nul"),
    fact("Tokens door provider gemeld", num(requests.filter(r => r.usage.usage_source === "provider_reported").length), "Overige: geschat of niet beschikbaar"),
    fact("Opgeteld bedrag", "Niet afgeleid", "Geen totaal zonder volledige kostenbron"));
  replace("usage-data",
    table("Token- en kostengegevens", ["Poging / modus", "Input geschat", "Input werkelijk", "Output werkelijk", "Bron tokens", "Kosten (EUR)", "Tariefversie"],
      requests.map(r => [r.attempt_id + " / " + (s.fixture ? "fixture · " : "") + r.execution_mode, num(r.input_tokens_estimate), num(r.usage.input_tokens_actual), num(r.usage.output_tokens_actual), USAGE_SOURCES[r.usage.usage_source] || UNKNOWN, num(r.usage.cost_eur), labels(r.usage.tariff_version)]),
      {numeric: [1, 2, 3, 5], emptyMessage: s.requests.length ? "Geen token- of kostengegevens voor dit filter." : "Geen pogingrecords in deze snapshot."}),
    el("p", "Kostengrondslag: gerapporteerd kostbedrag + tariefversie. Het contract heeft geen afzonderlijke kostenbron; tokenbron is niet automatisch kostenbron. Geen totaal of verrekening afgeleid.", "note"));
}

export function renderSettlementSteps({snapshot: s, security, fresh}) {
  const hybrid = runtimeProfile(s);
  const secOk = security?.source === "recorded_local_evidence" && !security.error;
  const withCost = s ? s.requests.filter(r => typeof r.usage.cost_eur === "number").length : 0;
  const step = (title, text, mark, on) => append(el("li", null, "step" + (on ? " is-on" : "")), el("h3", title), append(el("p", null, "step-state"), mark), el("p", text));
  replace("settlement-steps",
    step("Verbruik gemeld", s ? plural(withCost, "poging", "pogingen") + " van " + num(s.requests.length) + " met een gemeld kostbedrag in deze snapshot." : "Geen snapshot.",
      s ? provenance(sourceOf(s), s.fixture ? "Fixture" : "Runtime-snapshot") : provenance("none", "Onbekend"), withCost > 0),
    step("Receipt ondertekend", hybrid ? "Zie Veiligheid voor het aantal gemelde receipts. De snapshot bevat geen receipt per poging."
      : secOk ? "Receiptcontrole is afzonderlijk getest met synthetische gegevens." : "Geen receiptbewijs ingeladen.",
      hybrid ? provenance("runtime", fresh ? "Gemeld in actuele runtime-snapshot" : "Gemeld in verouderde runtime-snapshot")
        : provenance(secOk ? "recorded" : "none", secOk ? "Getest buiten de runtime" : "Niet beschikbaar"), Boolean(hybrid || secOk)),
    step("Vastgelegd in auditlog", hybrid ? "Zie Veiligheid voor de gemelde checkpointdekking. De snapshot bevat geen controleerbaar bewijs per receipt."
      : secOk && security.audit ? "Een checkpoint met " + num(security.audit.quorum.participating_audit_nodes) + " van " + num(security.audit.quorum.configured_audit_nodes) + " handtekeningen is afzonderlijk getest." : "Geen controleerbaar checkpoint ingeladen.",
      hybrid ? provenance("runtime", fresh ? "Gemeld in actuele runtime-snapshot" : "Gemeld in verouderde runtime-snapshot")
        : provenance(secOk && security.audit ? "recorded" : "none", secOk && security.audit ? "Getest buiten de runtime" : "Niet beschikbaar"), Boolean(hybrid || secOk && security.audit)),
    step("Verrekend tussen organisaties", "De gatewaysnapshot bevat geen afgewikkelde posities. Het afzonderlijke marktprofiel hieronder heeft een eigen creditadministratie.", provenance("none", "Niet geleverd door deze bron"), false));
}

// ── Veiligheid ─────────────────────────────────────────────────────────────
function runtimeProfile(s) {
  return s && !s.fixture ? s.errors.find(entry => entry.code === "security_hybrid_profile") : null;
}

export function renderRuntimeSecurity(s, fresh) {
  const profile = runtimeProfile(s);
  $("security-profile").hidden = !profile;
  const source = $("security-profile-source");
  const message = $("security-profile-message");
  const label = profile ? (fresh ? "Gemeld in actuele runtime-snapshot" : "Gemeld in laatste bekende runtime-snapshot · verouderd") : "";
  if (source.textContent !== label) source.textContent = label;
  if (message.textContent !== (profile?.message ?? "")) message.textContent = profile?.message ?? "";
}

export function renderErrors(s) {
  const profile = runtimeProfile(s);
  const errors = s.errors.filter(entry => entry !== profile);
  replace("errors", ...(errors.length ? errors.map(e => append(el("article", null, "record record-flat"),
    append(el("div", null, "record-row"), append(el("span", null, "record-route"), icon("alert"), el("strong", providerName(e.provider_id, s))), tag(e.code, "warn")),
    el("p", e.message, "record-explanation"),
    el("p", s.fixture ? "Fixture · geen runtimebewijs" : "Uitvoeringsmodus niet geleverd", "sub")))
    : [empty("Geen foutrecords gemeld; dit is geen bewijs dat alle providers gezond zijn.")]));
}

const RECEIPT_LABELS = {genuine_receipt: "Echte receipt met beide handtekeningen", tampered_receipt: "Achteraf gewijzigde receipt", replayed_receipt: "Opnieuw aangeboden receipt", missing_pq_signature: "Receipt zonder post-quantum handtekening"};
const QUORUM_LABELS = {
  hybrid_three_of_four_valid: "Drie van vier hybride handtekeningen vormen een geldig checkpoint", two_votes_rejected: "Twee handtekeningen zijn te weinig",
  duplicate_votes_rejected: "Dubbele stemmen tellen niet mee", missing_pq_rejected: "Stem zonder post-quantum handtekening geweigerd",
  expired_votes_rejected: "Verlopen stemmen geweigerd", old_vote_rejected: "Oude stem geweigerd", clock_rollback_rejected: "Teruggezette klok geweigerd",
  tampered_leaf_rejected: "Gewijzigde logregel geweigerd", invalid_prefix_proof_rejected: "Ongeldig consistentiebewijs geweigerd",
  v2_inclusion_verified: "Inclusion proof gecontroleerd", durable_vote_reused_after_restart: "Vastgelegde stem hergebruikt na herstart",
  fourth_replica_offline: "Vierde auditnode stond uit", hybrid_anchor_certificate_valid: "Hybride ankercertificaat geldig",
  legacy_anchor_preserved: "Bestaand anker ongewijzigd", legacy_certificate_still_valid: "Bestaand certificaat blijft geldig",
  legacy_semantic_replay_checked_separately: "Semantische herhaling apart gecontroleerd"};
const HANDSHAKE_LABELS = {classical_control: "Klassiek ↔ klassiek (controle)", hybrid: "Hybride ↔ hybride",
  classical_client_rejected_by_hybrid_server: "Klassieke client → hybride server", hybrid_client_rejected_by_classical_server: "Hybride client → klassieke server"};
const SIZE_LABELS = {ed25519_signature: "Ed25519-handtekening", mldsa65_signature: "ML-DSA-65-handtekening", hybrid_raw_signatures: "Beide handtekeningen samen", hybrid_json_envelope: "Hybride receipt-envelop (JSON)"};

function checklist(items) {
  const list = el("ul", null, "checklist");
  for (const [ok, text, sub] of items) list.append(append(el("li", null, ok ? "is-ok" : "is-fail"), icon(ok ? "check" : "block"), append(el("span"), el("strong", text), sub ? el("span", sub) : null)));
  return list;
}
function english(items, heading) {
  const box = el("details", null, "disclosure");
  const list = el("ul", null, "plain-list");
  list.lang = "en";
  for (const text of items) list.append(el("li", text));
  return append(box, el("summary", heading), list);
}
function hashTable(files, title) {
  return table(title, ["Bestand", "SHA-256 (eerste 16 tekens)", "Controle door dit portaal"],
    files.map(f => [f.name, append(el("code"), el("span", f.sha256.slice(0, 16) + "…")), tag(f.verified ? "Komt overeen met manifest" : "Wijkt af", f.verified ? "good" : "bad")]), {rowHeaders: true});
}
function evidenceArticle(title, iconName, mark, lead, ...body) {
  return append(el("article", null, "evidence evidence-wide"),
    append(el("div", null, "evidence-claim"), append(el("h3"), icon(iconName), el("span", title)), append(el("p", null, "evidence-state"), mark), el("p", lead)),
    append(el("div", null, "evidence-body"), ...body));
}
export function renderSecurity(data) {
  const fallback = $("security-default");
  if (!data || data.source === "not_configured") {
    fallback.hidden = false;
    replace("security-output", el("p", "Geen beveiligingsbewijs ingeladen. Start het portaal met een lokale kopie van het bewijs om het hier te tonen.", "note"));
    return;
  }
  if (data.error) {
    fallback.hidden = false;
    replace("security-output", el("div", "Beveiligingsbewijs geweigerd · " + data.error + " · Geen bewijs getoond.", "notice bad block"));
    return;
  }
  fallback.hidden = true;
  const {pq, audit} = data;
  const mark = () => provenance("recorded", "Opgenomen testbewijs · synthetisch");
  const receipts = evidenceArticle("Ondertekende receipts", "receipt", mark(),
    "Een receipt is een verbruiksclaim die de uitvoerende gateway ondertekent met twee handtekeningen: klassiek (Ed25519) en post-quantum (ML-DSA-65). Beide moeten kloppen.",
    checklist(pq.receipts.cases.map(c => [true, RECEIPT_LABELS[c.id] || c.id, c.accepted ? "Geaccepteerd" : "Geweigerd · " + c.reason])),
    el("p", "Deze test toont receiptcontrole. Een receipt kan de afzender en de integriteit van de claim staven. De kwaliteit van het modelantwoord valt buiten die controle.", "note"));

  const articles = [receipts];
  if (audit) {
    const q = audit.quorum, nodes = el("div", null, "quorum");
    nodes.setAttribute("role", "img");
    nodes.setAttribute("aria-label", num(q.participating_audit_nodes) + " van " + num(q.configured_audit_nodes) + " auditnodes ondertekenden het checkpoint");
    for (let i = 0; i < q.configured_audit_nodes; i++) nodes.append(append(el("span", null, "quorum-node" + (i < q.participating_audit_nodes ? " is-signed" : "")), i < q.participating_audit_nodes ? icon("check") : null));
    const passed = q.cases.filter(c => c.passed).length;
    const cases = el("details", null, "disclosure");
    append(cases, el("summary", "Alle " + num(q.cases.length) + " gecontroleerde gevallen"), checklist(q.cases.map(c => [c.passed, QUORUM_LABELS[c.id] || c.id, null])));
    articles.push(evidenceArticle("Auditlog en checkpoints", "hash", mark(),
      "Elke gebeurtenis komt in een alleen-toevoegen log. Een checkpoint is geldig als drie van de vier auditnodes dezelfde logwortel ondertekenen.",
      append(el("div", null, "quorum-row"), nodes, append(el("p"), el("strong", num(q.participating_audit_nodes) + " van " + num(q.configured_audit_nodes) + " handtekeningen"), el("span", passed === q.cases.length ? "Alle " + num(passed) + " gevallen van de demo geslaagd" : num(passed) + " van " + num(q.cases.length) + " gevallen geslaagd"))),
      dl([["Inclusion proofs gecontroleerd", num(audit.results.inclusion_proof_cases) + " gevallen"], ["Consistentiebewijzen gecontroleerd", num(audit.results.consistency_proof_cases) + " gevallen"],
        ["Logwortelprofiel", q.root_profile], ["Stemprofiel", q.vote_profile], ["Controle van het quorum", num(q.quorum_verification_ms) + " ms (één lokale meting)"], ["Omvang van drie stemmen", num(q.total_vote_wire_bytes) + " bytes"]], "facts-list"),
      cases, english(q.limitations, "Beperkingen volgens het bewijsbestand")));
  }

  const t = pq.tls, handshakes = el("div", null, "bar-rows compact");
  const totals = Object.keys(HANDSHAKE_LABELS).map(k => t[k].bytes_read + t[k].bytes_written);
  const scale = Math.max(...totals, 1);
  for (const key of Object.keys(HANDSHAKE_LABELS)) {
    const h = t[key], total = h.bytes_read + h.bytes_written;
    const meter = bar({value: total, max: scale, label: HANDSHAKE_LABELS[key] + ": " + num(total) + " bytes in de handshake", fill: h.handshake_completed ? "fill-recorded" : "fill-refused"});
    handshakes.append(append(el("div", null, "bar-row"),
      append(el("p", null, "bar-label"), el("strong", HANDSHAKE_LABELS[key]), el("span", h.handshake_completed ? "Voltooid · " + (h.negotiated_group || UNKNOWN) + (h.tls_1_3 ? " · TLS 1.3" : "") : "Geweigerd met handshake-alert")),
      meter, append(el("p", null, "bar-value"), el("strong", num(total) + " B"), el("span", h.handshake_completed ? "verzonden + ontvangen" : "afgebroken"))));
  }
  const sizes = el("div", null, "bar-rows compact"), b = pq.benchmark;
  const sizeScale = Math.max(...Object.keys(SIZE_LABELS).map(k => b.sizes_bytes[k]), 1);
  for (const key of Object.keys(SIZE_LABELS)) {
    const meter = bar({value: b.sizes_bytes[key], max: sizeScale, label: SIZE_LABELS[key] + ": " + num(b.sizes_bytes[key]) + " bytes", fill: "fill-recorded"});
    sizes.append(append(el("div", null, "bar-row"), append(el("p", null, "bar-label"), el("strong", SIZE_LABELS[key])), meter, append(el("p", null, "bar-value"), el("strong", num(b.sizes_bytes[key]) + " B"))));
  }
  const us = v => num(Math.round(v)) + " µs";
  articles.push(evidenceArticle("Post-quantum beveiliging", "shield", mark(),
    "Hybride betekent: klassieke en post-quantum cryptografie tegelijk. Een aanvaller moet beide breken. Getest tussen twee lokale processen, niet tussen gateways.",
    el("h4", "Sleuteluitwisseling in TLS 1.3"), handshakes,
    el("p", "Een hybride verbinding kost " + num(t.extra_handshake_bytes) + " bytes extra. Een klassieke en een hybride partij komen niet tot een verbinding: terugvallen op alleen klassiek is uitgesloten.", "chart-source"),
    dl([["Authenticatie volgens het bewijs", (() => { const span = el("span", t.authentication); span.lang = "en"; return span; })()], ["Bibliotheek", t.openssl]], "facts-list"),
    el("h4", "Omvang van handtekeningen"), sizes,
    dl([["Hybride ondertekenen (mediaan)", us(b.operations.hybrid_envelope_sign.median_us)], ["Hybride controleren (mediaan)", us(b.operations.hybrid_envelope_verify.median_us)],
      ["Alleen Ed25519 ondertekenen", us(b.operations.ed25519_sign.median_us)], ["Meting", num(b.iterations) + " herhalingen, één lokaal proces"]], "facts-list"),
    english(b.limitations, "Beperkingen van de meting volgens het bewijsbestand")));

  const verification = evidenceArticle("Controle door dit portaal", "check", provenance("recorded", "Hashes herberekend bij het opstarten"),
    "Het portaal heeft van elk bewijsbestand de SHA-256 opnieuw berekend en vergeleken met het manifest. Dat toont dat de bestanden bij het manifest horen, niet wie het manifest schreef.",
    hashTable(pq.files, "Hashcontrole post-quantum bewijs"),
    dl([["Uitgevoerde code", append(el("code"), el("span", pq.executed_code_commit))], ["Vastgelegd op", time(pq.recorded_at)],
      ["Gerichte tests geslaagd", num(pq.results.focused_tests_passed) + " · overgeslagen " + num(pq.results.skipped)], ["Volledige testsuite geslaagd", num(pq.results.full_tooling_tests_passed)],
      ["Live getest tegen GreenPT", pq.results.greenpt_live_test ? "Ja" : "Nee"], ["Productiekwalificatie", pq.results.production_qualification ? "Ja" : "Nee"]], "facts-list"),
    audit ? hashTable(audit.files, "Hashcontrole auditbewijs") : null,
    audit ? dl([["Uitgevoerde code (audit)", append(el("code"), el("span", audit.executed_code_commit))], ["Vastgelegd op", time(audit.recorded_at)],
      ["Gerichte tests geslaagd", num(audit.results.focused_tests_passed) + " · overgeslagen " + num(audit.results.skipped)]], "facts-list") : null);
  articles.push(verification);
  replace("security-output", ...articles);
}

// ── Scenariovergelijking ───────────────────────────────────────────────────
function evalMetric(row) {
  if (row?.metrics?.on_time_share != null) return percent(row.metrics.on_time_share);
  if (row?.status === "not comparable") return "Niet vergelijkbaar";
  return row?.status === "evaluated" ? UNKNOWN : "Niet beschikbaar";
}
function modeBar(share, mode, label) {
  const meter = bar({value: share, max: 1, label, fill: "mode-" + mode.replace("fair-share", "fair") + " fill-simulation"});
  return meter;
}
export function renderEvaluation(data) {
  const fallback = $("comparison-default");
  for (const cell of fallback.querySelectorAll(".cellbar[data-share]")) cell.style.inlineSize = Number(cell.dataset.share) * 100 + "%";
  if (!data || data.source === "not_configured") {
    fallback.hidden = false;
    replace("evaluation-output", el("p", "Geen afzonderlijke evaluatierapporten ingeladen. Hieronder staat een vaste overname van een eerdere basislijn.", "note"));
    return;
  }
  // Refused reports are not replaced by the older baseline figures.
  $("comparison-static").hidden = Boolean(data.error);
  if (data.error) {
    fallback.hidden = false;
    replace("evaluation-output", el("div", "Evaluatierapporten geweigerd · " + data.error + " · Geen vergelijking getoond.", "notice bad block"));
    return;
  }
  fallback.hidden = true;
  const legend = el("ul", null, "legend");
  legend.setAttribute("aria-label", "Legenda van routeermodi");
  for (const m of MODES) legend.append(append(el("li"), el("span", null, "key mode-" + m.replace("fair-share", "fair")), el("span", MODE_LABELS[m])));
  const groups = el("div", null, "scenario-groups");
  for (const sc of data.scenarios) {
    const rows = el("div", null, "bar-rows compact");
    for (const m of MODES) {
      const r = sc.modes[m], share = r?.metrics?.on_time_share;
      const text = evalMetric(r);
      rows.append(append(el("div", null, "bar-row"), append(el("p", null, "bar-label"), el("span", MODE_LABELS[m])),
        share != null ? modeBar(share, m, (SCENARIOS[sc.scenario] || sc.scenario) + ", " + MODE_LABELS[m] + ": " + text + " tijdig afgerond") : el("div", null, "bar unknown"),
        append(el("p", null, "bar-value"), share != null ? el("strong", text) : el("span", text))));
    }
    groups.append(append(el("div", null, "scenario"),
      append(el("div", null, "scenario-head"), el("h4", SCENARIOS[sc.scenario] || sc.scenario), el("p", "Beleid " + sc.policy_version + " · aangeboden " + num(sc.offered_ref_work == null ? null : Math.round(sc.offered_ref_work)) + " ref.-GPU-s", "sub")), rows));
  }
  const summary = el("details", null, "disclosure");
  append(summary, el("summary", "Scenariorapporten als tabel"),
    table("Vergelijkbare scenariorapporten", ["Scenario / beleid", "Aangeboden werk (fictieve ref.-GPU-s)", ...MODES.map(m => MODE_LABELS[m])],
      data.scenarios.map(sc => [(SCENARIOS[sc.scenario] || sc.scenario) + " · " + sc.policy_version, num(sc.offered_ref_work), ...MODES.map(m => evalMetric(sc.modes[m]))]), {rowHeaders: true, numeric: [1, 2, 3, 4]}));
  const panel = append(el("div", null, "evaluation-panel"),
    chartHead("Aandeel tijdig afgerond oorspronkelijk referentiewerk", "Procent van al het aangeboden werk · hoger is beter", provenance("simulation", "Opgeslagen simulatie · geen live meting")),
    legend, groups,
    el("p", "Bron: opgeslagen simulatierapporten, uitgevoerde coderevisie " + data.commit_sha + ". Invoer-, werkmanifest- en rapporthashes zijn gecontroleerd. De noemer is al het oorspronkelijk aangeboden referentiewerk, ook geweigerd, mislukt, geannuleerd, resterend en onbekend. De bron kan afwijken van de huidige runtime of fixture.", "chart-source"),
    summary);

  const detail = el("div", null, "eval-detail");
  const select = el("select");
  select.id = "evaluation-scenario";
  const label = el("label", "Bekijk effect op werk van elke organisatie");
  label.htmlFor = select.id;
  for (const sc of data.scenarios) { const option = el("option", SCENARIOS[sc.scenario] || sc.scenario); option.value = sc.scenario; select.append(option); }
  const showDetail = () => {
    const sc = data.scenarios.find(x => x.scenario === select.value);
    const rows = ORG_IDS.map(id => [ORG_NAMES[id], ...MODES.map(m => {
      const r = sc.modes[m], g = r.by_org?.[id];
      if (g?.on_time_share == null) return el("span", evalMetric({status: r.status, metrics: null}), "unavailable");
      const cell = el("span", null, "cell-measure");
      const mini = el("span", null, "cellbar fill-simulation mode-" + m.replace("fair-share", "fair"));
      mini.style.inlineSize = g.on_time_share * 100 + "%";
      return append(cell, append(el("span", null, "celltrack"), mini), el("strong", percent(g.on_time_share)));
    })]);
    const reading = [];
    const fair = sc.modes["fair-share"].by_org, naive = sc.modes.naive.by_org;
    if (fair && naive) {
      const held = ORG_IDS.filter(id => fair[id].on_time_share != null && naive[id].on_time_share != null && fair[id].on_time_share >= naive[id].on_time_share);
      const ranked = ORG_IDS.filter(id => fair[id].on_time_share != null).sort((a, b) => fair[a].on_time_share - fair[b].on_time_share);
      const lowest = ranked.length > 1 && fair[ranked[0]].on_time_share < fair[ranked[ranked.length - 1]].on_time_share ? ranked[0] : null;
      reading.push("Leeswijzer: met fair-share halen " + num(held.length) + " van de " + num(ORG_IDS.length) + " organisaties een gelijk of hoger aandeel dan met naive."
        + (lowest ? " Laagste aandeel met fair-share: " + ORG_NAMES[lowest] + " (" + percent(fair[lowest].on_time_share) + "); met naive was dat " + percent(naive[lowest].on_time_share) + "." : ""));
    }
    detail.replaceChildren(
      table("Tijdig afgerond werk per organisatie", ["Herkomst", ...MODES.map(m => MODE_LABELS[m])], rows, {rowHeaders: true, cls: "measure-table"}),
      ...reading.map(text => el("p", text, "reading")),
      el("p", "Werk van de eigen gebruikers, ongeacht uitvoeringslocatie. Dit is geen fysieke GPU-belasting en geen meting van uitsluitend lokaal uitgevoerde taken.", "note"));
  };
  // Open on the scenario where the modes differ most between organisations.
  const spread = sc => { const v = MODES.flatMap(m => ORG_IDS.map(id => sc.modes[m].by_org?.[id]?.on_time_share)).filter(x => x != null); return v.length ? Math.max(...v) - Math.min(...v) : -1; };
  select.value = [...data.scenarios].sort((a, b) => spread(b) - spread(a))[0].scenario;
  select.addEventListener("change", showDetail);
  const byOrg = append(el("div", null, "evaluation-panel"),
    chartHead("Tijdig afgerond werk per organisatie", "Procent van het werk van de eigen gebruikers", provenance("simulation", "Opgeslagen simulatie")),
    append(el("div", null, "filter-panel inline"), append(el("div", null, "field"), label, select)), detail);
  $("evaluation-output").replaceChildren(panel, byOrg);
  showDetail();
}

// ── Geen snapshot ──────────────────────────────────────────────────────────
export function renderUnknown() {
  for (const id of ["route-overview", "status-facts", "org-profiles", "external-profiles", "utilisation-chart", "share-chart", "counts", "requests", "decisions", "share-data", "usage-data", "usage-summary", "errors"]) replace(id, empty("Onbekend · geen geldige snapshot."));
  $("work-note").textContent = "Geen gegevens om aanvraag- of pogingtellers te bepalen.";
  $("filter-summary").textContent = "Geen geldige snapshot.";
  $("route-filter-summary").textContent = "Geen geldige snapshot.";
}
export {MEASUREMENTS};
