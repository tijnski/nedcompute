"""Record the cryptographic test evidence that the portal's security page shows.

The page shows recorded evidence only when the operator starts the portal with a local copy
of it (``--security-evidence-dir``). This script makes that copy from real runs, on this
machine and on this checkout:

* a hybrid receipt (Ed25519 and ML-DSA-65) that is accepted, and three that are refused:
  changed afterwards, offered twice, and without its post-quantum signature;
* a TLS 1.3 handshake with the hybrid group X25519MLKEM768 between two local processes,
  a classical control, and both mixed pairings, which must fail;
* a checkpoint of an append-only log that three of four audit nodes sign with hybrid keys,
  with the sixteen cases of that demonstration;
* sizes and timings of the signatures;
* the focused post-quantum tests, the linter on that code, and the result of the full suite.

It writes the layout that ``submissions/fairshare/dashboard/security_view.py`` reads, with
SHA-256 hashes of every file in two manifests, and refuses to write anything when a run
did not show what the page would say. Nothing here is a statement about a network, a
gateway or a provider being quantum-safe: these are separate tests on synthetic data.

    PYTHONPATH=tooling:. python tooling/scripts/record_security_evidence.py --out DIR \\
        --full-suite-junit REPORTS/tests.xml --full-suite-command "tooling/scripts/qualify.sh"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import ssl
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOCUSED = "tooling/tests/test_post_quantum*.py"
LINTED = ("tooling/inferentienet/post_quantum", FOCUSED)
SUMMARY = re.compile(r"^(?:=+ )?(\d+) passed(?:, (\d+) skipped)?(?:, \d+ warnings?)? in [0-9.]+s", re.M)
BAD = re.compile(r"\b(failed|error|errors)\b")


class Refused(RuntimeError):
    """A run did not show what the evidence would say; nothing is written."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def counted(output):
    """``(passed, skipped)`` of a quiet pytest run that had no failure and no error."""
    found = SUMMARY.findall(output)
    require(len(found) == 1 and not BAD.search(output.lower()), "test_run_not_clean")
    passed, skipped = found[0]
    require(int(passed) > 0, "test_run_empty")
    return int(passed), int(skipped or 0)


def junit(path):
    """The result of a full test run as its JUnit report states it, as a line of text."""
    suite = ElementTree.parse(path).getroot()
    if suite.tag == "testsuites":
        suite = suite[0]
    tests, failures, errors, skipped = (
        int(suite.get(key, 0)) for key in ("tests", "failures", "errors", "skipped")
    )
    require(tests > 0 and failures == 0 and errors == 0, "full_suite_not_clean")
    passed = tests - skipped
    took = float(suite.get("time", 0))
    summary = f"{passed} passed" + (f", {skipped} skipped" if skipped else "") + f" in {took:.2f}s"
    return summary + "\nFull suite exit code: 0\n"


def proof_cases():
    """Every inclusion and consistency proof of every tree of up to 64 leaves, verified."""
    from inferentienet.post_quantum.merkle import (
        ROOT_PROFILE,
        consistency,
        inclusion,
        root,
        verify_consistency,
        verify_inclusion,
    )

    inclusions = extensions = 0
    for size in range(65):
        leaves = [f"leaf-{index}".encode() for index in range(size)]
        target = root(leaves).hex()
        for index, leaf in enumerate(leaves):
            proof = inclusion(leaves, index)
            require(
                verify_inclusion(leaf, index, size, proof, target, root_profile=ROOT_PROFILE)
                and not verify_inclusion(b"tampered", index, size, proof, target, root_profile=ROOT_PROFILE),
                "inclusion_proof_failed",
            )
            inclusions += 1
        for prefix in range(size + 1):
            old = root(leaves[:prefix]).hex()
            proof = consistency(leaves, prefix)
            require(
                verify_consistency(prefix, size, old, target, proof, root_profile=ROOT_PROFILE)
                and not verify_consistency(
                    prefix, size, old, target, proof + ["00" * 48], root_profile=ROOT_PROFILE
                ),
                "consistency_proof_failed",
            )
            extensions += 1
    return inclusions, extensions


