"""Opt-in gateway views on the existing loopback dashboard."""

from pathlib import Path

from portal_shell import footer, header

from inferentienet.openai_audit.protocol import APIError


class InferenceView:
    def __init__(self, gateway):
        self.gateway = gateway

    def authenticate(self, handler):
        auth = handler.headers.get_all("Authorization") or []
        identity = self.gateway.identity.authenticate(auth[0]) if len(auth) == 1 else None
        if not identity:
            raise APIError(401, "invalid_api_key")
        grant, issuer = identity
        return grant, self.gateway.identity.principal(grant, issuer)

    def get(self, handler, config):
        path = handler.path
        if path == "/gateway":
            page = f"""<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Inference-audit | NetCompute</title>
  <link rel="stylesheet" href="/style.css">
  <script defer src="/gateway.js"></script>
</head>
<body class="document-portal">
{header("/gateway", config)}
<main id="main">
  <header class="page-head"><div class="wrap section">
    <h1>Inference-audit</h1>
    <p>Actuele gateway- en auditstatus · synthetische werklasten · gesimuleerde inferentie</p>
  </div></header>
  <section class="wrap section" aria-labelledby="access-heading">
    <h2 id="access-heading">Toegang</h2>
    <form id="gateway-form" autocomplete="off">
      <p><label for="gateway-token">Toegangstoken</label>
      <input id="gateway-token" type="password" maxlength="16377" required autocomplete="off"></p>
      <p><button type="submit" value="status">Organisatiestatus ophalen</button></p>
      <p><label for="gateway-receipt">Bewijsnummer</label>
      <input id="gateway-receipt" placeholder="rec_…" maxlength="40" spellcheck="false"></p>
      <button type="submit" value="receipt">Bewijs bekijken</button>
      <button type="submit" value="content">Geautoriseerde invoer en uitvoer bekijken</button>
    </form>
    <p id="gateway-notice" role="status"></p>
  </section>
  <section class="wrap section" aria-labelledby="gateway-result">
    <h2 id="gateway-result">Opgevraagde gegevens</h2>
    <dl id="gateway-summary"></dl>
    <pre id="gateway-detail" hidden class="gateway-detail"></pre>
  </section>
</main>
{footer()}
</body>
</html>"""
            handler.send_bytes(200, page.encode(), "text/html; charset=utf-8")
        elif path == "/gateway.js":
            content = Path(__file__).with_name("gateway.js").read_bytes()
            handler.send_bytes(200, content, "text/javascript; charset=utf-8")
        elif path == "/api/gateway/v1/status" or path.startswith("/api/gateway/v1/receipts/"):
            try:
                grant, principal = self.authenticate(handler)
                if path.endswith("/status"):
                    data = self.gateway.status(grant)
                else:
                    data = self.gateway.receipt(path.removeprefix("/api/gateway/v1/receipts/"), grant, principal)
                handler.json(200, data)
            except APIError as error:
                handler.json(error.status, {"error": error.code})
        else:
            return False
        return True

    def post(self, handler):
        prefix, suffix = "/api/gateway/v1/receipts/", "/content"
        path = handler.path
        if not (path.startswith(prefix) and path.endswith(suffix)):
            return False
        # The existing dashboard accepts only loopback hosts. Content disclosure additionally
        # accepts no cross-origin browser request and no request body.
        origin = handler.headers.get_all("Origin") or []
        host = handler.headers.get_all("Host") or []
        allowed = {f"{name}:{handler.server.server_port}" for name in ("127.0.0.1", "localhost")}
        if len(host) != 1 or host[0] not in allowed or (origin and origin != ["http://" + host[0]]):
            handler.json(403, {"error": "scope_denied"})
            return True
        if handler.headers.get_all("Transfer-Encoding") or handler.headers.get_all("Content-Length") != ["0"]:
            handler.json(400, {"error": "unexpected_body"})
            return True
        try:
            grant, principal = self.authenticate(handler)
            data = self.gateway.receipt(path[len(prefix):-len(suffix)], grant, principal, content=True)
            handler.json(200, data)
        except APIError as error:
            handler.json(error.status, {"error": error.code})
        return True
