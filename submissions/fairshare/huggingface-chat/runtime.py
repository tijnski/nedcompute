#!/usr/bin/env python3
"""Build and run pinned Hugging Face Chat UI at /chat, behind the audited gateway."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
from urllib.parse import urlparse

from patch_upstream import apply

HERE = Path(__file__).resolve().parent
UPSTREAM = json.loads((HERE / "upstream.json").read_text())
DEFAULT_SOURCE = HERE / ".runtime" / "chat-ui"
# Shown under the message box. Answers of the auction models may come from a rented GPU
# outside the EU; the visitor has to know before typing.
CAVEAT = "OneGov hackathon-demo · synthetische demo · voer geen persoonsgegevens in · antwoorden gesimuleerd of van een gehuurde GPU in of buiten de EU"

def patch_digest():
    digest = hashlib.sha256()
    for name in ("upstream.json", "patch_upstream.py", "adapter.ts"):
        digest.update(name.encode())
        digest.update((HERE / name).read_bytes())
    return digest.hexdigest()

def executable(name):
    value = shutil.which(name)
    if not value:
        raise RuntimeError(f"{name} is required on PATH")
    return value

def read_env(path):
    result = {}
    if not path:
        return result
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            raise RuntimeError(f"Invalid environment file entry at line {number}")
        values = shlex.split(raw, comments=True, posix=True)
        if len(values) > 1:
            raise RuntimeError(f"Quote values with spaces in environment file at line {number}")
        result[key] = values[0] if values else ""
    return result

def profile(env):
    # This profile is intentionally fixed: generic model settings must not
    # expand the audited gateway contract or enable external tools.
    env.update({
        "APP_BASE": "/chat",
        "PUBLIC_APP_NAME": "NEDcompute",
        "PUBLIC_APP_ASSETS": "chatui",
        "PUBLIC_APP_DESCRIPTION": "OneGov hackathon-demo",
        "PUBLIC_CAVEAT": CAVEAT,
        "PUBLIC_SHARE_PREFIX": "",
        "PUBLIC_FEATURE_ANNOUNCEMENTS": "",
        "PUBLIC_GOOGLE_ANALYTICS_ID": "",
        "PUBLIC_PLAUSIBLE_SCRIPT_URL": "",
        "ENABLE_CONFIG_MANAGER": "false",
        "ENABLE_DATA_EXPORT": "false",
        "ENABLE_ASSISTANTS": "false",
        "ML_ASSISTANT_MODE": "false",
        "LLM_SUMMARIZATION": "false",
        "TRANSCRIPTION_MODEL": "",
        "LLM_ROUTER_ENABLE_TOOLS": "false",
        "LLM_ROUTER_ENABLE_MULTIMODAL": "false",
        "LLM_ROUTER_ROUTES_PATH": "",
        "MCP_SERVERS": "[]",
        "MCP_FORWARD_HF_USER_TOKEN": "false",
        "MCP_DISABLE_ELICITATION": "true",
        "USE_USER_TOKEN": "false",
        "HF_TOKEN": "",
        "EXA_API_KEY": "",
        "GITHUB_TOKEN": "",
        "OPENID_CLIENT_ID": "",
        "OPENID_CLIENT_SECRET": "",
        "SLACK_ML_PUBLIC_INSTALL": "false",
        "ALLOW_IFRAME": "false",
        "COOKIE_NAME": "nedcompute-chat",
        "COOKIE_SAMESITE": "lax",
        "MODELS": "[]",
    })
    return env

def metadata_valid(source):
    try:
        meta = json.loads((source / "nedcompute-build.json").read_text())
    except (OSError, ValueError):
        raise RuntimeError("Missing or invalid build metadata; run runtime.py build first")
    if (meta.get("upstream_commit") != UPSTREAM["commit"]
        or meta.get("base") != "/chat"
        or meta.get("patch_sha256") != patch_digest()):
        raise RuntimeError("Build metadata does not match this pinned /chat integration; rebuild")
    if not (source / "build" / "index.js").is_file():
        raise RuntimeError("Compiled Node entry point is missing")
    return meta

def build(source, skip_install=False):
    git = executable("git")
    if not source.exists():
        source.mkdir(parents=True)
        subprocess.run([git, "init", "-q", str(source)], check=True)
        subprocess.run([git, "remote", "add", "origin", UPSTREAM["repository"]], cwd=source, check=True)
        subprocess.run([git, "fetch", "--depth=1", "origin", UPSTREAM["commit"]], cwd=source, check=True)
        subprocess.run([git, "checkout", "--detach", UPSTREAM["commit"]], cwd=source, check=True)
    if (source / ".env.local").exists():
        raise RuntimeError("Use the runtime --env-file; the build source must not contain .env.local")
    apply(source)
    env = profile(os.environ.copy())
    env.update({
        "HUSKY": "0",
        "OPENAI_BASE_URL": "http://127.0.0.1:8185/v1",
        "OPENAI_API_KEY": "build-placeholder",
        "MONGODB_URL": "mongodb://127.0.0.1:18193",
        "MONGODB_DB_NAME": "nedcompute_chat",
        "PUBLIC_ORIGIN": "https://tijnhoorneman.com",
    })
    env.pop("OPENAI_API_KEY_FILE", None)
    if not skip_install:
        subprocess.run([executable("npm"), "ci", "--no-audit", "--no-fund"], cwd=source, env=env, check=True)
    subprocess.run([executable("npm"), "run", "build"], cwd=source, env=env, check=True)
    meta = {
        "upstream_repository": UPSTREAM["repository"],
        "upstream_commit": UPSTREAM["commit"],
        "upstream_version": UPSTREAM["version"],
        "base": "/chat",
        "patch_sha256": patch_digest(),
        "node_version": subprocess.check_output([executable("node"), "--version"], text=True).strip(),
    }
    (source / "nedcompute-build.json").write_text(json.dumps(meta, indent=2) + "\n")
    print("Built pinned Hugging Face Chat UI for /chat:", source)

MONGO_PREFLIGHT = """
import { MongoClient } from "mongodb";
const client = new MongoClient(process.env.MONGODB_URL, { serverSelectionTimeoutMS: 10000 });
try {
    await client.connect();
    const conversations = client.db(process.env.MONGODB_DB_NAME).collection("conversations");
    await conversations.createIndex({ createdAt: 1 }, { expireAfterSeconds: 30 * 24 * 60 * 60 });
    const indexes = await conversations.listIndexes().toArray();
    if (!indexes.some(i => i.key.createdAt === 1 && i.expireAfterSeconds === 2592000)) {
        throw new Error("Missing TTL");
    }
} catch {
    console.error("Chat storage retention check failed. Use the dedicated database with a 30-day createdAt TTL.");
    process.exitCode = 1;
} finally {
    await client.close();
}
"""

def runtime_env(env_file=None, key_file=None):
    env = os.environ.copy()
    env.update(read_env(env_file))
    key_path = key_file or env.get("OPENAI_API_KEY_FILE")
    if not key_path:
        raise RuntimeError("Set OPENAI_API_KEY_FILE to the server-side gateway credential file")
    path = Path(key_path).expanduser()
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise RuntimeError("The gateway key file must be private to its owner (chmod 600)")
    key = path.read_text().strip()
    if not key or "\n" in key or "\r" in key:
        raise RuntimeError("Invalid gateway key file")
    profile(env)
    env["OPENAI_API_KEY"] = key
    env.pop("OPENAI_API_KEY_FILE", None)
    env.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:8185/v1")
    url = urlparse(env["OPENAI_BASE_URL"])
    if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost")
        or url.path.rstrip("/") != "/v1" or url.username or url.password or url.query or url.fragment):
        raise RuntimeError("This demo connects only to the loopback audited gateway /v1 endpoint")
    env.setdefault("MONGODB_URL", "mongodb://127.0.0.1:18193")
    env.setdefault("MONGODB_DB_NAME", "nedcompute_chat")
    if not env["MONGODB_DB_NAME"].startswith("nedcompute_chat"):
        raise RuntimeError("Use a dedicated database name starting with nedcompute_chat")
    env.setdefault("HOST", "127.0.0.1")
    if env["HOST"] != "127.0.0.1":
        raise RuntimeError("The chat service must bind loopback behind the portal proxy")
    env.setdefault("PORT", "18192")
    if not env["PORT"].isdigit() or not 1 <= int(env["PORT"]) <= 65535:
        raise RuntimeError("Invalid PORT")
    env.setdefault("ORIGIN", env.get("PUBLIC_ORIGIN") or "https://tijnhoorneman.com")
    origin = urlparse(env["ORIGIN"])
    if origin.scheme not in ("http", "https") or not origin.netloc or origin.path not in ("", "/"):
        raise RuntimeError("ORIGIN must be the external scheme and host, without /chat")
    env["PUBLIC_ORIGIN"] = env["ORIGIN"].rstrip("/")
    env["COOKIE_SECURE"] = "true" if origin.scheme == "https" else "false"
    return env

def run(source, env_file, key_file, check_only):
    metadata_valid(source)
    env = runtime_env(env_file, key_file)
    node = executable("node")
    # Await TTL creation before accepting traffic; upstream's index creation
    # is asynchronous and only logs index conflicts.
    subprocess.run([node, "--input-type=module", "-e", MONGO_PREFLIGHT], cwd=source, env=env, check=True)
    if check_only:
        print("Pinned /chat build, private key file, gateway configuration and MongoDB TTL verified.")
        return
    os.chdir(source)
    os.execve(node, [node, str(source / "build" / "index.js")], env)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "run", "check"))
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--skip-install", action="store_true", help="Reuse an existing npm ci installation")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--key-file", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    try:
        if args.action == "build":
            build(source, args.skip_install)
        else:
            run(source, args.env_file, args.key_file, args.action == "check")
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        # Do not log environment values or subprocess arguments (which can
        # otherwise turn connection credentials into operator-facing output).
        print(f"Chat runtime could not {args.action}: {error if isinstance(error, RuntimeError) else type(error).__name__}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
