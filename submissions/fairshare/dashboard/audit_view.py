"""Render the confidential-audit status summary in the existing portal (read-only).

The summary carries approved aggregate totals, proof envelopes and, for an organisation's
own operator view, aggregate retention status. ``validate`` accepts exactly that v1 shape
and ``page`` renders nothing else: an unknown field, type or status is refused, not shown.
"""

import re
from html import escape

from portal_shell import footer, header, recorded_at

SOURCE = "onegov-confidential-audit/v1"
EXECUTION = "secure_loopback_mock"
DEV_SETUP = "dev-local-single-party"
AUDIENCES = ("organisation", "public")
PROOF_STATUS = ("verified", "pending", "none")
# Closed allowlist: the only total names that are ever accepted or shown.
TOTALS = (
    "attempts", "logical_jobs", "receipts", "completed", "partial", "failed", "cancelled", "rejected",
    "unknown_outcome", "billable", "unknown_usage_attempts", "units_mock_token_estimate",
    "units_provider_reported", "units_independently_measured", "input_tokens", "output_tokens",
    "charge", "adjustments", "adjustment_credit", "adjustment_debit", "policy_exceptions", "gap_records",
)
COUNT, UNITS, CREDITS = "aantal", "milli-RWU", "credits"
DISCLOSED = (
    ("Aantallen", (
        ("Pogingen", "attempts", COUNT),
        ("Logische opdrachten", "logical_jobs", COUNT),
        ("Ontvangstbewijzen", "receipts", COUNT),
        ("Uitkomst: voltooid", "completed", COUNT),
        ("Uitkomst: gedeeltelijk", "partial", COUNT),
        ("Uitkomst: mislukt", "failed", COUNT),
        ("Uitkomst: geannuleerd", "cancelled", COUNT),
        ("Uitkomst: geweigerd", "rejected", COUNT),
        ("Uitkomst: onbekend", "unknown_outcome", COUNT),
        ("Factureerbaar", "billable", COUNT),
    )),
    ("Gebruik naar meetbron", (
        ("Geschat (mock-tokenschatting)", "units_mock_token_estimate", UNITS),
        ("Door aanbieder gerapporteerd", "units_provider_reported", UNITS),
        ("Onafhankelijk gemeten", "units_independently_measured", UNITS),
        ("Gebruik onbekend (pogingen)", "unknown_usage_attempts", COUNT),
        ("Invoertokens", "input_tokens", "tokens"),
        ("Uitvoertokens", "output_tokens", "tokens"),
    )),
    ("Verrekening", (
        ("Kosten", "charge", CREDITS),
        ("Correcties", "adjustments", COUNT),
        ("Correcties: bijgeschreven", "adjustment_credit", CREDITS),
        ("Correcties: afgeschreven", "adjustment_debit", CREDITS),
        ("Beleidsuitzonderingen", "policy_exceptions", COUNT),
        ("Niet-bewezen gebeurtenissen", "gap_records", COUNT),
    )),
)  # fmt: skip
CIRCUIT_STATUS = {"active": "Actief", "disabled": "Uitgeschakeld", "retired": "Buiten gebruik"}

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
HEX64 = re.compile(r"[0-9a-f]{64}")
DECIMAL = re.compile(r"0|[1-9][0-9]{0,77}")
SAFE_INTEGER = 2**53 - 1  # the same summary is served as JSON; a browser must not round it


def _fail(path):
    # Only this module's own field names: never an unexpected key or any value.
    raise ValueError(f"Auditsamenvatting geweigerd: onbekend of ongeldig bij {path}")


def _keys(value, path, names):
    if not isinstance(value, dict) or set(value) != set(names):
        _fail(path)
    return value


def _items(value, path):
    if not isinstance(value, (list, tuple)):
        _fail(path)
    return value


def _text(value, path, pattern=TOKEN):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        _fail(path)


def _choice(value, path, options):
    if not isinstance(value, str) or value not in options:
        _fail(path)


def _int(value, path, minimum=0):
    if type(value) is not int or not minimum <= value <= SAFE_INTEGER:
        _fail(path)


def _bool(value, path):
    if type(value) is not bool:
        _fail(path)


def _ints(value, path, names):
    for name in names:
        _int(value[name], f"{path}.{name}")


