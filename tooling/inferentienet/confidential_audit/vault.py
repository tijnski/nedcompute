"""Encrypted, removable off-chain evidence blobs with scheduler-independent expiry.

Local reference adapter for private audit evidence (records, optional content, prover witness
material). It is used by the gateway owner only and is NOT an authorization layer: the caller
performs role checks. The vault itself fails closed on expiry and erasure.

Retention (a product requirement, not a legal claim)
    deadline = min(first_persisted_at + retention_s,
                   source_deadline,
                   floor((first_persisted_at + max_retention_s) / bucket_s) * bucket_s)
    The clock starts at the FIRST persistence, in trusted server UTC seconds. A caller may pass an
    earlier ``first_persisted_at`` (derived items, re-encryption) but never a later one. Idempotent
    retries, completion, re-encryption and backup restoration never move a deadline forward. The
    floor term makes a default deadline up to ``bucket_s - 1`` seconds SHORTER than 30 x 24 h, never
    longer. A zero or already-passed deadline stores nothing (``state="not_retained"``).

Enforcement independent of a cleanup scheduler
    Every ``get`` and every internal key release compares the deadline with the effective time
    ``max(clock(), persisted high-water mark)``. A clock that moves backwards is ignored (the
    high-water mark is used) and reported by ``health()``. ``sweep()`` only does the physical
    deletion and reports honestly when it is late (``missed_bound``) or failing (``purge_failed``).

Encryption
    A fresh random 256-bit data key per object, never derived from a master key plus an identifier.
    Content is sealed in chunks with ChaCha20-Poly1305 in a STREAM-style construction: the 12-byte
    nonce is 7 zero bytes || 4-byte big-endian chunk counter || 1-byte final flag. Documented
    deviation from an XChaCha20-Poly1305 default (not available in the pinned ``cryptography``):
    random 192-bit nonces exist to make nonce reuse under a long-lived key negligible; here each
    key encrypts exactly ONE object and its nonces are a counter, so a (key, nonce) pair cannot
    repeat and the 96-bit nonce is safe. The associated data of every chunk binds FORMAT, item id,
    kind, group, the canonical caller aad, the chunk size, first_persisted_at, the deadline, the
    chunk index and the final flag, so chunks cannot be reordered, truncated or moved between
    objects and a metadata row cannot be edited to extend retention. The data key is wrapped with
    AES-256-GCM-SIV (random 12-byte nonce, AAD = item id + epoch) under an epoch key.

Epoch key-encryption keys (what makes old backups useless)
    ``kek_epoch = ceil(deadline / bucket_s)``; one random key per epoch lives in ``keystore/``,
    which is never part of a backup. ``sweep()`` destroys an epoch key once the epoch has ended
    (effective now >= kek_epoch * bucket_s). Because of the floor term an epoch always ends no later
    than ``first_persisted_at + max_retention_s``. Destroyed epochs are remembered as plain integers
    (compacted to "all epochs <= N") and are never recreated or released again.

Lifecycle (``info().state``)
    staged -> retained -> (erasure_requested | expired) -> access_revoked -> purge_pending -> purged
    ``access_revoked`` means the wrapped data key row is gone; ``purge_pending`` means physical
    deletion is outstanding or failed (``failures`` and ``last_error`` say so) and is retried by the
    next ``sweep()``. After a complete purge the metadata row is removed. An item erased before its
    deadline leaves a tombstone ``(item_id, kek_epoch)`` so a restore cannot revive it; the
    tombstone is dropped once its epoch key is destroyed. Tombstones hold nothing else.

Adapter contract for a regional object store
    Ciphertext objects are opaque and addressed by a random id. An adapter must provide: durable
    put with an atomic publish step, read, delete with an observable result, listing for orphan
    detection, and no provider-side versioning, replication or soft delete outside the managed
    scope. Metadata, wrapped keys and the keystore stay with the gateway owner (the keystore in a
    KMS/HSM with real key destruction and its own durability, since it is not in backups).

Residual limits (stated, not hidden)
    * Key and ciphertext removal is best effort: one overwrite, fsync, unlink. No claim is made
      about SSD wear levelling, copy-on-write or journaling file systems, snapshots, swap, or
      SQLite pages already copied elsewhere (``secure_delete`` and WAL truncation are best effort).
    * Python cannot zeroize process memory; keys and plaintext live until garbage collected.
    * A backup can be revived until the END of its epoch at the latest, and only where the live
      keystore still holds that epoch key; expiry and tombstones are applied before serving.
    * No claim about unmanaged copies (callers' own copies, plaintext already returned by ``get``,
      backups of the keystore made outside this module). A purge receipt describes actions
      observed within the managed scope only.
    * Losing the keystore loses the content; that is the intended trade-off.
    * A retry with the same idempotency key after the original item was purged is a new item.
    * Tombstones and the clock high-water mark live in ``meta.db``. If the live index is lost and
      rebuilt from a backup taken BEFORE an erasure, that erasure is unknown to the rebuilt index
      until a newer backup (which carries the tombstones) is restored; revival stays bounded by
      the epoch end. Restore the newest backup first and re-apply later erasure requests.
    * One owning process is assumed; in-process calls are serialized by a lock.
    * ``fault`` is a test hook ``(step, item_id)`` called before each deletion step: ``key``,
      ``object``, ``staging``, ``index``, and with an empty id ``keystore`` and ``orphan``.
    * ``orphaned_staging_removed`` counts abandoned uploads and unindexed files in ``staging/``
      and ``objects/``; file age for unindexed files is taken from the file mtime.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCMSIV, ChaCha20Poly1305

MAX_RETENTION_S = 30 * 24 * 3600
FORMAT = "onegov-audit-vault/v1"
SCOPE = "local_vault:objects,staging,wrapped_keys,index,keystore"
CLAIM = "actions_observed_within_managed_scope_only"
STATES = ("staged", "retained", "erasure_requested", "expired", "access_revoked", "purge_pending")
REPORT_COUNTS = (
    "observed_at",
    "expired",
    "purged",
    "purge_pending",
    "purge_failed",
    "missed_bound",
    "orphaned_staging_removed",
    "kek_epochs_destroyed",
)
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
KIND = re.compile(r"[a-z0-9_]{1,32}\Z")
PURPOSE = re.compile(r"[a-z0-9_]{1,48}\Z")
_KEK_NAME = re.compile(r"[0-9]{1,18}\.kek\Z")
TAG = 16
MAX_AAD_BYTES = 4096
MAX_INTEGER = 2**63 - 1
_AD_PREFIX = FORMAT.encode("ascii") + b"\x00"
_COLUMNS = "item_id, kind, grp, state, first_persisted_at, deadline, size, failures, last_error"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS items (
    item_id TEXT PRIMARY KEY, kind TEXT NOT NULL, grp TEXT NOT NULL, state TEXT NOT NULL,
    first_persisted_at INTEGER NOT NULL, deadline INTEGER NOT NULL, size INTEGER NOT NULL,
    kek_epoch INTEGER NOT NULL, chunk_bytes INTEGER NOT NULL, aad TEXT NOT NULL,
    staged_at INTEGER NOT NULL, cause TEXT, failures INTEGER NOT NULL DEFAULT 0, last_error TEXT);
CREATE INDEX IF NOT EXISTS items_grp ON items(grp);
CREATE INDEX IF NOT EXISTS items_deadline ON items(deadline);
CREATE TABLE IF NOT EXISTS keys (
    item_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL, nonce BLOB NOT NULL, wrapped BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS idem (tag TEXT PRIMARY KEY, item_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tombstones (item_id TEXT PRIMARY KEY, kek_epoch INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS destroyed_epochs (epoch INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS access_log (
    at INTEGER NOT NULL, purpose TEXT NOT NULL, kind TEXT NOT NULL, outcome TEXT NOT NULL);
"""


