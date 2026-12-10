// Live demo and ledger explorer of the live demonstration profile.
// Every backend value reaches the page through textContent; nothing is parsed as markup.
// The only write is one POST with four fixed choices; the prompt text stays on the server.

const API = "/api/live/v1/";
const SCHEMA = "netcompute-live/v1";
const HANDLE = /^j-[0-9]{4,6}$/;
const UNKNOWN = "Onbekend";
// How a ledger signs its block votes and transactions, when the backend states it.
const SIGNATURES = {"ed25519": "Ed25519 (klassiek)", "ed25519+mldsa65": "Ed25519 + ML-DSA-65 (hybride)"};
const UNREACHABLE = "De live demonstratie is nu niet bereikbaar. De pagina probeert het vanzelf opnieuw; "
  + "wat hieronder staat kan verouderd zijn.";

// ── Dutch labels. Only keys named here are ever shown; any other key is ignored. ──
const STEP_STATUS = {pending: ["Wacht"], active: ["Bezig", "info"], done: ["Gereed", "good"],
  skipped: ["Niet van toepassing"], refused: ["Geweigerd", "bad"], failed: ["Mislukt", "bad"]};
const JOB_STATE = {running: ["Loopt", "info"], completed: ["Afgerond", "good"], refused: ["Geweigerd", "bad"], failed: ["Mislukt", "bad"]};
const PATHS = {market: "Computemarkt en audit", audit_only: "Alleen audit"};
const PATH_LINES = {
  market: "verrekening per opdracht op de computemarkt, plus batchbewijs.",
  audit_only: "geen transactie per opdracht; alleen versleutelde registratie en een zero-knowledge-batchbewijs.",
};
const CHAIN_NAMES = {market: "marktgrootboek", audit: "auditgrootboek", auction: "veilinggrootboek"};
const PROOF_STATUS = {verified: ["Bewijs geverifieerd", "good"], pending: ["Bewijs in behandeling", "info"], none: ["Nog geen bewijs"]};
const EXECUTION = {secure_loopback_mock: "gesimuleerde inferentie op deze machine"};
const SETUP = {"dev-local-single-party": "lokale ontwikkelsetup van één partij"};
const TX_KINDS = {bid: "Bod/reservering", dispatch: "Vrijgave voor uitvoering", settle: "Verrekening", offer: "Capaciteitsaanbod",
  delegate: "Delegatie", source: "Bronattestatie", batch: "Batchbewijs", disclose: "Vrijgave totalen", govern: "Bestuursbesluit",
  blob: "Versleutelde kopie (alleen commitment)", cancel: "Annulering", dispute: "Betwisting", resolve: "Afhandeling van een geschil",
  confirm_refund: "Bevestigde terugbetaling", restrict: "Beperking", revoke: "Intrekking"};
