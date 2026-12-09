const byId = id => document.getElementById(id);
const unknown = "Onbekend";
const bytes = value => value == null ? unknown : `${(value / 1048576).toFixed(0)} MiB`;
const stamp = value => value == null ? unknown : new Date(value).toLocaleTimeString("nl-NL");
const facts = (node, values) => {
  const elements = [];
  for (const [label, value] of values) {
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value ?? unknown;
    elements.push(term, detail);
  }
  node.replaceChildren(...elements);
};
const states = {
  RESERVED: "Kredieten gereserveerd",
  DISPATCHED: "Vrijgegeven voor uitvoering",
  SETTLEMENT_PENDING: "Verrekening in behandeling",
  SETTLED: "Verrekend op het grootboek",
  RECONCILIATION_REQUIRED: "Controle vereist",
  REJECTED: "Geweigerd",
  DEFERRED: "Uitgesteld",
};
let active = false;
function showJob(job) {
  if (!job) return;
  const usage = job.usage || {};
  const measurement = job.measurements || {};
  byId("job-status").textContent = states[job.state] || job.state;
  facts(byId("compute-job"), [
    ["Werkopdracht", job.request_id], ["Werkstation", job.site],
    ["Model", measurement.model], ["Status", states[job.state] || job.state],
    ["Reserve / kosten / retour", job.escrow == null ? unknown :
      `${job.escrow} / ${job.charge ?? "–"} / ${job.refund ?? "–"} rekeneenheden`],
    ["Blok uitvoering / verrekening", `${job.dispatch_height ?? "–"} / ${job.settlement_height ?? "–"}`],
    ["Uitvoeringsbewijs", job.receipt_verified ? "Ed25519 + ML-DSA-65 geverifieerd" : unknown],
    ["Bewijshash", job.receipt_digest],
    ["Tokens in / uit", usage.prompt_tokens == null ? unknown :
      `${usage.prompt_tokens} / ${usage.completion_tokens} · runtime`],
    ["Eerste fragment", measurement.ttft_ms == null ? unknown : `${measurement.ttft_ms} ms`],
    ["Vertrouwelijke audit", "Afzonderlijk profiel"],
  ]);
}
async function refresh() {
  try {
    const response = await fetch("/api/compute/v1", {cache: "no-store"});
    if (!response.ok) throw Error();
    const data = await response.json();
    const cards = data.workers.map(worker => {
      const card = document.createElement("article");
      const heading = document.createElement("h2");
      const details = document.createElement("dl");
      heading.textContent = worker.worker_id;
      details.className = "compute-facts";
      card.append(heading, details);
      const hardware = worker.hardware || {};
      const telemetry = worker.telemetry || {};
      facts(details, [
        ["Organisatie", worker.organisation],
        ["Status", worker.online ? "Online" : "Onbereikbaar"],
        ["Runtime", [worker.runtime, worker.runtime_version].filter(Boolean).join(" ")],
        ["Model", worker.model],
        ["Accelerator", hardware.chip || hardware.accelerator],
        ["Gedeeld geheugen", bytes(hardware.unified_memory_bytes)],
        ["Modelgeheugen op GPU", bytes(telemetry.model_gpu_bytes)],
        ["GPU-belasting", telemetry.utilisation_percent],
        ["Actief / gereserveerd / vrij",
          `${worker.active_requests ?? "–"} / ${worker.outstanding_reservations ?? "–"} / ${worker.available_slots}`],
        ["Wachtrij", worker.queue_depth],
        ["Laatste meting", stamp(worker.observed_ms)],
        ["Bron", [worker.hybrid_verified && "Hybride geverifieerd", hardware.source].filter(Boolean).join(" · ") || unknown],
      ]);
      return card;
    });
    byId("workers").replaceChildren(...cards);
    byId("compute-health").textContent = `${data.workers.filter(worker => worker.online).length} van ${data.workers.length} werkers online`;
    if (!active) showJob(data.latest);
  } catch {
    byId("workers").replaceChildren();
    byId("compute-health").textContent = "Statusbron onbereikbaar.";
  }
}
byId("compute-form").addEventListener("submit", async event => {
  event.preventDefault();
  active = true;
  byId("submit-job").disabled = true;
  byId("compute-answer").textContent = "";
  byId("job-status").textContent = "Aanvraag verzonden…";
  try {
    const response = await fetch("/demo/compute/v1", {
      method: "POST",
      headers: {"Content-Type": "application/json", Authorization: `Bearer ${byId("compute-token").value}`},
      body: JSON.stringify({request_id: crypto.randomUUID()}),
    });
    if (!response.ok) throw Error(response.status === 403 ? "Onjuiste lokale democode." : "Aanvraag geweigerd.");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += value;
      if (buffer.length > 262144) throw Error("Uitvoer overschrijdt de limiet.");
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const [type, message] = buffer.slice(0, boundary).split("\n");
        buffer = buffer.slice(boundary + 2);
        const data = JSON.parse(message.slice(6));
        if (type === "event: job") showJob(data);
        if (type === "event: delta") byId("compute-answer").append(data.text);
        if (type === "event: job_error") throw Error(data.message);
      }
    }
  } catch (error) {
    byId("job-status").textContent = error.message;
  } finally {
    active = false;
    byId("submit-job").disabled = false;
    await refresh();
  }
});
refresh();
setInterval(refresh, 4000);
