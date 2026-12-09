"""Render the on-chain demo's finalized, sanitized report in the existing portal."""

from html import escape

SOURCE = "onegov-market/v1"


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


def page(data):
    balances = table(
        "Beschikbare credits na afwikkeling",
        ("Organisatie", "Credits"),
        sorted(data["balances"].items()),
    )
    allocations = table(
        "Afgewikkelde opdrachten",
        (
            "Aanvraag",
            "Organisatie",
            "Dataklasse",
            "Bestemming",
            "Geschikt aanbod",
            "Gereserveerd",
            "Kosten",
        ),
        (
            (
                item["job"],
                item["org"],
                item["class"],
                item["site"],
                ", ".join(item["eligible"]),
                item["escrow"],
                item["cost"],
            )
            for item in data["jobs"]
        ),
    )
    finality = table(
        "Laatste blok met quorum",
        ("Metriek", "Waarde"),
        (
            ("Blokhoogte", data["height"]),
            ("Validatoren", ", ".join(data["validators"])),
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
    provider = escape(pressure["borrowed_from"])
    deferred = escape(pressure["overloaded_local_job"])
    critical = escape(pressure["critical_local_job"])
    return f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Computemarkt | OneGov</title>
  <link rel="stylesheet" href="/style.css">
</head>
<body>
  <a class="skip" href="#main">Naar inhoud</a>
  <header class="masthead">
    <div class="wrap"><a href="/">OneGov Inferentienetwerk</a></div>
  </header>
  <main id="main">
    <header class="page-head">
      <div class="wrap section">
        <h1>Computemarkt</h1>
        <p>Prototype · vastgelegd demomoment met vier lokale validatorprocessen en gesimuleerde inferentie.</p>
      </div>
    </header>
    <section class="wrap section" aria-labelledby="market-budget">
      <h2 id="market-budget">Budget en verrekening</h2>
      <p>Uitgegeven credits {data["issued"]:d}. Credits zijn rekeneenheden voor dit fictieve netwerk.</p>
      {balances}
      {allocations}
    </section>
    <section class="wrap section" aria-labelledby="market-pressure">
      <h2 id="market-pressure">Bescherming bij schaarste</h2>
      <p>Een organisatie leende capaciteit bij {provider}. Bij lokale overbelasting kreeg een gewone
      aanvraag de status {deferred} en een kritieke aanvraag de status {critical}.</p>
    </section>
    <section class="wrap section" aria-labelledby="market-ledger">
      <h2 id="market-ledger">Gecertificeerd blok</h2>
      {finality}
      <p><a href="/api/market/v1">Samenvatting als JSON</a></p>
    </section>
  </main>
</body>
</html>
""".encode("utf-8")
