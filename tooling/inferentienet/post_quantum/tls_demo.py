"""Loopback-only, pinned TLS 1.3 hybrid key-establishment demonstration."""

from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

HYBRID_GROUP = "X25519MLKEM768"
CLASSICAL_GROUP = "X25519"


def run_tls_demo(openssl: str = "openssl") -> dict:
    version = subprocess.check_output([openssl, "version"], text=True).strip()
    groups = subprocess.check_output([openssl, "list", "-tls1_3", "-tls-groups"], text=True)
    if HYBRID_GROUP.lower() not in re.split(r"[\s:]+", groups.lower()):
        raise RuntimeError("required hybrid TLS group unavailable; no fallback")

    with tempfile.TemporaryDirectory(prefix="onegov-tls-") as directory:
        cert, key = str(Path(directory) / "cert.pem"), str(Path(directory) / "key.pem")
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                key,
                "-out",
                cert,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )

        def client(port: int, group: str) -> dict:
            # Do not print raw openssl diagnostics (may contain TLS session secrets).
            started = time.perf_counter()
            result = subprocess.run(
                [
                    openssl,
                    "s_client",
                    "-connect",
                    f"127.0.0.1:{port}",
                    "-servername",
                    "localhost",
                    "-tls1_3",
                    "-groups",
                    group,
                    "-CAfile",
                    cert,
                    "-verify_hostname",
                    "localhost",
                    "-verify_return_error",
                    "-no_ign_eof",
                ],
                input=b"",
                capture_output=True,
                timeout=10,
            )
            output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
            negotiated = re.search(
                r"Negotiated TLS1\.3 group:\s*(\S+)|(?:Peer|Server) Temp Key:\s*([^,\s]+)", output
            )
            counts = re.search(r"SSL handshake has read (\d+) bytes and written (\d+) bytes", output)
            group_name = next((v for v in negotiated.groups() if v), None) if negotiated else None
            if group_name == "<NULL>":
                group_name = None
            completed = result.returncode == 0 and group_name is not None
            return {
                "exit_code": result.returncode,
                "handshake_completed": completed,
                "negotiated_group": group_name,
                "tls_1_3": completed
                and bool(re.search(r"(?:Protocol\s*:\s*TLSv1\.3|New, TLSv1\.3)", output)),
                "certificate_verified": completed and "Verify return code: 0 (ok)" in output,
                "handshake_bytes_read": int(counts[1]) if counts else None,
                "handshake_bytes_written": int(counts[2]) if counts else None,
                "handshake_failure_alert": bool(
                    re.search(r"alert handshake failure|no suitable key share|no shared groups", output, re.I)
                ),
                "elapsed_ms_including_process": round((time.perf_counter() - started) * 1000, 3),
            }

        def pair(server_group: str, positive_group: str, rejected_group: str) -> tuple[dict, dict]:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            server = subprocess.Popen(
                [
                    openssl,
                    "s_server",
                    "-accept",
                    f"127.0.0.1:{port}",
                    "-tls1_3",
                    "-groups",
                    server_group,
                    "-cert",
                    cert,
                    "-key",
                    key,
                    "-www",
                    "-num_tickets",
                    "0",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                # The local certificate pins the test peer even if the port is occupied.
                for _ in range(50):
                    if server.poll() is not None:
                        raise RuntimeError("TLS demo server exited")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                            pass
                        break
                    except OSError:
                        time.sleep(0.02)
                else:
                    raise RuntimeError("TLS demo server not listening")

                good = client(port, positive_group)
                if (
                    good["exit_code"] != 0
                    or not good["tls_1_3"]
                    or not good["certificate_verified"]
                    or good["negotiated_group"] is None
                    or good["negotiated_group"].lower() != positive_group.lower()
                    or good["handshake_bytes_read"] is None
                    or good["handshake_bytes_written"] is None
                ):
                    raise RuntimeError(f"required TLS negotiation not verified: {good}")
                bad = client(port, rejected_group)
                if (
                    bad["exit_code"] == 0
                    or not bad["handshake_failure_alert"]
                    or bad["negotiated_group"] is not None
                ):
                    raise RuntimeError(f"incompatible group rejection not established: {bad}")
                return good, bad
            finally:
                server.terminate()
                try:
                    server.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=3)

        hybrid, classical_client = pair(HYBRID_GROUP, HYBRID_GROUP, CLASSICAL_GROUP)
        classical, hybrid_client = pair(CLASSICAL_GROUP, CLASSICAL_GROUP, HYBRID_GROUP)
        return {
            "status": "verified_loopback",
            "openssl": version,
            "authentication": (
                "classical ECDSA P-256 server certificate pinned to local demo trust; no PQ TLS auth"
            ),
            "hybrid": hybrid,
            "classical_control": classical,
            "classical_client_rejected_by_hybrid_server": classical_client,
            "hybrid_client_rejected_by_classical_server": hybrid_client,
            "extra_handshake_bytes": (
                hybrid["handshake_bytes_read"]
                + hybrid["handshake_bytes_written"]
                - classical["handshake_bytes_read"]
                - classical["handshake_bytes_written"]
            ),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args()
    print(json.dumps(run_tls_demo(args.openssl), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