def _validate_retention(value):
    path = "$.retention"
    counts = ("registered_events", "proven_events", "unproven_events", "gap_events", "retained_records",
              "open_attempts", "content_items_retained")  # fmt: skip
    _keys(value, path, ("organisation", "max_retention_hours", *counts, "vault", "last_purge", "intake"))
    _text(value["organisation"], f"{path}.organisation")
    _int(value["max_retention_hours"], f"{path}.max_retention_hours", 1)
    _ints(value, path, counts)
    states = ("retained", "expired", "purge_pending", "purge_failed", "missed_bound")
    _ints(_keys(value["vault"], f"{path}.vault", states), f"{path}.vault", states)
    purge = value["last_purge"]
    if purge is not None:
        measured = ("observed_at", "purged", "purge_pending", "purge_failed")
        _ints(_keys(purge, f"{path}.last_purge", (*measured, "complete")), f"{path}.last_purge", measured)
        _bool(purge["complete"], f"{path}.last_purge.complete")
    intake = _keys(value["intake"], f"{path}.intake", ("accepting", "reason"))
    _bool(intake["accepting"], f"{path}.intake.accepting")
    if intake["reason"] is not None:
        _text(intake["reason"], f"{path}.intake.reason")
    elif not intake["accepting"]:
        _fail(f"{path}.intake.reason")


def validate(data):
    """Raise ValueError unless ``data`` is exactly the closed v1 summary shape."""
    _keys(data, "$", ("schema_version", "audience", "execution", "as_of_ms", "ledger", "circuit",
                      "min_cohort", "streams", "envelopes", "retention"))  # fmt: skip
    _choice(data["schema_version"], "$.schema_version", (SOURCE,))
    _choice(data["audience"], "$.audience", AUDIENCES)
    # The page states that inference is simulated; any other execution mode is not understood.
    _choice(data["execution"], "$.execution", (EXECUTION,))
    _int(data["as_of_ms"], "$.as_of_ms")
    _int(data["min_cohort"], "$.min_cohort", 1)

    ledger = _keys(data["ledger"], "$.ledger", ("profile", "chain", "height", "validators", "finalized_by"))
    _text(ledger["profile"], "$.ledger.profile")
    _text(ledger["chain"], "$.ledger.chain", HEX64)
    _ints(ledger, "$.ledger", ("height", "validators"))
    for index, signer in enumerate(_items(ledger["finalized_by"], "$.ledger.finalized_by")):
        _text(signer, f"$.ledger.finalized_by[{index}]")

    names = ("id", "curve", "scheme", "status", "setup")
    circuit = _keys(data["circuit"], "$.circuit", (*names, "vk_sha256"))
    for name in names:
        _text(circuit[name], f"$.circuit.{name}")
    _text(circuit["vk_sha256"], "$.circuit.vk_sha256", HEX64)

    organisations = set()
    for index, stream in enumerate(_items(data["streams"], "$.streams")):
        path = f"$.streams[{index}]"
        counts = ("epochs_finalized", "incomplete_intervals", "disclosures")
        _keys(stream, path, ("organisation", *counts, "source_pending", "proof_status", "disclosure"))
        _text(stream["organisation"], f"{path}.organisation")
        if stream["organisation"] in organisations:
            _fail(f"{path}.organisation")
        organisations.add(stream["organisation"])
        _ints(stream, path, counts)
        _bool(stream["source_pending"], f"{path}.source_pending")
        _choice(stream["proof_status"], f"{path}.proof_status", PROOF_STATUS)
        disclosure = stream["disclosure"]
        if disclosure is not None:
            path += ".disclosure"
            _keys(disclosure, path, ("epoch", "events", "totals"))
            _int(disclosure["epoch"], f"{path}.epoch")
            _text(disclosure["events"], f"{path}.events", DECIMAL)
            totals = _keys(disclosure["totals"], f"{path}.totals", TOTALS)
            for name in TOTALS:
                _text(totals[name], f"{path}.totals.{name}", DECIMAL)

    for index, envelope in enumerate(_items(data["envelopes"], "$.envelopes")):
        path = f"$.envelopes[{index}]"
        counts = ("epoch", "height", "source_revision", "proof_bytes")
        _keys(envelope, path, ("stream", "circuit", "gap", "verified", *counts))
        _text(envelope["stream"], f"{path}.stream")
        _text(envelope["circuit"], f"{path}.circuit")
        _ints(envelope, path, counts)
        if type(envelope["gap"]) is not int or envelope["gap"] not in (0, 1):
            _fail(f"{path}.gap")
        _bool(envelope["verified"], f"{path}.verified")

    retention = data["retention"]
    if retention is not None:
        if data["audience"] != "organisation":
            _fail("$.retention")  # the public view never carries an organisation's retention status
        _validate_retention(retention)


class _Markup(str):
    """HTML assembled here from escaped parts; every other value is escaped on output."""


def _cell(value):
    return value if isinstance(value, _Markup) else escape(str(value))


