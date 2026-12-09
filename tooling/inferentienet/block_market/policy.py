"""Versioned service policy and exact credit arithmetic."""

from typing import NamedTuple

import yaml

from ..catalog import DATA_DIR
from ..onchain_market.protocol import MAX_AMOUNT, digest, integer, require

VERSION = "onegov-block-market/v2"
TARIFF = "pay-as-ask/v2"


class Service(NamedTuple):
    label: str
    objective_ms: int
    multiplier: int
    runtime_tier: str


def load_services():
    raw = yaml.safe_load((DATA_DIR / "block-market-policy.yaml").read_text(encoding="utf-8"))
    require(
        raw["version"] == VERSION and raw["tariff"] == TARIFF and raw["multiplier_denominator"] == 100,
        "unsupported_service_policy",
    )
    require(raw["services"].keys() == {"batch", "laag", "interactief", "kritiek"}, "invalid_service_policy")
    services = {}
    for tier, fields in raw["services"].items():
        service = Service(**fields)
        integer(service.objective_ms, 1, 28_800_000)
        integer(service.multiplier, 1, 150)
        require(service.runtime_tier in {"batch", "interactief", "kritiek"}, "invalid_runtime_tier")
        services[tier] = service
    return services


SERVICES = load_services()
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