def demonstrations(openssl="openssl", iterations=500):
    """Run the four demonstrations for real and check that each shows what the page says."""
    from inferentienet.post_quantum.audit_demo import run_demo as run_quorum
    from inferentienet.post_quantum.benchmark import run_benchmark
    from inferentienet.post_quantum.demo import run_demo as run_receipts
    from inferentienet.post_quantum.tls_demo import HYBRID_GROUP, run_tls_demo

    receipts = run_receipts()
    require(
        receipts["genuine_receipt"] == {"accepted": True}
        and all(
            receipts[name]["accepted"] is False
            for name in ("tampered_receipt", "replayed_receipt", "missing_pq_signature")
        ),
        "receipt_demonstration_failed",
    )
    tls = run_tls_demo(openssl)
    require(
        tls["status"] == "verified_loopback"
        and tls["hybrid"]["handshake_completed"]
        and tls["hybrid"]["tls_1_3"]
        and tls["hybrid"]["negotiated_group"] == HYBRID_GROUP
        and tls["classical_control"]["handshake_completed"]
        and not tls["classical_client_rejected_by_hybrid_server"]["handshake_completed"]
        and not tls["hybrid_client_rejected_by_classical_server"]["handshake_completed"],
        "tls_demonstration_failed",
    )
    quorum = run_quorum()
    require(
        quorum["status"] == "verified_local_synthetic" and all(quorum["cases"].values()),
        "quorum_demonstration_failed",
    )
    benchmark = run_benchmark(iterations)
    require(
        benchmark["status"] == "measured_local_synthetic"
        and benchmark["sizes_bytes"]["mldsa65_signature"] == 3309,
        "benchmark_failed",
    )
    return {"receipts": receipts, "tls": tls, "quorum": quorum, "benchmark": benchmark}


def write(directory, files):
    """Write the files and return the SHA-256 of each."""
    directory.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, content in files.items():
        raw = content.encode("utf-8")
        (directory / name).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()
    return hashes


def pretty(value):
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def record(out, commit, focused, lint, full, *, openssl="openssl", iterations=500, commands=()):
    """Run the demonstrations and write the evidence directory. Returns its summary.

    ``focused``, ``lint`` and ``full`` are the outputs of the focused tests, of the linter
    and of the full suite on this same commit; a run that was not clean is refused.
    """
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "commit_required")
    require(not out.exists() or not any(out.iterdir()), "output_directory_not_empty")
    focused_passed, focused_skipped = counted(focused)
    full_passed, full_skipped = counted(full)
    require("All checks passed" in lint, "lint_not_clean")
    runs = demonstrations(openssl, iterations)
    inclusions, extensions = proof_cases()
    stamp = datetime.now(timezone.utc).isoformat()
    host = {
        "python": platform.python_version(),
        "python_tls_library": ssl.OPENSSL_VERSION,
        "tls_demo_library": runs["tls"]["openssl"],
        "machine": platform.machine(),
        "system": platform.system(),
    }
    common = {
        "schema_version": "1.0",
        "status": "verified_local_synthetic",
        "executed_code_commit": commit,
        "utc": stamp,
        "recorded_by": "tooling/scripts/record_security_evidence.py",
        "host": host,
        "commands": list(commands),
    }
    hashes = write(
        out,
        {
            "benchmark.json": pretty(runs["benchmark"]),
            "focused-tests.txt": focused,
            "lint.txt": lint,
            "starter-and-pq-tests.txt": full,
            "tampered-receipt.json": pretty(runs["receipts"]),
            "tls.json": pretty(runs["tls"]),
        },
    )
    manifest = {
        **common,
        "file_sha256": hashes,
        "results": {
            "focused_tests_passed": focused_passed,
            "full_suite_exit": 0,
            "full_tooling_tests_passed": full_passed,
            "greenpt_live_test": False,
            "lint": "passed",
            "production_qualification": False,
            "skipped": focused_skipped + full_skipped,
            "tls": runs["tls"]["status"],
        },
    }
    (out / "manifest.json").write_text(pretty(manifest), encoding="utf-8")
    audit_hashes = write(
        out / "audit_v2",
        {
            "focused-tests.txt": focused,
            "full-tooling-tests.txt": full,
            "lint.txt": lint,
            "quorum-demo.json": pretty(runs["quorum"]),
        },
    )
    audit = {
        **common,
        "files_sha256": audit_hashes,
        "results": {
            "audit_demo_cases_passed": sum(runs["quorum"]["cases"].values()),
            "consistency_proof_cases": extensions,
            "focused_tests_passed": focused_passed,
            "full_tooling_tests_passed": full_passed,
            "inclusion_proof_cases": inclusions,
            "lint": "passed",
            "skipped": focused_skipped + full_skipped,
        },
    }
    (out / "audit_v2" / "manifest.json").write_text(pretty(audit), encoding="utf-8")
    # The page must accept what was written, or the directory is not evidence for it.
    sys.path.insert(0, str(ROOT / "submissions" / "fairshare" / "dashboard"))
    from security_view import load_security_evidence

    view = load_security_evidence(out)
    return {
        "directory": str(out),
        "commit": commit,
        "recorded_at": stamp,
        "host": host,
        "hybrid_tls_group": view["pq"]["tls"]["hybrid"]["negotiated_group"],
        "receipt_cases": {case["id"]: case["accepted"] for case in view["pq"]["receipts"]["cases"]},
        "quorum": f"{view['audit']['quorum']['participating_audit_nodes']} of"
        f" {view['audit']['quorum']['configured_audit_nodes']}",
        "quorum_cases_passed": audit["results"]["audit_demo_cases_passed"],
        "focused_tests_passed": focused_passed,
        "full_suite_passed": full_passed,
        "skipped": focused_skipped + full_skipped,
    }


