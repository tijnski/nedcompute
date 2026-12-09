// Network view: four organisation boundaries with their own gateway and local
// inference, and the external EU cloud. Routes are drawn only from decision records
// in the snapshot. Nothing moves unless the reader asks for one route to be replayed.
import {$, ORG_IDS, ORG_NAMES, REASONS, STATUSES, UNKNOWN, append, bar, carryBars, el, empty, icon, measurement,
  money, labels, num, org, provenance, reducedMotion, svg, tag} from "./lib.js";

const TYPE_ORDER = ["chosen", "excluded", "denied"];
const TYPE_LABEL = {chosen: "Gekozen", excluded: "Uitgesloten", denied: "Geweigerd"};
const KIND_LABEL = {local: "Lokale route gekozen", fed: "Rechtstreekse federatie", eu: "EU-cloud", other: "Overige bestemming", none: "Geen bestemming"};
const PLAY_MS = 900;
const ease = t => t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;

export function createNetwork() {
  let snapshot = null, edges = [], filter = "all", selected = null, running = null, frame = 0;
  const stage = $("net-stage"), layer = $("net-routes"), panel = $("net-panel-body"), status = $("motion-status");

  // ── Model ────────────────────────────────────────────────────────────────
  function destination(id, s) {
    if (id === null) return "none";
    const provider = s.providers.find(p => p.id === id);
    if (provider?.kind === "commercial") return "ext:" + id;
    if (id === "greenpt-eu") return "ext:greenpt-eu";
    return Object.hasOwn(ORG_NAMES, provider?.owner_org) ? provider.owner_org : "other";
  }
  function kindOf(origin, dest) {
    if (dest === "none" || dest === "other") return dest;
    if (dest.startsWith("ext:")) return dest === "ext:greenpt-eu" ? "eu" : "other";
    return dest === origin ? "local" : "fed";
  }
  function destLabel(dest) {
    if (dest === "none") return "geen bestemming";
    if (dest === "other") return "overige bestemming";
    if (dest === "ext:greenpt-eu") return "GreenPT EU";
    return dest.startsWith("ext:") ? dest.slice(4) : org(dest);
  }
  function buildEdges(s) {
    const map = new Map();
    const record = (type, origin, dest, decision) => {
      const key = type + "|" + origin + "|" + dest;
      if (!map.has(key)) map.set(key, {key, type, origin, dest, kind: kindOf(origin, dest), decisions: []});
      map.get(key).decisions.push(decision);
    };
    for (const d of s.decisions) {
      if (d.allowed && d.selected_provider_id !== null) record("chosen", d.origin_org, destination(d.selected_provider_id, s), d);
      if (!d.allowed) record("denied", d.origin_org, destination(d.selected_provider_id, s), d);
      // One excluded edge per destination owner within a decision, as in the table view.
      for (const dest of new Set(d.excluded_provider_ids.map(id => destination(id, s)))) record("excluded", d.origin_org, dest, d);
    }
    return [...map.values()].sort((a, b) => TYPE_ORDER.indexOf(a.type) - TYPE_ORDER.indexOf(b.type)
      || ORG_IDS.indexOf(a.origin) - ORG_IDS.indexOf(b.origin) || a.dest.localeCompare(b.dest));
  }
  const edgeTitle = e => e.dest === e.origin ? org(e.origin) + ", lokaal" : org(e.origin) + " → " + destLabel(e.dest);
  const edgeMeta = e => TYPE_LABEL[e.type] + (e.type === "chosen" || e.dest !== "none" ? " · " + KIND_LABEL[e.kind].toLowerCase() : "")
    + " · " + num(e.decisions.length) + (e.decisions.length === 1 ? " beslisrecord" : " beslisrecords");
  const visible = e => filter === "all" || e.type === filter;
  const touches = (e, node) => e.origin === node || e.dest === node;

  // ── Blocks ───────────────────────────────────────────────────────────────
  function statusTag(p, s) {
    const node = tag(STATUSES[p.status] || UNKNOWN);
    node.dataset.providerIndex = s.providers.indexOf(p);
    return node;
  }
  function capacityRow(p, s) {
    const c = p.capacity, value = c.outstanding_work_units, max = c.limit_work_units;
    const meter = bar({value, max, label: "Uitstaand werk " + num(value) + " van " + num(max) + " referentiewerkeenheden bij " + p.id,
      fill: s.fixture ? "fill-fixture" : p.execution_mode === "live" ? "fill-live" : "fill-mock"});
    meter.dataset.barKey = "net:" + p.id;
    const row = el("div", null, "local");
    append(row, append(el("div", null, "local-head"), append(el("span", null, "local-name"), icon("chip"), el("span", p.id)), statusTag(p, s)),
      meter, append(el("p", null, "local-value"), el("strong", num(value) + " / " + num(max) + " RWU"),
        el("span", typeof value === "number" && typeof max === "number" && value > max ? "boven gemelde limiet" : "uitstaand / limiet")));
    return row;
  }
  function nodeButton(id, label) {
    const button = el("button", null, "node-button");
    button.type = "button";
    button.dataset.select = id;
    button.setAttribute("aria-pressed", "false");
    append(button, el("span", label), icon("chevron"));
    return button;
  }
  function orgBlock(id, s) {
    const record = s.organisations.find(o => o.id === id);
    const block = el("article", null, "org node");
    block.dataset.node = id;
    const title = el("h3");
    title.append(nodeButton(id, record ? record.label : ORG_NAMES[id] + " · onbekend"));
    append(block, title, append(el("p", null, "gateway"), icon("gateway"), el("span", "Eigen gateway")));
    if (record) {
      const local = s.providers.filter(p => record.local_provider_ids.includes(p.id) && p.owner_org === id);
      for (const p of local.slice(0, 2)) block.append(capacityRow(p, s));
      if (local.length > 2) block.append(el("p", "+ " + num(local.length - 2) + " lokale aanbieders, zie Organisaties", "sub"));
      if (!local.length) block.append(empty("Lokale capaciteit onbekend; geen providerrecord."));
    } else block.append(empty("Geen organisatierecord ontvangen."));
    block.append(el("span", null, "port"));
    return block;
  }
  function externalBlock(p, s, id, name) {
    const block = el("article", null, "cloud-node node");
    block.dataset.node = "ext:" + id;
    const title = el("h3");
    title.append(nodeButton("ext:" + id, name));
    const identity = append(el("div", null, "cloud-identity"), title), facts = el("div", null, "cloud-facts");
    if (p) {
      const c = p.capacity, known = typeof c.outstanding_work_units === "number" && typeof c.limit_work_units === "number";
      identity.append(append(el("p", null, "gateway"), icon("cloud"), el("span", labels(p.region) + " · " + p.execution_mode + (s.fixture ? " · fixture" : "")), statusTag(p, s)));
      if (known) facts.append(capacityRow(p, s));
      else facts.append(el("p", "Capaciteit: " + num(c.outstanding_work_units) + " / " + num(c.limit_work_units) + " RWU", "sub"));
      facts.append(el("p", "Budget resterend: " + money(p.budget_remaining_eur) + " · " + measurement(c.measurement_source), "sub"));
    } else facts.append(empty("Geen GreenPT-providerrecord. Verbinding onbekend."));
    if (id === "greenpt-eu") facts.append(el("p", s.fixture ? "Geen live connectiviteit geverifieerd." : "Een live modus alleen bewijst geen geslaagde provideroproep.", "sub"));
    append(block, identity, facts, el("span", null, "port"));
    return block;
  }
  function renderBlocks(s) {
    carryBars(stage, () => {
      $("orgs").replaceChildren(...ORG_IDS.map(id => orgBlock(id, s)));
      const external = [externalBlock(s.providers.find(p => p.id === "greenpt-eu"), s, "greenpt-eu", "GreenPT EU")];
      for (const p of s.providers.filter(x => x.kind === "commercial" && x.id !== "greenpt-eu")) external.push(externalBlock(p, s, p.id, p.id));
      $("cloud").replaceChildren(...external);
    });
  }

  // ── Geometry ─────────────────────────────────────────────────────────────
  function rounded(points, radius = 8) {
    let d = "M" + points[0].x + " " + points[0].y;
    for (let i = 1; i < points.length - 1; i++) {
      const a = points[i - 1], b = points[i], c = points[i + 1];
      const r = Math.min(radius, Math.hypot(b.x - a.x, b.y - a.y) / 2, Math.hypot(c.x - b.x, c.y - b.y) / 2);
      const inPoint = {x: b.x - Math.sign(b.x - a.x) * r, y: b.y - Math.sign(b.y - a.y) * r};
      const outPoint = {x: b.x + Math.sign(c.x - b.x) * r, y: b.y + Math.sign(c.y - b.y) * r};
      d += " L" + inPoint.x + " " + inPoint.y + " Q" + b.x + " " + b.y + " " + outPoint.x + " " + outPoint.y;
    }
    const last = points[points.length - 1];
    return d + " L" + last.x + " " + last.y;
  }
  function measure() {
    const origin = stage.getBoundingClientRect();
    const nodes = new Map();
    for (const block of stage.querySelectorAll("[data-node]")) {
      const b = block.getBoundingClientRect(), p = block.querySelector(".port").getBoundingClientRect();
      const px = p.left + p.width / 2 - origin.left, cx = b.left + b.width / 2 - origin.left;
      const py = p.top + p.height / 2 - origin.top, top = b.top - origin.top;
      nodes.set(block.dataset.node, {left: b.left - origin.left, right: b.right - origin.left, top,
        bottom: b.bottom - origin.top, cx, x: px, y: py, side: px >= cx ? 1 : -1, above: Math.abs(py - top) < 4});
    }
    return {nodes, width: origin.width, height: origin.height};
  }
  function draw() {
    cancelAnimationFrame(frame);
    stopPlayback();
    if (!snapshot || !stage.offsetParent) return;
    for (const bar of stage.querySelectorAll(".port")) bar.removeAttribute("style");
    const {nodes, width, height} = measure();
    layer.setAttribute("width", width);
    layer.setAttribute("height", height);
    layer.setAttribute("viewBox", "0 0 " + width + " " + height);
    const orgs = ORG_IDS.map(id => nodes.get(id)).filter(Boolean);
    if (!orgs.length) { layer.replaceChildren(); return; }
    // Two columns facing a shared channel, or (narrow screens) one column with a rail on the right.
    const facing = orgs.some(n => n.side < 0);
    const lefts = orgs.filter(n => n.side > 0), rights = orgs.filter(n => n.side < 0);
    const channel = facing
      ? {from: Math.max(...lefts.map(n => n.right)), to: Math.min(...rights.map(n => n.left))}
      : {from: Math.max(...orgs.map(n => n.right)), to: width - 6};
    // The boundary between the federation and the external zone, crossed by routes to the EU cloud.
    const externals = [...nodes.entries()].filter(([id]) => id.startsWith("ext:")).map(([, n]) => n);
    const boundary = externals.length ? (Math.max(...orgs.map(n => n.bottom)) + Math.min(...externals.map(n => n.top))) / 2 : null;

    const shown = edges.filter(visible).filter(e => nodes.has(e.origin));
    // Spread the attachment points on a port so parallel routes do not merge.
    const ports = new Map();
    const attach = (node, edge) => { if (!ports.has(node)) ports.set(node, []); ports.get(node).push(edge); };
    for (const e of shown) { attach(e.origin, e); if (nodes.has(e.dest) && e.dest !== e.origin) attach(e.dest, e); }
    // The gateway is drawn as a bar on the block edge, long enough for every route that uses it.
    // Routes attach in the order of where they lead, so lines to the same side do not cross at the bar.
    const rank = (node, edge) => {
      const other = nodes.get(edge.origin === node ? edge.dest : edge.origin);
      if (edge.dest === edge.origin) return nodes.get(node).y + 1;
      return other ? other.y + (edge.type === "chosen" ? 0 : .5) : -Infinity;
    };
    const STEP = 12;
    for (const [node, list] of ports) {
      list.sort((x, y) => rank(node, x) - rank(node, y));
      const n = nodes.get(node), bar = stage.querySelector('[data-node="' + CSS.escape(node) + '"] .port');
      const length = Math.max(11, (list.length - 1) * STEP + 11);
      if (n.above) { bar.style.inlineSize = length + "px"; bar.style.insetInlineStart = "calc(50% - " + length / 2 + "px)"; }
      else { bar.style.blockSize = length + "px"; bar.style.marginBlockStart = -length / 2 + "px"; }
    }
    const offset = (node, edge) => {
      const list = ports.get(node) || [edge];
      return (list.indexOf(edge) - (list.length - 1) / 2) * STEP;
    };
    const channelEdges = shown.filter(e => nodes.has(e.dest) && e.dest !== e.origin);
    const lane = edge => {
      const i = channelEdges.indexOf(edge), n = channelEdges.length, gap = Math.min(13, (channel.to - channel.from - 16) / Math.max(n, 1));
      return (channel.from + channel.to) / 2 + (i - (n - 1) / 2) * gap;
    };

    const defs = svg("defs");
    for (const name of ["local", "fed", "eu", "other"]) {
      const marker = svg("marker", {id: "arrow-" + name, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse"});
      marker.append(svg("path", {d: "M1 1.5L9 5 1 8.5z", class: "arrow kind-" + name}));
      defs.append(marker);
    }
    const group = svg("g");
    for (const e of shown) {
      const a = nodes.get(e.origin), b = nodes.get(e.dest);
      const y1 = a.y + offset(e.origin, e);
      let points, endMark = null;
      if (e.dest === e.origin) {
        // Local execution never leaves the boundary: a short turn back into the own block.
        points = [{x: a.x, y: y1}, {x: a.x + a.side * 20, y: y1}, {x: a.x + a.side * 20, y: y1 + 18}, {x: a.x + a.side * 8, y: y1 + 18}];
      } else if (!b) {
        points = [{x: a.x, y: y1}, {x: a.x + a.side * 34, y: y1}];
        endMark = points[1];
      } else {
        const x = lane(e), stop = e.type === "chosen" ? 8 : 14;
        let end;
        if (b.above) {
          // Down the channel, across the boundary, into the top of the external block.
          const bx = b.x + offset(e.dest, e), cy = boundary + (channelEdges.filter(c => nodes.get(c.dest)?.above).indexOf(e) - .5) * 7;
          end = {x: bx, y: b.y - stop};
          points = Math.abs(x - bx) < 1.5 ? [{x: a.x, y: y1}, {x, y: y1}, end] : [{x: a.x, y: y1}, {x, y: y1}, {x, y: cy}, {x: bx, y: cy}, end];
        } else {
          const y2 = b.y + offset(e.dest, e);
          end = {x: b.x + b.side * stop, y: y2};
          points = Math.abs(y1 - y2) < 1.5 ? [{x: a.x, y: y1}, end] : [{x: a.x, y: y1}, {x, y: y1}, {x, y: y2}, end];
        }
        if (e.type !== "chosen") endMark = end;
      }
      points = points.filter((p, i) => !i || Math.abs(p.x - points[i - 1].x) + Math.abs(p.y - points[i - 1].y) > .5);
      const d = rounded(points);
      const g = svg("g", {class: "route type-" + e.type + " kind-" + e.kind, "data-edge": e.key});
      const line = svg("path", {d, class: "route-line"});
      if (e.type === "chosen") line.setAttribute("marker-end", "url(#arrow-" + (["local", "fed", "eu"].includes(e.kind) ? e.kind : "other") + ")");
      g.append(svg("path", {d, class: "route-hit"}), line);
      if (endMark) {
        g.append(svg("circle", {cx: endMark.x, cy: endMark.y, r: 5, class: "route-stop"}),
          svg("path", {d: "M" + (endMark.x - 3) + " " + (endMark.y + 3) + "L" + (endMark.x + 3) + " " + (endMark.y - 3), class: "route-stop-bar"}));
      }
      if (e.decisions.length > 1) {
        // Count label on the longest straight run.
        let best = 0;
        for (let i = 1; i < points.length; i++) {
          if (Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y) > Math.hypot(points[best + 1].x - points[best].x, points[best + 1].y - points[best].y)) best = i - 1;
        }
        const mx = (points[best].x + points[best + 1].x) / 2, my = (points[best].y + points[best + 1].y) / 2;
        const text = svg("text", {x: mx, y: my + 4, class: "route-count", "text-anchor": "middle"});
        text.textContent = num(e.decisions.length) + "×";
        g.append(svg("rect", {x: mx - 13, y: my - 9, width: 26, height: 18, class: "route-count-bg"}), text);
      }
      g.addEventListener("click", () => select(e.key));
      g.addEventListener("pointerenter", () => hover(e.key));
      g.addEventListener("pointerleave", () => hover(null));
      group.append(g);
    }
    layer.replaceChildren(defs, group, svg("circle", {r: 6, class: "route-marker", id: "net-marker", visibility: "hidden"}));
    highlight();
  }
  const schedule = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(draw); };

  // ── Selection ────────────────────────────────────────────────────────────
  let hovered = null;
  function hover(key) { hovered = key; highlight(); }
  function highlight() {
    const node = selected && !selected.includes("|") ? selected : null;
    const activeEdge = key => hovered ? key === hovered : selected ? (node ? touches(edges.find(e => e.key === key), node) : key === selected) : false;
    const any = Boolean(hovered || selected);
    const activeNodes = new Set(node ? [node] : []);
    for (const g of layer.querySelectorAll(".route")) {
      const on = activeEdge(g.dataset.edge);
      g.classList.toggle("is-active", on);
      g.classList.toggle("is-dim", any && !on);
      if (on) { const e = edges.find(x => x.key === g.dataset.edge); activeNodes.add(e.origin); activeNodes.add(e.dest); }
    }
    for (const block of stage.querySelectorAll("[data-node]")) {
      block.classList.toggle("is-active", activeNodes.has(block.dataset.node));
      block.classList.toggle("is-dim", any && !activeNodes.has(block.dataset.node));
      block.querySelector(".node-button")?.setAttribute("aria-pressed", String(block.dataset.node === selected));
    }
  }
  function select(key, focusPanel = true) {
    stopPlayback();
    selected = key === selected ? null : key;
    renderPanel();
    highlight();
    if (focusPanel && selected) $("net-panel-title").focus({preventScroll: true});
  }
  stage.addEventListener("click", event => {
    const button = event.target.closest("[data-select]");
    if (button) select(button.dataset.select);
  });

  // ── Side panel ───────────────────────────────────────────────────────────
  function edgeButton(e) {
    const button = el("button", null, "route-item");
    button.type = "button";
    append(button, el("span", null, "key key-" + (e.type === "chosen" ? e.kind : e.type)),
      append(el("span", null, "route-item-text"), el("strong", edgeTitle(e)), el("span", edgeMeta(e))), icon("chevron"));
    button.addEventListener("click", () => select(e.key));
    button.addEventListener("pointerenter", () => hover(e.key));
    button.addEventListener("pointerleave", () => hover(null));
    button.addEventListener("focus", () => hover(e.key));
    button.addEventListener("blur", () => hover(null));
    return button;
  }
  function edgeList(list, none) {
    if (!list.length) return empty(none);
    const ul = el("ul", null, "route-list");
    for (const e of list) ul.append(append(el("li"), edgeButton(e)));
    return ul;
  }
  function backButton() {
    const back = el("button", "Alle gemelde routes", "link-button");
    back.type = "button";
    back.addEventListener("click", () => { select(selected); $("net-panel-title").focus({preventScroll: true}); });
    return back;
  }
  function renderPanel() {
    const s = snapshot, title = $("net-panel-title");
    title.tabIndex = -1;
    if (!s) { title.textContent = "Gemelde routes"; panel.replaceChildren(empty("Onbekend · geen geldige snapshot.")); return; }
    const sourceMark = provenance(s.fixture ? "fixture" : "runtime", s.fixture ? "Fixture · geen uitgevoerde run" : "Runtime-snapshot");
    if (!selected) {
      title.textContent = "Gemelde routes";
      const list = edges.filter(visible);
      panel.replaceChildren(sourceMark,
        el("p", "Kies een route of een organisatie voor de toelichting.", "sub"),
        edgeList(list, s.decisions.length ? "Geen routes voor deze keuze." : "Geen gemelde routebeslissingen."));
      return;
    }
    if (!selected.includes("|")) {
      const mine = edges.filter(e => touches(e, selected));
      const out = mine.filter(e => e.origin === selected), incoming = mine.filter(e => e.dest === selected && e.origin !== selected && e.type === "chosen");
      title.textContent = selected.startsWith("ext:") ? destLabel(selected) : (s.organisations.find(o => o.id === selected)?.label || org(selected));
      const count = (list, type) => list.filter(e => e.type === type).reduce((n, e) => n + e.decisions.length, 0);
      const facts = el("dl", null, "panel-facts");
      const fact = (k, v) => append(facts, append(el("div"), el("dt", k), el("dd", v)));
      if (!selected.startsWith("ext:")) {
        fact("Als herkomst gekozen", num(count(out, "chosen")));
        fact("Als herkomst geweigerd", num(count(out, "denied")));
      }
      fact("Gekozen door anderen", num(incoming.reduce((n, e) => n + e.decisions.length, 0)));
      panel.replaceChildren(backButton(), sourceMark, facts, edgeList(mine, "Geen gemelde routes van of naar deze partij."),
        el("p", "Tellingen zijn beslisrecords in deze snapshot, geen verkeersvolume.", "sub"));
      return;
    }
    const e = edges.find(x => x.key === selected);
    if (!e) { selected = null; return renderPanel(); }
    title.textContent = edgeTitle(e);
    const kindTag = tag(TYPE_LABEL[e.type] + (e.type === "chosen" ? " · " + KIND_LABEL[e.kind].toLowerCase() : ""), e.type === "chosen" ? "info" : "bad");
    const records = el("ul", null, "decision-list");
    for (const d of e.decisions.slice(0, 3)) {
      records.append(append(el("li"), el("strong", d.request_id), el("span", (REASONS[d.reason_code] || d.reason_code) + " (" + d.reason_code + ")"),
        el("span", "Routeruitleg: " + d.explanation, "sub")));
    }
    const more = e.decisions.length > 3 ? el("p", "En nog " + num(e.decisions.length - 3) + " beslisrecords.", "sub") : null;
    const actions = el("div", null, "panel-actions");
    if (e.type === "chosen") {
      const play = el("button", null, "button");
      play.type = "button";
      play.id = "net-play";
      play.setAttribute("aria-describedby", "motion-help");
      append(play, icon("play"), el("span", "Speel route af"));
      play.disabled = reducedMotion.matches;
      play.addEventListener("click", () => playback(e.key));
      actions.append(play);
    }
    const link = el("a", "Alle beslissingen in Routering");
    link.href = "/routering";
    actions.append(link);
    const help = el("p", e.type === "chosen" ? "Afspelen toont eenmalig de weg van dit beslisrecord. Het is een illustratie, geen live verkeer." : "Deze route is niet gekozen; er valt niets af te spelen.", "sub");
    help.id = "motion-help";
    panel.replaceChildren(...[backButton(), sourceMark, kindTag, records, more, actions, help].filter(Boolean));
    updateMotion();
  }

  // ── One-shot replay of a reported route ──────────────────────────────────
  function stopPlayback() {
    if (!running) return;
    cancelAnimationFrame(running.id);
    running.line.classList.remove("is-playing");
    running.line.style.strokeDasharray = "";
    running.line.style.strokeDashoffset = "";
    $("net-marker")?.setAttribute("visibility", "hidden");
    stage.classList.remove("is-playing");
    running = null;
  }
  function playback(key) {
    if (reducedMotion.matches) return;
    stopPlayback();
    const line = layer.querySelector('.route[data-edge="' + CSS.escape(key) + '"] .route-line'), marker = $("net-marker");
    if (!line || !marker) return;
    const length = line.getTotalLength(), started = performance.now();
    line.classList.add("is-playing");
    line.style.strokeDasharray = length + " " + length;
    marker.setAttribute("visibility", "visible");
    marker.setAttribute("class", "route-marker " + line.parentNode.getAttribute("class").split(" ").find(c => c.startsWith("kind-")));
    stage.classList.add("is-playing");
    stage.dataset.played = String(Number(stage.dataset.played || 0) + 1);
    status.textContent = "";
    running = {line, id: 0};
    const step = now => {
      const t = Math.min(1, (now - started) / PLAY_MS), at = line.getPointAtLength(ease(t) * length);
      line.style.strokeDashoffset = String(length * (1 - ease(t)));
      marker.setAttribute("cx", at.x);
      marker.setAttribute("cy", at.y);
      if (t < 1) running.id = requestAnimationFrame(step);
      else { stopPlayback(); status.textContent = "Route-illustratie getoond; geen live verkeer."; }
    };
    running.id = requestAnimationFrame(step);
  }
  function updateMotion() {
    const play = $("net-play");
    if (play) play.disabled = reducedMotion.matches;
    if (reducedMotion.matches) { stopPlayback(); status.textContent = "Animatie uitgeschakeld wegens bewegingsvoorkeur."; }
    else if (status.textContent.startsWith("Animatie uitgeschakeld")) status.textContent = "";
  }
  reducedMotion.addEventListener("change", updateMotion);

  $("net-filter").addEventListener("change", event => {
    filter = event.target.value;
    if (selected?.includes("|") && !visible(edges.find(e => e.key === selected) || {type: ""})) selected = null;
    renderPanel();
    draw();
  });
  new ResizeObserver(schedule).observe(stage);

  return {
    render(s) {
      snapshot = s;
      edges = buildEdges(s);
      if (selected && (selected.includes("|") ? !edges.some(e => e.key === selected) : false)) selected = null;
      renderBlocks(s);
      const total = s.decisions.length;
      $("net-summary").textContent = total
        ? num(total) + (total === 1 ? " beslisrecord" : " beslisrecords") + " in deze snapshot, samengevat in " + num(edges.length) + (edges.length === 1 ? " route" : " routes") + ". Wat niet gemeld is, staat er niet."
        : "Geen beslisrecords ontvangen; toegestane routes zijn onbekend.";
      renderPanel();
      draw();
      updateMotion();
    },
    clear() {
      snapshot = null; edges = []; selected = null;
      stopPlayback();
      $("orgs").replaceChildren(empty("Onbekend · geen geldige snapshot."));
      $("cloud").replaceChildren(empty("Onbekend · geen geldige snapshot."));
      layer.replaceChildren();
      $("net-summary").textContent = "Geen geldige snapshot; het netwerk kan niet worden getekend.";
      renderPanel();
    },
    layout: schedule,
    edges: () => edges,
  };
}
