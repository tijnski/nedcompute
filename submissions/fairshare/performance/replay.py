"""Bind an opt-in planning policy to the native replay, isolated from other callers."""

from __future__ import annotations

import hashlib
from types import FunctionType

from inferentienet import simulate
from inferentienet.model import World

from .policy import Planner, Policy


def perturb(rows: list[dict], seed: int | None) -> list[dict]:
    """Stable +/-25% organisation-hour shocks, shared by every policy in a case."""
    if seed is None:
        return rows
    shocks = {}
    changed = []
    for row in rows:
        key = (row["org"], row["slot"] // 4)
        if key not in shocks:
            digest = hashlib.sha256(f"{seed}/{key[0]}/{key[1]}".encode()).digest()
            shocks[key] = 75 + int.from_bytes(digest[:2], "big") % 51
        scale = shocks[key]
        changed.append({
            **row,
            **{field: max(1, (row[field] * scale + 50) // 100) if row[field] else 0
               for field in ("requests", "tokens_in", "tokens_out")},
        })
    return changed


def replay(
    world: World, scenario: str, mode: str, *, policy: Policy | None = None, seed: int | None = None,
) -> tuple[simulate.SimResult, dict[str, int], dict[str, int]]:
    """Run the same chunking, clock, capacity, dispatch and outcome code for all policies.

    The integration branch has no injection hooks. Bind replacements in a copied
    function namespace so we can reuse the original loop without editing Agent 1's
    file, mutating any globals, or affecting another thread's replay.
    """
    if policy is not None and mode != "fair-share":
        raise ValueError("the optional planner requires native fair-share admission and dispatch")
    planner = Planner(world, policy) if policy is not None else None
    counts = {}
    environment = vars(simulate).copy()

    def make_chunks(rows, original_world, chunk_s):
        arrivals = simulate.make_chunks(perturb(rows, seed), original_world, chunk_s)
        counts.update((c.chunk_id, c.request.requests) for group in arrivals.values() for c in group)
        return arrivals

    environment["make_chunks"] = make_chunks
    if planner is not None:
        current = None
        slot = 0

        def arrivals(todo, original_world, offered):
            nonlocal current, slot
            planner.slot = slot
            slot += 1
            for chunk in planner.arrivals(todo, original_world, offered):
                current = chunk
                yield chunk

        def pick(request, snapshots, original_world, mode):
            if (current is None or current.request is not request
                    or original_world is not world or mode != "fair-share"):
                raise RuntimeError("native replay changed its planning call sequence")
            return planner.pick(current, snapshots)

        environment.update(_fair_arrivals=arrivals, route=pick)

    run = FunctionType(simulate.run.__code__, environment, simulate.run.__name__, simulate.run.__defaults__)
    result = run(world, scenario, mode, chunk_s=300.0, drain_slots=32)
    result.parameters["seed"] = seed
    if policy is not None:
        result.mode = f"performance/{policy.name}"
        result.parameters["planner"] = policy.name
    return result, counts, dict(planner.counters) if planner is not None else {}
