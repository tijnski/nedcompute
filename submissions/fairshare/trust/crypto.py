"""Restricted canonical JSON and Ed25519 via the existing OpenSSL CLI.

No hand-written signature algorithm, no shell interpolation, no key material
in the signed envelope. OpenSSL >= 3 with Ed25519 support is required.
"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

MAX_INT = (1 << 53) - 1
PREFIX = bytes.fromhex("302a300506032b6570032100")  # Ed25519 SubjectPublicKeyInfo
DOMAIN = b"onegov-trust/v1\x00"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z", re.ASCII)


class TrustError(ValueError):
    """Invalid or unauthorized trust operation."""


def require(condition, message):
    if not condition:
        raise TrustError(message)


def identifier(value):
    require(type(value) is str and IDENTIFIER.fullmatch(value), "invalid identifier")
    return value


def integer(value, *, minimum=0, maximum=MAX_INT):
    require(type(value) is int and minimum <= value <= maximum, "invalid integer")
    return value


def fields(value, names):
    require(type(value) is dict and set(value) == set(names.split()), "unexpected fields")


def hex_bytes(value, length):
    require(type(value) is str and len(value) == 2 * length, "invalid hex length")
    require(re.fullmatch(r"[0-9a-f]+", value) is not None, "invalid hex encoding")
    return bytes.fromhex(value)


def _check_json(value):
    if value is None or type(value) is bool or type(value) is str:
        return
    if type(value) is int:
        integer(value, minimum=-MAX_INT)
    elif type(value) is list:
        for item in value:
            _check_json(item)
    elif type(value) is dict:
        for key, item in value.items():
            require(type(key) is str and key.isascii(), "invalid JSON key")
            _check_json(item)
    else:
        raise TrustError("only JSON primitives, no floats")


def canonical(value):
    """Versioned restricted JSON profile, not a claim of RFC 8785 support."""
    _check_json(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def _openssl(*args):
    return subprocess.run(["openssl", *map(str, args)], capture_output=True,
                          timeout=15, check=False)


def public_key(private_path):
    result = _openssl("pkey", "-in", private_path, "-pubout", "-outform", "DER")
    require(result.returncode == 0, "cannot read Ed25519 key")
    der = result.stdout
    require(len(der) == len(PREFIX) + 32 and der.startswith(PREFIX), "not Ed25519")
    return der[len(PREFIX):].hex()


def generate_key(path):
    """Generate an independent synthetic test key, refusing to overwrite files."""
    path = Path(path)
    result = _openssl("genpkey", "-algorithm", "ED25519")
    require(result.returncode == 0, "Ed25519 generation failed")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(result.stdout)
    return public_key(path)


def signed_bytes(signer, payload):
    identifier(signer)
    require(type(payload) is dict, "payload must be an object")
    return DOMAIN + canonical({"signer": signer, "payload": payload})


def sign(private_path, signer, payload):
    message = signed_bytes(signer, payload)
    with tempfile.TemporaryDirectory(prefix="onegov-sign-") as directory:
        data = Path(directory) / "message"
        data.write_bytes(message)
        result = _openssl("pkeyutl", "-sign", "-rawin", "-inkey", private_path,
                          "-in", data)
    require(result.returncode == 0 and len(result.stdout) == 64, "signing failed")
    # Freeze input by round-tripping; callers cannot mutate the signed input in place.
    return {"signer": signer, "payload": json.loads(canonical(payload)),
            "signature": result.stdout.hex()}


def verify(envelope, public):
    """Fail closed on malformed signatures or an incorrect key."""
    try:
        fields(envelope, "signer payload signature")
        key = PREFIX + hex_bytes(public, 32)
        signature = hex_bytes(envelope["signature"], 64)
        message = signed_bytes(envelope["signer"], envelope["payload"])
        with tempfile.TemporaryDirectory(prefix="onegov-verify-") as directory:
            directory = Path(directory)
            (directory / "key").write_bytes(key)
            (directory / "message").write_bytes(message)
            (directory / "signature").write_bytes(signature)
            result = _openssl("pkeyutl", "-verify", "-rawin", "-pubin",
                              "-keyform", "DER", "-inkey", directory / "key",
                              "-in", directory / "message", "-sigfile", directory / "signature")
        return result.returncode == 0
    except (TrustError, OSError, subprocess.SubprocessError, KeyError, TypeError):
        return False