def _tag(label, tone=None):
    return _Markup(f'<span class="tag{" " + tone if tone else ""}">{escape(label)}</span>')


def _code(value):
    return _Markup(f"<code>{escape(value)}</code>")


def _table(caption, headings, *bodies):
    """One keyboard-scrollable table; ``bodies`` are (group title or None, rows) pairs."""
    label = escape(caption)
    html = (
        f'<div class="table-wrap" role="region" aria-label="{label}" tabindex="0"><table>'
        f"<caption>{label}</caption><thead><tr>"
        + "".join(f'<th scope="col">{escape(heading)}</th>' for heading in headings)
        + "</tr></thead>"
    )
    for title, rows in bodies:
        html += "<tbody>"
        if title:
            html += f'<tr><th colspan="{len(headings)}" scope="rowgroup">{escape(title)}</th></tr>'
        for first, *rest in rows:
            html += (
                f'<tr><th scope="row">{_cell(first)}</th>'
                + "".join(f"<td>{_cell(value)}</td>" for value in rest)
                + "</tr>"
            )
        html += "</tbody>"
    return _Markup(html + "</table></div>")


def _stream_status(stream):
    if stream["proof_status"] == "verified":
        if stream["incomplete_intervals"]:
            return _tag("Bewijs geverifieerd · broninterval onvolledig", "warn")
        return _tag("Bewijs geverifieerd", "good")
    if stream["proof_status"] == "pending":
        return _tag("Bewijs in behandeling", "info")
    return _tag("Nog geen bewijs")


def _envelope_status(envelope):
    if not envelope["verified"]:
        return _tag("Bewijs niet geverifieerd", "bad")
    if envelope["gap"]:
        return _tag("Broninterval onvolledig", "warn")
    return _tag("Bewijs geverifieerd", "good")


def _names(names):
    return " en ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def _totals(data):
    disclosed = [stream for stream in data["streams"] if stream["disclosure"] is not None]
    protected = [stream["organisation"] for stream in data["streams"] if stream["disclosure"] is None]
    parts = []
    if disclosed:
        released = [stream["disclosure"] for stream in disclosed]
        parts.append(_table(
            "Vrijgegeven cumulatieve totalen per organisatie",
            ("Onderdeel", *(stream["organisation"] for stream in disclosed), "Eenheid"),
            ("Vrijgave", [
                ("Epoch van de vrijgave", *(item["epoch"] for item in released), "volgnummer"),
                ("Gebeurtenissen", *(item["events"] for item in released), COUNT),
            ]),
            *((group, [(label, *(item["totals"][name] for item in released), unit) for label, name, unit in rows])
              for group, rows in DISCLOSED),
        ))  # fmt: skip
        parts.append(
            '<p class="note">Onbekend gebruik is niet nul: voor die pogingen is geen verbruik vastgesteld '
            "en ze tellen niet mee in de eenheden.</p>"
        )
    if protected:
        # Protected totals are stated as protected; they are never shown as zero.
        parts.append(
            f'<p class="evidence-label"><strong>Totalen van {escape(_names(protected))}:</strong> '
            f"nog niet vrijgegeven; minimaal {data['min_cohort']:d} pogingen vereist.</p>"
        )
    return "\n      ".join(parts) or '<p class="empty">Nog geen organisaties met een bewijsstroom.</p>'


