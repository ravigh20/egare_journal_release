"""Append-only research records and content-addressed raw artifacts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from typing import Any

from .models import canonical_json, content_hash, file_hash, require_sha256, required_string


class Registry:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.raw_root = self.path.with_suffix(".raw")
        self.raw_root.mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS records(
              kind TEXT NOT NULL, record_id TEXT NOT NULL,
              sha256 TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(kind,record_id));
            CREATE TABLE IF NOT EXISTS artifacts(
              sha256 TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL,
              media_type TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS records_no_update BEFORE UPDATE ON records
              BEGIN SELECT RAISE(ABORT,'records are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS records_no_delete BEFORE DELETE ON records
              BEGIN SELECT RAISE(ABORT,'records are append-only'); END;
        """)
        self.db.commit()

    def __enter__(self) -> "Registry":
        return self

    def __exit__(self, *_: Any) -> None:
        self.db.close()

    def append(self, kind: str, record_id: str, payload: Any) -> str:
        required_string(kind, "kind")
        required_string(record_id, "record_id")
        encoded, digest = canonical_json(payload), content_hash(payload)
        prior = self.db.execute("SELECT sha256,payload FROM records WHERE kind=? AND record_id=?", (kind, record_id)).fetchone()
        if prior:
            if prior != (digest, encoded):
                raise ValueError("record identity already exists with different content; create a new version ID")
            return digest
        with self.db:
            self.db.execute("INSERT INTO records VALUES (?,?,?,?)", (kind, record_id, digest, encoded))
        return digest

    def add_artifact(self, path: str | Path, *, media_type: str = "application/octet-stream") -> str:
        source = Path(path)
        if not source.is_file() or source.is_symlink():
            raise ValueError("artifact must be a regular nonsymlink file")
        required_string(media_type, "media_type")
        digest = file_hash(source)
        target = self.raw_root / digest
        if target.exists():
            if file_hash(target) != digest:
                raise ValueError("existing content-addressed artifact is corrupt")
        else:
            # Exclusive creation protects parallel writers from partial overwrites.
            try:
                with target.open("xb") as out, source.open("rb") as inp:
                    shutil.copyfileobj(inp, out)
            except FileExistsError:
                if file_hash(target) != digest:
                    raise ValueError("artifact collision or concurrent incomplete write")
        if file_hash(target) != digest:
            target.unlink(missing_ok=True)
            raise ValueError("source changed during artifact capture")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO artifacts VALUES (?,?,?)", (digest, target.stat().st_size, media_type))
        return digest

    def get(self, kind: str, record_id: str) -> Any:
        row = self.db.execute("SELECT sha256,payload FROM records WHERE kind=? AND record_id=?", (kind, record_id)).fetchone()
        if row is None:
            raise KeyError((kind, record_id))
        payload = json.loads(row[1])
        if content_hash(payload) != row[0]:
            raise ValueError("record digest mismatch")
        return payload

    def verify(self) -> dict:
        n_records = 0
        for kind, rid, digest, encoded in self.db.execute("SELECT kind,record_id,sha256,payload FROM records"):
            if content_hash(json.loads(encoded)) != digest:
                raise ValueError(f"record digest mismatch: {kind}/{rid}")
            n_records += 1
        n_artifacts = 0
        for digest, size in self.db.execute("SELECT sha256,size_bytes FROM artifacts"):
            require_sha256(digest)
            path = self.raw_root / digest
            if path.is_symlink() or not path.is_file() or path.stat().st_size != size or file_hash(path) != digest:
                raise ValueError(f"raw artifact missing or modified: {digest}")
            n_artifacts += 1
        return {"verified_records": n_records, "verified_artifacts": n_artifacts}

    def export_jsonl(self, path: str | Path) -> None:
        self.verify()
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8") as f:
            for kind, rid, digest, encoded in self.db.execute("SELECT kind,record_id,sha256,payload FROM records ORDER BY kind,record_id"):
                f.write(canonical_json({"kind": kind, "record_id": rid, "sha256": digest, "payload": json.loads(encoded)}) + "\n")