def run(command):
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    require(done.returncode == 0, "command_failed: " + " ".join(command[:4]))
    return done.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="new or empty directory for the evidence")
    parser.add_argument("--openssl", default="openssl", help="OpenSSL CLI with the hybrid TLS group")
    parser.add_argument("--iterations", type=int, default=500, help="samples per benchmarked operation")
    parser.add_argument("--full-suite-junit", type=Path, help="JUnit report of a full run on this commit")
    parser.add_argument("--full-suite-command", help="the command that produced that report")
    args = parser.parse_args()
    commit = run(["git", "rev-parse", "HEAD"]).strip()
    require(
        not run(["git", "status", "--porcelain", "--untracked-files=no"]).strip(),
        "tracked_files_differ_from_the_commit",
    )
    python = sys.executable
    focused_command = [python, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"]
    focused_files = sorted(str(path.relative_to(ROOT)) for path in ROOT.glob(FOCUSED))
    focused = run([*focused_command, *focused_files])
    ruff = str(Path(python).parent / "ruff")
    lint = run([ruff, "check", LINTED[0], *focused_files])
    commands = [
        "python -m pytest -q -rs " + FOCUSED,
        "ruff check " + " ".join(LINTED),
        "python -m inferentienet.post_quantum.demo",
        f"python -m inferentienet.post_quantum.benchmark --iterations {args.iterations}",
        "python -m inferentienet.post_quantum.tls_demo",
        "python -m inferentienet.post_quantum.audit_demo",
    ]
    if args.full_suite_junit:
        require(bool(args.full_suite_command), "name_the_command_of_the_full_run")
        full = junit(args.full_suite_junit)
        commands.append(args.full_suite_command + " (JUnit report)")
    else:
        full = run([python, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "tooling/tests"])
        full += "Full suite exit code: 0\n"
        commands.append("python -m pytest -q -rs tooling/tests")
    summary = record(
        args.out,
        commit,
        focused,
        lint,
        full,
        openssl=args.openssl,
        iterations=args.iterations,
        commands=commands,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Refused as refusal:
        raise SystemExit(f"No evidence recorded: {refusal}") from None
