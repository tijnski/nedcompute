"""Page shell and closed response shape of the read-only auction page (``/veiling``).

``AuctionView(backend)`` wraps an object whose ``snapshot()`` returns the
``netcompute-auction/v1`` dict. Every answer is rebuilt from the allowlist below: a key
outside it is never copied, a value of the wrong type or outside its bounds becomes null
(the page shows "onbekend", never zero), and a failing backend gives one fixed 503 body.
Nothing is cached, so a failure never serves earlier numbers.
"""

import re
from html import escape

from portal_shell import footer, header

CONTRACT = "netcompute-auction/v1"
PAGE = "/veiling"
ENDPOINT = "/api/auction/v1/state"
SCRIPT = "/auction.js"
CAPABILITY = {"available": True, "status": "available", "page": PAGE, "endpoint": ENDPOINT,
              "data_mode": "live_demo", "execution": "secure_loopback_mock"}  # fmt: skip
UNAVAILABLE = {"error": {"code": "auction_unavailable"}}
SAFE_INTEGER = 2**53 - 1  # larger integers would be rounded by the browser
MAX_TEXT = 64

INTEGER = "integer"  # whole number, 0 … 2^53 - 1
TEXT = "text"  # printable, at most MAX_TEXT characters
FLAG = "flag"  # true or false
STATE = {
    "contract": TEXT, "as_of_ms": INTEGER,
    "block": {"height": INTEGER, "as_of_ms": INTEGER, "target_ms": INTEGER, "interval_ms": INTEGER,
              "finality_ms": INTEGER, "status": TEXT, "validators": INTEGER, "quorum": INTEGER,
              "vote_profile": TEXT, "transaction_profile": TEXT},
    "services": [{"id": TEXT, "label": TEXT, "objective_ms": INTEGER, "multiplier": INTEGER}, 8],
    "multiplier_denominator": INTEGER, "automatic": FLAG,
    "queue": {"pending": INTEGER, "reserved": INTEGER, "reserved_credits": INTEGER},
    "totals": {"settled": INTEGER, "credits": INTEGER, "expired": INTEGER},
    "employee": {"organisation": TEXT, "limit": INTEGER, "per_request": INTEGER, "used": INTEGER,
                 "pending": INTEGER, "reserved": INTEGER, "remaining": INTEGER, "period_ms": INTEGER,
                 "period_end_ms": INTEGER},
    "providers": [{"site": TEXT, "organisation": TEXT, "capacity": INTEGER, "reserved": INTEGER, "status": TEXT,
                   "base_price": INTEGER, "source": TEXT}, 8],
    "jobs": [{"priority": TEXT, "class": TEXT, "tier": TEXT, "state": TEXT, "submitted_ms": INTEGER, "allocation_height": INTEGER,
              "terminal_ms": INTEGER, "cost": INTEGER, "refund": INTEGER, "site": TEXT, "usage": TEXT}, 12],
    "transactions": [{"kind": TEXT, "height": INTEGER, "id": TEXT}, 12],
    "engines": [{"label": TEXT, "gpu": TEXT, "sites": TEXT, "status": TEXT, "served": INTEGER,
                 "failed": INTEGER, "last_ms": INTEGER, "meter": TEXT, "location": TEXT}, 4],
}  # fmt: skip
SECTIONS = (
    ("block", "Blokstatus", "Het laatste blok van het marktgrootboek van deze demo."),
    ("services", "Prioriteiten", "Elke prioriteit heeft een doeltijd en een prijsfactor op de basisprijs."),
    ("queue", "Wachtrij", "Wat nu wacht of gereserveerd is, en de totalen van deze sessie in fictieve credits."),
    ("employee", "Creditlimiet van de synthetische medewerker",
     "Een fictieve medewerker met een limiet per periode. Er zijn geen persoonsgegevens."),
    ("providers", "Aanbieders", "De rekenlocaties die capaciteit aanbieden in deze demo."),
    ("engines", "Rekenkracht achter de antwoorden",
     "Een demo-engine op gehuurde GPU's schrijft de antwoorden, in de plaats van de rekenlocaties; de tabel zegt "
     "waar elke GPU staat. "
     "Is zij niet bereikbaar, dan is het antwoord gesimuleerd. Staat er een meter bij, dan meet die op de GPU-host "
     "de tokens en ondertekent ze met een eigen sleutel; het grootboek rekent dan af op die gemeten tokens."),
    ("jobs", "Recente opdrachten",
     "De nieuwste eerst. Alleen dataklasse, prioriteit, status en bedragen; geen inhoud. De dataklasse staat in "
     "het bod op het grootboek, en de veiling wijst alleen een locatie toe die het beleid voor die klasse toestaat. Afrekening zegt of de kosten "
     "volgen uit gemeten tokens met een ondertekend bonnetje van de GPU-worker, of uit een schatting."),
    ("transactions", "Recente grootboektransacties", "De laatste transacties op het marktgrootboek."),
)  # fmt: skip


