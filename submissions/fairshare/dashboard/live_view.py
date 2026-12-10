"""Page shells and the closed response shape of the live demonstration profile.

The two pages are static, script-free shells; ``/live.js`` fills them from the three read
endpoints. ``project`` reduces whatever the backend returns to the names of the
``netcompute-live/v1`` contract, so a field outside it never reaches a browser.
"""

import re
from html import escape

from portal_shell import footer, header

HANDLE = re.compile(r"j-[0-9]{4,6}")
ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}")
SAFE_INTEGER = 2**53 - 1  # larger integers would be rounded by the browser
MAX_TEXT = 512
STEPS = (
    ("intake", "Ontvangen en gecontroleerd"),
    ("routing", "Routering"),
    ("reservation", "Reservering op de computemarkt"),
    ("execution", "Uitvoering"),
    ("receipt", "Ondertekend ontvangstbewijs"),
    ("settlement", "Verrekening"),
    ("registration", "Versleutelde auditregistratie"),
    ("proof", "Zero-knowledge-bewijs"),
    ("finalized", "Vastgelegd op het auditgrootboek"),
)
CHAINS = (
    ("market", "Marktgrootboek", "Transacties per opdracht voor de open dataklassen: aanbod, reservering, "
     "vrijgave voor uitvoering en verrekening in fictieve credits."),
    ("audit", "Auditgrootboek", "Alleen commitments en zero-knowledge-bewijzen per organisatie en epoch, "
     "en vrijgegeven totalen. Geen gegevens per opdracht."),
)  # fmt: skip
AUCTION_CHAIN = (
    "auction", "Veilinggrootboek", "De biedingen, vrijgaven en verrekeningen van de veiling, waar de chatdemo "
    "op biedt. Elke 500 ms sluit een blok; hier staan de nieuwste blokken met een transactie, de lege blokken "
    "ertussen niet.")  # fmt: skip
# Closed allowlists: the only step facts and transaction fields that are ever served or shown.
FACT_KEYS = frozenset("""
    input_tokens_estimate max_output_tokens route_basis destination relation model eligible estimated_delay_ms
    reason reference escrow_credits unit_price skipped_reason execution_mode measurement_source input_tokens
    output_tokens units_milli_rwu receipt_profile receipt_verified matches_market_settlement cost_credits
    refund_credits provider record_encrypted retention_hours outcome charge_credits charge_matches_market
    circuit proof_ms proof_bytes epoch gap validators replica_validators replica_bytes
    replica_expires_hours""".split())
FIELD_KEYS = frozenset("""
    stream epoch revision root policy verification circuit proof_bytes new_acc batch_commitment gap
    attestation_bytes job class tier task input output max_price site capacity price units input_tokens
    output_tokens source native_receipt attempt id limit proposal action subject events attempts digest size
    expires""".split())

VALUE = "value"  # text, safe integer, boolean or null
NAMED = "named"  # object keyed by organisation name, with scalar values
_JOB = {name: VALUE for name in ("handle", "organisation", "class", "tier", "task", "path", "state", "submitted_ms")}
_LEDGER = {"profile": VALUE, "chain": VALUE, "height": VALUE, "validators": VALUE}
STATE = {
    "schema_version": VALUE, "execution": VALUE, "trusted_setup": VALUE, "as_of_ms": VALUE, "accepting": VALUE,
    "options": {"organisations": [VALUE, 16], "classes": [{"id": VALUE, "path": VALUE}, 16], "tiers": [VALUE, 16],
                "tasks": [VALUE, 16], "prompt": VALUE},
    "credits": {"issued": VALUE, "balances": NAMED},
    "chains": {"market": _LEDGER, "audit": _LEDGER},
    "audit": {"circuit": VALUE, "min_cohort": VALUE, "streams": [
        {"organisation": VALUE, "epochs_finalized": VALUE, "incomplete_intervals": VALUE, "proof_status": VALUE,
         "disclosed_attempts": VALUE, "replicated_intervals": VALUE}, 16]},
    "jobs": [_JOB, 20],
}  # fmt: skip
JOB = {
    **_JOB, "updated_ms": VALUE,
    "steps": [{"id": VALUE, "status": VALUE, "at_ms": VALUE, "facts": FACT_KEYS,
               "ledger": {"chain": VALUE, "height": VALUE, "kind": VALUE}}, 16],
}  # fmt: skip
EXPLORER = {
    "schema_version": VALUE, "as_of_ms": VALUE,
    "chains": [{
        "id": VALUE, "profile": VALUE, "chain": VALUE, "height": VALUE, "quorum": VALUE, "validators": [VALUE, 16],
        # Optional: how block votes and transactions of this ledger are signed.
        "vote_signatures": VALUE, "transaction_signatures": VALUE,
        "blocks": [{
            "height": VALUE, "time_ms": VALUE, "hash": VALUE, "parent": VALUE, "tx_root": VALUE,
            "state_root": VALUE, "signers": [VALUE, 16],
            "transactions": [{"index": VALUE, "kind": VALUE, "actor": VALUE, "bytes": VALUE, "fields": FIELD_KEYS}, 256],
        }, 64],
    }, 4],
}  # fmt: skip


