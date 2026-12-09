"""Explicit runtime seam: copy only allowlisted BackendResult metadata.

Invoke in an optional post-completion worker/outbox, never in the admission
lock or before returning inference. This module does not change gateway.py.
"""
from decimal import Decimal, InvalidOperation

from .crypto import TrustError, integer, require, sign


def exact_eur_micros(eur):
    """Exact decimal conversion. No float, no implicit rounding; unknown stays None."""
    if eur is None:
        return None
    require(type(eur) in (str, int, Decimal), "supply exact decimal EUR, not a float")
    try:
        value = Decimal(eur)
        require(value.is_finite() and value >= 0, "invalid EUR amount")
        # Use the decimal tuple, not Decimal arithmetic with a rounded context.
        tup = value.as_tuple()
        digits = "".join(str(d) for d in tup.digits).lstrip("0") or "0"
        if digits == "0":
            return 0
        power = tup.exponent + 6
        if power >= 0:
            require(len(digits) + power <= 16, "EUR amount out of range")
            micros = int(digits) * 10**power
        else:
            cut = -power
            require(cut < len(digits) and digits.endswith("0"*cut),
                    "EUR not exactly representable in micro-EUR")
            require(len(digits)-cut <= 16, "EUR amount out of range")
            micros = int(digits[:-cut])
        return integer(micros)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise TrustError("invalid exact EUR amount") from exc


def signed_completed_claim(store, result, *, private_path, origin_org, executor_org,
                           policy_version, completed_at, cost_eur_micros, cost_source):
    """Return None for non-completed/unknown states; never access content/messages.

    cost_eur_micros is an explicit trusted exact amount (or None). It is not
    inferred from result.cost_eur or from unknown provider usage.
    """
    if result.state != "completed":
        return None
    return sign(private_path, executor_org, {
        **store.context("receipt"),
        "request_id": result.request_id,
        "attempt_id": result.attempt_id,
        "origin_org": origin_org,
        "executor_org": executor_org,
        "provider_id": result.provider_id,
        "model_id": result.model_id,
        "execution_mode": result.execution_mode,
        "state": "completed",
        "input_tokens_actual": result.input_tokens_actual,
        "output_tokens_actual": result.output_tokens_actual,
        "usage_source": result.usage_source,
        "cost_eur_micros": cost_eur_micros,
        "cost_source": cost_source,
        "tariff_version": result.tariff_version,
        "policy_version": policy_version,
        "completed_at": completed_at,
    })