const SUBMIT_ERRORS = {
  queue_full: "De wachtrij is vol. Wacht tot een lopende opdracht klaar is en probeer het dan opnieuw.",
  not_accepting: "Het netwerk neemt op dit moment geen nieuwe opdrachten aan.",
  invalid_request: "Deze combinatie van keuzes is niet geldig. Controleer de vier keuzes en probeer het opnieuw.",
  cross_origin_refused: "De opdracht is geweigerd omdat ze niet van deze pagina afkomstig lijkt. Open de demo via het lokale adres van dit portaal.",
};
const SUBMIT_FAILED = "De opdracht kon niet worden verstuurd: de live demonstratie reageert niet. Probeer het opnieuw.";
const SUBMIT_OFFLINE = "Geen verbinding met het portaal. Het is niet bekend of de opdracht is aangekomen; kijk onder Recente opdrachten.";
const YES_NO = {true: "Ja", false: "Nee"};
const CODES = {
  route_basis: {market_offers: "Aanbod op de computemarkt", gateway_policy: "Beleid van de gateway (geen markttransactie)"},
  skipped_reason: {
    sealed_class_no_per_job_transaction: "Vertrouwelijke klasse: er komt geen transactie per opdracht op de keten",
    confidential_settlement_unavailable: "Vertrouwelijke financiële verrekening is niet beschikbaar; alleen bewezen totalen",
  },
  receipt_profile: {"ed25519+mldsa65": "Ed25519 + ML-DSA-65 (hybride)"},
  execution_mode: {mock: "Gesimuleerde inferentie"},
  measurement_source: {mock_token_estimate: "Geschat (mock-tokenschatting)", provider_reported: "Door aanbieder gerapporteerd", unknown: "Onbekend (niet nul)"},
  relation: {eigen: "Eigen organisatie", federatie: "Federatie"},
  outcome: {completed: "Voltooid", partial: "Gedeeltelijk", failed: "Mislukt", cancelled: "Geannuleerd", rejected: "Geweigerd", unknown: "Onbekend"},
  reason: {
    policy_denied: "Beleid verbiedt deze route", capacity_exhausted: "Capaciteit uitgeput", queue_full: "Wachtrij vol",
    budget_exhausted: "Budget uitgeput", provider_unavailable: "Aanbieder niet beschikbaar", outcome_unknown: "Uitkomst niet bevestigd",
    no_policy_eligible_offer: "Geen aanbod dat het beleid toestaat", no_timely_critical_offer: "Geen tijdig aanbod voor kritiek werk",
    no_affordable_admitted_capacity: "Geen betaalbare, toegelaten capaciteit", audit_registration_timeout: "Auditregistratie kwam niet op tijd",
    declared_unproven: "Gemeld als niet bewezen", proof_timeout: "Bewijs kwam niet op tijd",
    market_ledger_capacity_reached: "Het marktgrootboek van deze sessie is vol. Vertrouwelijke klassen werken nog; een herstart begint met een leeg grootboek",
    internal_error: "Interne fout in de demonstratie", not_reserved: "Er is geen reservering gemaakt",
    request_limit: "Limiet per opdracht overschreden", period_limit: "Limiet voor deze periode bereikt", daily_limit: "Daglimiet bereikt",
  },
  gap: {0: "Nee", 1: "Ja", ...YES_NO},
};
// [key, label, kind]: "code" is translated when known, "bool" is Ja/Nee, "id" is always shown as code.
const FACTS = [
  ["input_tokens_estimate", "Geschatte invoertokens"],
  ["max_output_tokens", "Maximaal aantal uitvoertokens"],
  ["route_basis", "Grondslag van de route", "code"],
  ["destination", "Bestemming", "id"],
  ["relation", "Relatie tot de bestemming", "code"],
  ["model", "Model", "id"],
  ["eligible", "Geschikt aanbod"],
  ["estimated_delay_ms", "Geschatte wachttijd (ms)"],
  ["reason", "Reden", "code"],
  ["reference", "Referentie", "id"],
  ["escrow_credits", "Gereserveerd (credits)"],
  ["unit_price", "Eenheidsprijs"],
  ["skipped_reason", "Waarom niet van toepassing", "code"],
  ["execution_mode", "Uitvoeringsmodus", "code"],
  ["measurement_source", "Meetbron van het verbruik", "code"],
  ["input_tokens", "Invoertokens"],
  ["output_tokens", "Uitvoertokens"],
  ["units_milli_rwu", "Verbruik (milli-RWU)"],
  ["receipt_profile", "Handtekeningprofiel", "code"],
  ["receipt_verified", "Ontvangstbewijs geverifieerd", "bool"],
  ["matches_market_settlement", "Komt overeen met de marktverrekening", "bool"],
  ["cost_credits", "Kosten (credits)"],
  ["refund_credits", "Terug uit de reservering (credits)"],
  ["provider", "Aanbieder", "id"],
  ["record_encrypted", "Record versleuteld", "bool"],
  ["retention_hours", "Bewaartermijn (uur)"],
  ["outcome", "Uitkomst", "code"],
  ["charge_credits", "Geregistreerde kosten (credits)"],
  ["charge_matches_market", "Kosten gelijk aan de marktverrekening", "bool"],
  ["circuit", "Circuit", "id"],
  ["proof_ms", "Bewijsduur (ms)"],
  ["proof_bytes", "Bewijsgrootte (bytes)"],
  ["epoch", "Epoch"],
  ["gap", "Broninterval onvolledig", "code"],
  ["validators", "Validatoren"],
  ["replica_validators", "Versleutelde kopie bij validatoren"],
  ["replica_bytes", "Grootte van de kopie (bytes)"],
  ["replica_expires_hours", "Kopie verloopt na (uur)"],
];
const FIELDS = [
  ["stream", "Organisatie (stroom)"],
  ["epoch", "Epoch"],
  ["revision", "Bronrevisie"],
  ["root", "Wortel"],
  ["policy", "Beleid"],
  ["verification", "Verificatie"],
  ["circuit", "Circuit"],
  ["proof_bytes", "Bewijsgrootte (bytes)"],
  ["new_acc", "Nieuwe accumulator"],
  ["batch_commitment", "Batchcommitment"],
  ["gap", "Broninterval onvolledig", "code"],
  ["attestation_bytes", "Attestatiegrootte (bytes)"],
  ["job", "Opdracht"],
  ["class", "Dataklasse"],
  ["tier", "Prioriteit"],
  ["task", "Taak"],
  ["input", "Invoer (tokens)"],
  ["output", "Uitvoer (tokens)"],
  ["max_price", "Maximumprijs"],
  ["site", "Locatie"],
  ["capacity", "Capaciteit"],
  ["price", "Prijs"],
  ["units", "Eenheden"],
  ["input_tokens", "Invoertokens"],
  ["output_tokens", "Uitvoertokens"],
  ["source", "Meetbron"],
  ["native_receipt", "Ontvangstbewijs van de runtime"],
  ["attempt", "Poging"],
  ["id", "Kenmerk"],
  ["limit", "Limiet"],
  ["proposal", "Voorstel"],
  ["action", "Actie"],
  ["subject", "Onderwerp"],
  ["events", "Gebeurtenissen"],
  ["attempts", "Pogingen"],
  ["digest", "Digest van de versleutelde kopie"],
  ["size", "Grootte (bytes)"],
  ["expires", "Verloopt op (UTC)"],
];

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
const list = value => Array.isArray(value) ? value : [];
const count = value => Number.isSafeInteger(value) && value >= 0;
// Backend values are used as lookup keys, so only own entries of a label table count.
const pick = (map, key) => (typeof key === "string" || count(key)) && Object.hasOwn(map, key) ? map[key] : undefined;
// Text or a whole number is shown unchanged; anything else is unknown, never zero.
const shown = value => typeof value === "string" && value !== "" ? value : count(value) ? String(value) : UNKNOWN;
const titled = value => { const text = shown(value); return text.charAt(0).toUpperCase() + text.slice(1); };
const names = value => list(value).filter(item => typeof item === "string" && item !== "");
const shorten = value => { const text = shown(value); return text.length > 24 ? text.slice(0, 12) + "…" + text.slice(-6) : text; };
const code = value => el("code", value);
const tag = (label, tone) => el("span", label, "tag" + (tone ? " " + tone : ""));
const two = value => String(value).padStart(2, "0");

