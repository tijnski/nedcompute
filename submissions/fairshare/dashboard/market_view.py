"""Render only the closed, sanitized v1 report of a recorded market demonstration."""

import math
import re
from html import escape

from portal_shell import footer, header, recorded_at

SOURCE = "onegov-market/v1"
EXECUTION = "secure_loopback_mock"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX96 = re.compile(r"[0-9a-f]{96}")
SAFE_INTEGER = 2**53 - 1

# Presentation labels for the four existing synthetic organisation IDs, not
# a registry of actual organisations or additional consensus participants.
MOCK_VALIDATOR_LABELS = {
    "provincie": "Provincie Zuid-Holland (PZH)",
    "ministerie": "Ministerie van Binnenlandse Zaken en Koninkrijksrelaties (MinBZK)",
    "gemeenten": "Vereniging van Nederlandse Gemeenten (VNG)",
    "uitvoering": "Belastingdienst",
}


def summary(result):
    tip = result["chain"][-1]
    jobs = [
        {
            key: job[key]
            for key in (
                "job",
                "org",
                "class",
                "tier",
                "site",
                "eligible",
                "reason",
                "state",
                "escrow",
                "cost",
            )
        }
        for job in result["jobs"]
    ]
    benchmark = result["benchmark"]
    return {
        "schema_version": SOURCE,
        "execution": "secure_loopback_mock",
        "as_of_ms": tip["block"]["header"]["time_ms"],
        "issued": result["issued"],
        "balances": result["balances"],
        "jobs": jobs,
        "height": result["height"],
        "validators": list(benchmark["validator_resources"]),
        "finalized_by": sorted(tip["votes"]),
        "tx_root": tip["block"]["header"]["tx_root"],
        "state_root": tip["block"]["header"]["state_root"],
        "pressure": result["pressure"],
        "mean_interval_ms": benchmark["mean_interval_ms"],
        "median_finality_ms": benchmark["median_finality_ms"],
        "observed_transactions_per_second": benchmark[
            "observed_transactions_per_second"
        ],
    }


def _fail(path):
    # Fixed field paths only; do not disclose the rejected key or its value.
    raise ValueError(f"Marktsamenvatting geweigerd: onbekend of ongeldig bij {path}")


def _keys(value, path, names):
    if not isinstance(value, dict) or set(value) != set(names):
        _fail(path)


def _text(value, path, pattern=TOKEN):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        _fail(path)


def _int(value, path):
    if type(value) is not int or not 0 <= value <= SAFE_INTEGER:
        _fail(path)


def _items(value, path):
    if not isinstance(value, list):
        _fail(path)
    return value


def validate(data):
    """Reject extra fields and non-displayable types before serving HTML or JSON.

    This validates the public summary shape, not the underlying certified chain.
    It does not derive costs, balances, or completion from another data source.
    """
    _keys(data, "$", (
        "schema_version", "execution", "as_of_ms", "issued", "balances", "jobs", "height",
        "validators", "finalized_by", "tx_root", "state_root", "pressure", "mean_interval_ms",
        "median_finality_ms", "observed_transactions_per_second",
    ))
    if data["schema_version"] != SOURCE:
        _fail("$.schema_version")
    if data["execution"] != EXECUTION:
        _fail("$.execution")
    for name in ("as_of_ms", "issued", "height"):
        _int(data[name], f"$.{name}")
    balances = data["balances"]
    if not isinstance(balances, dict):
        _fail("$.balances")
    for organisation, credits in balances.items():
        _text(organisation, "$.balances.organisation")
        _int(credits, "$.balances.credits")
    for index, job in enumerate(_items(data["jobs"], "$.jobs")):
        path = f"$.jobs[{index}]"
        _keys(job, path, ("job", "org", "class", "tier", "site", "eligible", "reason", "state", "escrow", "cost"))
        for name in ("job", "org", "class", "tier", "reason", "state"):
            _text(job[name], f"{path}.{name}")
        if job["site"] is not None:
            _text(job["site"], f"{path}.site")
        for site in _items(job["eligible"], f"{path}.eligible"):
            _text(site, f"{path}.eligible")
        for name in ("escrow", "cost"):
            if job[name] is not None:
                _int(job[name], f"{path}.{name}")
    for name in ("validators", "finalized_by"):
        for signer in _items(data[name], f"$.{name}"):
            _text(signer, f"$.{name}")
    # The producer uses the SHA-384 Merkle profile for transactions and SHA-256 for state.
    _text(data["tx_root"], "$.tx_root", HEX96)
    _text(data["state_root"], "$.state_root", HEX64)
    pressure = data["pressure"]
    _keys(pressure, "$.pressure", (
        "borrowing_observed", "borrowed_from", "concurrent_ordinary_market_result",
        "overloaded_local_job", "critical_local_job", "source",
    ))
    if type(pressure["borrowing_observed"]) is not bool:
        _fail("$.pressure.borrowing_observed")
    if pressure["borrowed_from"] is not None:
        _text(pressure["borrowed_from"], "$.pressure.borrowed_from")
    for name in ("concurrent_ordinary_market_result", "overloaded_local_job", "critical_local_job"):
        _text(pressure[name], f"$.pressure.{name}")
    if pressure["source"] != "synthetic_capacity_reservation":
        _fail("$.pressure.source")
    for name in ("mean_interval_ms", "median_finality_ms", "observed_transactions_per_second"):
        value = data[name]
        if type(value) not in (int, float) or not 0 <= value <= SAFE_INTEGER or not math.isfinite(value):
            _fail(f"$.{name}")


