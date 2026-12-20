import asyncio
import json

import pytest

import database


@pytest.mark.asyncio
async def test_concurrent_inserts_are_not_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", tmp_path / "transcribo.sqlite3")
    monkeypatch.setattr(database, "LEGACY_FILE", tmp_path / "missing.json")

    await asyncio.gather(*[
        database.insert_one("transcriptions", {"user_email": "test@example.com", "title": str(i)})
        for i in range(30)
    ])

    records = await database.find_many("transcriptions", {"user_email": "test@example.com"})
    assert len(records) == 30


@pytest.mark.asyncio
async def test_legacy_json_is_migrated_once(tmp_path, monkeypatch):
    legacy = tmp_path / "data.json"
    legacy.write_text(json.dumps({
        "users": [{"_id": "u1", "email": "legacy@example.com", "password": "hash"}],
        "transcriptions": [{"_id": "t1", "user_email": "legacy@example.com", "title": "Old transcript"}],
    }), encoding="utf-8")
    monkeypatch.setattr(database, "DB_FILE", tmp_path / "new" / "transcribo.sqlite3")
    monkeypatch.setattr(database, "LEGACY_FILE", legacy)

    user = await database.find_one("users", {"email": "legacy@example.com"})
    transcript = await database.find_one("transcriptions", {"_id": "t1"})

    assert user["password"] == "hash"
    assert transcript["title"] == "Old transcript"
