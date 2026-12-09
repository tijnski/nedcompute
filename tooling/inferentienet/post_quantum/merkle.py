"""New checkpoint scheme, deliberately separate from legacy audit roots."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from .signing import Rejected

ROOT_PROFILE = "onegov-merkle-sha384-v2"
_PREFIX = b"OneGov/audit/merkle-sha384-v2\x00"


def root(leaves: Sequence[bytes]) -> bytes:
    """RFC 9162-style split at the largest power of two, with distinct v2 domains.

    Leaves are exact historical event bytes chosen by the audit owner.
    No duplicate-last padding; never substitute this for a legacy root.
    """
    if any(type(leaf) is not bytes for leaf in leaves):
        raise Rejected("invalid_merkle_leaf")

    def subtree(start: int, count: int) -> bytes:
        if count == 0:
            return hashlib.sha384(_PREFIX + b"\x02").digest()
        if count == 1:
            return hashlib.sha384(_PREFIX + b"\x00" + leaves[start]).digest()
        split = 1 << ((count - 1).bit_length() - 1)
        return hashlib.sha384(
            _PREFIX + b"\x01" + subtree(start, split) + subtree(start + split, count - split)
        ).digest()

    return subtree(0, len(leaves))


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
