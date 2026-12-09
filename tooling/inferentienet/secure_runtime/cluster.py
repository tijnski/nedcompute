"""Owner-provisioned, four-organization loopback cluster."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, mldsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from ..gateway import Gateway, enable_runtime, make_server
from ..post_quantum.signing import HYBRID_V1, HybridSigner
from ..providers.config import ORGS
from ..runtime_admission import CLASSES
from .audit import RuntimeAudit
from .registry import OrganizationIdentityRegistry, digest, nonce, require
from .runtime import SecureGateway
from .tls import PeerServer, context, is_peer_url

AUDITORS = ("audit-a", "audit-b", "audit-c", "audit-d")


def write_private(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())


def read_private(path):
    require(
        not path.is_symlink() and path.is_file() and not path.stat().st_mode & 0o077,
        "owner_only_secret_required",
    )
    return path.read_bytes()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_key(path, key):
    write_private(
        path,
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


def write_signer(path, identity):
    ed, pq = ed25519.Ed25519PrivateKey.generate(), mldsa.MLDSA65PrivateKey.generate()
    write_key(path / "ed.pem", ed)
    write_key(path / "pq.pem", pq)
    return HybridSigner(identity, ed, pq)


def load_signer(path, identity):
    ed, pq = [
        serialization.load_pem_private_key(read_private(path / name), None) for name in ("ed.pem", "pq.pem")
    ]
    return HybridSigner(identity, ed, pq)


def certificate(identity, key, *, issuer=None, issuer_key=None):
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, identity)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer.subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=7 if issuer else 30))
        .add_extension(x509.BasicConstraints(ca=issuer is None, path_length=None if issuer else 0), True)
    )
    if issuer:
        cert = cert.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]),
            False,
        )
    return cert.sign(issuer_key or key, hashes.SHA256())


class ClusterState:
    def __init__(self, path):
        self.path = Path(path)
        require(
            not self.path.is_symlink() and self.path.is_dir() and not self.path.stat().st_mode & 0o077,
            "owner_only_state_required",
        )
        self.network = read_private(self.path / "network").decode("ascii")
        require((self.path / "runtime.db").is_file(), "missing_existing_runtime_database")
        self.registry = OrganizationIdentityRegistry(self.path / "runtime.db", self.network, ORGS)
        self.ca_path = self.path / "ca.pem"
    def workload_token(self, org, classification, *, critical=False):
        require(org in ORGS and classification in CLASSES, "invalid_workload_grant")
        tokens = json.loads(read_private(self.path / f"{org}-clients.json"))
        return tokens["critical" if critical else "client"][classification]

    @classmethod
    def provision(cls, path):
        path = Path(path)
        path.mkdir(mode=0o700)
        network = "onegov-" + str(uuid.uuid4())
        write_private(path / "network", network.encode("ascii"))
        OrganizationIdentityRegistry(path / "runtime.db", network, ORGS)
        for org in ORGS:
            credentials = path / org
            credentials.mkdir(mode=0o700)
            tokens = {
                role: {classification: secrets.token_urlsafe(32) for classification in CLASSES}
                for role in ("client", "critical")
            }
            write_private(path / f"{org}-clients.json", json.dumps(tokens).encode("ascii"))
            grants = {
                role: {classification: digest(token) for classification, token in scoped.items()}
                for role, scoped in tokens.items()
            }
            write_private(credentials / "workload-grants.json", json.dumps(grants).encode("ascii"))
        ca_key = ec.generate_private_key(ec.SECP256R1())
        write_key(path / "ca-key.pem", ca_key)
        write_private(
            path / "ca.pem",
            certificate("OneGov local demo CA", ca_key).public_bytes(
                serialization.Encoding.PEM,
            ),
        )
        state = cls(path)
        for org in sorted(ORGS):
            state.install(org)
        for name in AUDITORS:
            folder = path / name
            folder.mkdir(mode=0o700)
            write_signer(folder, name)
        state.audit()
        return state

    def install(self, org, previous=None):
        """Generate a proof for a new key/cert pair and apply the operator CAS."""
        require(org in ORGS, "unknown_organization")
        with TemporaryDirectory(dir=self.path / org) as temporary:
            temporary = Path(temporary)
            keys = temporary / "identity"
            keys.mkdir(mode=0o700)
            signer = write_signer(keys, org)
            cert_key = ec.generate_private_key(ec.SECP256R1())
            ca = x509.load_pem_x509_certificate(read_private(self.ca_path))
            ca_key = serialization.load_pem_private_key(read_private(self.path / "ca-key.pem"), None)
            cert = certificate(org, cert_key, issuer=ca, issuer_key=ca_key)
            fingerprint = cert.fingerprint(hashes.SHA256()).hex()
            write_key(keys / "tls-key.pem", cert_key)
            write_private(keys / "tls-cert.pem", cert.public_bytes(serialization.Encoding.PEM))
            now = int(time.time())
            public = signer.public_key
            proof = signer.sign(
                kind="organisation_identity",
                audience=self.network,
                message_id=nonce(),
                sequence=0,
                payload={"tls_fingerprint": fingerprint, "previous_key": previous},
                issued_at=now,
                expires_at=now + 60,
            )
            # Publish the complete immutable credential directory before making it active in SQL.
            sync_directory(keys)
            keys.rename(self.path / org / public.key_id)
            sync_directory(self.path / org)
            self.registry.install_identity(public, fingerprint, proof, previous=previous)
        return public.key_id

    def identity(self, org, credentials=None):
        key_id = self.registry.current(org)
        keys = (credentials if credentials is not None else self.path / org) / key_id
        signer = load_signer(keys, org)
        cert_path, key_path = keys / "tls-cert.pem", keys / "tls-key.pem"
        cert = x509.load_pem_x509_certificate(read_private(cert_path))
        read_private(key_path)
        fingerprint = cert.fingerprint(hashes.SHA256()).hex()
        self.registry.current(org, fingerprint, signer.public_key.key_id)
        return signer, fingerprint, cert_path, key_path

    def audit(self):
        return RuntimeAudit(
            self.path, self.registry, [load_signer(self.path / name, name) for name in AUDITORS]
        )


@contextmanager
def cluster(
    world, state, *, execution_mode="mock", provider_config=None, use_default_ports=False,
    organization=None, credentials_dir=None, peer_endpoints=None, peer_port=0,
    gateway_factory=SecureGateway,
):
    """Serve the existing local ingress and separate mTLS-only federation listeners."""
    require(state.registry.orgs == set(world.network.organisations), "world_membership_mismatch")
    if organization is not None:
        require(organization in state.registry.orgs and credentials_dir is not None, "invalid_worker_scope")
        require(
            type(peer_endpoints) is dict and set(peer_endpoints) == state.registry.orgs - {organization}
            and all(is_peer_url(url) for url in peer_endpoints.values())
            and type(peer_port) is int and 0 < peer_port <= 65535,
            "invalid_worker_peer_configuration",
        )
    else:
        require(credentials_dir is None and peer_endpoints is None and peer_port == 0, "invalid_worker_scope")
    selected = (organization,) if organization else world.network.organisations
    gateways = [Gateway(world, org) for org in selected]
    contexts = {}
    identities = {}
    for gw in gateways:
        directory = Path(credentials_dir) if organization else state.path / gw.org
        require(
            directory.is_dir() and not directory.is_symlink() and not directory.stat().st_mode & 0o077,
            "private_worker_credentials",
        )
        signer, fingerprint, cert, key = state.identity(gw.org, directory)
        grants = json.loads(read_private(directory / "workload-grants.json"))
        identities[gw.org] = (signer, fingerprint, context(cert, key, state.ca_path, server=False), grants)
        contexts[gw.org] = context(cert, key, state.ca_path, server=True)

    def factory(gw, *args, **kwargs):
        signer, fingerprint, client_ctx, grants = identities[gw.org]
        return gateway_factory(
            gw,
            *args,
            registry=state.registry,
            signer=signer,
            fingerprint=fingerprint,
            tls_context=client_ctx,
            workload_grants=grants,
            **kwargs,
        )

    with ExitStack() as stack:
        lock = stack.enter_context(
            os.fdopen(
                os.open(state.path / "cluster.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600),
                "rb",
            )
        )
        try:
            fcntl.flock(lock, (fcntl.LOCK_SH if organization else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            require(False, "runtime_state_in_use")
        if organization:
            worker_lock = stack.enter_context(os.fdopen(
                os.open(state.path / f"{organization}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600),
                "rb",
            ))
            try:
                fcntl.flock(worker_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                require(False, "runtime_state_in_use")
        require(
            not any(state.registry.unresolved_executions(gw.org) for gw in gateways),
            "unresolved_execution_requires_operator_reconciliation",
        )
        enable_runtime(
            gateways,
            creds=({}, {}, {}),
            execution_mode=execution_mode,
            provider_config=provider_config,
            adapter_factory=factory,
        )
        for gw in gateways:
            stack.callback(gw.runtime.close)
        locals_, peers = {}, {}
        servers = []
        for gw in gateways:
            port = world.network.organisations[gw.org].gateway_port if use_default_ports else 0
            ingress = make_server(gw, port=port)
            ingress.daemon_threads = False
            stack.callback(ingress.server_close)
            peer = PeerServer(gw.runtime, contexts[gw.org], port=peer_port)
            peer.daemon_threads = False
            stack.callback(peer.server_close)
            locals_[gw.org] = f"http://127.0.0.1:{ingress.server_port}"
            peers[gw.org] = f"https://127.0.0.1:{peer.server_port}"
            servers.extend((ingress, peer))
        for gw in gateways:
            gw.peers = (
                peer_endpoints if organization else {org: url for org, url in peers.items() if org != gw.org}
            )
        for server in servers:
            thread = threading.Thread(target=partial(server.serve_forever, poll_interval=0.1), daemon=True)
            thread.start()
            stack.callback(server.shutdown)
        yield locals_, {gw.org: gw.runtime for gw in gateways}


def negotiate(profile):
    """An explicit operator choice. Transport must negotiate this exact ALPN."""
    require(profile == HYBRID_V1, "unsupported_security_profile")