def _retention(retention):
    if retention is None:
        return ""
    vault, purge, intake = retention["vault"], retention["last_purge"], retention["intake"]
    confirmed = purge is not None and purge["complete"] and not (
        vault["purge_pending"] or vault["purge_failed"] or purge["purge_pending"] or purge["purge_failed"]
    )
    if confirmed:
        deletion = _tag("Verwijdering bevestigd", "good") + (
            " Op dit demomoment was de laatste verwijderronde volledig afgerond; er stond geen verwijdering open of als mislukt."
        )
    else:
        deletion = _tag("Verwijdering nog niet bevestigd", "warn") + (
            " Op dit demomoment was nog geen verwijderronde gemeld." if purge is None else
            " Op dit demomoment stond een verwijdering open, was er een mislukt of was de laatste ronde niet afgerond."
        )  # fmt: skip
    facts = [("Verwijdering", deletion)]
    if vault["expired"]:
        facts.append(("Verlopen gegevens", _tag("Gegevens verlopen", "warn") + (
            f" Aantal onderdelen: {vault['expired']:d}. De toegang was op dit demomoment ingetrokken; de verwijdering "
            "zelf kon nog in behandeling zijn."
        )))  # fmt: skip
    if intake["accepting"]:
        facts.append(("Nieuwe opdrachten", _tag("Nieuwe vertrouwelijke opdrachten konden worden geaccepteerd", "good")))
    else:
        facts.append(("Nieuwe opdrachten", _tag(
            f"Nieuwe vertrouwelijke opdrachten werden geweigerd ({intake['reason']})", "bad"
        ) + " Op het demomoment weigerde de gateway nieuw vertrouwelijk werk omdat duurzame vastlegging voor "
            "de audit niet kon worden gegarandeerd."))  # fmt: skip
    missed = (
        '\n      <p class="notice block bad">Verwijdertermijn overschreden: de uiterste verwijdertermijn is gemist '
        f"(aantal onderdelen: {vault['missed_bound']:d}). Dit wordt gemeld.</p>"
        if vault["missed_bound"]
        else ""
    )
    rows = [
        ("Maximale bewaartermijn", f"{retention['max_retention_hours']:d} uur"),
        ("Bewaarde records", retention["retained_records"]),
        ("Geregistreerde gebeurtenissen", retention["registered_events"]),
        ("Bewezen gebeurtenissen", retention["proven_events"]),
        ("Nog niet bewezen gebeurtenissen", retention["unproven_events"]),
        ("Verwijdering in behandeling", vault["purge_pending"]),
        ("Verwijdering mislukt", vault["purge_failed"]),
        ("Laatste verwijderronde",
         "Nog niet gemeld" if purge is None else "Afgerond" if purge["complete"] else "Niet afgerond"),
    ]  # fmt: skip
    if purge is not None:
        rows.append(("Verwijderd in de laatste ronde", purge["purged"]))
    return f"""
    <section class="wrap section" aria-labelledby="audit-retention">
      <div class="section-head">
        <h2 id="audit-retention">Bewaartermijn en verwijdering</h2>
        <p>Dit is de bewaarstatus op het vastgelegde demomoment. Versleuteld bewijsmateriaal per opdracht
        van {escape(retention["organisation"])} staat in de beheerde auditvault buiten het grootboek.
        De toegang verloopt na maximaal {retention["max_retention_hours"]:d} uur, of eerder bij verwijdering
        op verzoek. Verlopen toegang en bevestigde verwijdering zijn afzonderlijke statussen.</p>
        <p>Deze verwijdercyclus omvat de auditvault en het bijbehorende registrarjournaal. Bestaande
        receipts in het native runtimegrootboek, replica’s en losse exports worden hierdoor niet automatisch
        verwijderd. Goedgekeurde totalen en bewijzen blijven op het auditgrootboek controleerbaar.</p>
      </div>{missed}
      <dl class="facts-list">
        {"".join(f"<div><dt>{escape(term)}</dt><dd>{detail}</dd></div>" for term, detail in facts)}
      </dl>
      {_table(f"Bewaarstatus van {retention['organisation']}", ("Onderdeel", "Waarde"), (None, rows))}
    </section>"""


