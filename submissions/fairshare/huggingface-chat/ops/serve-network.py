#!/usr/bin/env python3
"""Keep the demo's private API available to a local or SSH-connected Chat UI.

Run as the presenter, with an already configured SSH host for remote mode. The UI
reads the private key file at startup; only this integration's UI service is
restarted after key rotation. No credentials, prompts, or responses reach stdout.
"""

import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def configure_local_ui(directory, key, service, log):
    """Atomically publish a private credential and restart only a loaded UI."""
    config = directory / "config"
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    config.chmod(0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=".api.key.", dir=config)
    try:
        with os.fdopen(descriptor, "w") as key_file:
            os.fchmod(key_file.fileno(), 0o600)
            key_file.write(key)
            key_file.flush()
            os.fsync(key_file.fileno())
        os.replace(temporary, config / "api.key")
    finally:
        Path(temporary).unlink(missing_ok=True)
    loaded = subprocess.run(
        ["/bin/launchctl", "print", service],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    if loaded.returncode == 0:
        subprocess.run(
            ["/bin/launchctl", "kickstart", "-k", service],
            stdout=log,
            stderr=log,
            timeout=30,
            check=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    location = parser.add_mutually_exclusive_group(required=True)
    location.add_argument("--remote-host")
    location.add_argument("--local-ui-directory", type=Path)
    parser.add_argument("--remote-directory")
    parser.add_argument("--remote-ui-service", default="gui/501/com.nedcompute.chat.ui")
    parser.add_argument("--api-port", type=int, default=8185)
    parser.add_argument("--portal-port", type=int, default=8184)
    parser.add_argument("--public-portal", action="store_true")
    parser.add_argument(
        "--auction",
        action="store_true",
        help="also start the block-driven market: priority models in the API, /veiling in the portal",
    )
    parser.add_argument("--auction-budget", type=int, help="credit limit of the auction's employee")
    parser.add_argument("--greenpt-config", type=Path, help="private GreenPT provider file")
    parser.add_argument("--greenpt-key-file", type=Path, help="private file with the GreenPT API key")
    parser.add_argument("--greenpt-state-dir", type=Path, help="private directory for the budget journal")
    parser.add_argument("--greenpt-check", action="store_true", help="one fixed synthetic call at start")
    parser.add_argument(
        "--real-answers-only",
        action="store_true",
        help="when no demonstration engine answers, the chat gets an error instead of a simulated answer",
    )
    parser.add_argument(
        "--auction-models-only",
        action="store_true",
        help="the chat's model list holds the auction's models only, not the mock-runtime ones",
    )
    parser.add_argument(
        "--wording",
        type=Path,
        help="this host's own wording of the portal's pages: a JSON list of [phrase, replacement] pairs",
    )
    parser.add_argument(
        "--hide-page",
        action="append",
        default=[],
        help="a page that this host leaves out of the portal's menu (repeatable)",
    )
    parser.add_argument(
        "--home-section",
        action="append",
        default=[],
        help="a section of another page that this host shows on the home page (repeatable)",
    )
    parser.add_argument(
        "--hide-section",
        action="append",
        default=[],
        help="a section of the portal's page that this host leaves out (repeatable)",
    )
    parser.add_argument(
        "--security-evidence-dir",
        type=Path,
        help="recorded cryptographic test evidence for the portal's security page",
    )
    parser.add_argument(
        "--demo-engines",
        type=Path,
        help="private file of demonstration engines for the auction's requests",
    )
    args = parser.parse_args()
    if args.remote_host is not None and not args.remote_directory:
        parser.error("--remote-directory is required with --remote-host")
    if args.local_ui_directory is not None and args.remote_directory is not None:
        parser.error("--remote-directory requires --remote-host")
    if not 1024 <= args.api_port <= 65535 or not 1024 <= args.portal_port <= 65535:
        parser.error("ports must be between 1024 and 65535")
    if args.remote_host is not None and args.remote_host.startswith("-"):
        parser.error("remote host cannot be an option")
    args.state.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(args.state, 0o700)
    key_path = args.state / "api.key"
    # Each backend generation writes a new key atomically. An old generation's
    # credential must never count as a successful startup.
    old_key = key_path.read_text() if key_path.exists() else None
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(args.repo / "tooling") + ":" + str(args.repo)
    environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + environment.get(
        "PATH", ""
    )
    descriptor = os.open(
        args.state / "network.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600
    )
    os.fchmod(descriptor, 0o600)
    network = tunnel = None

    def stop(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        with os.fdopen(descriptor, "ab", buffering=0) as log:
            network = subprocess.Popen(
                [
                    str(args.python),
                    "-m",
                    "inferentienet.netcompute",
                    "--api",
                    "--api-port",
                    str(args.api_port),
                    "--port",
                    str(args.portal_port),
                    "--api-key-file",
                    str(key_path),
                    "--artifacts",
                    str(args.state / "artifacts"),
                    "--rows",
                    "8",
                    "--no-browser",
                    *(["--public-portal"] if args.public_portal else []),
                    *(["--auction"] if args.auction else []),
                    *(["--demo-engines", str(args.demo_engines)] if args.demo_engines else []),
                    *(["--auction-budget", str(args.auction_budget)] if args.auction_budget else []),
                    *(
                        ["--security-evidence-dir", str(args.security_evidence_dir)]
                        if args.security_evidence_dir
                        else []
                    ),
                    *(part for name in args.hide_section for part in ("--hide-section", name)),
                    *(part for name in args.home_section for part in ("--home-section", name)),
                    *(part for path in args.hide_page for part in ("--hide-page", path)),
                    *(["--wording", str(args.wording)] if args.wording else []),
                    *(["--api-auction-models-only"] if args.auction_models_only else []),
                    *(["--auction-real-answers-only"] if args.real_answers_only else []),
                    *(
                        [
                            "--greenpt-config",
                            str(args.greenpt_config),
                            "--greenpt-key-file",
                            str(args.greenpt_key_file),
                            "--greenpt-state-dir",
                            str(args.greenpt_state_dir),
                        ]
                        if args.greenpt_config
                        else []
                    ),
                    *(["--greenpt-check"] if args.greenpt_check else []),
                ],
                cwd=args.repo,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if network.poll() is not None:
                    raise RuntimeError(
                        "network startup failed; inspect the private service log"
                    )
                key = key_path.read_text() if key_path.exists() else None
                if key and key != old_key:
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{args.api_port}/v1/models",
                        headers={"Authorization": "Bearer " + key.strip()},
                    )
                    try:
                        with opener.open(request, timeout=3) as response:
                            catalogue = json.load(response)
                        if any(
                            # The audited model, or the auction's own when only those are listed.
                            model["id"] in ("nedcompute-auto", "nedcompute-veiling-automatisch")
                            for model in catalogue["data"]
                        ):
                            break
                    except (OSError, ValueError, KeyError):
                        pass
                time.sleep(0.5)
            else:
                raise RuntimeError("network readiness timed out")

            if args.local_ui_directory is not None:
                configure_local_ui(
                    args.local_ui_directory, key, args.remote_ui_service, log
                )
                print("Private API and local Chat UI configuration ready.", flush=True)
                while network.poll() is None:
                    time.sleep(3)
                raise RuntimeError("network exited; supervisor must restart")

            ssh = [
                "/usr/bin/ssh",
                "-T",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
            ]
            remote_config = args.remote_directory.rstrip("/") + "/config"
            remote_next = shlex.quote(remote_config + "/api.key.next")
            remote_key = shlex.quote(remote_config + "/api.key")
            # Transfer secret content on encrypted stdin, never in argv or logs.
            command = (
                "umask 077; mkdir -p "
                + shlex.quote(remote_config)
                + "; cat > "
                + remote_next
                + " && chmod 600 "
                + remote_next
                + " && mv "
                + remote_next
                + " "
                + remote_key
            )
            subprocess.run(
                ssh + [args.remote_host, command],
                input=key.encode(),
                stdout=log,
                stderr=log,
                check=True,
                timeout=30,
            )
            remote_service = shlex.quote(args.remote_ui_service)
            restart = (
                "if launchctl print " + remote_service + " >/dev/null 2>&1; then "
                "launchctl kickstart -k " + remote_service + "; fi"
            )

            while network.poll() is None:
                if tunnel is None or tunnel.poll() is not None:
                    tunnel = subprocess.Popen(
                        [
                            "/usr/bin/ssh",
                            "-NT",
                            "-o",
                            "BatchMode=yes",
                            "-o",
                            "ExitOnForwardFailure=yes",
                            "-o",
                            "ConnectTimeout=10",
                            "-o",
                            "ServerAliveInterval=30",
                            "-o",
                            "ServerAliveCountMax=3",
                            "-R",
                            f"127.0.0.1:{args.api_port}:127.0.0.1:{args.api_port}",
                            args.remote_host,
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                    )
                    time.sleep(2)
                    if tunnel.poll() is None:
                        subprocess.run(
                            ssh + [args.remote_host, restart],
                            stdout=log,
                            stderr=log,
                            timeout=30,
                            check=False,
                        )
                        print("Private API and Chat UI connection ready.", flush=True)
                time.sleep(3)
            raise RuntimeError("network exited; supervisor must restart")
    finally:
        for process in (tunnel, network):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print(
            "NEDcompute network service stopped; inspect its private service log.",
            file=sys.stderr,
        )
        sys.exit(1)
