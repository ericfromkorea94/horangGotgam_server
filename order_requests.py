"""Per-installation coordination for the Gunicorn workers.

A reservation is committed before calling Sheets. Never keep a SQLite write
lock during network I/O. Store keyed digests, receipt numbers and amounts only.
"""
from contextlib import closing, contextmanager
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

DEV_DB = os.environ.get("HORANG_DEV_SQLITE")
DIRECTORY = Path(DEV_DB).parent if DEV_DB else Path(__file__).parent / ".runtime"
DB = DIRECTORY / "order-requests.sqlite3"
SECRET = os.environ["ADMIN_SECRET"].encode()
RETRY_DELAY = 120


def _digest(value):
    return hmac.digest(SECRET, value.encode(), "sha256").hex()


@contextmanager
def transaction():
    DB.parent.mkdir(exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(DB, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            request_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
            number TEXT UNIQUE NOT NULL, total INTEGER NOT NULL,
            updated INTEGER NOT NULL, done INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS lookups (
            bucket TEXT PRIMARY KEY, started INTEGER, attempts INTEGER)""")
        yield db


def allow_lookup(product, lookup):
    # Scope retries to the identifier, not to an IP shared by Vercel visitors.
    scope = lookup["order_number"] or lookup["name"]
    bucket = _digest(f"lookup:{product}:{scope.casefold()}")
    now = int(time.time())
    with transaction() as db:
        db.execute("DELETE FROM lookups WHERE started <= ?", (now - 60,))
        db.execute("""INSERT INTO lookups VALUES (?, ?, 1)
            ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1""", (bucket, now))
        return db.execute("SELECT attempts FROM lookups WHERE bucket=?", (bucket,)).fetchone()[0] <= 12


def identity(data, namespace, destination=None):
    request_id = data.get("requestId")
    if request_id is not None and (
        not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id)
    ):
        raise ValueError("Invalid request ID")
    body = {k: v for k, v in data.items() if k not in ("requestId", "orderDate", "sheetName", "storeVersion")}
    # Keep the original receipt keys valid. A request retried after moving to
    # another sheet/tab must conflict rather than append a second order there.
    payload = body if destination is None else [destination, body]
    fingerprint = _digest(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    # Older forms have no request ID. Coalesce identical payloads for two minutes.
    key = _digest(f"request:{namespace}:{request_id or fingerprint}")
    return key, fingerprint, request_id is None


class RequestConflict(Exception):
    pass


class RequestPending(Exception):
    pass


def existing(identity):
    key, fingerprint, legacy = identity
    with transaction() as db:
        row = db.execute("SELECT * FROM receipts WHERE request_key=?", (key,)).fetchone()
        if row and legacy and row["done"] and time.time() - row["updated"] >= RETRY_DELAY:
            db.execute("DELETE FROM receipts WHERE request_key=?", (key,))
            return None
        if row and row["fingerprint"] != fingerprint:
            raise RequestConflict
        return row


def complete(number):
    with transaction() as db:
        db.execute("UPDATE receipts SET done=1, updated=? WHERE number=?", (int(time.time()), number))


def reserve(identity, total, previous=None):
    """Only one worker may append, including when an interrupted write is retried."""
    key, fingerprint, _ = identity
    now = int(time.time())
    with transaction() as db:
        if previous is None:
            number = "HG-" + "-".join(secrets.token_hex(2).upper() for _ in range(4))
            result = db.execute(
                "INSERT INTO receipts VALUES (?, ?, ?, ?, ?, 0) ON CONFLICT(request_key) DO NOTHING",
                (key, fingerprint, number, total, now))
        else:
            number = previous["number"]
            if previous["total"] != total:
                raise RequestConflict
            result = db.execute("""UPDATE receipts SET updated=?
                WHERE request_key=? AND number=? AND updated=? AND done=0 AND updated<=?""",
                (now, key, number, previous["updated"], now - RETRY_DELAY))
        if result.rowcount != 1:
            raise RequestPending
        return number
