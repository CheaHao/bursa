import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.path = data_dir / "application.sqlite3"
        self.documents = data_dir / "documents"
        self.documents.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS assessments (
                    id TEXT PRIMARY KEY,
                    document_version INTEGER NOT NULL DEFAULT 1,
                    filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'uploaded',
                    stage TEXT NOT NULL DEFAULT 'ingest_report',
                    review_round INTEGER NOT NULL DEFAULT 1,
                    pending_review TEXT,
                    result TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY,
                    assessment_id TEXT NOT NULL REFERENCES assessments(id),
                    operation_key TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(assessment_id, operation_key)
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    assessment_id TEXT NOT NULL REFERENCES assessments(id),
                    request_id TEXT NOT NULL,
                    review_round INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    applied INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(assessment_id, request_id),
                    UNIQUE(assessment_id, review_round)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS evidence_search
                    USING fts5(assessment_id UNINDEXED, evidence_id UNINDEXED, text);
            """)
        from bursa.evidence_store import EvidenceRepository
        self.evidence = EvidenceRepository(self)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self) -> None:
        # The graph checkpoint remains authoritative for resumption. Never rerun
        # interrupted jobs automatically when a local backend starts.
        with self.connect() as db:
            db.execute(
                "UPDATE assessments SET status='interrupted', updated_at=? "
                "WHERE status='running'", (now(),)
            )
            unfinished = [dict(r) for r in db.execute("SELECT id,assessment_id FROM traces WHERE status='running'")]
            db.execute("UPDATE extraction_runs SET status='interrupted',finished_at=? WHERE status='running'", (now(),))
            db.execute("UPDATE coverage_runs SET status='interrupted',finished_at=? WHERE status='running'", (now(),))
            db.execute("UPDATE coverage_batches SET status='interrupted' WHERE status='running'")
        for trace in unfinished:
            artifact_id = self.evidence.artifact(trace["assessment_id"], "trace_output", {"status": "interrupted", "reason": "Backend stopped before an output was committed; actual model usage may be unknown."})
            with self.connect() as db:
                db.execute("UPDATE traces SET status='interrupted',ended_at=?,output_artifact_id=?,error=? WHERE id=?", (now(), artifact_id, "Backend stopped before completion", trace["id"]))

    def create(self, assessment_id: str, filename: str, digest: str, metadata: dict, mode="mock") -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO assessments(id, filename, sha256, metadata, mode, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (assessment_id, filename, digest, json.dumps(metadata), mode, now(), now()),
            )

    def get(self, assessment_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM assessments WHERE id=?", (assessment_id,)).fetchone()
        if row is None:
            raise KeyError(assessment_id)
        result = dict(row)
        for key in ("metadata", "pending_review", "result"):
            result[key] = json.loads(result[key]) if result[key] else None
        result["thread_id"] = assessment_id
        return result

    def list_assessments(self) -> list[dict]:
        with self.connect() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM assessments ORDER BY created_at DESC")]
        return [self.get(i) for i in ids]

    def update(self, assessment_id: str, **values) -> None:
        allowed = {"status", "stage", "review_round", "pending_review", "result", "error", "latest_extraction_id", "latest_coverage_id"}
        if not values or not set(values) <= allowed:
            raise ValueError("Unsupported assessment update")
        values["updated_at"] = now()
        for key in ("pending_review", "result"):
            if key in values and values[key] is not None:
                values[key] = json.dumps(values[key])
        with self.connect() as db:
            db.execute(
                f"UPDATE assessments SET {', '.join(f'{key}=?' for key in values)} WHERE id=?",
                (*values.values(), assessment_id),
            )

    def event(self, assessment_id: str, key: str, stage: str, message: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO events(assessment_id, operation_key, stage, message, created_at) "
                "VALUES(?,?,?,?,?)", (assessment_id, key, stage, message, now()),
            )

    def events(self, assessment_id: str) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE assessment_id=? ORDER BY id", (assessment_id,)
            )]

    def reviews(self, assessment_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM reviews WHERE assessment_id=? ORDER BY review_round", (assessment_id,)
            ).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]

    def reserve_review(self, assessment_id: str, payload: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO reviews(assessment_id, request_id, review_round, payload, created_at) "
                "VALUES(?,?,?,?,?)",
                (assessment_id, payload["request_id"], payload["review_round"], json.dumps(payload), now()),
            )

    def apply_review(self, assessment_id: str, payload: dict) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE reviews SET applied=1 WHERE assessment_id=? AND request_id=?",
                (assessment_id, payload["request_id"]),
            )
