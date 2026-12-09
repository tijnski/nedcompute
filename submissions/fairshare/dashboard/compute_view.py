"""Live, loopback-only compute infrastructure view."""

from portal_shell import footer, header


def page(config):
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rekeninfrastructuur | NEDcompute</title>
<link rel="stylesheet" href="/style.css"><script type="module" src="/compute.js"></script>
</head><body>{header("/rekeninfrastructuur", config)}
<main class="wrap compute-page" id="main">
  <h1>Rekeninfrastructuur</h1>
  <p>Status van geregistreerde rekenwerkers, gecontroleerd met hybride handtekeningen.</p>
  <p id="compute-health" role="status">Werkers ophalen…</p>
  <div id="workers" class="compute-grid"></div>
  <section class="compute-run" aria-labelledby="run-title">
    <div>
      <h2 id="run-title">Openbare proefaanvraag</h2>
      <p>Gemeentelijke samenwerking · Openbaar · Interactief</p>
      <p>De vaste oefenvraag vraagt hoe een bibliotheek en een buurttuin inwoners helpen.</p>
      <form id="compute-form">
        <label for="compute-token">Lokale democode</label>
        <input id="compute-token" type="password" autocomplete="off" required minlength="32">
        <button id="submit-job" type="submit">Voer oefenvraag uit</button>
      </form>
      <dl id="compute-job" class="compute-facts"></dl>
      <p id="job-status" role="status"></p>
    </div>
    <div>
      <h2>Gegenereerd antwoord</h2>
      <p id="compute-answer" class="compute-answer"></p>
    </div>
  </section>
</main>{footer()}</body></html>""".encode()
