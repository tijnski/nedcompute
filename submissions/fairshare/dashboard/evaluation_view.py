"""Read-only adapter for Agent 4's saved evaluation reports (not snapshot fields).

The operator explicitly selects a local report directory. Only a bounded, selected
summary is exposed; no paths, raw attempts, messages or arbitrary report text.
Hashes prove internal consistency, not authenticity or real hardware execution.
"""
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import re

SCENARIOS = ("werkdag", "drukke-dag", "storing-ministerie", "piek-uitvoering", "netcongestie", "handhaving")
MODES = ("naive", "coordinated", "fair-share")
ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")
BUCKETS = ("on_time", "late", "rejected", "failed", "cancelled", "remaining", "unknown")
ARTIFACTS = ("offered.json.gz", "request-counts.json.gz", "attempts.json.gz",
             "remaining-without-attempt.json.gz", "outcomes.json.gz", "report.json")
MAX_BYTES = 16 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")
POLICY = re.compile(r"[A-Za-z0-9._-]{1,64}")
FINGERPRINT = ("input_hashes", "offered_manifest_sha256", "request_counts_sha256",
               "policy_version", "policy_variant", "reference_work_rule", "units",
               "measurement_sources", "execution_mode", "runtime", "seed",
               "chunk_target_ref_seconds", "drain_slots", "slot_norm_seconds")


class InvalidEvaluation(ValueError):
    """Report source cannot safely be compared."""


def require(condition):
    if not condition:
        raise InvalidEvaluation("Rapporten onvolledig, gewijzigd of niet vergelijkbaar")


def read_bytes(root, relative):
    file = root / relative
    # Paths are constructed from fixed names, never supplied by a browser or report.
    require(file.resolve().is_relative_to(root))
    with file.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES)
    return raw


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def bad_constant(_):
        require(False)
    return json.loads(raw, object_pairs_hook=unique, parse_constant=bad_constant)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def expanded_digest(raw):
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        data = stream.read(MAX_EXPANDED + 1)
    require(len(data) <= MAX_EXPANDED)
    return digest(data)


def number(value, integer=False, nullable=False):
    if value is None and nullable:
        return None
    require(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 2**53-1)
    if integer:
        require(value == int(value))
        return int(value)
    return value


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-7)


def metric_view(metrics):
    offered = number(metrics["offered_ref_work"])
    chunks = number(metrics["offered_chunks"], integer=True)
    requests = number(metrics["offered_requests"], integer=True)
    on_time = number(metrics["on_time_completed_original_ref_work"])
    share = number(metrics["on_time_share"], nullable=True)
    require(on_time <= offered + 1e-7)
    if share is not None:
        require(offered > 0 and share <= 1 and close(on_time / offered, share))
    if offered == 0:
        require(share is None)
    bucket_view = {}
    require(set(metrics["buckets"]) == set(BUCKETS))
    for key in BUCKETS:
        b = metrics["buckets"][key]
        bucket_view[key] = {
            "work": number(b["original_ref_work"]),
            "chunks": number(b["chunks"], integer=True),
            "requests": number(b["requests"], integer=True),
        }
    require(close(sum(v["work"] for v in bucket_view.values()), offered))
    require(sum(v["chunks"] for v in bucket_view.values()) == chunks)
    require(sum(v["requests"] for v in bucket_view.values()) == requests)
    require(close(bucket_view["on_time"]["work"], on_time))
    return dict(offered_ref_work=offered, offered_chunks=chunks, offered_requests=requests,
                on_time_work=on_time, on_time_share=share, buckets=bucket_view)