def table(caption, headings, rows):
    def row(values, kind):
        return (
            "<tr>"
            + "".join(f"<{kind}>{escape(str(value))}</{kind}>" for value in values)
            + "</tr>"
        )

    return (
        f'<div class="table-wrap" role="region" aria-label="{escape(caption)}" tabindex="0"><table><caption>'
        + escape(caption)
        + "</caption><thead>"
        + row(headings, "th")
        + "</thead><tbody>"
        + "".join(row(values, "td") for values in rows)
        + "</tbody></table></div>"
    )


def page(data, portalconfig=None):
    validate(data)

    def displayed(value):
        return "Niet gemeld" if value is None else value

    balances = table(
        "Beschikbare credits op het demomoment",
        ("Organisatie", "Credits (fictief)"),
        sorted(data["balances"].items()),
    )
    allocations = table(
        "Opdrachten in dit demoverslag",
        (
            "Aanvraag", "Organisatie", "Dataklasse", "Servicelaag", "Bestemming",
            "Geschikt aanbod", "Status", "Reden", "Gereserveerd (credits)", "Kosten (credits)",
        ),
        (
            (
                item["job"], item["org"], item["class"], item["tier"], displayed(item["site"]),
                ", ".join(item["eligible"]) or "Geen", item["state"], item["reason"],
                displayed(item["escrow"]), displayed(item["cost"]),
            )
            for item in data["jobs"]
        ),
    )
    mock_validator_names = [
        f"{MOCK_VALIDATOR_LABELS[validator]} [{validator}]"
        if validator in MOCK_VALIDATOR_LABELS else f"Onbekend organisatielabel [{validator}]"
        for validator in data["validators"]
    ]
    finality = table(
        "Laatste blok in het demoverslag",
        ("Metriek", "Waarde"),
        (
            ("Blokhoogte", data["height"]),
            ("Validatoren (mock)", ", ".join(mock_validator_names) or "Geen"),
            ("Ondertekenaars", ", ".join(data["finalized_by"])),
            ("Transactiewortel", data["tx_root"]),
            ("Toestandscommitment", data["state_root"]),
            ("Gemiddelde blokinterval (ms)", data["mean_interval_ms"]),
            ("Mediane bevestiging (ms)", data["median_finality_ms"]),
            (
                "Transacties per seconde in de meting",
                data["observed_transactions_per_second"],
            ),
        ),
    )
    pressure = data["pressure"]
    borrowing = (
        "Een organisatie leende capaciteit bij " + escape(displayed(pressure["borrowed_from"])) + "."
        if pressure["borrowing_observed"] else "Er is geen geleende capaciteit gemeld in deze demonstratie."
    )
    deferred = escape(pressure["overloaded_local_job"])
    critical = escape(pressure["critical_local_job"])
    concurrent = escape(pressure["concurrent_ordinary_market_result"])
    return f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Computemarkt | NEDcompute</title>
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/style.css">
</head>
<body class="document-portal">
  {header("/markt", portalconfig)}
  <main id="main" tabindex="-1">
    <header class="page-head">
      <div class="wrap section">
        <h1>Computemarkt</h1>
        <p>Prototype · vastgelegd demomoment met lokale validatorprocessen en gesimuleerde inferentie.</p>
        <p class="source-line"><strong>Vastgelegd demomoment</strong> · {recorded_at(data["as_of_ms"])}</p>
        <p class="note">Dit vaste verslag ververst niet mee met de gatewaysnapshot. Het marktprofiel,
        het auditprofiel en de native runtime hebben elk een eigen administratie.</p>
      </div>
    </header>
    <section class="wrap section" aria-labelledby="market-budget">
      <h2 id="market-budget">Budget en verrekening</h2>
      <p>Uitgegeven credits {data["issued"]:d}. Credits zijn fictieve rekeneenheden en geen eurobedragen.
      De status per opdracht geeft aan of deze is afgewikkeld; niet gemelde kosten blijven onbekend.</p>
      {balances}
      {allocations}
    </section>
    <section class="wrap section" aria-labelledby="market-pressure">
      <h2 id="market-pressure">Bescherming bij schaarste</h2>
      <p>{borrowing} Bij lokale overbelasting kreeg een gewone aanvraag de status <code>{deferred}</code>
      en een kritieke aanvraag de status <code>{critical}</code>. Een gelijktijdige gewone marktaanvraag
      kreeg de status <code>{concurrent}</code>. Dit zijn synthetische capaciteitsreserveringen.</p>
    </section>
    <section class="wrap section" aria-labelledby="market-ledger">
      <h2 id="market-ledger">Gecertificeerd blok</h2>
      {finality}
      <p class="note">De transacties en validatorstemmen in dit marktprofiel gebruiken klassieke Ed25519-handtekeningen.
      Hybride uitvoeringsreceipts maken deze buitenste grootboeklaag niet post-quantumveilig.</p>
      <p><a href="/api/market/v1">Samenvatting als JSON</a></p>
      <p class="note"><a href="/veiligheid#mock-validatoren">Bekijk de vier mock-validatororganisaties</a>. De organisatielabels zijn illustratief; technische validatoren en ondertekenaars komen uit het demoverslag.</p>
    </section>
  </main>
  {footer()}
</body>
</html>
""".encode("utf-8")
