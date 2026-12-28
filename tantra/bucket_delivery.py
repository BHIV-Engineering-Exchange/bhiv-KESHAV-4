"""Sovereign Core Bucket protocol with a process-shared SQLite outbox."""
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)
_worker = None


def worker_running():
    return _worker is not None and _worker.is_alive()


@contextmanager
def database():
    path = Path(os.getenv("BUCKET_OUTBOX_PATH", ".keshav/bucket.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
            id TEXT PRIMARY KEY, target TEXT, body TEXT, stage TEXT,
            digest TEXT, attempts INTEGER DEFAULT 0, due REAL DEFAULT 0)""")
        yield db


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=40) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise ValueError("Invalid Bucket response")
    return result


def digest(value):
    if not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{64}", value):
        raise ValueError("Invalid Bucket hash")
    return value


def parent(target):
    try:
        head = request(target + "/chain-state")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        head = request(target + "/latest-hash")
    head = head.get("chain_state", head)
    if head["last_hash"] is None and head.get("artifact_count", 0) == 0:
        return None
    return digest(head["last_hash"])


def verify(target, artifact, expected):
    record = request(target + "/artifact/" + artifact["artifact_id"])
    record = record.get("artifact", record)
    if any(k not in record or record[k] != v for k, v in artifact.items()):
        raise ValueError("Bucket read-back mismatch")
    actual = record.get("hash") or record.get("artifact_hash")
    if actual is not None and expected and actual != expected:
        raise ValueError("Bucket receipt mismatch")
    return digest(actual or expected)


def enqueue(target, artifact):
    with database() as db:
        db.execute("INSERT INTO deliveries(id,target,body,stage) VALUES(?,?,?,'append')",
                   (artifact["artifact_id"], target, json.dumps(artifact)))


def deliver(target, key=None):
    # Claim one delivery across Gunicorn workers. Never hold SQLite locks during HTTP.
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT id,body,stage,digest,attempts FROM deliveries
            WHERE target=? AND due<=? AND (? IS NULL OR id=?) ORDER BY due LIMIT 1""",
            (target, time.time(), key, key)).fetchone()
        if row is None:
            return None
        key, body, stage, expected, attempts = row
        db.execute("UPDATE deliveries SET due=?,attempts=attempts+1 WHERE id=?",
                   (time.time()+600, key))
    artifact = json.loads(body)

    def checkpoint(state, receipt=None):
        with database() as db:
            db.execute("UPDATE deliveries SET stage=?,body=?,digest=? WHERE id=?",
                       (state, json.dumps(artifact), receipt, key))

    try:
        if stage in ("check", "verify"):
            try:
                confirmed = verify(target, artifact, expected)
            except urllib.error.HTTPError as exc:
                if exc.code != 404 or stage == "verify":
                    raise
                stage = "append"
        if stage == "append":
            for attempt in range(3):
                artifact["parent_hash"] = parent(target)
                checkpoint("check")
                try:
                    reply = request(target + "/artifact", artifact)
                except urllib.error.HTTPError as exc:
                    if exc.code not in (400, 409, 422) or b"parent_hash" not in exc.read().lower():
                        raise
                    checkpoint("append")
                    continue
                if "invalid parent_hash" in str(reply.get("error")).lower():
                    checkpoint("append")
                    continue
                checkpoint("verify")
                if (reply.get("artifact_id", key) != key or reply.get("error")
                        or any(reply.get(k) is False for k in ("success", "stored", "valid", "ok"))
                        or str(reply.get("status", "")).lower() not in
                        {"", "success", "ok", "stored", "created", "appended", "persisted"}):
                    raise ValueError("Invalid Bucket receipt")
                expected = reply.get("hash") or reply.get("artifact_hash")
                if expected is not None:
                    digest(expected)
                checkpoint("verify", expected)
                confirmed = verify(target, artifact, expected)
                break
            else:
                raise ValueError("Bucket parent conflict")
        with database() as db:
            db.execute("DELETE FROM deliveries WHERE id=?", (key,))
        logger.info("Bucket verified artifact=%s hash=%s", key, confirmed)
        return confirmed
    except Exception:
        with database() as db:
            db.execute("UPDATE deliveries SET due=? WHERE id=?",
                       (time.time()+min(600, 5 * 2**min(attempts, 7)), key))
        logger.exception("Bucket delivery pending artifact=%s", key)
        return None


def worker(stop, target):
    while not stop.wait(2):
        try:
            while not stop.is_set() and deliver(target):
                pass
        except Exception:
            logger.exception("Bucket outbox unavailable")


@asynccontextmanager
async def lifespan(app):
    from . import bucket

    global _worker
    stop = threading.Event()
    if bucket.BUCKET_LIVE_INTEGRATION:
        with database():
            pass
        _worker = threading.Thread(target=worker, args=(stop, bucket.BUCKET_API_BASE), daemon=True)
        _worker.start()
    try:
        yield
    finally:
        stop.set()
        _worker = None