class VaultError(ValueError):
    """A stable snake_case code and nothing else: no payloads, keys, paths or identifiers."""


class Unavailable(VaultError):
    """The item cannot be served: expired, erased, purged, not ready or unknown."""


@dataclass(frozen=True)
class Item:
    item_id: str = field(repr=False)
    kind: str
    group: str = field(repr=False)
    state: str
    first_persisted_at: int
    deadline: int
    size: int
    failures: int = 0
    last_error: str | None = None


def _match(pattern: re.Pattern[str], value: Any, code: str) -> str:
    if type(value) is not str or not pattern.fullmatch(value):
        raise VaultError(code)
    return value


def _integer(value: Any, code: str, low: int = 0, high: int = MAX_INTEGER) -> int:
    if type(value) is not int or not low <= value <= high:
        raise VaultError(code)
    return value


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _aad_text(aad: Any) -> str:
    if aad is None:
        aad = {}
    if type(aad) is not dict or len(aad) > 32:
        raise VaultError("invalid_aad")
    for key, value in aad.items():
        if type(key) is not str or not 0 < len(key) <= 64 or type(value) not in (str, int):
            raise VaultError("invalid_aad")
        if type(value) is int and not -MAX_INTEGER <= value <= MAX_INTEGER:
            raise VaultError("invalid_aad")
    try:
        text = _canonical(aad).decode("ascii")
    except (ValueError, RecursionError):
        raise VaultError("invalid_aad") from None
    if len(text) > MAX_AAD_BYTES:
        raise VaultError("invalid_aad")
    return text


def _digest(item_id: str, kind: str, group: str, aad: str, first: int, deadline: int, chunk: int) -> bytes:
    header = {
        "aad": aad,
        "chunk_bytes": chunk,
        "deadline": deadline,
        "first_persisted_at": first,
        "format": FORMAT,
        "group": group,
        "item_id": item_id,
        "kind": kind,
    }
    return hashlib.sha256(_canonical(header)).digest()


def _nonce(index: int, final: bool) -> bytes:
    return b"\x00" * 7 + struct.pack(">IB", index, final)


def _chunk_ad(digest: bytes, index: int, final: bool) -> bytes:
    return _AD_PREFIX + digest + struct.pack(">IB", index, final)


def _wrap_ad(item_id: str, epoch: int) -> bytes:
    return _AD_PREFIX + item_id.encode("ascii") + struct.pack(">Q", epoch)


def _read(stream: Any, wanted: int) -> bytes:
    parts, got = [], 0
    while got < wanted:
        part = stream.read(wanted - got)
        if not isinstance(part, (bytes, bytearray)) or len(part) > wanted - got:
            raise VaultError("invalid_data")
        if not part:
            break
        parts.append(bytes(part))
        got += len(part)
    return b"".join(parts)


def _blocks(stream: Any, size: int, limit: int | None = None) -> Iterator[tuple[bytes, bool]]:
    """Yield (block, is_final) holding one block plus a single look-ahead byte."""
    carry, done = b"", 0
    while True:
        block = carry + _read(stream, size - len(carry))
        carry = _read(stream, 1) if len(block) == size else b""
        if limit is not None and done + len(block) + len(carry) > limit:
            raise VaultError("object_too_large")
        yield block, not carry
        if not carry:
            return
        done += len(block)


def _slices(data: bytes, size: int) -> Iterator[tuple[bytes, bool]]:
    last = max(len(data) - 1, 0) // size
    for index in range(last + 1):
        yield data[index * size : (index + 1) * size], index == last


def _seal(target: Any, chunks: Iterator[tuple[bytes, bool]], key: bytes, digest: bytes) -> int:
    cipher, size = ChaCha20Poly1305(key), 0
    for index, (chunk, final) in enumerate(chunks):
        target.write(cipher.encrypt(_nonce(index, final), chunk, _chunk_ad(digest, index, final)))
        size += len(chunk)
    return size


def _unseal(source: Any, key: bytes, digest: bytes, chunk_bytes: int) -> Iterator[bytes]:
    cipher = ChaCha20Poly1305(key)
    for index, (block, final) in enumerate(_blocks(source, chunk_bytes + TAG)):
        try:
            yield cipher.decrypt(_nonce(index, final), block, _chunk_ad(digest, index, final))
        except (InvalidTag, ValueError, struct.error):
            raise VaultError("integrity_failure") from None


