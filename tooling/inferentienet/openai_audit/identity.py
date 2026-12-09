"""Resolve credentials to organisation-owned workload and disclosure grants."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import dataclass, field

import jwt

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
CLASSES = ("openbaar", "intern", "vertrouwelijk", "bijzonder")
TIERS = {"interactief", "batch", "kritiek"}
ROLES = frozenset(
    {
        "inference",
        "receipt_auditor",
        "content_auditor",
        "organisation_admin",
        "department_admin",
        "finops",
        "security_officer",
        "dpo",
        "validator",
        "provider",
    }
)


@dataclass(frozen=True)
class Disclosure:
    receipt_id: str
    purpose: str
    basis: str
    approvals: tuple[str, ...]
    starts_at: int
    expires_at: int

    def __post_init__(self):
        if (
            not re.fullmatch(r"rec_[0-9a-f-]{36}", self.receipt_id)
            or not IDENTIFIER.fullmatch(self.purpose)
            or not IDENTIFIER.fullmatch(self.basis)
            or not isinstance(self.approvals, (list, tuple))
            or not self.approvals
            or not all(IDENTIFIER.fullmatch(ref) for ref in self.approvals)
            or type(self.starts_at) is not int
            or type(self.expires_at) is not int
            or self.starts_at >= self.expires_at
        ):
            raise ValueError("invalid_disclosure")


@dataclass(frozen=True)
class Grant:
    org: str
    department: str
    cost_center: str
    application: str
    subject: str = field(repr=False)
    principal_type: str
    purposes: dict[str, str]  # policy-authorised purpose to network task
    default_purpose: str
    classifications: tuple[str, ...]
    tiers: tuple[str, ...]
    retention_s: int
    legal_basis: str
    agent_id: str | None = None
    roles: tuple[str, ...] = ("inference",)
    disclosures: tuple[Disclosure, ...] = ()

    def __post_init__(self):
        ids = (self.org, self.department, self.cost_center, self.application, *self.purposes)
        if (
            not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in ids)
            or not self.subject
            or "\x00" in self.subject
            or self.principal_type not in {"human", "service", "agent"}
            or (self.principal_type == "agent") != bool(self.agent_id)
            or (self.agent_id and not IDENTIFIER.fullmatch(self.agent_id))
            or not isinstance(self.roles, (list, tuple))
            or not all(isinstance(role, str) and role in ROLES for role in self.roles)
            or not isinstance(self.classifications, (list, tuple))
            or not isinstance(self.tiers, (list, tuple))
            or set(self.classifications) - set(CLASSES)
            or not self.classifications
            or set(self.tiers) - TIERS
            or "interactief" not in self.tiers
            or self.default_purpose not in self.purposes
            or type(self.retention_s) is not int
            or not 1 <= self.retention_s <= 30 * 86400
            or not IDENTIFIER.fullmatch(self.legal_basis)
        ):
            raise ValueError("invalid_grant")


@dataclass(frozen=True)
class Issuer:
    org: str
    issuer: str
    audience: str
    jwks: tuple[dict, ...]
    # Tuples are (OAuth client ID, subject, principal mode). Enrolment is authoritative.
    grants: dict[tuple[str, str, str], Grant]
    delegated_scope: str = "inference.access"
    application_role: str = "Inference.Access"
    client_claim: str = "azp"
    subject_claim: str = "sub"
    tenant_id: str | None = None

    def authenticate(self, token: str) -> Grant | None:
        try:
            header = jwt.get_unverified_header(token)
            if set(header) & {"jku", "jwk", "x5u", "crit"}:
                return None
            keys = [key for key in self.jwks if key.get("kid") == header.get("kid")]
            if len(keys) != 1 or header.get("alg") != "RS256":
                return None
            key = jwt.PyJWK.from_dict(keys[0], algorithm="RS256")
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["iss", "aud", "exp", "nbf", "iat", "sub"], "strict_aud": True},
            )
            if self.tenant_id is not None and claims.get("tid") != self.tenant_id:
                return None
            scope = claims.get("scp")
            roles = claims.get("roles")
            if isinstance(scope, str) and self.delegated_scope in scope.split():
                mode = "human"
            elif scope is None and isinstance(roles, list) and self.application_role in roles:
                mode = "application"
            else:
                return None
            grant = self.grants.get((claims[self.client_claim], claims[self.subject_claim], mode))
            if grant and grant.org == self.org and (grant.principal_type == "human") == (mode == "human"):
                return grant
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            return None
        return None


class Identity:
    def __init__(self, *, pseudonym_key, org, api_keys, issuers=()):
        if len(pseudonym_key) < 32 or any(
            grant.org != org or grant.principal_type == "human" for grant in api_keys.values()
        ):
            raise ValueError("invalid_identity_configuration")
        if any(issuer.org != org for issuer in issuers):
            raise ValueError("invalid_issuer_organisation")
        self.org, self.key = org, pseudonym_key
        issuer_index = {issuer.issuer: issuer for issuer in issuers}
        if len(issuer_index) != len(issuers):
            raise ValueError("duplicate_issuer")
        self.credentials = (dict(api_keys), issuer_index)

    @property
    def api_keys(self):
        return self.credentials[0]

    def reload(self, successor):
        if successor.org != self.org or not hmac.compare_digest(successor.key, self.key):
            raise ValueError("reload_requires_same_organisation_and_pseudonym_key")
        self.credentials = successor.credentials

    def authenticate(self, header):
        if not header or not header.startswith("Bearer ") or len(header) > 16384 or not header.isascii():
            return None
        token = header[7:]
        api_keys, issuers = self.credentials
        if token.startswith("ned_"):
            digest = hashlib.sha256(token.encode()).hexdigest()
            for expected, grant in api_keys.items():
                if hmac.compare_digest(digest, expected):
                    return grant, "key"
            return None
        try:
            issuer = issuers.get(jwt.decode(token, options={"verify_signature": False})["iss"])
        except (jwt.PyJWTError, KeyError, TypeError):
            return None
        grant = issuer.authenticate(token) if issuer else None
        return (grant, issuer.issuer) if grant else None

    def tag(self, domain, *parts):
        material = "\x00".join((domain, self.org, *parts)).encode()
        return hmac.digest(self.key, material, "sha256").hex()

    def principal(self, grant, issuer):
        prefix = {"human": "usr_", "service": "svc_", "agent": "agt_"}[grant.principal_type]
        return (
            prefix
            + self.tag("principal-v1", issuer, grant.principal_type, grant.subject, grant.agent_id or "")[:32]
        )

    @staticmethod
    def disclosure(grant, receipt_id, classification):
        minimum = 2 if classification in {"vertrouwelijk", "bijzonder"} else 1
        now = int(time.time())
        if "content_auditor" in grant.roles:
            return next(
                (
                    item
                    for item in grant.disclosures
                    if item.receipt_id == receipt_id
                    and item.starts_at <= now < item.expires_at
                    and item.basis
                    and item.purpose
                    and len(set(item.approvals)) >= minimum
                ),
                None,
            )
        return None


def load_config(config, environ):
    """Provisioning data is supplied by the organisation in a private operator file."""

    def grant(data):
        return Grant(
            **{**data, "disclosures": tuple(Disclosure(**entry) for entry in data.get("disclosures", ()))}
        )

    return Identity(
        org=config["organisation_id"],
        pseudonym_key=bytes.fromhex(environ[config["pseudonym_key_env"]]),
        api_keys={entry["sha256"]: grant(entry["grant"]) for entry in config.get("api_keys", ())},
        issuers=tuple(
            Issuer(
                **{key: value for key, value in entry.items() if key != "grants"},
                grants={
                    (binding["client_id"], binding["subject"], binding["mode"]): grant(binding["grant"])
                    for binding in entry["grants"]
                },
            )
            for entry in config.get("issuers", ())
        ),
    )