def _scalar(value):
    if type(value) is bool or (type(value) is int and abs(value) <= SAFE_INTEGER):
        return value
    return value[:MAX_TEXT] if isinstance(value, str) else None


def _reduce(value, shape):
    if value is None:
        return None
    if shape is VALUE:
        return _scalar(value)
    if isinstance(shape, list):
        item, limit = shape
        return [_reduce(entry, item) for entry in value[:limit]] if isinstance(value, list) else None
    if not isinstance(value, dict):
        return None
    if shape is NAMED:
        return {key: _scalar(entry) for key, entry in list(value.items())[:16]
                if isinstance(key, str) and NAME.fullmatch(key)}  # fmt: skip
    if isinstance(shape, frozenset):
        # Facts and fields are text; a number from the backend is shown as the same digits.
        texts = {}
        for key in value:
            entry = _scalar(value[key]) if isinstance(key, str) and key in shape else None
            if entry is not None:
                texts[key] = entry if isinstance(entry, str) else str(entry).lower()
        return texts
    return {key: _reduce(value[key], shape[key]) for key in value if isinstance(key, str) and key in shape}


def project(value, shape):
    """Return ``value`` reduced to the contract's names; raise ValueError when it is not an object.

    Unknown keys are dropped, never copied. A value of an unexpected type becomes null, which
    the page shows as unknown; it is not replaced by zero or by an example.
    """
    if not isinstance(value, dict):
        raise ValueError("Live-antwoord geweigerd")
    return _reduce(value, shape)


def submitted(status, body):
    """Reduce the backend's answer to a job request to ``{"handle"}`` or ``{"error": {"code"}}``."""
    if type(status) is not int or not isinstance(body, dict):
        raise ValueError("Live-antwoord geweigerd")
    handle, error = body.get("handle"), body.get("error")
    if 200 <= status < 300 and isinstance(handle, str) and HANDLE.fullmatch(handle):
        return status, {"handle": handle}
    code = error.get("code") if isinstance(error, dict) else None
    if 400 <= status < 600 and isinstance(code, str) and ERROR_CODE.fullmatch(code):
        return status, {"error": {"code": code}}
    raise ValueError("Live-antwoord geweigerd")


def _page(path, title, body, portalconfig):
    name = "demo" if path == "/demo" else "explorer"
    return f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} | NEDcompute</title>
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/style.css">
  <script type="module" src="/live.js"></script>
</head>
<body class="document-portal" data-live-page="{name}">
  {header(path, portalconfig)}
  <main id="main" tabindex="-1">{body}
  </main>
  {footer(path)}
