"""Versioned service policy and exact credit arithmetic."""

from typing import NamedTuple

from ..onchain_market.protocol import MAX_AMOUNT, digest, integer, require

VERSION = "onegov-block-market/v2"
TARIFF = "pay-as-ask/v2"


class Service(NamedTuple):
    label: str
    objective_ms: int
    multiplier: int
    runtime_tier: str


SERVICES = {
    "batch": Service("Batch", 28_800_000, 25, "batch"),
    "laag": Service("Laag", 900_000, 60, "batch"),
    "interactief": Service("Normaal", 60_000, 100, "interactief"),
    "kritiek": Service("Spoed", 5_000, 150, "kritiek"),
}
ALIASES = {
    "low": "laag",
    "normaal": "interactief",
    "normal": "interactief",
    "spoed": "kritiek",
    "urgent": "kritiek",
    "automatisch": "automatic",
}
MAX_BASE = 100_000
MAX_BID = MAX_BASE * 150
MAX_WORK = 100_000
MAX_JOBS = 256
# Must fit exactly in JavaScript and other safe-integer JSON decoders.
MAX_CREDITS = MAX_AMOUNT // 4
ARCHIVE_BLOCKS = 64
POLICY = digest(
    {
        "version": VERSION,
        "tariff": TARIFF,
        "services": {tier: service._asdict() for tier, service in SERVICES.items()},
        "active_job_limit": MAX_JOBS,
        "terminal_retention_blocks": ARCHIVE_BLOCKS,
    }
)


def priority(value):
    require(type(value) is str, "tier_forbidden")
    value = ALIASES.get(value, value)
    require(value == "automatic" or value in SERVICES, "tier_forbidden")
    return value


def unit_price(tier, base):
    """Hundredths of a credit per 100 milli-reference-work units."""
    return integer(base, 1, MAX_BASE) * SERVICES[tier].multiplier


def charge(work, unit):
    """Round once, up to whole administrative credits, including at settlement."""
    integer(work, 1, MAX_WORK)
    integer(unit, 1, MAX_BID)
    return (work * unit + 9_999) // 10_000