def _reduce(value, shape):
    if shape is INTEGER:
        return value if type(value) is int and 0 <= value <= SAFE_INTEGER else None
    if shape is TEXT:
        return value if type(value) is str and len(value) <= MAX_TEXT and value.isprintable() else None
    if shape is FLAG:
        return value if type(value) is bool else None
    if isinstance(shape, list):
        item, limit = shape
        if not isinstance(value, list):
            return None
        return [_reduce(entry, item) for entry in value if isinstance(entry, dict)], limit
    if not isinstance(value, dict):
        return None
    reduced = {}
    for key, rule in shape.items():
        entry = _reduce(value.get(key), rule)
        if isinstance(rule, list) and entry is not None:
            rows, limit = entry
            if key == "jobs":
                # Newest first, before the bound is applied; a job without a time keeps its place at the end.
                rows.sort(key=lambda job: -1 if job["submitted_ms"] is None else job["submitted_ms"], reverse=True)
            entry = rows[:limit]
        reduced[key] = entry
    return reduced


def project(snapshot):
    """Return ``snapshot`` rebuilt from the allowlist; raise ValueError when it is not this contract."""
    if not isinstance(snapshot, dict) or snapshot.get("contract") != CONTRACT:
        raise ValueError("Veilingantwoord geweigerd")
    return _reduce(snapshot, STATE)


class AuctionView:
    """What ``server.make_handler(..., auction=...)`` needs for the page and its one read route."""

    def __init__(self, backend):
        self.backend = backend

    def snapshot(self):
        """The backend's snapshot, reduced to the contract; raises when it is unavailable or malformed."""
        return project(self.backend.snapshot())

    def state(self):
        """``(status, body)`` for ``GET /api/auction/v1/state``; never an exception or its text."""
        try:
            return 200, self.snapshot()
        except Exception:
            return 503, {"error": dict(UNAVAILABLE["error"])}

    def transaction(self, tx_id):
        if not re.fullmatch(r"[0-9a-f]{64}", tx_id):
            return 404, None
        try:
            row = self.backend.transaction(tx_id)
            if row is None:
                return 404, None
            if (not isinstance(row, dict) or row.get("id") != tx_id
                    or row.get("kind") != "settle" or type(row.get("height")) is not int
                    or not 1 <= row["height"] <= SAFE_INTEGER):
                return 503, None
            return 200, {"id": tx_id, "kind": "settle", "height": row["height"]}
        except Exception:
            return 503, None

    def chain(self):
        """The auction's ledger for the explorer page, or None when the backend cannot give it."""
        try:
            value = self.backend.explorer()
        except Exception:
            return None
        return value if isinstance(value, dict) else None

    def page(self, portalconfig=None):
        return page(portalconfig)


def page(portalconfig=None):
    sections = "".join(f"""
    <section class="wrap section auction-section" aria-labelledby="auction-{name}-title">
      <div class="section-head">
        <h2 id="auction-{name}-title">{escape(title)}</h2>
        <p>{escape(summary)}</p>
      </div>
      <div id="auction-{name}" class="auction-host"><p class="empty">Laden…</p></div>
    </section>""" for name, title, summary in SECTIONS)  # fmt: skip
    return f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Veiling | NEDcompute</title>
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/style.css">
  <script type="module" src="{SCRIPT}"></script>
