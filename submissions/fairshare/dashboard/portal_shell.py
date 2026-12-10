"""Shared, script-free navigation and provenance for recorded portal reports and the live pages."""

import datetime as dt
from html import escape

BASE_PAGES = (
    ("/", "Overzicht"),
    ("/chat", "Chatdemo"),
    ("/organisaties", "Organisaties"),
    ("/capaciteit", "Capaciteit"),
    ("/routering", "Routering"),
    ("/verrekening", "Verrekening"),
    ("/veiligheid", "Veiligheid"),
    ("/over", "Over dit netwerk"),
)
OPTIONAL_PAGES = (
    ("market", "/markt", "Computemarkt"),
    ("audit", "/audit", "Audit & privacy"),
    ("compute", "/rekeninfrastructuur", "Rekeninfrastructuur"),
    ("live", "/demo", "Live demo"),
    ("explorer", "/verkenner", "Verkenner"),
    ("auction", "/veiling", "Veiling"),
    ("inference", "/gateway", "Inference-audit"),
)
# The live demonstration accepts a synthetic job, so these pages are not labelled read-only.
LIVE_PATHS = ("/demo", "/verkenner")
# Pages of a running session: they show their own state, not the gateway snapshot or a recorded report.
SESSION_PATHS = LIVE_PATHS + ("/veiling",)


def header(current_path, portalconfig=None):
    """Use only known internal routes; without a server config, show this report."""
    pages = list(BASE_PAGES[:-1])
    for name, path, title in OPTIONAL_PAGES:
        available = (
            path == current_path if portalconfig is None
            else portalconfig.get("capabilities", {}).get(name, {}).get("available") is True
        )
        if available:
            pages.append((path, title))
    if current_path == "/gateway" and ("/gateway", "Inference-audit") not in pages:
        pages.append(("/gateway", "Inference-audit"))
    pages.append(BASE_PAGES[-1])  # Keep the About route last, matching the main portal.
    links = "\n      ".join(
        f'<a href="{path}"' + (' aria-current="page"' if path == current_path else "")
        + f">{escape(title)}</a>"
        for path, title in pages
    )
    fixture_note = (
        '<p class="wrap source-line">Gatewaybron: synthetische fixture. De gatewaysnapshot bevat testgegevens; '
        'de afzonderlijk aangeleverde rapporten zijn vaste demonstratieweergaven.</p>'
        # The live pages show their own session, not the gateway snapshot or a recorded report.
        if portalconfig is not None and portalconfig.get("source") == "fixture" and current_path not in SESSION_PATHS
        else ""
    )
    mode = "Live demonstratie" if current_path in LIVE_PATHS else "Dashboard · alleen lezen"
    return f"""
  <a class="skip" href="#main">Naar hoofdinhoud</a>
  <header class="masthead">
    <div class="phase">
      <div class="wrap"><strong class="phase-tag">Prototype</strong><span class="prototype">Gebouwd voor de
      OneGov-hackathon. Dit is geen officiële overheidsdienst. De operationele demo-organisaties en validatoridentiteiten zijn fictief.</span></div>
    </div>
    <div class="wrap masthead-inner">
      <a class="brand" href="/">
        <span class="brand-text"><span class="brand-name"><img class="brand-logo" src="/nedcompute-logo.svg" alt="NEDcompute" width="182" height="30"> <span class="brand-product">Inferentienetwerk</span></span>
        <span class="brand-payoff">Gedeelde rekenkracht, eigen zeggenschap</span></span>
      </a>
      <p class="read-only">{mode}</p>
    </div>
    <nav class="navigation" id="navigation" aria-label="Hoofdnavigatie">
      <div class="wrap nav-inner">
      {links}
      </div>
    </nav>
    {fixture_note}
  </header>"""


def footer(current_path=None):
    mode = "Live demonstratie met synthetische gegevens." if current_path in LIVE_PATHS else "Alleen lezen."
    return f"""
  <footer class="footer">
    <div class="wrap footer-inner">
      <div>
        <p class="footer-name"><img class="brand-logo footer-logo" src="/nedcompute-logo-white.svg" alt="NEDcompute" width="182" height="30"> · OneGov-prototype</p>
        <p>Hackathonprototype. {mode} Geen officiële overheidsdienst.</p>
      </div>
      <ul>
        <li><a href="/over">Over dit netwerk</a></li>
        <li><a href="/veiligheid">Veiligheid</a></li>
        <li><a href="#main">Naar boven</a></li>
      </ul>
    </div>
  </footer>"""


def recorded_at(as_of_ms):
    """Render the supplied block time exactly, never the time of this HTTP request."""
    try:
        instant = dt.datetime.fromtimestamp(as_of_ms // 1000, tz=dt.timezone.utc).replace(
            microsecond=as_of_ms % 1000 * 1000
        )
    except (ValueError, OverflowError, OSError):
        # The v1 audit contract admits safe integers beyond datetime's calendar range.
        # Keep that exact recorded value rather than inventing a date or changing v1.
        return f'<span class="recorded-at">{as_of_ms:d} milliseconden sinds de Unix-epoch (UTC)</span>'
    stamp = instant.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return f'<time class="recorded-at" datetime="{stamp}">{stamp}</time>'