// Local wall-clock time with milliseconds; the machine-readable value stays UTC.
function clock(ms) {
  const date = new Date(count(ms) ? ms : NaN);
  if (Number.isNaN(date.getTime())) return el("span", UNKNOWN);
  const node = el("time", `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}.${String(date.getMilliseconds()).padStart(3, "0")}`);
  node.dateTime = date.toISOString();
  return node;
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
function described(key, value, kind) {
  if (value === "") return "Geen";
  if (kind === "id") return code(value);
  if (kind === "bool") return pick(YES_NO, value) ?? code(value);
  if (kind === "code") return pick(CODES[key] ?? {}, value) ?? code(value);
  return value.length > 24 && !value.includes(" ") ? code(value) : value;
}
// The labelled subset of a facts/fields object, in the fixed order of its label table.
function labelled(table, values) {
  if (!plain(values)) return [];
  return table.filter(([key]) => typeof values[key] === "string" && Object.hasOwn(values, key))
    .map(([key, label, kind]) => [label, described(key, values[key], kind)]);
}
function table(caption, headings, ...bodies) {
  const wrap = el("div", null, "table-wrap");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", caption);
  wrap.tabIndex = 0;
  wrap.dataset.key = "region";
  const head = el("tr");
  for (const heading of headings) add(head, el("th", heading)).lastChild.scope = "col";
  add(wrap, add(el("table"), el("caption", caption), add(el("thead"), head), ...bodies));
  return wrap;
}
// Replace a part of the page only when its data changed, and leave the keyboard where it was.
const signatures = new WeakMap();
function rebuild(host, data, build) {
  const signature = JSON.stringify(data);
  if (signatures.get(host) === signature) return;
  signatures.set(host, signature);
  const active = document.activeElement, key = host.contains(active) ? active.dataset.key : null;
  const open = new Set([...host.querySelectorAll("details[open]")].map(node => node.dataset.key));
  host.replaceChildren(...[build()].flat().filter(Boolean));
  for (const node of host.querySelectorAll("details")) node.open = open.has(node.dataset.key);
  if (key) [...host.querySelectorAll("[data-key]")].find(node => node.dataset.key === key)?.focus({preventScroll: true});
}
// Show or clear a message without re-announcing an unchanged one on every poll.
function message(node, text) {
  if ((node.hidden ? null : node.textContent) === text) return;
  node.textContent = text ?? "";
  node.hidden = text === null;
}
async function read(path) {
  const response = await fetch(API + path, {cache: "no-store", headers: {Accept: "application/json"}});
  if (response.status === 404) return null;
  const data = response.ok ? await response.json() : null;
  if (!plain(data)) throw Error("live");
  return data;
}
// One request at a time; the next is scheduled when the previous has finished. Calling the
// returned function runs the task now.
function loop(task, every) {
  let timer = null, busy = false, again = false;
  return async function run() {
    clearTimeout(timer);
    if (busy) { again = true; return; }
    busy = true;
    try { await task(); } finally {
      busy = false;
      timer = setTimeout(run, again ? 0 : every);
      again = false;
    }
  };
}
function asOf(ms) {
  $("live-as-of").replaceChildren("Stand van ", clock(ms));
}
// The page's one problem line stays up while any of its polling loops is failing.
const failing = new Set();
function reachable(source, ok) {
  if (ok) failing.delete(source); else failing.add(source);
  message($("live-problem"), failing.size ? UNREACHABLE : null);
}

// ── Live demo ───────────────────────────────────────────────────────────────
function demo() {
  const form = $("job-form"), button = $("job-submit"), status = $("job-status");
  const controls = {organisation: $("job-organisation"), class: $("job-class"), tier: $("job-tier"), task: $("job-task")};
  const steps = [...$("job-steps").children];
  let selected = null, generation = 0, timer = null, seen = null, jobs = [], sending = false, ready = false;

  function renderStep(li, step) {
    const signature = JSON.stringify(step);
    if (signatures.get(li) === signature) return;
    signatures.set(li, signature);
    const focused = li.contains(document.activeElement);
    const head = li.firstElementChild, heading = head.firstElementChild;
    const label = step && pick(STEP_STATUS, step.status);
    li.className = "live-step" + (label ? " is-" + step.status : "");
    head.replaceChildren(heading);
    li.replaceChildren(head);
    if (!step) return;
    add(head, tag(label?.[0] ?? UNKNOWN, label?.[1]), step.at_ms === null || step.at_ms === undefined ? null : clock(step.at_ms));
    const pairs = labelled(FACTS, step.facts), ledger = step.ledger;
    if (pairs.length) li.append(facts(pairs));
    if (plain(ledger) && pick(CHAIN_NAMES, ledger.chain) && count(ledger.height)) {
      const kind = pick(TX_KINDS, ledger.kind);
      const link = el("a", `Blok ${ledger.height} op het ${CHAIN_NAMES[ledger.chain]}${kind ? " (" + kind + ")" : ""}`);
      link.href = `/verkenner#${ledger.chain}-${ledger.height}`;
      add(li, add(el("p", null, "live-ledger"), "Vastgelegd in: ", link));
      if (focused) link.focus({preventScroll: true});
    }
  }
  function renderJob(job) {
    const state = pick(JOB_STATE, job.state), route = pick(PATHS, job.path);
    rebuild($("job-summary"), [job.handle, job.organisation, job.class, job.tier, job.task, job.path, job.state, job.submitted_ms, job.updated_ms],
      () => facts([["Opdracht", code(shown(job.handle))], ["Status", tag(state?.[0] ?? UNKNOWN, state?.[1])],
        ["Organisatie", shown(job.organisation)], ["Dataklasse", shown(job.class)], ["Prioriteit", shown(job.tier)], ["Taak", shown(job.task)],
        ["Route", route ?? UNKNOWN], ["Verstuurd", clock(job.submitted_ms)], ["Laatst bijgewerkt", clock(job.updated_ms)]]));
    const byId = new Map(list(job.steps).filter(plain).map(step => [step.id, step]));
    const now = new Map(), said = [];
    steps.forEach((li, index) => {
      const step = byId.get(li.dataset.step) ?? {status: null};
      renderStep(li, step);
      now.set(li.dataset.step, step.status);
      const label = pick(STEP_STATUS, step.status), name = li.querySelector("h3").textContent;
      if (seen === null) {
        if (step.status === "active" && job.state === "running") said.push(`Stap ${index + 1} van ${steps.length} is bezig: ${name}.`);
      } else if (label && seen.get(li.dataset.step) !== step.status && ["done", "refused", "failed"].includes(step.status)) {
        said.push(`Stap ${index + 1} van ${steps.length}, ${name}: ${label[0]}.`);
      }
    });
    // One polite line: step completions as they happen, and the job's state when it changes.
    const outcome = `Opdracht ${shown(job.handle)}: ${state?.[0] ?? UNKNOWN}.`;
    if (seen === null) said.unshift(outcome); else if (seen.get("") !== job.state) said.push(outcome);
    now.set("", job.state);
    seen = now;
    if (said.length) status.textContent = said.join(" ");
  }
  async function follow(token) {
    let wait = 2000;
    try {
      const job = await read("jobs/" + selected);
      if (token !== generation) return;
      if (job === null) {
        status.textContent = `Opdracht ${selected} is in deze sessie niet (meer) bekend.`;
        return;
      }
      reachable("job", true);
      renderJob(job);
      if (job.state !== "running") { refresh(); return; }
      wait = 500;
    } catch {
      if (token !== generation) return;
      reachable("job", false);
    }
    timer = setTimeout(() => follow(token), wait);
  }
  function choose(handle, {focus = false} = {}) {
    if (handle !== selected) {
      selected = handle; seen = null; generation += 1;
      clearTimeout(timer);
      reachable("job", true);
      signatures.delete($("job-summary"));
      $("job-summary").replaceChildren();
      for (const li of steps) renderStep(li, null);
      status.textContent = `Opdracht ${handle} wordt geladen…`;
      recent();
      follow(generation);
    }
    if (focus) {
      const heading = $("demo-lifecycle");
      heading.focus({preventScroll: true});
      heading.scrollIntoView({block: "start"});
    }
  }

  function fill(select, values) {
    const current = select.value;
    rebuild(select, values, () => values.map(value => Object.assign(el("option", titled(value)), {value})));
    if (values.includes(current)) select.value = current;
    select.disabled = !values.length;
  }
  function recent() {
    rebuild($("recent-jobs"), [jobs, selected], () => {
      const body = el("tbody");
      for (const job of jobs) {
        const link = el("a", job.handle), state = pick(JOB_STATE, job.state);
        link.href = "#" + job.handle;
        link.dataset.key = link.dataset.job = job.handle;
        const row = add(el("tr"), add(el("th"), link), el("td", shown(job.organisation)), el("td", shown(job.class)), el("td", shown(job.tier)),
          el("td", shown(job.task)), el("td", pick(PATHS, job.path) ?? UNKNOWN), add(el("td"), tag(state?.[0] ?? UNKNOWN, state?.[1])),
          add(el("td"), clock(job.submitted_ms)));
        row.firstChild.scope = "row";
        if (job.handle === selected) { row.className = "is-target"; link.setAttribute("aria-current", "true"); }
        body.append(row);
      }
      return jobs.length ? table("Recente opdrachten van deze sessie", ["Opdracht", "Organisatie", "Dataklasse", "Prioriteit", "Taak", "Route", "Status", "Verstuurd"], body)
        : el("p", "Nog geen opdrachten in deze sessie.", "empty");
    });
  }
  function renderState(state) {
    asOf(state.as_of_ms);
    const execution = pick(EXECUTION, state.execution), setup = pick(SETUP, state.trusted_setup);
    const mode = ` · Uitvoering: ${execution ?? "onbekend, wijkt af van de beschrijving hierboven"} · Trusted setup: ${setup ?? "onbekend, wijkt af van de beschrijving hierboven"}`
      + (state.accepting === false ? " · Neemt nu geen nieuwe opdrachten aan" : "");
    if ($("live-mode").textContent !== mode) $("live-mode").textContent = mode;

    const options = plain(state.options) ? state.options : {};
    const choice = value => typeof value === "string" && value !== "" && value.length <= 32;
    const classes = list(options.classes).filter(item => plain(item) && choice(item.id));
    fill(controls.organisation, list(options.organisations).filter(choice));
    fill(controls.class, classes.map(item => item.id));
    fill(controls.tier, list(options.tiers).filter(choice));
    fill(controls.task, list(options.tasks).filter(choice));
    ready = Object.values(controls).every(control => control.options.length > 0);
    button.disabled = sending || !ready;
    if (classes.length) rebuild($("class-paths"), classes, () => Object.entries(PATH_LINES).map(([path, line]) => {
      const ids = classes.filter(item => item.path === path).map(item => item.id);
      return ids.length ? el("li", `${ids.join(", ")}: ${line}`) : null;
    }));
    const prompt = typeof options.prompt === "string" && options.prompt ? options.prompt : UNKNOWN;
    if ($("job-prompt").textContent !== prompt) $("job-prompt").textContent = prompt;

    const credits = plain(state.credits) ? state.credits : {}, balances = plain(credits.balances) ? credits.balances : {};
    rebuild($("live-credits"), credits, () => [
      facts([...Object.keys(balances).map(name => [name, shown(balances[name])]), ["Uitgegeven in totaal", shown(credits.issued)]], "facts-list tight"),
      el("p", "Credits zijn fictieve rekeneenheden, geen eurobedragen.", "sub")]);

    const audit = plain(state.audit) ? state.audit : {};
    rebuild($("live-proofs"), audit, () => {
      const items = list(audit.streams).filter(plain).map(stream => {
        const proof = pick(PROOF_STATUS, stream.proof_status);
        const totals = stream.disclosed_attempts === null || stream.disclosed_attempts === undefined
          ? `totalen beschermd; minimaal ${shown(audit.min_cohort)} pogingen vereist`
          : `totalen vrijgegeven (${shown(stream.disclosed_attempts)} pogingen)`;
        return add(el("li"), el("strong", shown(stream.organisation)), add(el("span"), tag(proof?.[0] ?? UNKNOWN, proof?.[1])),
          el("span", `${totals} · afgeronde epochs: ${shown(stream.epochs_finalized)}`
            + (count(stream.incomplete_intervals) && stream.incomplete_intervals > 0 ? ` · onvolledige bronintervallen: ${stream.incomplete_intervals}` : "")
            + (count(stream.replicated_intervals) ? ` · versleutelde kopieën bij validatoren: ${stream.replicated_intervals}` : "")));
      });
      return [items.length ? add(el("ul", null, "decision-list"), ...items) : el("p", "Nog geen organisaties met een bewijsstroom.", "sub"),
        add(el("p", null, "sub"), "Circuit: ", code(shown(audit.circuit)))];
    });

    const chains = plain(state.chains) ? state.chains : {};
    rebuild($("live-chains"), chains, () => add(el("ul", null, "decision-list"), ...Object.keys(CHAIN_NAMES).map(name => {
      const chain = plain(chains[name]) ? chains[name] : {};
      const label = titled(CHAIN_NAMES[name]);
      const height = count(chain.height) ? Object.assign(el("a", `${label}, blok ${chain.height}`), {href: `/verkenner#${name}-${chain.height}`}) : el("strong", label);
      height.dataset.key = name;
      return add(el("li"), height, el("span", `profiel ${shown(chain.profile)} · validatoren: ${shown(chain.validators)}`));
    })));

    jobs = list(state.jobs).filter(job => plain(job) && HANDLE.test(job.handle));
    recent();
  }
  const refresh = loop(async () => {
    try {
      const state = await read("state");
      if (state === null || state.schema_version !== SCHEMA) throw Error("live");
      reachable("state", true);
      renderState(state);
    } catch {
      reachable("state", false);
    }
  }, 2000);

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (sending || !ready) return;
    const request = Object.fromEntries(Object.entries(controls).map(([name, control]) => [name, control.value]));
    const focused = document.activeElement === button;
    sending = true; button.disabled = true; button.textContent = "Bezig…";
    message($("form-problem"), null);
    try {
      const response = await fetch(API + "jobs", {method: "POST", cache: "no-store", headers: {"Content-Type": "application/json"}, body: JSON.stringify(request)});
      const body = await response.json().catch(() => null);
      if (response.ok && plain(body) && HANDLE.test(body.handle)) {
        history.replaceState(null, "", "#" + body.handle);
        choose(body.handle);
        refresh();
      } else {
        message($("form-problem"), pick(SUBMIT_ERRORS, body?.error?.code) ?? SUBMIT_FAILED);
      }
    } catch {
      message($("form-problem"), SUBMIT_OFFLINE);
    } finally {
      sending = false; button.disabled = !ready; button.textContent = "Verstuur opdracht";
      // A disabled button drops the keyboard focus; give it back so the form stays operable.
      if (focused && (document.activeElement === document.body || document.activeElement === null)) button.focus();
    }
  });
  $("recent-jobs").addEventListener("click", event => {
    const link = event.target.closest("a[data-job]");
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    history.pushState(null, "", link.getAttribute("href"));
    choose(link.dataset.job, {focus: true});
  });
  const fromAddress = () => { const handle = location.hash.slice(1); if (HANDLE.test(handle)) choose(handle); };
  window.addEventListener("hashchange", fromAddress);
  fromAddress();
  refresh();
}

