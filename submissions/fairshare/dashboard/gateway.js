const form = document.querySelector("#gateway-form");
const notice = document.querySelector("#gateway-notice");
const summary = document.querySelector("#gateway-summary");
const detail = document.querySelector("#gateway-detail");
const credential = document.querySelector("#gateway-token");

function clearResults() {
  summary.replaceChildren();
  detail.textContent = "";
  detail.hidden = true;
}

function facts(entries) {
  for (const [label, value] of entries) {
    const term = document.createElement("dt");
    const definition = document.createElement("dd");
    term.textContent = label;
    definition.textContent = String(value);
    summary.append(term, definition);
  }
}

credential.addEventListener("input", clearResults);
window.addEventListener("pagehide", () => {
  credential.value = "";
  clearResults();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearResults();
  const action = event.submitter?.value ?? "status";
  const receipt = document.querySelector("#gateway-receipt").value.trim();
  if (action !== "status" && !/^rec_[0-9a-f-]{36}$/.test(receipt)) {
    notice.textContent = "Vul een geldig bewijsnummer in.";
    return;
  }
  const supplied = credential.value;
  credential.value = "";
  notice.textContent = "Gegevens ophalen…";
  const root = "/api/gateway/v1";
  const path = action === "status" ? root + "/status" : root + "/receipts/" + receipt;
  try {
    const response = await fetch(action === "content" ? path + "/content" : path, {
      method: action === "content" ? "POST" : "GET",
      cache: "no-store",
      headers: {Authorization: "Bearer " + supplied},
    });
    if (!response.ok) {
      notice.textContent = "Gegevens niet beschikbaar of toegang geweigerd.";
      return;
    }
    const data = await response.json();
    if (action === "status") {
      facts([
        ["Organisatie", data.organisation_id],
        ["In behandeling", data.active_and_retained.pending ?? 0],
        ["Afgerond en bewaard", data.active_and_retained.completed ?? 0],
        ["Auditgebeurtenissen geregistreerd", data.audit.registered_events],
        ["Auditgebeurtenissen bewezen", data.audit.proven_events],
        ["Auditgebeurtenissen zonder bewijs", data.audit.unproven_events],
        ["Versleutelde objecten in de kluis", data.audit.vault.retained],
        ["Objecten in afwachting van verwijdering", data.audit.vault.purge_pending],
        ["Mislukte verwijderingen", data.audit.vault.purge_failed],
        ["Financiële verrekening", ({
          awaiting_cohort: "Wacht op een goedgekeurd cohort",
          awaiting_provider_cohort: "Wacht op voldoende opdrachten per aanbieder",
          audit_hold: "Wacht op beoordeling van het auditregister",
          settled: "Vastgelegd in het marktgrootboek",
          retry_pending: "Wacht op herstel",
        })[data.credit_settlement?.state] ?? "Niet beschikbaar"],
      ]);
      if (data.credit_settlement?.balance !== undefined) {
        facts([
          ["Resterende fictieve credits", data.credit_settlement.balance],
          ["Verrekende fictieve credits", data.credit_settlement.cumulative],
        ]);
      }
      if (data.credit_settlement?.audit_hold) {
        facts([["Nieuwe verrekening", "Wacht op beoordeling van het auditregister"]]);
      }
      if (data.credit_settlement?.mode === "provider_escrow") {
        const escrow = data.credit_settlement;
        facts([
          ["Gestort in escrow", escrow.funded],
          ["Beschikbaar voor nieuwe opdrachten", escrow.available],
          ["Gereserveerd voor opdrachten", escrow.reserved],
          ["Geblokkeerd voor beoordeling", escrow.stranded],
          ...Object.entries(escrow.payouts ?? {}).map(
            ([provider, amount]) => [`Laatste uitbetaling aan ${provider}`, amount],
          ),
        ]);
      }
      if (data.validator_replica) {
        const replica = data.validator_replica;
        facts([
          ["Kopie bij validators", ({
            awaiting_batch: "Wacht op een geverifieerde batch",
            replicated: "Versleutelde kopie vastgelegd",
            revoked: "Sleutel ingetrokken",
            expired: "Verlopen en verwijderd uit beheerde opslag",
            unavailable: "Bewijsmateriaal niet beschikbaar",
            prune_pending: "Verwijdering nog niet overal bevestigd",
            retry_pending: "Wacht op herstel",
          })[replica.state] ?? "Onbekend"],
          ["Validators met een geldige kopie", replica.validators_holding ?? "Onbekend"],
        ]);
      }
    } else if (action === "receipt") {
      const result = data.audit.at(-1)?.status;
      facts([
        ["Bewijsnummer", receipt],
        ["Grootboekbewijs", result?.proof_verified ? "Geverifieerd" : "Nog niet geverifieerd"],
        ["Opname in broncommitment", result?.inclusion === "recomputed_source_commitment_matches"
          ? "Opnieuw berekend en komt overeen" : "Niet bevestigd"],
      ]);
      detail.textContent = data.receipt;
      detail.hidden = false;
    } else {
      detail.textContent = JSON.stringify({invoer: data.request, uitvoer: data.result}, null, 2);
      detail.hidden = false;
    }
    notice.textContent = "Gegevens opgehaald.";
  } catch {
    notice.textContent = "De gateway kon niet worden bereikt.";
  }
});
