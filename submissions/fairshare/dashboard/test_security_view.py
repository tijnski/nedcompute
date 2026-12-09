"""Checks for the read-only security-evidence adapter (no network, no provider calls).

    python -u test_security_view.py --security-evidence-dir <copy of evidence/post_quantum>

Every tampering case works on a temporary copy; the supplied directory is only read.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect
from security_view import InvalidSecurityEvidence, load_security_evidence

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--security-evidence-dir", type=Path, required=True)
root = parser.parse_args().security_evidence_dir.resolve()


def refused(path):
    try:
        load_security_evidence(path)
    except InvalidSecurityEvidence as exc:
        assert str(path) not in str(exc), "no operator path in the message"
        return True
    return False


def rehash(directory, name, manifest="manifest.json", key="file_sha256"):
    """Make the manifest agree with an edited file, to reach the semantic checks."""
    file = directory / manifest
    data = json.loads(file.read_text())
    data[key][name] = hashlib.sha256((file.parent / name).read_bytes()).hexdigest()
    file.write_text(json.dumps(data))


def edit(directory, name, change, **kwargs):
    file = directory / name
    data = json.loads(file.read_text())
    change(data)
    file.write_text(json.dumps(data))
    if kwargs.get("consistent"):
        rehash(directory, Path(name).name, **{k: v for k, v in kwargs.items() if k != "consistent"})


@contextlib.contextmanager
def copy():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "post_quantum"
        shutil.copytree(root, target)
        yield target


@contextlib.contextmanager
def dashboard(extra=()):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [sys.executable, "-B", str(HERE / "server.py"), "--port", str(port), "--source", "fixture", *extra]
    with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT) as proc:
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(50):
                try:
                    with urlopen(base + "/api/config", timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            yield base
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def get(url):
    try:
        with urlopen(url, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


view = load_security_evidence(root)
assert view["source"] == "recorded_local_evidence" and view["synthetic"] is True
assert all(f["verified"] for f in view["pq"]["files"]) and len(view["pq"]["files"]) == 6
assert view["pq"]["tls"]["hybrid"]["negotiated_group"] == "X25519MLKEM768"
assert view["pq"]["results"]["greenpt_live_test"] is False and view["pq"]["results"]["production_qualification"] is False
assert [c["accepted"] for c in view["pq"]["receipts"]["cases"]] == [True, False, False, False]
assert view["audit"]["quorum"]["participating_audit_nodes"] == 3 and len(view["audit"]["quorum"]["cases"]) == 16
serialised = json.dumps(view)
assert str(root) not in serialised and "commands" not in serialised and "pythonpath" not in serialised
print("PASS recorded evidence loads: 6 + 4 files match their manifests; allow-listed summary, no paths or commands")

cases = 0
with copy() as d:  # a changed byte in a listed file
    (d / "tls.json").write_bytes((d / "tls.json").read_bytes() + b" ")
    assert refused(d); cases += 1
with copy() as d:  # manifest hash replaced without the file matching
    edit(d, "manifest.json", lambda m: m["file_sha256"].update({"tls.json": "0" * 64}))
    assert refused(d); cases += 1
with copy() as d:  # a listed file is missing
    (d / "benchmark.json").unlink()
    assert refused(d); cases += 1
with copy() as d:  # manifest lists an unexpected extra file
    edit(d, "manifest.json", lambda m: m["file_sha256"].update({"../../etc/passwd": "0" * 64}))
    assert refused(d); cases += 1
with copy() as d:  # manifest status is not the recorded local qualification
    edit(d, "manifest.json", lambda m: m.update(status="verified_production"))
    assert refused(d); cases += 1
print(f"PASS {cases} integrity cases refused: changed file, wrong hash, missing file, unlisted file, unknown status")

semantic = 0
with copy() as d:  # internally consistent, but the "hybrid" handshake is not hybrid
    edit(d, "tls.json", lambda t: t["hybrid"].update(negotiated_group="X25519"), consistent=True)
    assert refused(d); semantic += 1
with copy() as d:  # a downgrade pairing that completed must never be shown as rejected
    edit(d, "tls.json", lambda t: t["classical_client_rejected_by_hybrid_server"].update(handshake_completed=True, negotiated_group="X25519"), consistent=True)
    assert refused(d); semantic += 1
with copy() as d:  # a tampered receipt that was accepted
    edit(d, "tampered-receipt.json", lambda r: r["tampered_receipt"].update(accepted=True), consistent=True)
    assert refused(d); semantic += 1
with copy() as d:  # markup in a free-text field
    edit(d, "tls.json", lambda t: t.update(authentication="<img src=x onerror=alert(1)>" + "x" * 300), consistent=True)
    assert refused(d); semantic += 1
with copy() as d:  # non-finite number
    (d / "benchmark.json").write_text((d / "benchmark.json").read_text().replace('"message_bytes": 886', '"message_bytes": NaN'))
    rehash(d, "benchmark.json")
    assert refused(d); semantic += 1
with copy() as d:  # audit continuation: more signers than configured nodes
    edit(d, "audit_v2/quorum-demo.json", lambda q: q.update(participating_audit_nodes=9), consistent=True, manifest="audit_v2/manifest.json", key="files_sha256")
    assert refused(d); semantic += 1
with copy() as d:  # audit continuation: an unknown case name
    edit(d, "audit_v2/quorum-demo.json", lambda q: q["cases"].update(bft_consensus=True), consistent=True, manifest="audit_v2/manifest.json", key="files_sha256")
    assert refused(d); semantic += 1
print(f"PASS {semantic} self-consistent but misleading cases refused: non-hybrid group, completed downgrade, accepted tampered receipt, markup, NaN, impossible quorum, unknown case")

with copy() as d:  # evidence taken before the audit continuation existed
    shutil.rmtree(d / "audit_v2")
    older = load_security_evidence(d)
    assert older["audit"] is None and older["pq"]["tls"]["status"] == "verified_loopback"
assert refused(root / "does-not-exist")
print("PASS evidence without the audit continuation loads without an audit section; missing directory refused")

with sync_playwright() as pw:
    chrome_path = os.environ.get("CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    browser = pw.chromium.launch(headless=True, **({"executable_path": chrome_path} if Path(chrome_path).exists() else {}))
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    with dashboard(["--security-evidence-dir", str(root)]) as base:
        code, body = get(base + "/api/security")
        assert code == 200 and json.loads(body) == view and str(root).encode() not in body
        page.goto(base + "/veiligheid")
        expect(page.locator("#security-output")).to_contain_text("X25519MLKEM768")
        expect(page.locator("#security-default")).to_be_hidden()
        expect(page.locator("#security-output")).to_contain_text("3 van 4 handtekeningen")
        expect(page.locator("#security-output .tag.good")).to_have_count(10)
        expect(page.locator("#security-output")).to_contain_text("Opgenomen testbewijs · synthetisch")
        expect(page.locator("#security-output")).to_contain_text("Deze test toont receiptcontrole")
        expect(page.locator("#security-profile")).to_be_hidden()
        expect(page.locator("#issues")).to_contain_text("Geen quantumveilige status toegekend")
        expect(page.locator("#security-output dd").filter(has_text="Nee")).to_have_count(2)
        print("PASS endpoint serves the same summary; page shows hybrid group, 3-of-4 quorum, 10 hash checks, and keeps the no-quantum-safe-status caveat")
    with copy() as d:
        (d / "tampered-receipt.json").write_bytes((d / "tampered-receipt.json").read_bytes() + b"\n")
        with dashboard(["--security-evidence-dir", str(d)]) as base:
            code, body = get(base + "/api/security")
            assert code == 502 and b"X25519" not in body and str(d).encode() not in body
            page.goto(base + "/veiligheid")
            expect(page.locator("#security-output")).to_contain_text("Beveiligingsbewijs geweigerd")
            expect(page.locator("#security-output")).not_to_contain_text("X25519MLKEM768")
            expect(page.locator("#security-default")).to_be_visible()
            expect(page.locator("#security-default")).to_contain_text("Niet beschikbaar")
            page.goto(base + "/")
            expect(page.locator("#evidence-ladder .rung-side")).to_contain_text("Geweigerd")
            print("PASS changed evidence: 502, nothing shown, three sections stay 'Niet beschikbaar', refusal visible on the overview")
    with dashboard() as base:
        assert get(base + "/api/security") == (200, b'{"source": "not_configured"}')
        page.goto(base + "/veiligheid")
        expect(page.locator("#security-output")).to_contain_text("Geen beveiligingsbewijs ingeladen")
        expect(page.locator("#security-default .evidence")).to_have_count(3)
        expect(page.locator("#security-default")).to_contain_text("Niet beschikbaar")
        print("PASS no evidence configured: explicit 'not loaded' state, no fallback content")
    assert not errors, errors
    browser.close()
print("ALL SECURITY EVIDENCE CHECKS PASSED (recorded synthetic evidence only; no claim about a running network)")