def page(data, portalconfig=None):
    validate(data)  # fail closed: nothing below runs for a shape this module does not know
    ledger, circuit = data["ledger"], data["circuit"]
    setup = (
        " · de trusted setup is een lokale ontwikkelsetup van één partij, geen ceremonie"
        if circuit["setup"] == DEV_SETUP
        else ""
    )
    view = (
        "Weergave voor de eigen organisatie."
        if data["audience"] == "organisation"
        else "Publieke weergave voor het consortium."
    )
    streams = (
        _table(
            "Afgeronde epochs en bewijsstatus",
            ("Organisatie", "Afgeronde epochs", "Status van het bewijs", "Onvolledige bronintervallen"),
            (None, [
                (stream["organisation"], stream["epochs_finalized"], _stream_status(stream),
                 stream["incomplete_intervals"])
                for stream in data["streams"]
            ]),
        )  # fmt: skip
        if data["streams"]
        else '<p class="empty">Nog geen organisaties met een bewijsstroom.</p>'
    )
    envelopes = (
        _table(
            "Bewijsenveloppen op het grootboek",
            ("Organisatie", "Epoch", "Blokhoogte", "Circuit", "Status van het bewijs", "Bewijsgrootte (bytes)"),
            (None, [
                (item["stream"], item["epoch"], item["height"], item["circuit"], _envelope_status(item),
                 item["proof_bytes"])
                for item in data["envelopes"]
            ]),
        )  # fmt: skip
        if data["envelopes"]
        else '<p class="empty">Nog geen bewijsenveloppen op het grootboek.</p>'
    )
    key = _table(
        "Laatste gecertificeerde blok en verificatiesleutel",
        ("Onderdeel", "Waarde"),
        (None, [
            ("Grootboekprofiel", ledger["profile"]),
            ("Blokhoogte", ledger["height"]),
            ("Validatoren", ledger["validators"]),
            ("Ondertekenaars van het laatste blok", ", ".join(ledger["finalized_by"]) or "Geen"),
            ("Circuit", _code(circuit["id"])),
            ("Curve", circuit["curve"]),
            ("Bewijssysteem", circuit["scheme"]),
            ("Verificatiesleutel (SHA-256)", _code(circuit["vk_sha256"])),
            ("Status van het circuit", CIRCUIT_STATUS.get(circuit["status"], circuit["status"])),
        ]),
    )  # fmt: skip
    return f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Audit &amp; privacy | NetCompute</title>
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/style.css">
</head>
<body class="document-portal">
  {header("/audit", portalconfig)}
  <main id="main" tabindex="-1">
    <header class="page-head">
      <div class="wrap section">
        <h1>Audit &amp; privacy</h1>
        <p>Prototype · gesimuleerde inferentie met synthetische demogegevens{setup}.</p>
        <p class="source-line"><strong>Vastgelegd demomoment</strong> · {recorded_at(data["as_of_ms"])}</p>
        <p class="note">Dit vaste auditverslag ververst niet mee met de gatewaysnapshot. De bewaarklok is
        geïnjecteerd voor de demo: dertig dagen bewaartijd worden versneld gesimuleerd. De tijdstempel
        hierboven is de werkelijke bloktijd in UTC, geen meting van dertig dagen bedrijfsvoering.</p>
        <p class="note">Dit auditprofiel, de computemarkt en de native runtime hebben elk een eigen administratie.</p>
      </div>
    </header>
    <section class="wrap section" aria-labelledby="audit-status">
      <div class="section-head">
        <h2 id="audit-status">Bewijsstatus per organisatie</h2>
        <p>{view} Elke organisatie bewijst met zero-knowledge-bewijzen op een besloten grootboek dat haar
        verbruiksadministratie de rekenregels volgt, zonder afzonderlijke opdrachten te publiceren.</p>
      </div>
      {streams}
      <p class="note">Een onvolledig broninterval betekent dat de bron gebeurtenissen had geregistreerd die niet
      meer bewezen konden worden, omdat het versleutelde bewijsmateriaal eerder was verlopen of gewist.</p>
    </section>
    <section class="wrap section" aria-labelledby="audit-totals">
      <div class="section-head">
        <h2 id="audit-totals">Vrijgegeven totalen</h2>
        <p>Een organisatie geeft alleen goedgekeurde cumulatieve totalen vrij. Verbruik staat in milli-RWU
        (fictieve referentie-werkeenheden), kosten in fictieve credits.</p>
      </div>
      {_totals(data)}
    </section>
    <section class="wrap section" aria-labelledby="audit-envelopes">
      <div class="section-head">
        <h2 id="audit-envelopes">Bewijsenveloppen</h2>
        <p>Elke enveloppe bevat het bewijs voor één epoch van één organisatie.</p>
      </div>
      {envelopes}
    </section>{_retention(data["retention"])}
    <section class="wrap section" aria-labelledby="audit-ledger">
      <h2 id="audit-ledger">Grootboek en sleutel</h2>
      {key}
      <p class="note"><a href="/api/audit/v1">Samenvatting als JSON</a></p>
      <p class="note"><a href="/veiligheid#mock-validatoren">Bekijk de vier mock-validatororganisaties</a>. De organisatielabels zijn illustratief; technische validatoren en ondertekenaars komen uit het demoverslag.</p>
    </section>
    <section class="wrap section" aria-labelledby="audit-limits">
      <h2 id="audit-limits">Wat dit wel en niet aantoont</h2>
      <div class="prose">
        <p>Een bewijs toont aan dat de geregistreerde records de rekenregels van de administratie volgen. Het toont
        niet aan dat een aanbieder een bepaald model werkelijk heeft uitgevoerd of bepaalde GPU-capaciteit heeft
        gebruikt. Na het verlopen van de bewaartermijn zijn beheerde bewijsdetails niet meer via de
        auditvault op te zoeken; dit bewijst geen verwijdering van alle kopieën in het hele systeem.</p>
        <p>Groth16 en de Ed25519-handtekeningen van de buitenste transacties en validatorstemmen zijn
        klassieke cryptografie. Hybride uitvoeringsreceipts maken deze grootboeklaag niet post-quantumveilig.
        Deze pagina is geen juridische certificering.</p>
      </div>
    </section>
  </main>
  {footer()}
</body>
</html>
""".encode("utf-8")
