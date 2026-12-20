"""Small SQLite document store with one-time migration from the legacy JSON file."""
import asyncio
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent))
DB_FILE = Path(os.getenv("DATABASE_PATH", DATA_DIR / "transcribo.sqlite3"))
LEGACY_FILE = Path(os.getenv("LEGACY_DATA_FILE", Path(__file__).resolve().parent / "data.json"))
_lock = asyncio.Lock()


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            collection TEXT NOT NULL,
            id TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (collection, id)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_collection_created ON documents(collection, created_at)")
    return conn


def _initialize_and_migrate():
    conn = _connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        marker = conn.execute("SELECT 1 FROM documents WHERE collection='__meta__' AND id='json_migrated'").fetchone()
        if not marker and LEGACY_FILE.exists() and count == 0:
            try:
                legacy = json.loads(LEGACY_FILE.read_text(encoding="utf-8"))
                with conn:
                    for collection, items in legacy.items():
                        if collection == "__meta__" or not isinstance(items, list):
                            continue
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            item = dict(item)
                            if collection == "users" and isinstance(item.get("email"), str):
                                item["email"] = item["email"].strip().lower()
                            item.setdefault("_id", str(uuid.uuid4()))
                            item.setdefault("created_at", datetime.now(timezone.utc).isoformat())
                            conn.execute(
                                "INSERT OR IGNORE INTO documents(collection,id,payload,created_at) VALUES(?,?,?,?)",
                                (collection, str(item["_id"]), json.dumps(item), str(item["created_at"])),
                            )
                    conn.execute(
                        "INSERT OR REPLACE INTO documents(collection,id,payload,created_at) VALUES(?,?,?,?)",
                        ("__meta__", "json_migrated", "{}", datetime.now(timezone.utc).isoformat()),
                    )
            except (OSError, json.JSONDecodeError):
                # Leave the marker absent so a corrected legacy file can be migrated later.
                pass
    finally:
        conn.close()


def _run(operation):
    _initialize_and_migrate()
    conn = _connect()
    try:
        return operation(conn)
    finally:
        conn.close()


def _decode(row):
    return json.loads(row["payload"]) if row else None


async def find_many(collection: str, query: dict, sort_by: str | None = None, reverse: bool = True) -> list[dict]:
    def operation(conn):
        rows = conn.execute("SELECT payload FROM documents WHERE collection=?", (collection,)).fetchall()
        items = [json.loads(row["payload"]) for row in rows]
        result = [item for item in items if all(item.get(k) == v for k, v in query.items())]
        if sort_by:
            result.sort(key=lambda item: item.get(sort_by, ""), reverse=reverse)
        return result
    return await asyncio.to_thread(_run, operation)


async def find_one(collection: str, query: dict) -> dict | None:
    items = await find_many(collection, query)
    return items[0] if items else None


class DuplicateEmailError(ValueError):
    """Raised when a user email is already registered."""


async def insert_one(collection: str, doc: dict) -> dict:
    item = dict(doc)
    item.setdefault("_id", str(uuid.uuid4()))
    item.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    def operation(conn):
        conn.execute("BEGIN IMMEDIATE")
        if collection == "users":
            existing = conn.execute(
                "SELECT payload FROM documents WHERE collection='users'"
            ).fetchall()
            email = item.get("email")
            if any(json.loads(row["payload"]).get("email") == email for row in existing):
                conn.rollback()
                raise DuplicateEmailError("Email already registered")
        conn.execute(
            "INSERT INTO documents(collection,id,payload,created_at) VALUES(?,?,?,?)",
            (collection, str(item["_id"]), json.dumps(item, default=str), str(item["created_at"])),
        )
        conn.commit()
    async with _lock:
        await asyncio.to_thread(_run, operation)
    return item


async def update_one(collection: str, query: dict, update: dict) -> bool:
    async with _lock:
        item = await find_one(collection, query)
        if item is None:
            return False
        item.update(update)
        def operation(conn):
            with conn:
                cursor = conn.execute(
                    "UPDATE documents SET payload=?, created_at=? WHERE collection=? AND id=?",
                    (json.dumps(item, default=str), str(item.get("created_at", "")), collection, str(item["_id"])),
                )
                return cursor.rowcount > 0
        return await asyncio.to_thread(_run, operation)


async def delete_one(collection: str, query: dict) -> bool:
    async with _lock:
        item = await find_one(collection, query)
        if item is None:
            return False
        def operation(conn):
            with conn:
                cursor = conn.execute("DELETE FROM documents WHERE collection=? AND id=?", (collection, str(item["_id"])))
                return cursor.rowcount > 0
        return await asyncio.to_thread(_run, operation)