</body>
</html>
""".encode("utf-8")


def _select(name, label, described=""):
    return (
        f'<div class="field"><label for="job-{name}">{escape(label)}</label>'
        f'<select id="job-{name}" name="{name}"{described} disabled><option value="">Laden…</option></select></div>'
    )


def demo_page(portalconfig=None):
    steps = "\n          ".join(
        f'<li class="live-step" data-step="{name}"><div class="live-step-head"><h3>{escape(title)}</h3></div></li>'
        for name, title in STEPS
    )
    return _page("/demo", "Live demo", f"""
    <header class="page-head">
      <div class="wrap section">
        <h1>Live demo</h1>
        <p class="lead">Verstuur een synthetische rekenopdracht en volg stap voor stap wat ermee gebeurt.
        Deze demonstratie draait op één machine: de inferentie is gesimuleerd, het bewijssysteem gebruikt een
        lokale ontwikkelsetup van één partij (geen ceremonie), elke opdracht gebruikt dezelfde vaste,
        synthetische oefenvraag en credits zijn fictieve rekeneenheden.</p>
        <p class="source-line"><strong>Live sessie</strong> · <span id="live-as-of">Stand laden…</span>
        <span id="live-mode"></span></p>
        <p id="live-problem" class="notice block bad" role="alert" hidden></p>
        <noscript><p class="notice block bad">Deze pagina heeft JavaScript nodig om de live sessie te tonen.</p></noscript>
      </div>
    </header>
    <section class="wrap section" aria-labelledby="demo-submit">
      <div class="section-head">
        <h2 id="demo-submit">Opdracht versturen</h2>
        <p>Kies een organisatie, dataklasse, prioriteit en taak. De inhoud van de opdracht ligt vast op de
        server: de browser verstuurt alleen deze vier keuzes, geen eigen tekst.</p>
      </div>
      <form id="job-form" class="filter-panel" novalidate>
        {_select("organisation", "Organisatie")}
        {_select("class", "Dataklasse", ' aria-describedby="class-paths"')}
        {_select("tier", "Prioriteit")}
        {_select("task", "Taak")}
        <button class="button" id="job-submit" type="submit" disabled>Verstuur opdracht</button>
      </form>
      <p id="form-problem" class="notice block bad" role="alert" hidden></p>
      <ul id="class-paths" class="plain-list">
        <li>openbaar, intern: verrekening per opdracht op de computemarkt, plus batchbewijs.</li>
        <li>vertrouwelijk, bijzonder: geen transactie per opdracht; alleen versleutelde registratie en een
        zero-knowledge-batchbewijs.</li>
      </ul>
      <p class="evidence-label"><strong>Vaste synthetische oefenvraag (niet aanpasbaar):</strong>
      <span id="job-prompt">Laden…</span></p>
    </section>
    <div class="band">
      <div class="wrap status-grid">
        <section class="live-main" aria-labelledby="demo-lifecycle">
          <h2 id="demo-lifecycle" tabindex="-1">Levensloop van de opdracht</h2>
          <p id="job-status" class="evidence-label live-status" role="status" aria-live="polite">Nog geen
          opdracht gekozen. Verstuur een opdracht of kies er een onder Recente opdrachten.</p>
          <div id="job-summary"></div>
          <ol id="job-steps" class="live-steps">
          {steps}
          </ol>
        </section>
        <section class="live-side" aria-labelledby="demo-network">
          <h2 id="demo-network">Stand van het netwerk</h2>
          <div class="source">
            <h3>Credits per organisatie</h3>
            <div id="live-credits"><p class="sub">Laden…</p></div>
          </div>
          <div class="source">
            <h3>Bewijsstatus per organisatie</h3>
            <div id="live-proofs"><p class="sub">Laden…</p></div>
          </div>
          <div class="source">
            <h3>Grootboeken</h3>
            <div id="live-chains"><p class="sub">Laden…</p></div>
          </div>
        </section>
      </div>
    </div>
    <section class="wrap section" aria-labelledby="demo-recent">
      <div class="section-head">
        <h2 id="demo-recent">Recente opdrachten</h2>
        <p>De laatste opdrachten van deze sessie, de nieuwste eerst. Kies een opdracht om de levensloop
        te tonen.</p>
      </div>
      <div id="recent-jobs"><p class="empty">Nog geen opdrachten in deze sessie.</p></div>
    </section>""", portalconfig)  # fmt: skip


def explorer_page(portalconfig=None):
    capabilities = (portalconfig or {}).get("capabilities") or {}
    auction = bool((capabilities.get("auction") or {}).get("available"))
    ledgers = (AUCTION_CHAIN, *CHAINS) if auction else CHAINS
    count = "drie" if auction else "twee"
    extra = (" Het veilinggrootboek toont de transacties van de veiling; een antwoord in de chatdemo "
             "verwijst naar zijn verrekening op dat grootboek." if auction else "")  # fmt: skip
    chains = "".join(f"""
    <section class="wrap section" aria-labelledby="chain-{name}">
      <div class="section-head">
        <h2 id="chain-{name}">{escape(title)}</h2>
        <p>{escape(summary)}</p>
      </div>
      <div id="{name}-facts"><p class="empty">Grootboek laden…</p></div>
      <div id="{name}-blocks"></div>
    </section>""" for name, title, summary in ledgers)  # fmt: skip
    return _page("/verkenner", "Verkenner", f"""
    <header class="page-head">
      <div class="wrap section">
        <h1>Verkenner</h1>
        <p class="lead">Deze live sessie gebruikt {count} besloten grootboeken. Een blok is pas vastgelegd als ten
        minste 3 van de 4 validatoren het hebben ondertekend. Het marktgrootboek toont transacties per opdracht
        voor de open dataklassen; het auditgrootboek toont alleen commitments en bewijzen.{extra}</p>
        <p class="evidence-label"><strong>Vertrouwelijke opdrachten staan hier niet afzonderlijk.</strong>
        Een opdracht in de klasse vertrouwelijk of bijzonder krijgt geen eigen transactie op een grootboek;
        ze telt alleen mee in een bewezen batch van haar organisatie.</p>
        <p class="source-line"><strong>Live sessie</strong> · <span id="live-as-of">Stand laden…</span></p>
        <p id="live-problem" class="notice block bad" role="alert" hidden></p>
        <p id="explorer-target" class="evidence-label live-status" role="status" aria-live="polite" hidden></p>
        <noscript><p class="notice block bad">Deze pagina heeft JavaScript nodig om de grootboeken te tonen.</p></noscript>
      </div>
    </header>{chains}""", portalconfig)  # fmt: skip
