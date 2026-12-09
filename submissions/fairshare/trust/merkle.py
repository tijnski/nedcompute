"""SHA-256 binary Merkle tree, CT-style domain separation and split.

Proofs are bottom-up sequences of lowercase 32-byte hash strings. Tree
shape is determined by the signed tree size, not by untrusted directions.
"""
from hashlib import sha256

from .crypto import TrustError, hex_bytes, integer, require

EMPTY = sha256(b"").digest()


def leaf(data):
    return sha256(b"\x00" + data).digest()


def node(left, right):
    return sha256(b"\x01" + left + right).digest()


def split(n):
    require(n > 1, "cannot split singleton")
    return 1 << ((n - 1).bit_length() - 1)


def _root(hashes):
    n = len(hashes)
    if n == 0:
        return EMPTY
    if n == 1:
        return hashes[0]
    k = split(n)
    return node(_root(hashes[:k]), _root(hashes[k:]))


def root(entries):
    return _root([leaf(entry) for entry in entries]).hex()


def inclusion(entries, index):
    integer(index, maximum=len(entries) - 1)
    def path(hashes, i):
        if len(hashes) == 1:
            return []
        k = split(len(hashes))
        if i < k:
            return path(hashes[:k], i) + [_root(hashes[k:])]
        return path(hashes[k:], i - k) + [_root(hashes[:k])]
    return [h.hex() for h in path([leaf(entry) for entry in entries], index)]


def verify_inclusion(entry, index, size, proof, expected_root):
    try:
        integer(size, minimum=1)
        integer(index, maximum=size - 1)
        target = hex_bytes(expected_root, 32)
        require(type(proof) is list and len(proof) <= 64, "invalid proof")
        items = iter(hex_bytes(h, 32) for h in proof)
        def rebuild(i, n):
            if n == 1:
                return leaf(entry)
            k = split(n)
            if i < k:
                return node(rebuild(i, k), next(items))
            right = rebuild(i - k, n - k)
            return node(next(items), right)
        return rebuild(index, size) == target and next(items, None) is None
    except (TrustError, StopIteration, TypeError):
        return False


def consistency(entries, old_size):
    """Compact prefix-consistency proof (CT-style SUBPROOF)."""
    integer(old_size, maximum=len(entries))
    if old_size == 0 or old_size == len(entries):
        return []
    def subproof(m, hashes, complete):
        n = len(hashes)
        if m == n:
            return [] if complete else [_root(hashes)]
        k = split(n)
        if m <= k:
            return subproof(m, hashes[:k], complete) + [_root(hashes[k:])]
        return subproof(m-k, hashes[k:], False) + [_root(hashes[:k])]
    return [h.hex() for h in subproof(old_size, [leaf(e) for e in entries], True)]


def verify_consistency(old_size, new_size, old_root, new_root, proof):
    """Verify two roots commit to the same prefix; reject surplus hashes."""
    try:
        integer(new_size)
        integer(old_size, maximum=new_size)
        old = hex_bytes(old_root, 32)
        new = hex_bytes(new_root, 32)
        require(type(proof) is list and len(proof) <= 64, "invalid proof")
        if old_size == 0:
            return old == EMPTY and not proof and (new_size != 0 or new == EMPTY)
        if old_size == new_size:
            return old == new and not proof
        items = iter(hex_bytes(h, 32) for h in proof)
        def rebuild(m, n, complete):
            if m == n:
                h = old if complete else next(items)
                return h, h
            k = split(n)
            if m <= k:
                a, b = rebuild(m, k, complete)
                return a, node(b, next(items))
            a, b = rebuild(m-k, n-k, False)
            left = next(items)
            return node(left, a), node(left, b)
        a, b = rebuild(old_size, new_size, True)
        return a == old and b == new and next(items, None) is None
    except (TrustError, StopIteration, TypeError):
        return False
