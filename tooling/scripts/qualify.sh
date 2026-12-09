#!/usr/bin/env bash
# Run from a clean Git checkout after installing the qualification dependencies.
set -euo pipefail

root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$root"
python="$root/.venv-secure/bin/python"
reports=$(mktemp -d "${TMPDIR:-/tmp}/onegov-qualification.XXXXXXXX")
echo "Qualification output: $reports"
git rev-parse HEAD

export PYTHONPATH="$root/tooling:$root"
export PYTHONDONTWRITEBYTECODE=1
export ONEGOV_DASHBOARD_BROWSER_PYTHON="$python"

# The OpenAI-compatible gateway is tested with the official SDK and a JWT library, which are
# pinned in its own requirements file and installed next to the qualification dependencies.
"$python" -c 'import jwt, openai' 2>/dev/null || {
    echo "Install submissions/fairshare/openai-audit/requirements.txt into .venv-secure first" >&2
    exit 1
}
"$root/.venv-secure/bin/ruff" check tooling
"$root/.venv-secure/bin/ruff" check --isolated --select E9,F submissions/fairshare/{demo.py,evaluation,dashboard,trust,performance,red-team,secure_runtime}
# The confidential-audit prover is a pinned Go module. Its soundness tests run inside pytest.
(cd submissions/fairshare/zk-audit && test -z "$(gofmt -l .)" && go vet ./... && go mod verify)
gitleaks git --log-opts=HEAD --redact --no-banner .
uv pip freeze --python "$python" | sed '/^-e /d' > "$reports/audit-pins.txt"
"$python" -m pip_audit --strict --no-deps --disable-pip -r "$reports/audit-pins.txt"

"$python" -m pytest tooling/tests submissions/fairshare/performance submissions/fairshare/red-team/tests \
    submissions/fairshare/secure_runtime/tests \
    -q -rs --junitxml="$reports/tests.xml"
"$python" - "$reports/tests.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET

tests = ET.parse(sys.argv[1])
skips = [case.get("name") for case in tests.iter("testcase") if case.find("skipped") is not None]
if skips:
    raise SystemExit(f"Unqualified tests skipped: {skips}")
PY
PYTHONPATH="$PYTHONPATH:$root/tooling/tests" "$python" -m pytest submissions/fairshare/openai-audit/tests \
    -q -rs --junitxml="$reports/gateway-tests.xml"
"$python" - "$reports/gateway-tests.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET

skips = [case.get("name") for case in ET.parse(sys.argv[1]).iter("testcase") if case.find("skipped") is not None]
if skips:
    raise SystemExit(f"Unqualified gateway tests skipped: {skips}")
PY
"$python" -m unittest discover -s submissions/fairshare/trust/tests -v

evaluation=submissions/fairshare/evaluation
for pass in scenarios replay; do
    "$python" "$evaluation/run_scenarios.py" --scenario all --mode all --out "$reports/$pass"
    "$python" "$evaluation/verify_reports.py" "$reports/$pass"
done
"$python" - "$reports" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
first = root / "scenarios"
index = (first / "comparison.json").read_bytes()
if index != (root / "replay/comparison.json").read_bytes():
    raise SystemExit("Scenario comparison differs on replay")
for row in json.loads(index)["results"]:
    if row["status"] != "evaluated":
        raise SystemExit(f"Unevaluated mode: {row}")
    directory = Path(row["report"]).parent
    artefacts = json.loads((first / directory / "run.json").read_bytes())["artifact_hashes"]
    for name, digest in artefacts.items():
        if hashlib.sha256((root / "replay" / directory / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"Replayed evidence differs: {directory / name}")
print("All comparison scores and evaluation artifacts reproduced byte for byte")
PY

# Browser scripts save screenshots. Use a disposable export to preserve tracked evidence.
mkdir "$reports/browser"
git archive HEAD submissions/fairshare/dashboard submissions/fairshare/contracts | tar -xf - -C "$reports/browser"
browser="$reports/browser/submissions/fairshare/dashboard"
"$python" "$browser/test_dashboard.py"
"$python" -c 'from axe_playwright_python.sync_playwright import Axe'
"$python" "$browser/test_government_ui.py" --evaluation-dir "$reports/scenarios" \
    --security-evidence-dir "$root/evidence/post_quantum"
"$python" "$browser/test_security_view.py" --security-evidence-dir "$root/evidence/post_quantum"
"$python" "$browser/test_audit_view.py"
"$python" "$browser/test_live_view.py"
"$python" "$browser/test_auction_view.py"
"$python" "$browser/test_evaluation_view.py" --evaluation-dir "$reports/scenarios" \
    --evidence-revision "$(git rev-parse HEAD)"

"$python" -m inferentienet.demand --check
"$python" -m inferentienet.litellm_config --check
"$python" -m inferentienet.router --org gemeenten --data-class vertrouwelijk --task chat --load uvo-rc1=0.95
"$python" tooling/examples/federation_demo.py
"$python" -m submissions.fairshare.demo --check-only --browser-check --evaluation-dir "$reports/scenarios"
# Confidential audit: receipt, encrypted evidence, real proof, ledger admission, expiry, re-verification.
"$python" -m inferentienet.confidential_audit.demo --rows 8 --output "$reports/confidential-audit.json"
"$python" -m inferentienet.confidential_audit.demo --verify "$reports/confidential-audit.json" \
    --genesis "$("$python" -c 'import json,sys; print(json.load(open(sys.argv[1]))["genesis_hash"])' "$reports/confidential-audit.json")"
# Live profile: one job of each path across the gateways, the market ledger and the audit ledger.
"$python" -m inferentienet.netcompute --selftest --rows 8
echo "Release qualification completed: $reports"