</head>
<body class="document-portal">
  {header(PAGE, portalconfig)}
  <main id="main" tabindex="-1">
    <header class="page-head">
      <div class="wrap section">
        <h1>Veiling</h1>
        <p class="lead">Elke 500 ms sluit een blok. Elk blok is een veiling: het hoogste bod binnen de regels krijgt de rekenkracht, de rest wacht op het volgende blok.</p>
        <section id="auction-notice" aria-label="Kanttekening bij deze demo">
        <p class="evidence-label auction-note"><strong>Synthetische demo:</strong> fictieve credits en lokale validators. De antwoorden zijn gesimuleerd, of komen van een demo-engine op gehuurde GPU's in of buiten de EU. Voer geen persoonsgegevens of vertrouwelijke informatie in.</p>
        </section>
        <p class="sub">Zelf bieden: stel in de <a href="/chat">chatdemo</a> onder het tekstveld de snelheid in (Auto, Batch, Laag, Normaal of Spoed). Je bericht is dan een bod; het antwoord sluit af met wat de veiling besliste.</p>
        <div id="auction-status" role="status" aria-live="polite"></div>
        <noscript><p class="notice block bad">Deze pagina heeft JavaScript nodig om de veiling te tonen.</p></noscript>
      </div>
    </header>{sections}
  </main>
  {footer(PAGE)}
</body>
</html>
""".encode("utf-8")


def transaction_page(row, portalconfig=None, *, unavailable=False):
    """Render a public synthetic settlement reference without job content or identity.

    Without a row the page says why: the lookup itself failed (``unavailable``), or this
    session's ledger does not hold the transaction.
    """
    capabilities = (portalconfig or {}).get("capabilities") or {}
    explorer = bool((capabilities.get("explorer") or {}).get("available"))
    where = ("De pagina Verkenner toont dit grootboek naast de andere grootboeken van de demo."
             if explorer else
             "De pagina Verkenner toont de andere grootboeken van de demo; deze verrekening staat daar niet in.")  # fmt: skip
    if row:
        details = (
            '<p>Deze verrekening is door de lokale demovalidators gecertificeerd.</p>'
            f'<dl><dt>Transactie-ID</dt><dd><code>{escape(row["id"])}</code></dd>'
            f'<dt>Blokhoogte</dt><dd>{row["height"]}</dd>'
            '<dt>Type</dt><dd>Verrekening (settle)</dd></dl>'
        )  # fmt: skip
        if explorer:
            # The explorer opens and marks this block of the auction's ledger.
            details += (f'<p><a class="button" href="/verkenner#auction-{row["height"]}">'
                        f'Bekijk blok {row["height"]} in de verkenner</a></p>')  # fmt: skip
    elif unavailable:
        details = '<p>De veiling is nu niet bereikbaar. Probeer het over een ogenblik opnieuw.</p>'
    else:
        details = (
            '<p>Deze transactie is niet beschikbaar in de huidige demosessie.</p>'
            '<p>Het grootboek van deze demo begint opnieuw bij elke herstart van de dienst. Een verrekening '
            'van daarvoor is dan niet meer op te zoeken, ook als een eerder gesprek de link nog toont.</p>'
        )  # fmt: skip
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blockchaintransactie | NEDcompute</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/style.css">
</head><body class="document-portal">
{header(PAGE, portalconfig)}
<main id="main" tabindex="-1" class="wrap section">
<h1>Blockchaintransactie</h1>{details}
<p>Dit is het grootboek van de veiling in deze synthetische demo, met fictieve credits: geen productiebetalingen en geen vertrouwelijke inhoud. {where}</p>
<p><a href="/veiling">Naar de veiling</a> · <a href="/chat">Naar de chatdemo</a></p>
</main>{footer(PAGE)}</body></html>""".encode("utf-8")