def _private_dir(path: Path, prefix: str, *, create: bool = True) -> None:
    try:
        if path.is_symlink():
            raise VaultError(f"{prefix}_symlink")
        if create and not path.exists():
            path.mkdir(mode=0o700, parents=prefix == "root")
        status = path.lstat()
    except OSError:
        raise VaultError(f"{prefix}_unavailable") from None
    if not stat.S_ISDIR(status.st_mode):
        raise VaultError(f"{prefix}_not_directory")
    if status.st_uid != os.geteuid() or status.st_mode & 0o077:
        raise VaultError(f"{prefix}_not_private")


def _private_file(path: Path, *, size: int | None = None) -> int:
    """Open an owner-only regular file for reading without following symlinks."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    status = os.fstat(fd)
    if (
        not stat.S_ISREG(status.st_mode)
        or status.st_mode & 0o077
        or status.st_uid != os.geteuid()
        or (size is not None and status.st_size != size)
    ):
        os.close(fd)
        raise VaultError("owner_only_file_required")
    return fd


def _create_private(path: Path) -> int:
    return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)


def _copy(source: Path, target: Path, limit: int | None = None) -> int:
    size = 0
    with os.fdopen(_private_file(source), "rb") as reader, os.fdopen(_create_private(target), "wb") as writer:
        while block := reader.read(1 << 16):
            size += len(block)
            if limit is not None and size > limit:
                raise VaultError("object_too_large")
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    return size


def _sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _unlink(path: Path) -> bool:
    try:
        os.unlink(path)
    except FileNotFoundError:
        return False
    return True


def _shred(path: Path) -> None:
    """Best effort only: one overwrite, fsync, unlink. No claim about the storage medium."""
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW)
    try:
        status = os.fstat(fd)
        if status.st_nlink == 1:  # never overwrite content that another name still refers to
            os.write(fd, secrets.token_bytes(max(status.st_size, 32)))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.unlink(path)


def _api(method: Callable[..., Any]) -> Callable[..., Any]:
    """Serialize calls and guarantee that no path or database detail leaves in an exception."""

    @functools.wraps(method)
    def guarded(self: EvidenceVault, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self._db is None:
                raise VaultError("closed")
            try:
                return method(self, *args, **kwargs)
            except OSError:
                raise VaultError("storage_failure") from None
            except sqlite3.Error:
                raise VaultError("metadata_failure") from None

    return guarded


class EvidenceVault:
    """Owner-only local evidence store. See the module docstring for the guarantees and limits."""

    def __init__(
        self,
        root,
        *,
        clock=None,
        max_retention_s=MAX_RETENTION_S,
        bucket_s=3600,
        max_object_bytes=1 << 20,
        chunk_bytes=64 * 1024,
        staging_grace_s=900,
    ):
        self.max_retention_s = _integer(max_retention_s, "invalid_config", 0, MAX_RETENTION_S)
        self.bucket_s = _integer(bucket_s, "invalid_config", 1)
        self.chunk_bytes = _integer(chunk_bytes, "invalid_config", 1, 1 << 24)
        most = self.chunk_bytes * (2**32 - 1)  # the 4-byte chunk counter must never wrap
        self.max_object_bytes = _integer(max_object_bytes, "invalid_config", 0, most)
        self.staging_grace_s = _integer(staging_grace_s, "invalid_config")
        self.fault: Callable[[str, str], None] | None = None  # test hook: (step, item_id), may raise OSError
        self._clock = clock if clock is not None else (lambda: int(time.time()))
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._behind, self._lag = False, 0
        self.root = Path(root)
        _private_dir(self.root, "root")
        self._objects, self._staging, self._keystore = (
            self.root / name for name in ("objects", "staging", "keystore")
        )
        for folder in (self._objects, self._staging, self._keystore):
            _private_dir(folder, "layout")
        path = self.root / "meta.db"
        try:
            try:
                os.close(_create_private(path))
            except FileExistsError:
                os.close(_private_file(path))
            db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=5)
        except (OSError, sqlite3.Error):
            raise VaultError("metadata_unavailable") from None
        try:
            db.row_factory = sqlite3.Row
            for pragma in ("journal_mode=WAL", "synchronous=FULL", "secure_delete=ON"):
                db.execute(f"PRAGMA {pragma}")
            db.executescript(_SCHEMA)
            self._db = db
            config = {"format": FORMAT, "bucket_s": self.bucket_s, "max_retention_s": self.max_retention_s}
            with self._tx():
                stored = {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM meta")}
                if not stored:
                    fresh = {"high_water": 0, "clock_rollbacks": 0, "destroyed_through": 0}
                    fresh["idem_salt"] = secrets.token_hex(32)
                    db.executemany("INSERT INTO meta VALUES (?,?)", list({**config, **fresh}.items()))
                    stored = {**config, **fresh}
                if any(stored.get(name) != value for name, value in config.items()):
                    raise VaultError("config_mismatch")
            self._salt = bytes.fromhex(stored["idem_salt"])
        except (sqlite3.Error, KeyError, TypeError, ValueError) as error:
            self._db = None
            db.close()
            if isinstance(error, VaultError):
                raise
            raise VaultError("metadata_unavailable") from None

    def __repr__(self) -> str:
        return f"EvidenceVault(format={FORMAT!r}, open={self._db is not None})"

    # -- internals ---------------------------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        db = self._db
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")

    @staticmethod
    def _get(db: sqlite3.Connection, name: str) -> int:
        return db.execute("SELECT value FROM meta WHERE key=?", (name,)).fetchone()[0]

    @staticmethod
    def _set(db: sqlite3.Connection, name: str, value: int) -> None:
        db.execute("UPDATE meta SET value=? WHERE key=?", (value, name))

    def _tick(self, db: sqlite3.Connection) -> int:
        """Effective time: never earlier than anything this vault has already observed."""
        raw = self._clock()
        if type(raw) is not int or not 0 <= raw <= MAX_INTEGER:
            raise VaultError("invalid_clock")
        high = self._get(db, "high_water")
        if raw > high:
            self._set(db, "high_water", raw)
        elif raw < high and not self._behind:
            self._set(db, "clock_rollbacks", self._get(db, "clock_rollbacks") + 1)
        self._behind, self._lag = raw < high, max(high - raw, 0)
        return max(raw, high)

    @staticmethod
    def _expire_due(db: sqlite3.Connection, now: int) -> None:
        db.execute(
            "UPDATE items SET state='expired', cause='expired' WHERE state='retained' AND deadline<=?", (now,)
        )

    @staticmethod
    def _log(db: sqlite3.Connection, now: int, purpose: str, kind: str, outcome: str) -> None:
        db.execute("INSERT INTO access_log VALUES (?,?,?,?)", (now, purpose, kind, outcome))

    @staticmethod
    def _item(row: sqlite3.Row) -> Item:
        return Item(*(row[name.strip()] for name in _COLUMNS.split(",")))

    def _tag(self, idempotency_key: str) -> str:
        return hmac.new(self._salt, idempotency_key.encode("ascii"), hashlib.sha256).hexdigest()

    def _fault(self, step: str, item_id: str) -> None:
        if self.fault is not None:
            self.fault(step, item_id)

    def _destroyed(self, db: sqlite3.Connection, epoch: int) -> bool:
        if epoch <= self._get(db, "destroyed_through"):
            return True
        return db.execute("SELECT 1 FROM destroyed_epochs WHERE epoch=?", (epoch,)).fetchone() is not None

    def _kek(self, db: sqlite3.Connection, epoch: int, now: int, *, create: bool = False) -> bytes:
        """Release an epoch key. Refused once the epoch ended or was destroyed; never recreated."""
        if epoch * self.bucket_s <= now or self._destroyed(db, epoch):
            raise Unavailable("expired")
        path = self._keystore / f"{epoch}.kek"
        try:
            fd = _private_file(path, size=32)
        except FileNotFoundError:
            lost = db.execute("SELECT 1 FROM keys WHERE epoch=? LIMIT 1", (epoch,)).fetchone()
            if not create or lost is not None:  # a missing key that items depend on is never replaced
                raise VaultError("key_unavailable") from None
            temporary = self._keystore / f"{epoch}.{secrets.token_hex(8)}.tmp"
            fd = _create_private(temporary)
            try:
                os.write(fd, secrets.token_bytes(32))
                os.fsync(fd)
            finally:
                os.close(fd)
            try:
                os.link(temporary, path)  # atomic and never replaces an existing key
            except FileExistsError:
                _shred(temporary)  # another writer won: discard the unused key material
            else:
                os.unlink(temporary)
            _sync_dir(self._keystore)
            fd = _private_file(path, size=32)
        with os.fdopen(fd, "rb") as source:
            return source.read(32)

    def _release(self, db: sqlite3.Connection, row: sqlite3.Row, now: int) -> bytes:
        """The only place a data key is unwrapped. Expiry and erasure are checked here, always."""
        if row["state"] != "retained" or now >= row["deadline"]:
            if row["state"] == "staged":
                raise Unavailable("not_ready")
            raise Unavailable({"erased": "erased", "abandoned": "unknown_item"}.get(row["cause"], "expired"))
        wrapped = db.execute(
            "SELECT epoch, nonce, wrapped FROM keys WHERE item_id=?", (row["item_id"],)
        ).fetchone()
        if wrapped is None:
            raise VaultError("key_unavailable")
        if wrapped["epoch"] != row["kek_epoch"] or wrapped["epoch"] != -(-row["deadline"] // self.bucket_s):
            raise VaultError("integrity_failure")
        kek = self._kek(db, wrapped["epoch"], now)
        try:
            return AESGCMSIV(kek).decrypt(
                wrapped["nonce"], wrapped["wrapped"], _wrap_ad(row["item_id"], wrapped["epoch"])
            )
        except (InvalidTag, ValueError, TypeError):
            raise VaultError("integrity_failure") from None

    @staticmethod
    def _row_digest(row: sqlite3.Row) -> bytes:
        return _digest(
            row["item_id"],
            row["kind"],
            row["grp"],
            row["aad"],
            row["first_persisted_at"],
            row["deadline"],
            row["chunk_bytes"],
        )

    def _plaintext(self, path: Path, key: bytes, row: sqlite3.Row, *, keep: bool = True) -> bytes:
        """Authenticate and decrypt a whole object; with ``keep=False`` only verify it."""
        try:
            fd = _private_file(path)
        except OSError:
            raise VaultError("object_unavailable") from None
        parts, size = [], 0
        with os.fdopen(fd, "rb") as source:
            for chunk in _unseal(source, key, self._row_digest(row), row["chunk_bytes"]):
                size += len(chunk)
                if size > row["size"]:
                    break
                if keep:
                    parts.append(chunk)
        if size != row["size"]:
            raise VaultError("integrity_failure")
        return b"".join(parts)

    # -- intake ------------------------------------------------------------------------------

    @_api
    def put(
        self,
        kind,
        data,
        *,
        group,
        aad=None,
        retention_s=None,
        source_deadline=None,
        first_persisted_at=None,
        idempotency_key=None,
    ) -> Item:
        """Encrypt and retain ``data`` until its deadline; see the module docstring for the formula.

        With zero retention or a passed deadline nothing about the item is written anywhere.
        """
        _match(KIND, kind, "invalid_kind")
        _match(HEX32, group, "invalid_group")
        aad_text = _aad_text(aad)
        retention = self.max_retention_s
        if retention_s is not None:
            retention = _integer(retention_s, "invalid_retention", 0, self.max_retention_s)
        if source_deadline is not None:
            _integer(source_deadline, "invalid_source_deadline")
        if first_persisted_at is not None:
            _integer(first_persisted_at, "invalid_first_persistence")
        tag = None
        if idempotency_key is not None:
            tag = self._tag(_match(HEX32, idempotency_key, "invalid_idempotency_key"))
        if isinstance(data, (bytes, bytearray, memoryview)):
            data = bytes(data)
            if len(data) > self.max_object_bytes:
                raise VaultError("object_too_large")
            chunks = _slices(data, self.chunk_bytes)
        elif callable(getattr(data, "read", None)):
            chunks = _blocks(data, self.chunk_bytes, self.max_object_bytes)
        else:
            raise VaultError("invalid_data")
        prior = None
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            first = now if first_persisted_at is None else first_persisted_at
            if first > now:
                raise VaultError("invalid_first_persistence")
            if tag is not None:
                prior = db.execute(
                    "SELECT items.* FROM idem JOIN items USING (item_id) WHERE tag=?", (tag,)
                ).fetchone()
            if prior is not None and (prior["kind"] != kind or prior["grp"] != group):
                raise VaultError("idempotency_conflict")
            completed = prior is not None and (
                prior["state"] == "retained" or prior["cause"] in ("expired", "erased")
            )
            if completed:
                return self._item(prior)  # the original, untouched: no rewrite, no extension
        if prior is not None:  # an interrupted or failed earlier attempt: its clock keeps running
            first = min(first, prior["first_persisted_at"])
        deadline = min(first + retention, (first + self.max_retention_s) // self.bucket_s * self.bucket_s)
        if source_deadline is not None:
            deadline = min(deadline, source_deadline)
        if prior is not None:
            deadline = min(deadline, prior["deadline"])
            if not self._purge(prior["item_id"]):
                raise VaultError("staging_conflict")
        item_id = secrets.token_hex(16)
        if deadline <= now:
            return Item(item_id, kind, group, "not_retained", first, deadline, 0)
        key, epoch = secrets.token_bytes(32), -(-deadline // self.bucket_s)
        digest = _digest(item_id, kind, group, aad_text, first, deadline, self.chunk_bytes)
        with self._tx() as db:
            nonce = secrets.token_bytes(12)
            wrapped = AESGCMSIV(self._kek(db, epoch, now, create=True)).encrypt(
                nonce, key, _wrap_ad(item_id, epoch)
            )
            db.execute(
                "INSERT INTO items (item_id, kind, grp, state, first_persisted_at, deadline, size,"
                " kek_epoch, chunk_bytes, aad, staged_at) VALUES (?,?,?,'staged',?,?,0,?,?,?,?)",
                (item_id, kind, group, first, deadline, epoch, self.chunk_bytes, aad_text, now),
            )
            db.execute("INSERT INTO keys VALUES (?,?,?,?)", (item_id, epoch, nonce, wrapped))
            if tag is not None:
                db.execute("INSERT INTO idem VALUES (?,?)", (tag, item_id))
        # The staged row is durable before any ciphertext exists, so a crash from here on leaves
        # only an unreadable 'staged' item that sweep() removes after the grace period.
        part = self._staging / f"{item_id}.part"
        try:
            with os.fdopen(_create_private(part), "wb") as target:
                size = _seal(target, chunks, key, digest)
                target.flush()
                os.fsync(target.fileno())
            os.rename(part, self._objects / item_id)
            _sync_dir(self._objects)
            _sync_dir(self._staging)
            with self._tx() as db:
                db.execute(
                    "UPDATE items SET state='retained', size=? WHERE item_id=? AND state='staged'",
                    (size, item_id),
                )
        except BaseException:
            self._purge(item_id)  # a failed cleanup stays visible as purge_pending for sweep()
            raise
        return Item(item_id, kind, group, "retained", first, deadline, size)

    # -- access ------------------------------------------------------------------------------

    @_api
    def get(self, item_id, *, purpose) -> bytes:
        """Return the plaintext, or fail closed. Expiry is checked here even if sweep() never ran."""
        _match(PURPOSE, purpose, "invalid_purpose")
        _match(HEX32, item_id, "invalid_item_id")
        key = error = None
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            row = db.execute("SELECT * FROM items WHERE item_id=?", (item_id,)).fetchone()
            try:
                if row is None:
                    erased = db.execute("SELECT 1 FROM tombstones WHERE item_id=?", (item_id,)).fetchone()
                    raise Unavailable("erased" if erased else "unknown_item")
                key = self._release(db, row, now)
            except VaultError as denied:
                error = denied
            kind = row["kind"] if row is not None else ""
            self._log(db, now, purpose, kind, "released" if error is None else str(error))
        if error is not None:
            raise error
        try:
            return self._plaintext(self._objects / item_id, key, row)
        except VaultError as failure:
            with self._tx() as db:
                self._log(db, self._tick(db), purpose, kind, str(failure))
            raise

    @_api
    def info(self, item_id) -> Item:
        """Metadata only, never plaintext. Unknown after the metadata row was purged."""
        _match(HEX32, item_id, "invalid_item_id")
        with self._tx() as db:
            self._expire_due(db, self._tick(db))
            row = db.execute(f"SELECT {_COLUMNS} FROM items WHERE item_id=?", (item_id,)).fetchone()
        if row is None:
            raise Unavailable("unknown_item")
        return self._item(row)

    @_api
    def items(self, group) -> list[Item]:
        _match(HEX32, group, "invalid_group")
        with self._tx() as db:
            self._expire_due(db, self._tick(db))
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM items WHERE grp=? ORDER BY first_persisted_at, item_id", (group,)
            ).fetchall()
        return [self._item(row) for row in rows]

    # -- erasure and purge -------------------------------------------------------------------

    @_api
    def request_erasure(self, *, group=None, item_ids=None, reason="erasure_requested") -> int:
        """Revoke access now; physical deletion is finished (and reported) by sweep().

        The transaction that records the request is the one that makes ``get`` fail. The wrapped
        data key row is removed right after it; if that fails the item is visibly purge_pending.
        """
        _match(PURPOSE, reason, "invalid_reason")
        if group is None and item_ids is None:
            raise VaultError("invalid_erasure_scope")
        if group is not None:
            _match(HEX32, group, "invalid_group")
        if item_ids is not None and type(item_ids) not in (list, tuple, set, frozenset):
            raise VaultError("invalid_item_id")
        wanted = [_match(HEX32, item_id, "invalid_item_id") for item_id in item_ids or ()]
        select = "SELECT item_id, kind, deadline, kek_epoch FROM items WHERE state IN ('staged','retained')"
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            rows = db.execute(f"{select} AND grp=?", (group,)).fetchall() if group is not None else []
            for item_id in wanted:
                rows += db.execute(f"{select} AND item_id=?", (item_id,)).fetchall()
            targets = {row["item_id"]: row for row in rows}
            for item_id, row in targets.items():
                db.execute(
                    "UPDATE items SET state='erasure_requested', cause='erased' WHERE item_id=?", (item_id,)
                )
                if now < row["deadline"]:  # bounded journal: nothing but the id and its key epoch
                    db.execute("INSERT OR IGNORE INTO tombstones VALUES (?,?)", (item_id, row["kek_epoch"]))
                self._log(db, now, reason, row["kind"], "erasure_requested")
        for item_id in targets:
            self._purge(item_id, key_only=True)
        return len(targets)

    def _purge(self, item_id: str, *, key_only: bool = False) -> bool:
        """Delete one item step by step; any failed step leaves it purge_pending for a retry."""
        failed = None
        try:
            self._fault("key", item_id)
            with self._tx() as db:
                db.execute("DELETE FROM keys WHERE item_id=?", (item_id,))
                state = "access_revoked" if key_only else "purge_pending"
                db.execute("UPDATE items SET state=? WHERE item_id=?", (state, item_id))
        except (OSError, sqlite3.Error):
            failed = "key"
        if not key_only:
            for step, folder in (("object", self._objects), ("staging", self._staging)):
                try:
                    self._fault(step, item_id)
                    removed = [_unlink(path) for path in sorted(folder.glob(f"{item_id}*"))]
                    if any(removed):
                        _sync_dir(folder)
                except (OSError, sqlite3.Error):
                    failed = failed or step
            if failed is None:
                try:
                    self._fault("index", item_id)
                    with self._tx() as db:
                        db.execute("DELETE FROM idem WHERE item_id=?", (item_id,))
                        db.execute("DELETE FROM items WHERE item_id=?", (item_id,))
                except (OSError, sqlite3.Error):
                    failed = "index"
        if failed is None:
            return True
        with self._tx() as db:
            db.execute(
                "UPDATE items SET state='purge_pending', cause=COALESCE(cause,'abandoned'),"
                " failures=failures+1, last_error=? WHERE item_id=?",
                (f"purge_{failed}_failed", item_id),
            )
        return False

    def _epoch_files(self) -> dict[int, Path]:
        names = (entry.name for entry in os.scandir(self._keystore))
        return {int(name[:-4]): self._keystore / name for name in names if _KEK_NAME.fullmatch(name)}

    def _remove_orphans(self, now: int) -> tuple[int, int]:
        """Unindexed files can only be interrupted work or foreign; they are never readable."""
        removed = failed = 0
        for folder in (self._staging, self._objects, self._keystore):
            for entry in list(os.scandir(folder)):
                try:
                    status = entry.stat(follow_symlinks=False)
                    if folder == self._keystore:
                        known = _KEK_NAME.fullmatch(entry.name) is not None
                    else:
                        known = (
                            HEX32.fullmatch(entry.name[:32]) is not None
                            and self._db.execute(
                                "SELECT 1 FROM items WHERE item_id=?", (entry.name[:32],)
                            ).fetchone()
                            is not None
                        )
                    if known or stat.S_ISDIR(status.st_mode):
                        continue
                    if now - int(status.st_mtime) < self.staging_grace_s:
                        continue
                    self._fault("orphan", "")
                    (_shred if folder == self._keystore else os.unlink)(Path(entry.path))
                    removed += folder != self._keystore
                except (OSError, sqlite3.Error):
                    failed += 1
        return removed, failed

    def _destroy_epochs(self, now: int) -> tuple[int, int]:
        """Destroy every epoch key whose epoch has ended; remember the epoch as a bare integer."""
        destroyed = failed = 0
        for epoch, path in sorted(self._epoch_files().items()):
            if epoch * self.bucket_s > now:
                continue
            try:
                with self._tx() as db:
                    needed = db.execute(
                        "SELECT 1 FROM items WHERE kek_epoch=? AND state IN ('staged','retained')"
                        " AND deadline>?",
                        (epoch, now),
                    ).fetchone()
                    if needed is None:  # recorded first: a destroyed epoch is never recreated
                        db.execute("INSERT OR IGNORE INTO destroyed_epochs VALUES (?)", (epoch,))
                if needed is None:
                    self._fault("keystore", "")
                    for found in sorted(self._keystore.glob(f"{epoch}.*"), key=path.__eq__):
                        _shred(found)  # stray links of this epoch first, the key itself last
                    _sync_dir(self._keystore)
                    destroyed += 1
            except (OSError, sqlite3.Error):
                failed += 1
        return destroyed, failed

    @_api
    def sweep(self, *, limit=None) -> dict:
        """Drive expiry and physical deletion and return the purge report.

        ``purge_failed`` counts items whose purge failed plus keystore or orphan deletions that
        failed in this run; ``missed_bound`` counts items still present after their deadline.
        """
        if limit is not None:
            _integer(limit, "invalid_limit")
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            db.execute(
                "UPDATE items SET state='purge_pending', cause='abandoned'"
                " WHERE state='staged' AND (staged_at+?<=? OR deadline<=?)",
                (self.staging_grace_s, now, now),
            )
            db.execute("DELETE FROM access_log WHERE at<=?", (now - self.max_retention_s,))
            due = db.execute(
                "SELECT item_id, state, cause FROM items WHERE state NOT IN ('staged','retained')"
                " ORDER BY deadline, item_id LIMIT ?",
                (-1 if limit is None else limit,),
            ).fetchall()
        expired = sum(row["state"] == "expired" for row in due)
        purged = orphaned = 0
        for row in due:
            if self._purge(row["item_id"]):
                purged += row["cause"] != "abandoned"
                orphaned += row["cause"] == "abandoned"
        unindexed, orphan_failures = self._remove_orphans(now)
        destroyed, epoch_failures = self._destroy_epochs(now)
        with self._tx() as db:
            remaining = set(self._epoch_files())
            ended = now // self.bucket_s
            through = min([ended, *(epoch - 1 for epoch in remaining)])
            through = max(through, self._get(db, "destroyed_through"))
            self._set(db, "destroyed_through", through)
            db.execute("DELETE FROM destroyed_epochs WHERE epoch<=?", (through,))
            for (epoch,) in db.execute("SELECT DISTINCT kek_epoch FROM tombstones").fetchall():
                if epoch <= ended and epoch not in remaining:  # the destroyed key already prevents revival
                    db.execute("DELETE FROM tombstones WHERE kek_epoch=?", (epoch,))
            pending, failed, missed, _, oldest = self._backlog(db, now)
        try:
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # best effort: drop stale WAL pages
        except sqlite3.Error:
            pass
        return {
            "format": FORMAT,
            "observed_at": now,
            "expired": expired,
            "purged": purged,
            "purge_pending": pending,
            "purge_failed": failed + orphan_failures + epoch_failures,
            "missed_bound": missed,
            "orphaned_staging_removed": orphaned + unindexed,
            "kek_epochs_destroyed": destroyed,
            "oldest_pending_deadline": oldest,
            "scope": SCOPE,
        }

    @staticmethod
    def _backlog(db: sqlite3.Connection, now: int) -> tuple[int, int, int, int, int | None]:
        return tuple(
            db.execute(
                "SELECT COALESCE(SUM(state NOT IN ('staged','retained')), 0), COALESCE(SUM(failures>0), 0),"
                " COALESCE(SUM(deadline<?), 0), COALESCE(SUM(failures>0 AND deadline<?), 0),"
                " MIN(CASE WHEN state NOT IN ('staged','retained') THEN deadline END) FROM items",
                (now, now),
            ).fetchone()
        )

    @_api
    def health(self) -> dict:
        """Counts only, no identifiers. ``intake_ok`` is False when durable intake is not assured."""
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            states = dict.fromkeys(STATES, 0)
            for state, count in db.execute("SELECT state, COUNT(*) FROM items GROUP BY state"):
                states[state] = count
            _, failed, missed, overdue, oldest = self._backlog(db, now)
            rollbacks = self._get(db, "clock_rollbacks")
            tombstones = db.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0]
        folders = (self.root, self._objects, self._staging, self._keystore)
        writable = all(os.access(folder, os.W_OK | os.X_OK) for folder in folders)
        epochs = self._epoch_files()
        return {
            "format": FORMAT,
            "observed_at": now,
            "states": states,
            "purge_failed": failed,
            "missed_bound": missed,
            "oldest_pending_deadline": oldest,
            "clock_rollback_detected": rollbacks > 0,
            "clock_behind_s": self._lag,
            "intake_ok": writable and overdue == 0,
            "max_retention_s": self.max_retention_s,
            "bucket_s": self.bucket_s,
            "tombstones": tombstones,
            "kek_epochs": len(epochs),
            "kek_epochs_overdue": sum(epoch * self.bucket_s <= now for epoch in epochs),
        }

    def signed_purge_receipt(self, report, sign) -> dict:
        """Sign a statement of the purge actions this vault observed within its managed scope.

        A receipt is NOT a universal proof of deletion: it makes no claim about overwriting on
        SSDs or other media, file system snapshots, or any copy outside the managed scope. It
        never reads as complete while anything is pending, failed or past its deadline.
        """
        if type(report) is not dict or report.get("format") != FORMAT or report.get("scope") != SCOPE:
            raise VaultError("invalid_report")
        statement: dict[str, Any] = {"format": FORMAT, "scope": SCOPE, "claim": CLAIM}
        for name in REPORT_COUNTS:
            statement[name] = _integer(report.get(name), "invalid_report")
        oldest = report.get("oldest_pending_deadline")
        statement["oldest_pending_deadline"] = None if oldest is None else _integer(oldest, "invalid_report")
        statement["complete"] = not any(
            statement[name] for name in ("purge_pending", "purge_failed", "missed_bound")
        )
        signature = sign(dict(statement))
        if type(signature) is not str:
            raise VaultError("invalid_signature")
        return {"statement": statement, "signature": signature}

    # -- backup, restore, teardown -----------------------------------------------------------

    @_api
    def export_backup(self, destination) -> dict:
        """Snapshot retained metadata and ciphertext into a NEW owner-only directory.

        ``keystore/`` is deliberately not copied: a backup alone can never be decrypted, and it
        stops being restorable when the live epoch key is destroyed.
        """
        target = Path(destination)
        if target.is_symlink() or target.exists():
            raise VaultError("backup_destination_exists")
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
        target.mkdir(mode=0o700)
        try:
            (target / "objects").mkdir(mode=0o700)
            os.close(_create_private(target / "meta.db"))
            with closing(sqlite3.connect(target / "meta.db", isolation_level=None)) as copy:
                self._db.backup(copy)  # consistent snapshot of the live database
                copy.execute("PRAGMA journal_mode=DELETE")
                copy.execute("PRAGMA secure_delete=ON")
                copy.execute("BEGIN")
                copy.execute("DELETE FROM items WHERE state!='retained' OR deadline<=?", (now,))
                for table in ("keys", "idem"):
                    copy.execute(f"DELETE FROM {table} WHERE item_id NOT IN (SELECT item_id FROM items)")
                for table in ("destroyed_epochs", "access_log"):
                    copy.execute(f"DELETE FROM {table}")
                # Live tombstones travel with the backup so a rebuilt index still honours erasures.
                copy.execute("DELETE FROM tombstones WHERE kek_epoch*?<=?", (self.bucket_s, now))
                copy.execute(
                    "DELETE FROM meta WHERE key NOT IN ('format','bucket_s','max_retention_s','idem_salt')"
                )
                copy.execute("COMMIT")
                copy.execute("VACUUM")
                ids = [row[0] for row in copy.execute("SELECT item_id FROM items")]
            size = sum(_copy(self._objects / item_id, target / "objects" / item_id) for item_id in ids)
            _sync_dir(target / "objects")
            _sync_dir(target)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)  # never leave a partial backup behind
            raise
        return {
            "format": FORMAT,
            "observed_at": now,
            "items": len(ids),
            "objects": len(ids),
            "bytes": size,
            "keystore_included": False,
        }

    @_api
    def restore_backup(self, source) -> dict:
        """Merge a backup; expiry, erasure and key destruction are applied before serving anything.

        Deadlines come from the backup and are re-validated; nothing restarts a clock. Besides the
        skip counters the result carries ``rejected`` for malformed, tampered or extended rows.
        """
        origin = Path(source)
        _private_dir(origin, "backup", create=False)
        _private_dir(origin / "objects", "backup", create=False)
        try:
            os.close(_private_file(origin / "meta.db"))
            uri = f"file:{quote(str((origin / 'meta.db').resolve()))}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as backup:
                backup.row_factory = sqlite3.Row
                meta = {row["key"]: row["value"] for row in backup.execute("SELECT key, value FROM meta")}
                rows = backup.execute(
                    "SELECT items.*, keys.epoch, keys.nonce, keys.wrapped, idem.tag FROM items"
                    " LEFT JOIN keys USING (item_id) LEFT JOIN idem USING (item_id)"
                ).fetchall()
                erased = backup.execute("SELECT item_id, kek_epoch FROM tombstones").fetchall()
        except (OSError, sqlite3.Error):
            raise VaultError("backup_unreadable") from None
        config = {"format": FORMAT, "bucket_s": self.bucket_s, "max_retention_s": self.max_retention_s}
        if any(meta.get(name) != value for name, value in config.items()):
            raise VaultError("backup_incompatible")
        names = ("restored", "skipped_expired", "skipped_erased", "skipped_key_destroyed", "skipped_existing")
        result = dict.fromkeys((*names, "rejected"), 0)
        with self._tx() as db:  # erasures recorded in the backup apply before any row is considered
            now = self._tick(db)
            horizon = now + self.max_retention_s + self.bucket_s
            for item_id, epoch in erased:
                if type(item_id) is str and HEX32.fullmatch(item_id) and type(epoch) is int:
                    if now < epoch * self.bucket_s <= horizon:
                        db.execute("INSERT OR IGNORE INTO tombstones VALUES (?,?)", (item_id, epoch))
        for row in rows:
            result[self._restore_row(origin, row, meta.get("idem_salt") == self._salt.hex())] += 1
        return result

    def _restore_row(self, origin: Path, row: sqlite3.Row, same_vault: bool) -> str:
        try:
            item_id = _match(HEX32, row["item_id"], "rejected")
            _match(KIND, row["kind"], "rejected")
            _match(HEX32, row["grp"], "rejected")
            numbers = ("first_persisted_at", "deadline", "size", "chunk_bytes")
            first, deadline, size, chunk = (_integer(row[name], "rejected") for name in numbers)
            if type(row["aad"]) is not str or len(row["aad"]) > MAX_AAD_BYTES:
                raise VaultError("rejected")
            if type(row["nonce"]) is not bytes or type(row["wrapped"]) is not bytes:
                raise VaultError("rejected")
        except VaultError:
            return "rejected"
        if row["state"] != "retained":
            return {"expired": "skipped_expired", "erased": "skipped_erased"}.get(row["cause"], "rejected")
        epoch = -(-deadline // self.bucket_s)
        bound = (first + self.max_retention_s) // self.bucket_s * self.bucket_s
        with self._tx() as db:
            now = self._tick(db)
            self._expire_due(db, now)
            if not (
                1 <= chunk <= 1 << 24
                and size <= self.max_object_bytes
                and first <= now
                and first < deadline <= bound
                and row["kek_epoch"] == epoch == row["epoch"]
            ):
                return "rejected"  # a row may never claim more retention than the formula allows
            if deadline <= now:
                return "skipped_expired"
            if db.execute("SELECT 1 FROM tombstones WHERE item_id=?", (item_id,)).fetchone():
                return "skipped_erased"
            if db.execute("SELECT 1 FROM items WHERE item_id=?", (item_id,)).fetchone():
                return "skipped_existing"
            try:
                kek = self._kek(db, epoch, now)
            except VaultError:
                return "skipped_key_destroyed"
        part, final = self._staging / f"{item_id}.part", self._objects / item_id
        try:
            key = AESGCMSIV(kek).decrypt(row["nonce"], row["wrapped"], _wrap_ad(item_id, epoch))
            _copy(origin / "objects" / item_id, part, size + TAG * max(1, -(-size // chunk)))
            self._plaintext(part, key, row, keep=False)  # authenticates content AND the row's deadline
            os.rename(part, final)
            _sync_dir(self._objects)
            _sync_dir(self._staging)
            with self._tx() as db:
                now = self._tick(db)
                if now >= deadline:
                    raise Unavailable("expired")
                db.execute(
                    "INSERT INTO items (item_id, kind, grp, state, first_persisted_at, deadline, size,"
                    " kek_epoch, chunk_bytes, aad, staged_at) VALUES (?,?,?,'retained',?,?,?,?,?,?,?)",
                    (item_id, row["kind"], row["grp"], first, deadline, size, epoch, chunk, row["aad"], now),
                )
                wrapped = (item_id, epoch, row["nonce"], row["wrapped"])
                db.execute("INSERT INTO keys VALUES (?,?,?,?)", wrapped)
                if same_vault and type(row["tag"]) is str:
                    db.execute("INSERT OR IGNORE INTO idem VALUES (?,?)", (row["tag"], item_id))
        except BaseException as error:
            _unlink(part)
            _unlink(final)
            if isinstance(error, Unavailable):
                return "skipped_expired"
            if isinstance(error, (VaultError, InvalidTag, ValueError, TypeError, OSError)):
                return "rejected"
            raise
        return "restored"

    def destroy(self) -> None:
        """Remove the whole managed footprint (generation teardown); epoch keys go first."""
        with self._lock:
            self.close()
            try:
                if not self.root.exists():
                    return
                plan = ((self._keystore, _shred), (self._objects, os.unlink), (self._staging, os.unlink))
                for folder, remove in plan:
                    if folder.exists():
                        for path in sorted(folder.iterdir()):
                            remove(path)
                        os.rmdir(folder)
                for name in ("meta.db", "meta.db-wal", "meta.db-shm", "meta.db-journal"):
                    _unlink(self.root / name)
                os.rmdir(self.root)
            except OSError:
                raise VaultError("destroy_incomplete") from None

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                db, self._db = self._db, None
                try:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                db.close()