def load_evaluation(directory):
    """Reject mismatched policy, workload, input files, revision or metric provenance.

    The report producer's full verifier should be run independently for every
    new set. This consumer checks the stored hashes and arithmetic, not execution.
    """
    try:
        root = Path(directory).resolve(strict=True)
        index = decode(read_bytes(root, "comparison.json"))
        rev = index["commit_sha"]
        require(index["schema_version"] == "0.1.0" and REVISION.fullmatch(rev))
        require(isinstance(index["results"], list) and 0 < len(index["results"]) <= len(SCENARIOS)*len(MODES))
        groups = {}
        fingerprints = {}
        for item in index["results"]:
            scenario, mode = item["scenario"], item["mode"]
            require(scenario in SCENARIOS and mode in MODES)
            require(item["report"] == f"{scenario}/{mode}/report.json")
            group = groups.setdefault(scenario, {})
            require(mode not in group)
            prefix = Path(scenario) / mode
            manifest = decode(read_bytes(root, prefix / "run.json"))
            raw_report = read_bytes(root, prefix / "report.json")
            report = decode(raw_report)
            for record in (manifest, report):
                require(record["schema_version"] == "0.1.0" and record["commit_sha"] == rev)
                require(record["scenario"] == scenario and record["mode"] == mode)
                require(record["status"] == item["status"])
            require(manifest["run_id"] == report["run_id"])
            require(manifest["execution_mode"] == "mock" and manifest["measurement_sources"] == ["simulator"])
            require(manifest["units"] == {"work":"fictional reference GPU-seconds","time":"slot-relative seconds","cost":"EUR"})
            require(POLICY.fullmatch(manifest["policy_version"]))
            hashes = manifest["input_hashes"]
            require(isinstance(hashes, dict) and {"data/network.yaml","data/policy.yaml","data/scenarios.yaml"} <= hashes.keys())
            require(any(k.startswith("data/demand/") for k in hashes))
            require(all(SHA.fullmatch(v) for v in hashes.values()))
            offered = read_bytes(root, prefix / "offered.json.gz")
            requests = read_bytes(root, prefix / "request-counts.json.gz")
            require(expanded_digest(offered) == manifest["offered_manifest_sha256"])
            require(expanded_digest(requests) == manifest["request_counts_sha256"])
            fingerprint = {key: manifest[key] for key in FINGERPRINT}
            require(fingerprints.setdefault(scenario, fingerprint) == fingerprint)
            status = item["status"]
            row = {"status": status, "metrics": None, "by_org": None}
            if status == "not available":
                require(report["metrics"] is None)
                require(all(item[key] is None for key in ("offered_ref_work","offered_chunks","offered_requests","on_time_share","placed_norm_share")))
            else:
                require(status == "evaluated" and report["inconsistencies"] == [])
                for field in ("input_hashes","offered_manifest_sha256","request_counts_sha256"):
                    require(report[field] == manifest[field])
                artifacts = manifest["artifact_hashes"]
                history = report.get("attempt_history_source", "legacy-final-records")
                require(history in {"legacy-final-records", "native-simulator"})
                expected = ARTIFACTS + (("awaiting-retry.json.gz",) if history == "native-simulator" else ())
                require(set(artifacts) == set(expected))
                for file in expected:
                    blob = raw_report if file=="report.json" else offered if file=="offered.json.gz" else requests if file=="request-counts.json.gz" else read_bytes(root,prefix/file)
                    require(digest(blob) == artifacts[file])
                view = metric_view(report["metrics"])
                for key in ("offered_ref_work","offered_chunks","offered_requests","on_time_share"):
                    require(view[key] == item[key])
                require(set(report["by_org"]) == set(ORGS))
                by_org = {org: metric_view(report["by_org"][org]) for org in ORGS}
                require(close(sum(v["offered_ref_work"] for v in by_org.values()),view["offered_ref_work"]))
                require(close(sum(v["on_time_work"] for v in by_org.values()),view["on_time_work"]))
                require(sum(v["offered_chunks"] for v in by_org.values()) == view["offered_chunks"])
                require(sum(v["offered_requests"] for v in by_org.values()) == view["offered_requests"])
                row.update(metrics=view, by_org=by_org)
            group[mode] = row
        results=[]
        for scenario in SCENARIOS:
            if scenario not in groups:
                continue
            group=groups[scenario]
            available=[r["metrics"] for r in group.values() if r["metrics"] is not None]
            if len(available)>=2:
                for v in available[1:]:
                    require(close(v["offered_ref_work"],available[0]["offered_ref_work"]))
                    require(v["offered_chunks"]==available[0]["offered_chunks"] and v["offered_requests"]==available[0]["offered_requests"])
                for org in ORGS:
                    org_metrics=[r["by_org"][org] for r in group.values() if r["by_org"] is not None]
                    require(all(close(v["offered_ref_work"],org_metrics[0]["offered_ref_work"]) and
                                v["offered_chunks"]==org_metrics[0]["offered_chunks"] and
                                v["offered_requests"]==org_metrics[0]["offered_requests"] for v in org_metrics))
                denominator=available[0]["offered_ref_work"]
            else:
                denominator=None
                # A single run does not support a mode comparison.
                for row in group.values():
                    if row["metrics"] is not None:
                        row.update(status="not comparable",metrics=None,by_org=None)
            results.append(dict(scenario=scenario, policy_version=fingerprints[scenario]["policy_version"],
                                offered_ref_work=denominator,
                                modes={mode:group.get(mode,{"status":"not available","metrics":None,"by_org":None}) for mode in MODES}))
        return {"source":"saved_simulator_reports","schema_version":"0.1.0","commit_sha":rev,"scenarios":results}
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
        # Never pass file contents, arbitrary field names or the operator's paths to clients.
        raise InvalidEvaluation("Rapporten onvolledig, gewijzigd of niet vergelijkbaar") from exc
