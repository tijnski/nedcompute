const unknown = "Onbekend";
const number = new Intl.NumberFormat("nl-NL", { maximumFractionDigits: 1 });
const size = (value, units) => value == null ? unknown : `${number.format(value)} ${units}`;
const byId = id => document.getElementById(id);
const stamp = value => value == null ? unknown : new Date(value).toLocaleTimeString("nl-NL");

function facts(node, rows) {
  node.replaceChildren(...rows.flatMap(([label, value]) => {
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value ?? unknown;
    return [term, detail];
  }));
}

function workerCard(worker) {
  const card = document.createElement("article");
  const heading = document.createElement("h2");
  const details = document.createElement("dl");
  const gpu = worker.nvidia?.gpu ?? {};
  const metrics = worker.nvidia?.vllm ?? {};
  const rates = worker.nvidia?.interval_rates ?? {};
  heading.textContent = worker.model;
  details.className = "compute-facts";
  facts(details, [
    ["Werker", worker.worker_id],
    ["Status", worker.online ? "Online · wacht op inschrijving" : "Onbereikbaar"],
    ["GPU", worker.hardware.accelerator],
    ["Quantisatie", worker.quantization],
    ["Runtime", `${worker.runtime} ${worker.runtime_version ?? ""}`],
    ["GPU-belasting", size(gpu["utilization.gpu"], "%")],
    ["VRAM in gebruik", gpu["memory.used"] == null ? unknown : `${gpu["memory.used"]} / ${gpu["memory.total"]} MiB`],
    ["Temperatuur", size(gpu["temperature.gpu"], "°C")],
    ["Vermogen", size(gpu["power.draw"], "W")],
    ["Actief / wachtend", metrics.active_requests == null ? unknown : `${metrics.active_requests} / ${metrics.queue_depth ?? "–"}`],
    ["Uitvoertokens", size(rates.generated_tokens_per_second, "tokens/s")],
    ["Laatste hostmeting", stamp(worker.telemetry_observed_ms)],
  ]);
  card.append(heading, details);
  return card;
}

async function refresh() {
  try {
    const response = await fetch("/api/compute/v1", { cache: "no-store" });
    if (!response.ok) throw Error();
    const data = await response.json();
    const online = data.workers.filter(worker => worker.online).length;
    byId("compute-health").textContent = `${online} van ${data.host.gpu_count} werkers online`;
    facts(byId("vast-host"), [
      ["Vast.ai-instantie", data.host.id],
      ["Totaal VRAM", size(data.host.vram_mib, "MiB")],
      ["Waargenomen huurprijs", `US$ ${data.host.usd_per_host_hour_observed.toFixed(2).replace(".", ",")}/uur`],
      ["Meetbron", "Vast.ai-host · NVIDIA SMI en vLLM"],
    ]);
    byId("workers").replaceChildren(...data.workers.map(workerCard));
  } catch {
    byId("compute-health").textContent = "Statusbron onbereikbaar.";
    byId("workers").replaceChildren();
  } finally {
    setTimeout(refresh, 5000);
  }
}
refresh();
