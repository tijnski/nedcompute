"""Encrypted replicas of an interval's private records, held by the validators as sidecars.

The audit ledger never stores private data. With the optional blob ledger it commits to
one **replica** per finalized interval: the digest, the size and the expiry of an encrypted
bundle of that interval's private records. The bundle itself is a sidecar of the block. A
validator votes only when it holds it, and deletes it at the stated expiry.

What this adds: the organisation's evidence survives the loss of its own store during
retention, and the consortium has attested that it was available.

What it does not change:

* The validators hold ciphertext only. The key is an item in the organisation's vault with
  the deadline of the earliest record in the bundle, so it is destroyed with those records.
* Every replica of a chain has the same size, so it does not reveal how many events its
  interval holds.
* Erasing one record revokes the key of the whole replica of its interval. The other
  records stay in the vault; they only lose their copy at the validators.
* A validator that keeps a ciphertext past its expiry breaks the protocol but learns
  nothing: the key is gone.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

MAGIC = b"OGAR1\x00"
NONCE, TAG, KEY, LABEL = 12, 16, 32, 32
# One slot per circuit row. A private record with its hybrid receipt is about 6.5 kB.
RECORD_BUDGET = 8192
SLACK = 4096


class ReplicaError(ValueError):
    """A stable snake_case code and nothing else."""


def blob_size(rows):
    """The one replica size of a chain whose circuit proves ``rows`` events per interval."""
    return rows * RECORD_BUDGET + SLACK


def label(chain, stream, epoch):
    """The first bytes of every replica: which chain, stream and interval it belongs to.

    A validator checks them against the transaction it votes for. The ciphertext of one
    interval can therefore not be committed for another stream or another interval, which
    would let someone else shorten or prolong how long the validators keep it.
    """
    context = "\0".join((chain, stream, str(epoch))).encode()
    return hashlib.sha256(b"OneGov/audit-replica-label/v1\x00" + context).digest()


def pack(entries, size):
    """Frame ``[(sequence, sealed record)]`` and pad to the fixed plaintext length."""
    body = MAGIC + struct.pack(">I", len(entries))
    for sequence, data in entries:
        body += struct.pack(">QI", sequence, len(data)) + data
    room = size - LABEL - NONCE - TAG
    if len(body) > room:
        raise ReplicaError("replica_too_large")
    return body + bytes(room - len(body))


def unpack(plain):
    if len(plain) < len(MAGIC) + 4 or plain[: len(MAGIC)] != MAGIC:
        raise ReplicaError("replica_unreadable")
    offset = len(MAGIC) + 4
    (count,) = struct.unpack(">I", plain[len(MAGIC) : offset])
    entries = []
    try:
        for _ in range(count):
            sequence, length = struct.unpack(">QI", plain[offset : offset + 12])
            offset += 12
            if offset + length > len(plain):
                raise ReplicaError("replica_unreadable")
            entries.append((sequence, plain[offset : offset + length]))
            offset += length
    except struct.error:
        raise ReplicaError("replica_unreadable") from None
    if any(plain[offset:]):
        raise ReplicaError("replica_unreadable")
    return entries


def binding(chain, stream, epoch, size, expires_ms):
    """Associated data: a replica cannot be presented for another chain, stream, interval or expiry."""
    context = {"chain": chain, "epoch": epoch, "expires_ms": expires_ms, "size": size, "stream": stream}
    return (
        b"OneGov/audit-replica/v1\x00" + json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
    )


def seal(key, entries, *, chain, stream, epoch, size, expires_ms):
    """Return the sidecar: label, nonce, ciphertext and tag, exactly ``size`` bytes."""
    nonce = os.urandom(NONCE)
    aad = binding(chain, stream, epoch, size, expires_ms)
    blob = (
        label(chain, stream, epoch) + nonce + ChaCha20Poly1305(key).encrypt(nonce, pack(entries, size), aad)
    )
    if len(blob) != size:
        raise ReplicaError("replica_size_mismatch")
    return blob


def unseal(key, blob, *, chain, stream, epoch, size, expires_ms):
    if type(blob) is not bytes or len(blob) != size or blob[:LABEL] != label(chain, stream, epoch):
        raise ReplicaError("replica_unreadable")
    aad = binding(chain, stream, epoch, size, expires_ms)
    body = blob[LABEL:]
    try:
        plain = ChaCha20Poly1305(key).decrypt(body[:NONCE], body[NONCE:], aad)
    except (InvalidTag, ValueError):
        raise ReplicaError("replica_unreadable") from None
    return unpack(plain)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()