// ── Explorer ────────────────────────────────────────────────────────────────
function explorer() {
  const note = $("explorer-target"), heights = {};
  let target = null, loaded = false;

  function open(body, expanded) {
    body.querySelector("button").setAttribute("aria-expanded", String(expanded));
    body.rows[1].hidden = !expanded;
  }
  function blockNode(chain, block, validators) {
    const key = `${chain}-${block.height}`, body = el("tbody");
    body.dataset.height = block.height;
    body.dataset.hash = shown(block.hash);
    const button = el("button", block.height, "link-button block-toggle");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", key + "-detail");
    button.setAttribute("aria-label", `Blok ${block.height}, details`);
    const transactions = list(block.transactions).filter(plain), signers = names(block.signers);
    const row = add(el("tr"), add(el("th"), button), add(el("td"), clock(block.time_ms)), el("td", transactions.length),
      el("td", signers.length ? `${signers.length}${validators ? " van " + validators : ""}: ${signers.join(", ")}` : "Geen"),
      add(el("td"), code(shorten(block.tx_root))), add(el("td"), code(shorten(block.state_root))));
    row.id = key;
    row.firstChild.scope = "row";
    const detail = el("tr", null, "block-detail"), cell = el("div", null, "block-detail-inner");
    detail.id = key + "-detail";
    detail.hidden = true;
    add(cell, facts([["Blokhash", code(shown(block.hash))], ["Voorgaand blok", code(shown(block.parent))],
      ["Transactiewortel", code(shown(block.tx_root))], ["Toestandscommitment", code(shown(block.state_root))]]));
    if (transactions.length) {
      add(cell, add(el("ol", null, "tx-list"), ...transactions.map(tx => add(el("li"),
        add(el("p"), el("strong", `Transactie ${shown(tx.index)}`), " · ", pick(TX_KINDS, tx.kind) ? tag(TX_KINDS[tx.kind]) : code(shown(tx.kind))),
        facts([["Indiener", shown(tx.actor)], ["Grootte", `${shown(tx.bytes)} bytes`], ...labelled(FIELDS, tx.fields)], "inline-facts")))));
    } else {
      add(cell, el("p", "Dit blok bevat geen transacties.", "empty"));
    }
    return add(body, row, add(detail, Object.assign(add(el("td"), cell), {colSpan: 6})));
  }
  // Blocks never change once certified: keep the rows the reader already has (and what they
  // opened), add new blocks at the top and drop the ones that left the window.
  function renderBlocks(chain, blocks, validators) {
    const host = $(chain + "-blocks"), name = CHAIN_NAMES[chain];
    if (!blocks.length) {
      rebuild(host, null, () => el("p", `Nog geen blokken op het ${name}.`, "empty"));
      return;
    }
    rebuild(host, chain, () => table(`Blokken van het ${name}, nieuwste eerst`,
      ["Hoogte", "Tijd", "Transacties", "Ondertekenaars", "Transactiewortel", "Toestandscommitment"]));
    const grid = host.querySelector("table");
    let cursor = grid.tBodies[0] ?? null;
    const drop = () => { const gone = cursor; cursor = cursor.nextElementSibling; gone.remove(); };
    for (const block of blocks) {
      while (cursor && Number(cursor.dataset.height) > block.height) drop();
      if (cursor && Number(cursor.dataset.height) === block.height && cursor.dataset.hash === shown(block.hash)) {
        cursor = cursor.nextElementSibling;
        continue;
      }
      const fresh = blockNode(chain, block, validators);
      if (cursor && Number(cursor.dataset.height) === block.height) {
        open(fresh, cursor.querySelector("button").getAttribute("aria-expanded") === "true");
        cursor.replaceWith(fresh);
        cursor = fresh.nextElementSibling;
      } else {
        grid.insertBefore(fresh, cursor);
      }
    }
    while (cursor) drop();
  }
  function renderChain(chain) {
    const id = chain.id, validators = names(chain.validators);
    const signing = [["Stemmen van validatoren", chain.vote_signatures], ["Transacties", chain.transaction_signatures]]
      .filter(([, value]) => typeof value === "string" && value)
      .map(([label, value]) => `${label}: ${SIGNATURES[value] ?? value}`).join(" · ");
    rebuild($(id + "-facts"), [chain.profile, chain.chain, chain.height, chain.quorum, validators, signing], () => {
      const full = add(el("details", null, "disclosure"), el("summary", "Volledige keten-ID tonen"), code(shown(chain.chain)));
      full.dataset.key = "chain";
      full.firstChild.dataset.key = "chain-summary";
      return [facts([["Profiel", shown(chain.profile)], ["Keten-ID (ingekort)", code(shorten(chain.chain))], ["Blokhoogte", shown(chain.height)],
        ["Validatoren", validators.length ? `${validators.length}: ${validators.join(", ")}` : UNKNOWN],
        ["Quorum", count(chain.quorum) ? `${chain.quorum} van ${validators.length || UNKNOWN} handtekeningen per blok` : UNKNOWN],
        ...(signing ? [["Handtekeningen", signing]] : [])]), full];
    });
    const byHeight = new Map(list(chain.blocks).filter(block => plain(block) && count(block.height)).map(block => [block.height, block]));
    renderBlocks(id, [...byHeight.values()].sort((a, b) => b.height - a.height), validators.length);
    heights[id] = count(chain.height) ? chain.height : null;
  }
  // A link such as /verkenner#market-15 opens that block, marks it and moves the keyboard to it.
  function settle() {
    if (!target || !loaded) return;
    const row = document.getElementById(target.key), where = `Blok ${target.height} van het ${CHAIN_NAMES[target.chain]}`;
    if (!row) {
      const pending = heights[target.chain] !== null && heights[target.chain] !== undefined && target.height > heights[target.chain];
      message(note, pending ? `${where} is nog niet vastgelegd. De pagina toont het zodra het er is.`
        : `${where} staat niet (meer) tussen de blokken die deze verkenner toont.`);
      if (!pending) target = null;
      return;
    }
    for (const old of document.querySelectorAll("tr.is-target")) old.classList.remove("is-target");
    row.classList.add("is-target");
    open(row.parentElement, true);
    row.querySelector("button").focus({preventScroll: true});
    row.scrollIntoView({block: "center"});
    message(note, `${where} is geopend en gemarkeerd.`);
    target = null;
  }
  function fromAddress() {
    const match = /^#(market|audit|auction)-([0-9]{1,15})$/.exec(location.hash);
    target = match ? {key: match[0].slice(1), chain: match[1], height: Number(match[2])} : null;
    settle();
  }
  const refresh = loop(async () => {
    try {
      const data = await read("explorer");
      if (data === null || data.schema_version !== SCHEMA) throw Error("live");
      reachable("explorer", true);
      asOf(data.as_of_ms);
      for (const chain of list(data.chains)) if (plain(chain) && pick(CHAIN_NAMES, chain.id)) renderChain(chain);
      loaded = true;
      settle();
    } catch {
      reachable("explorer", false);
    }
  }, 2000);
  document.addEventListener("click", event => {
    const button = event.target.closest("button.block-toggle");
    if (button) open(button.closest("tbody"), button.getAttribute("aria-expanded") !== "true");
  });
  window.addEventListener("hashchange", fromAddress);
  fromAddress();
  refresh();
}

({demo, explorer})[document.body.dataset.livePage]?.();
