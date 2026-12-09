"""New checkpoint scheme, deliberately separate from legacy audit roots."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from .signing import Rejected

ROOT_PROFILE = "onegov-merkle-sha384-v2"
_PREFIX = b"OneGov/audit/merkle-sha384-v2\x00"


EMPTY = hashlib.sha384(_PREFIX + b"\x02").digest()
MAX_SIZE = 2**53 - 1
MAX_PROOF = 64


def _leaf(data: bytes) -> bytes:
    if type(data) is not bytes:
        raise Rejected("invalid_merkle_leaf")
    return hashlib.sha384(_PREFIX + b"\x00" + data).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha384(_PREFIX + b"\x01" + left + right).digest()


def _split(n: int) -> int:
    return 1 << ((n - 1).bit_length() - 1)


def _size(n, *, minimum=0, maximum=MAX_SIZE):
    if type(n) is not int or not minimum <= n <= maximum:
        raise Rejected("invalid_merkle_size_or_index")
    return n


def _digest(value):
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{96}", value):
        raise Rejected("invalid_sha384_digest")
    return bytes.fromhex(value)


def _proof(value):
    if type(value) is not list or len(value) > MAX_PROOF:
        raise Rejected("invalid_merkle_proof")
    return iter(_digest(item) for item in value)


def _root(hashes: Sequence[bytes], start: int, count: int) -> bytes:
    if count == 0:
        return EMPTY
    if count == 1:
        return hashes[start]
    k = _split(count)
    return _node(_root(hashes, start, k), _root(hashes, start + k, count - k))


def root(leaves: Sequence[bytes]) -> bytes:
    """Same v2 roots as the initial implementation; no legacy substitution."""
    hashes = [_leaf(entry) for entry in leaves]
    return _root(hashes, 0, len(hashes))


def inclusion(leaves: Sequence[bytes], index: int) -> list[str]:
    """Compact bottom-up proof for a leaf in the v2 tree."""
    _size(index, maximum=len(leaves) - 1)
    hashes = [_leaf(entry) for entry in leaves]

    def path(start, n, i):
        if n == 1:
            return []
        k = _split(n)
        if i < k:
            return path(start, k, i) + [_root(hashes, start + k, n - k)]
        return path(start + k, n - k, i - k) + [_root(hashes, start, k)]

    return [h.hex() for h in path(0, len(hashes), index)]


def verify_inclusion(
    entry: bytes,
    index: int,
    size: int,
    proof: list[str],
    expected_root: str,
    *,
    root_profile: str,
) -> bool:
    """Strict v2 inclusion verification; size determines direction and shape."""
    try:
        if root_profile != ROOT_PROFILE:
            return False
        _size(size, minimum=1)
        _size(index, maximum=size - 1)
        target = _digest(expected_root)
        items = _proof(proof)

        def rebuild(i, n):
            if n == 1:
                return _leaf(entry)
            k = _split(n)
            if i < k:
                return _node(rebuild(i, k), next(items))
            right = rebuild(i - k, n - k)
            return _node(next(items), right)

        return rebuild(index, size) == target and next(items, None) is None
    except (Rejected, StopIteration, TypeError):
        return False


def consistency(leaves: Sequence[bytes], old_size: int) -> list[str]:
    """Compact RFC 9162-style prefix proof over the versioned SHA-384 tree."""
    n = len(leaves)
    _size(old_size, maximum=n)
    if old_size in (0, n):
        return []
    hashes = [_leaf(entry) for entry in leaves]

    def path(m, start, count, complete):
        if m == count:
            return [] if complete else [_root(hashes, start, count)]
        k = _split(count)
        if m <= k:
            return path(m, start, k, complete) + [_root(hashes, start + k, count - k)]
        return path(m - k, start + k, count - k, False) + [_root(hashes, start, k)]

    return [h.hex() for h in path(old_size, 0, n, True)]


def verify_consistency(
    old_size: int,
    new_size: int,
    old_root: str,
    new_root: str,
    proof: list[str],
    *,
    root_profile: str,
) -> bool:
    """Verify exact prefix relationship, rejecting truncated or surplus proofs."""
    try:
        if root_profile != ROOT_PROFILE:
            return False
        _size(new_size)
        _size(old_size, maximum=new_size)
        old, new = _digest(old_root), _digest(new_root)
        items = _proof(proof)
        if old_size == 0:
            return old == EMPTY and not proof and (new_size != 0 or new == EMPTY)
        if old_size == new_size:
            return old == new and not proof

        def rebuild(m, n, complete):
            if m == n:
                h = old if complete else next(items)
                return h, h
            k = _split(n)
            if m <= k:
                a, b = rebuild(m, k, complete)
                return a, _node(b, next(items))
            a, b = rebuild(m - k, n - k, False)
            left = next(items)
            return _node(left, a), _node(left, b)

        a, b = rebuild(old_size, new_size, True)
        return a == old and b == new and next(items, None) is None
    except (Rejected, StopIteration, TypeError):
        return False


def checkpoint(
    leaves: Sequence[bytes], *, ledger_id: str, legacy_profile: str, legacy_root: str, legacy_size: int
) -> dict:
    """Bridge the exact same prefix; old roots remain independently verifiable.

    The legacy implementation must independently verify its supplied root.
    This function does not infer a legacy algorithm or assert legacy validity.
    """
    if (
        not isinstance(legacy_profile, str)
        or not legacy_profile
        or legacy_profile == ROOT_PROFILE
        or type(legacy_size) is not int
        or legacy_size != len(leaves)
        or not isinstance(legacy_root, str)
        or not re.fullmatch(r"[0-9a-f]{64,128}", legacy_root)
        or len(legacy_root) % 2
    ):
        raise Rejected("invalid_legacy_checkpoint_reference")
    return {
        "ledger_id": ledger_id,
        "root_profile": ROOT_PROFILE,
        "tree_size": len(leaves),
        "root": root(leaves).hex(),
        "legacy": {"root_profile": legacy_profile, "root": legacy_root, "tree_size": legacy_size},
    }
