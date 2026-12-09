"""Server-only credentials and one-use, fixed live budget allocations."""

from __future__ import annotations

import os
import re
from decimal import Decimal
from pathlib import Path

import yaml

from .backends import GreenPTBackend
from .journal import LiveJournal

ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")


def load_config(path):
    cfg = yaml.safe_load(Path(path).read_text())
    budgets = {k: Decimal(str(v)) for k, v in cfg["org_budgets_eur"].items()}
    account = Decimal(str(cfg["account_budget_eur"]))
    if set(budgets) != set(ORGS) or any(not v.is_finite() or v < 0 for v in [account, *budgets.values()]):
        raise ValueError("invalid fixed EUR budgets")
    if sum(budgets.values()) > account:
        raise ValueError("gateway budgets exceed account allocation")
    return cfg, budgets


def require_commercial_assurance(cfg, classification):
    properties = cfg.get("verified_commercial_properties", [])
    reference = cfg.get("commercial_assurance_reference", "")
    if (
        "commercieel" not in classification.allowed_relations
        or type(properties) is not list
        or any(type(value) is not str for value in properties)
        or not set(classification.commercial_requires).issubset(properties)
        or type(reference) is not str
        or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", reference)
    ):
        raise ValueError("verified GreenPT commercial assurances required by data/policy.yaml")


def allocation_directory(state_dir, allocation_id, org):
    if not state_dir or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", allocation_id or "") or org not in ORGS:
        raise ValueError("live allocation ID and durable state directory required")
    directory = Path(state_dir).expanduser()
    if not directory.is_absolute():
        raise ValueError("absolute allocation directory required")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:
        raise ValueError("allocation directory must be private (0700)")
    return directory


def claim_allocation(state_dir, allocation_id, org):
    # Deliberately never remove the marker, even on clean shutdown. An operator must
    # reconcile old liabilities before allocating a new, truly remaining budget.
    directory = allocation_directory(state_dir, allocation_id, org)
    marker = directory / f"{allocation_id}-{org}.spent-allocation"
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write("allocation claimed; reconcile before issuing a new ID\n")
            stream.flush()
            os.fsync(stream.fileno())
        dirfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    except FileExistsError:
        raise ValueError("live allocation already claimed; restart blocked") from None


def live_backend(cfg, budget, org, environ=os.environ):
    if budget <= 0:
        raise ValueError("positive preallocated EUR budget required for live")
    backend = GreenPTBackend(
        key=environ.get("GREENPT_API_KEY"),
        base_url=cfg["base_url"],
        model_id=cfg["model_id"],
        input_eur_per_million=cfg["input_eur_per_million"],
        output_eur_per_million=cfg["output_eur_per_million"],
        tariff_version=cfg["version"],
    )
    state_dir, allocation = environ.get("ONEGOV_BUDGET_STATE_DIR"), environ.get("ONEGOV_ALLOCATION_ID")
    directory = allocation_directory(state_dir, allocation, org)
    journal = LiveJournal(directory)
    journal.activate(org, allocation, lambda: claim_allocation(directory, allocation, org))
    backend.live_journal = journal, org, allocation
    return backend
