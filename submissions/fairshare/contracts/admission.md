# Pure admission and fair-share seam

Target module: `tooling/inferentienet/admission.py`, owned by agent 1. Runtime state and locking: agent 2.

```python
check_admission(request: AdmissionRequest,
                snapshot: AdmissionSnapshot,
                policy: AdmissionPolicy) -> AdmissionDecision

select_next(candidates: list[AdmissionRequest],
            snapshot: AdmissionSnapshot,
            policy: AdmissionPolicy) -> str | None
```

The first function decides whether an unregistered attempt can reserve outstanding work. The second returns an already accepted, queued attempt ID for the next available execution slot. Both are deterministic and pure; neither performs I/O or mutates a snapshot. Empty candidates return `None`.

Implement the following dataclasses with these keyword fields. Extra internal helpers are allowed; public changes need integrator agreement. Nested mappings use organisation → tier → non-negative reference work; missing keys mean zero. Read-only mapping inputs must not be mutated.

| Type | Fields |
|---|---|
| `AdmissionRequest` | `request_id: str`, `attempt_id: str`, `origin_org: str`, `receiver_org: str`, `tier: str`, `data_class: str`, `model_profile: str`, `reserved_work_units: float`, `deadline: float \| None`, `authorized: bool`, `policy_eligible: bool` |
| `AdmissionSnapshot` | `now: float`, `window_started_at: float`, `capacity_work_units: float`, `outstanding_work_units: float`, `queued_requests: int`, `reserved_by_org_tier: dict[str, dict[str, float]]`, `served_by_org_tier: dict[str, dict[str, float]]`, `pending_by_org_tier: dict[str, dict[str, float]]`, `seen_attempt_ids: frozenset[str]` |
| `AdmissionPolicy` | `version: str`, `max_queue_requests: int`, `max_request_work_units: float`, `local_reserved_work_units: float`, `critical_reserved_work_units: float`, `org_weights: dict[str, float]`, `tier_order: tuple[str, ...]`, `borrow_idle: bool`, `window_seconds: float` |
| `AdmissionDecision` | `allowed: bool`, `reason_code: str`, `reserved_work_units: float`, `borrowed: bool` |

`authorized` and `policy_eligible` are set by trusted server logic after identity/profile and destination policy checks; they are never copied from a client claim. `deadline` is a dispatch/expiry limit, not a promise that a non-preemptible request will finish by then.

## Units and state

`capacity_work_units` is a **configured outstanding reference-work limit** for one receiver. It is not instantaneous GPU utilisation. `outstanding_work_units` equals the sum of accepted reservations, including queued, running and ambiguous attempts. `reserved_by_org_tier` must reconcile with it. An input contradiction, negative/non-finite number, unknown organisation/tier or non-positive weight fails closed as `invalid_request`.

The adapter supplies a snapshot under the receiver's lock. Under that same lock it performs check, attempt registration and reservation; only then may it release the lock and start provider I/O. Failed admissions do not mutate outstanding work. Returning `allowed=false` requires `reserved_work_units=0`.

`served_by_org_tier` is charged work in the current fairness window; `pending_by_org_tier` describes known queued demand, excluding currently running jobs. An outstanding reservation is charged once; completion transfers its charge to served work for that window. Do not reset outstanding work at a window boundary. Agent 1 documents how a boundary affects fairness counters; agent 2 applies that same rule.

## Invariants

1. Hard policy and authorisation precede capacity scoring. Invalid/missing classification fails closed. A duplicate attempt does not reserve again.
2. `outstanding + requested <= capacity` always, even for critical work. The per-request bound and queue bound are checked before accepting.
3. Local protection reserves headroom for the receiver's own work; external work cannot consume it. Critical protection reserves part of the same total for critical work; noncritical work cannot consume it. A simple conservative implementation can treat these as overlapping upper bounds: external outstanding ≤ capacity − local reserve, noncritical outstanding ≤ capacity − critical reserve. Their intersection is intentional; **do not add either reserve on top of capacity**.
4. Within the first nonempty priority tier, dispatch by least charged work relative to organisation weight, with deterministic tie breaking. Running work counts toward charge to avoid selecting a borrower repeatedly before it completes. Record how pending demand and idle-share borrowing affect eligibility. Idle capacity can be borrowed when `borrow_idle=true`; when an idle member returns, reclaim only at future dispatches. Strict cross-tier fairness is not promised; critical status is authorised and bounded.
5. Borrowing never bypasses policy, local protection, critical protection, a request bound or a hard cap. `borrowed` describes a share decision, not a money transfer.
6. Only unstarted attempts can expire automatically. Running or ambiguous attempts release work only on confirmed terminal state. `select_next` does not re-reserve already admitted work.

For simultaneous attempts that jointly exceed the budget, the runtime must prove that at most a fitting subset is accepted. For returning members, test fair-share decisions at subsequent dispatches; do not demand preemption of an executing task.

Keep `route(req, snapshots, world, mode=None, exclude=())`, existing `Request`, `SiteSnapshot`, `Decision`, `Decision.to_dict()`, `hard_exclusions()` and `receiving_protection()` compatible. Introduce fields with defaults. The simulator must label its own per-slot accounting separately from runtime outstanding-work limits; do not claim the 15-minute model is a live GPU scheduler.
