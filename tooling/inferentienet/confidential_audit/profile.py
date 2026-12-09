"""The versioned confidential-audit profile: identifiers, code tables and governed tariff.

Everything here is public, governed configuration. Nothing in this module is
derived from a job, a requester or a prompt.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal

from ..catalog import DATA_DIR
from ..onchain_market.market import price
from . import fieldhash as fh

PROFILE = "onegov-confidential-audit/v1"
LEDGER = "onegov-audit/v1"
RECORD_SCHEMA = "onegov-audit-record/v1"
MAX_RETENTION_S = 30 * 24 * 3600
RETENTION_DOMAIN = "max-720h-from-first-persistence"
TARIFF_VERSION = "audit-tariff-fictional-1"
TARIFF_ROWS = 64
# Classes that may never enter the legacy per-job market transaction or export path.
SEALED_CLASSES = ("vertrouwelijk", "bijzonder")
MIN_COHORT = 5


def codes(world):
    """Stable small integers for sites and models. Zero means "none"."""
    return {
        "sites": {site: index + 1 for index, site in enumerate(sorted(world.network.sites))},
        "models": {model: index + 1 for index, model in enumerate(sorted(world.network.models))},
    }


def coefficient(value):
    scaled = Decimal(str(value)) * fh.UNIT_SCALE
    fh.require(scaled == int(scaled) and 0 <= scaled < 1 << fh.BITS_COEF, "unsupported_tariff_coefficient")
    return int(scaled)


def base_price(site):
    """Fictional credits per 100 milli-RWU, derived from the fictional catalogue tariff."""
    scaled = Decimal(str(site.tariff_eur_per_gpu_hour)) * 10
    fh.require(scaled == int(scaled) and scaled > 0, "unsupported_site_tariff")
    return int(scaled)


def policy_document(world):
    """The governed, public policy/tariff document every batch proof is bound to.

    Units follow ``onchain_market.market.accounting_units`` and prices follow
    ``onchain_market.market.price`` with the catalogue tier multipliers. The
    relation matrix is the starter classification rule from ``data/policy.yaml``.
    """
    table = codes(world)
    relations = 0
    for class_index, name in enumerate(fh.CLASSES):
        for relation_index, relation in enumerate(fh.RELATIONS):
            if relation in world.policy.data_classes[name].allowed_relations:
                relations |= 1 << (class_index * 4 + relation_index)
    rows = []
    for site_id in sorted(world.network.sites):
        site = world.network.sites[site_id]
        for model_id in sorted(site.models):
            model = world.network.models[model_id]
            for tier_index, tier in enumerate(fh.TIERS):
                rows.append(
                    {
                        "site": table["sites"][site_id],
                        "model": table["models"][model_id],
                        "tier": tier_index,
                        "coef_in": coefficient(model.gpu_s_per_1k_in),
                        "coef_out": coefficient(model.gpu_s_per_1k_out),
                        "price": price(world, tier, base_price(site)),
                    }
                )
    source = {
        "policy_sha256": hashlib.sha256((DATA_DIR / "policy.yaml").read_bytes()).hexdigest(),
        "policy_version": world.policy.version,
        "tariff_version": TARIFF_VERSION,
        "codes": table,
        "unit_scale": fh.UNIT_SCALE,
        "price_unit": fh.PRICE_UNIT,
    }
    return {
        "version": str(fh.domain_element({"purpose": "policy-version", **source})),
        "relations": relations,
        "rows": rows,
        "source": source,
    }


def circuit_policy(document):
    """The exact projection of the policy document that the circuit commits to."""
    return {key: document[key] for key in ("version", "relations", "rows")}


def stream_domain(chain, stream, curve):
    """Domain separation by protocol, network, schema, purpose and retention domain."""
    return fh.domain_element(
        {
            "protocol": PROFILE,
            "chain": chain,
            "stream": stream,
            "schema": RECORD_SCHEMA,
            "relation": fh.PROFILE,
            "curve": curve,
            "retention": RETENTION_DOMAIN,
        }
    )
