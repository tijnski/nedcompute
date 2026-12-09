"""Verify both receipt signatures with a key file from a trusted provisioning channel."""

import json
import sys
from pathlib import Path

from inferentienet.openai_audit.audit import verify_receipt
from inferentienet.post_quantum.signing import HybridPublicKey

key = json.loads(Path(sys.argv[1]).read_text())
receipt = json.loads(Path(sys.argv[2]).read_text())
public = HybridPublicKey(
    key["organisation"], bytes.fromhex(key["ed25519"]), bytes.fromhex(key["mldsa65"])
)
if public.key_id != key["key_id"]:
    raise SystemExit("Trusted key identifier mismatch")
result = verify_receipt(receipt["receipt"].encode("ascii"), public, key["network"])
# Print only verification status. The signed payload is itself restricted.
print(
    json.dumps(
        {
            "signature_verified": True,
            "status": result["status"],
            "schema": result["schema"],
        }
    )
)
