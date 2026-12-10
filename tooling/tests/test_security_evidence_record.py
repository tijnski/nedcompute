"""The recorder of the portal's security evidence: real runs, written only when they hold."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "0123456789abcdef0123456789abcdef01234567"
FOCUSED = (
    "...                                                                      [100%]\n3 passed in 0.10s\n"
)
FULL = "9 passed in 1.00s\nFull suite exit code: 0\n"
LINT = "All checks passed!\n"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recorder = load("record_security_evidence", ROOT / "tooling" / "scripts" / "record_security_evidence.py")


def openssl():
    """The same condition as the TLS test of the post-quantum profile: no CLI, no TLS proof."""
    binary = shutil.which("openssl")
    if binary is None:
        pytest.skip("OpenSSL CLI absent: TLS proof not available")
    listed = subprocess.run([binary, "list", "-tls1_3", "-tls-groups"], capture_output=True, text=True)
    if listed.returncode or "X25519MLKEM768" not in listed.stdout:
        pytest.skip("OpenSSL CLI has no required hybrid group: TLS proof not available")
    return binary


def test_real_runs_are_recorded_in_the_layout_the_portal_accepts(tmp_path):
    out = tmp_path / "evidence"
    summary = recorder.record(out, COMMIT, FOCUSED, LINT, FULL, openssl=openssl(), iterations=10)
    assert summary["hybrid_tls_group"] == "X25519MLKEM768" and summary["quorum"] == "3 of 4"
    assert summary["receipt_cases"] == {
        "genuine_receipt": True,
        "tampered_receipt": False,
        "replayed_receipt": False,
        "missing_pq_signature": False,
    }
    assert (summary["focused_tests_passed"], summary["full_suite_passed"], summary["skipped"]) == (3, 9, 0)
    assert summary["quorum_cases_passed"] == 16
    sys.path.insert(0, str(ROOT / "submissions" / "fairshare" / "dashboard"))
    from security_view import InvalidSecurityEvidence, load_security_evidence

    view = load_security_evidence(out)
    assert view["pq"]["executed_code_commit"] == COMMIT == view["audit"]["executed_code_commit"]
    assert view["pq"]["benchmark"]["sizes_bytes"]["mldsa65_signature"] == 3309
    assert view["pq"]["results"]["production_qualification"] is False
    assert view["audit"]["results"]["inclusion_proof_cases"] == 2080
    assert view["audit"]["results"]["consistency_proof_cases"] == 2145
    assert all(row["verified"] for row in view["pq"]["files"] + view["audit"]["files"])
    # A file changed after recording no longer matches its manifest and is refused.
    (out / "tampered-receipt.json").write_text("{}")
    with pytest.raises(InvalidSecurityEvidence):
        load_security_evidence(out)
    # An existing directory with content is never written over.
    with pytest.raises(recorder.Refused):
        recorder.record(out, COMMIT, FOCUSED, LINT, FULL, iterations=10)


@pytest.mark.parametrize(
    ("focused", "lint", "full", "commit"),
    [
        ("1 failed, 2 passed in 0.10s\n", LINT, FULL, COMMIT),
        ("2 passed, 1 error in 0.10s\n", LINT, FULL, COMMIT),
        ("no tests ran in 0.01s\n", LINT, FULL, COMMIT),
        (FOCUSED, "Found 2 errors.\n", FULL, COMMIT),
        (FOCUSED, LINT, "1 failed, 8 passed in 1.00s\n", COMMIT),
        (FOCUSED, LINT, FULL, "not-a-commit"),
    ],
)
def test_nothing_is_recorded_when_a_run_was_not_clean(tmp_path, focused, lint, full, commit):
    with pytest.raises(recorder.Refused):
        recorder.record(tmp_path / "evidence", commit, focused, lint, full, iterations=10)
    assert not (tmp_path / "evidence").exists()


def test_a_junit_report_of_the_full_run_gives_its_result_or_refuses(tmp_path):
    def report(**counts):
        path = tmp_path / "tests.xml"
        attributes = " ".join(f'{key}="{value}"' for key, value in counts.items())
        path.write_text(f"<testsuites><testsuite {attributes}></testsuite></testsuites>")
        return path

    text = recorder.junit(report(tests=603, failures=0, errors=0, skipped=0, time="412.5"))
    assert text == "603 passed in 412.50s\nFull suite exit code: 0\n" and recorder.counted(text) == (603, 0)
    assert recorder.counted(recorder.junit(report(tests=10, failures=0, errors=0, skipped=2, time="1"))) == (
        8,
        2,
    )
    for bad in ({"tests": 5, "failures": 1}, {"tests": 5, "errors": 1}, {"tests": 0}):
        with pytest.raises(recorder.Refused):
            recorder.junit(report(**bad))


def test_every_small_tree_proof_is_verified_while_recording():
    assert recorder.proof_cases() == (2080, 2145)
