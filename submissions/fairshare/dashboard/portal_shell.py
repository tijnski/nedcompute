"""Shared, script-free navigation and provenance for recorded portal reports."""

import datetime as dt
from html import escape

BASE_PAGES = (
    ("/", "Overzicht"),
    ("/organisaties", "Organisaties"),
    ("/capaciteit", "Capaciteit"),
    ("/routering", "Routering"),
    ("/verrekening", "Verrekening"),
    ("/veiligheid", "Veiligheid"),
    ("/over", "Over dit netwerk"),
)
OPTIONAL_PAGES = (("market", "/markt", "Computemarkt"), ("audit", "/audit", "Audit & privacy"))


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
    if current_path == "/gateway":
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
        if portalconfig is not None and portalconfig.get("source") == "fixture" else ""
    )
    return f"""
  <a class="skip" href="#main">Naar hoofdinhoud</a>
  <header class="masthead">
    <div class="phase">
      <div class="wrap"><strong class="phase-tag">Prototype</strong><span class="prototype">Gebouwd voor de
      OneGov-hackathon. Dit is geen officiële overheidsdienst en toont geen echte organisaties of gegevens.</span></div>
    </div>
    <div class="wrap masthead-inner">
      <a class="brand" href="/">
        <span class="brand-text"><span class="brand-name">NetCompute <span class="brand-product">Inferentienetwerk</span></span>
        <span class="brand-payoff">Gedeelde rekenkracht, eigen zeggenschap</span></span>
      </a>
      <p class="read-only">Alleen lezen</p>
    </div>
    <nav class="navigation" id="navigation" aria-label="Hoofdnavigatie">
      <div class="wrap nav-inner">
      {links}
      </div>
    </nav>
    {fixture_note}
  </header>"""


def footer():
    return """
  <footer class="footer">
    <div class="wrap footer-inner">
      <div>
        <p class="footer-name">NetCompute · OneGov-prototype</p>
        <p>Hackathonprototype. Alleen lezen. Geen officiële overheidsdienst.</p>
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
