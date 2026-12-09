"""Provision a random synthetic service credential and organisation config in a fresh directory."""

import hashlib
import json
import secrets
import sys
from pathlib import Path

directory = Path(sys.argv[1])
directory.mkdir(mode=0o700)
key = "ned_" + secrets.token_urlsafe(32)
identity = {
    "organisation_id": "gemeenten",
    "pseudonym_key_env": "NEDCOMPUTE_PSEUDONYM_KEY",
    "api_keys": [
        {
            "sha256": hashlib.sha256(key.encode()).hexdigest(),
            "grant": {
                "org": "gemeenten",
                "department": "onderzoek",
                "cost_center": "onderzoek-demo",
                "application": "voorbeeld",
                "subject": "synthetic-operator",
                "principal_type": "service",
                "purposes": {"demo": "chat"},
                "default_purpose": "demo",
                "classifications": ["intern"],
                "tiers": ["interactief"],
                "retention_s": 3600,
                "legal_basis": "synthetic-demo",
                "roles": ["inference", "organisation_admin"],
            },
        },
    ],
}
for filename, value in {
    "identity.json": json.dumps(identity),
    "environment": "export NEDCOMPUTE_API_KEY="
    + key
    + "\nexport NEDCOMPUTE_PSEUDONYM_KEY="
    + secrets.token_hex(32)
    + "\nexport NEDCOMPUTE_BASE_URL=http://127.0.0.1:8088/v1\n",
}.items():
    path = directory / filename
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(value)
