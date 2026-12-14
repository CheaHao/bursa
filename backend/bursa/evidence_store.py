"""Versioned evidence and execution records. Large payloads live in hashed artifacts."""
import hashlib
import json
import re
import uuid
from pathlib import Path

from bursa.store import now


class EvidenceRepository:
    def __init__(self, store):
        self.store = store
        self.artifacts = store.data_dir / "artifacts"
        self.artifacts.mkdir(exist_ok=True)
        with store.connect() as db:
            columns = {r[1] for r in db.execute("PRAGMA table_info(assessments)")}
            for column, definition in {
                "mode": "TEXT NOT NULL DEFAULT 'mock'",
                "latest_extraction_id": "TEXT",
                "latest_coverage_id": "TEXT",
            }.items():
                if column not in columns:
                    db.execute(f"ALTER TABLE assessments ADD COLUMN {column} {definition}")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL,
                    kind TEXT NOT NULL, sha256 TEXT NOT NULL, path TEXT NOT NULL,
                    bytes INTEGER NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS traces (
                    id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, parent_id TEXT,
                    name TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL,
                    started_at TEXT NOT NULL, ended_at TEXT, duration_ms REAL,
                    trace_id TEXT NOT NULL, span_id TEXT NOT NULL,
                    input_artifact_id TEXT, output_artifact_id TEXT,
                    error TEXT, metadata TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trace_steps (
                    id INTEGER PRIMARY KEY, trace_id TEXT NOT NULL, name TEXT NOT NULL,
                    data TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS extraction_runs (
                    id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL, backend TEXT NOT NULL, config TEXT NOT NULL,
                    artifact_id TEXT, warnings TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL, finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS pages (
                    run_id TEXT NOT NULL, page INTEGER NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY(run_id, page)
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    page INTEGER NOT NULL, kind TEXT NOT NULL, coverable INTEGER NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_run ON evidence(run_id, page);
                CREATE TABLE IF NOT EXISTS coverage_runs (
                    id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, status TEXT NOT NULL,
                    model TEXT NOT NULL, prompt_version TEXT NOT NULL,
                    created_at TEXT NOT NULL, finished_at TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS coverage_batches (
                    id TEXT PRIMARY KEY, coverage_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                    input_hash TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL,
                    UNIQUE(coverage_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS coverage_items (
                    coverage_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                    classification TEXT NOT NULL, reason TEXT NOT NULL,
                    PRIMARY KEY(coverage_id, evidence_id)
                );
                CREATE TABLE IF NOT EXISTS sections (
                    coverage_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                    data TEXT NOT NULL, PRIMARY KEY(coverage_id, evidence_id)
                );
            """)

    def artifact(self, assessment_id: str, kind: str, value) -> str:
        content = json.dumps(value, ensure_ascii=False, default=str, indent=2).encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        artifact_id = str(uuid.uuid4())
        folder = self.artifacts / assessment_id
        folder.mkdir(exist_ok=True)
        path = folder / f"{artifact_id}.json"
        with path.open("xb") as output:
            output.write(content)
        with self.store.connect() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?)", (
                artifact_id, assessment_id, kind, digest,
                str(path.relative_to(self.store.data_dir)), len(content), now(),
            ))
        return artifact_id

    def read_artifact(self, assessment_id: str, artifact_id: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM artifacts WHERE id=? AND assessment_id=?", (artifact_id, assessment_id)).fetchone()
        if row is None:
            raise KeyError(artifact_id)
        content = (self.store.data_dir / row["path"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != row["sha256"]:
            raise ValueError("Artifact integrity check failed")
        return {**dict(row), "content": json.loads(content)}

    def evidence(self, assessment_id: str, evidence_id: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT data FROM evidence WHERE id=? AND assessment_id=?", (evidence_id, assessment_id)).fetchone()
        if not row:
            raise KeyError(evidence_id)
        return json.loads(row[0])

    def elements(self, run_id: str, *, coverable=False, page=None, limit=None, offset=0) -> list[dict]:
        query = "SELECT data FROM evidence WHERE run_id=?"
        args = [run_id]
        if coverable:
            query += " AND coverable=1"
        if page is not None:
            query += " AND page=?"
            args.append(page)
        query += " ORDER BY page, rowid"
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            args.extend([limit, offset])
        with self.store.connect() as db:
            return [json.loads(row[0]) for row in db.execute(query, args)]

    def insert_elements(self, db, assessment_id, run_id, elements):
        for element in elements:
            db.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?)", (
                element["id"], assessment_id, run_id, element["page"], element["kind"],
                int(element.get("coverable", True)), json.dumps(element),
            ))
            # Source-location-only manual records and numeric tokens are not
            # duplicated into first-pass coverage, but can still be searched.
            db.execute("INSERT INTO evidence_search VALUES(?,?,?)", (
                assessment_id, element["id"], element["text"],
            ))

    def extraction(self, assessment_id, run_id=None):
        record = self.store.get(assessment_id)
        run_id = run_id or record["latest_extraction_id"]
        with self.store.connect() as db:
            run = db.execute("SELECT * FROM extraction_runs WHERE id=? AND assessment_id=?", (run_id, assessment_id)).fetchone()
            if not run:
                return None
            pages = [json.loads(r[0]) for r in db.execute("SELECT data FROM pages WHERE run_id=? ORDER BY page", (run_id,))]
            count = db.execute("SELECT count(*) FROM evidence WHERE run_id=?", (run_id,)).fetchone()[0]
        return {**dict(run), "config": json.loads(run["config"]), "warnings": json.loads(run["warnings"]), "pages": pages, "element_count": count}

    def search(self, assessment_id, query, limit=20, partial=False):
        """Keyword search: every term must match. With partial=True, if no element contains every
        term, elements containing some of them are returned instead, most terms first, each with
        the terms it matched (design decisions 11.13)."""
        record = self.store.get(assessment_id)
        # Quote terms rather than executing user-provided FTS syntax. This keeps
        # malformed queries from causing SQL/FTS errors without hiding terms.
        terms = query.split()[:20]
        if not terms or not record["latest_extraction_id"]:
            return []

        def run(joiner, count):
            expression = joiner.join('"' + term.replace('"', '""') + '"' for term in terms)
            with self.store.connect() as db:
                return db.execute("""
                    SELECT e.data, bm25(evidence_search) AS rank FROM evidence_search
                    JOIN evidence e ON e.id=evidence_search.evidence_id
                    WHERE evidence_search MATCH ? AND e.assessment_id=? AND e.run_id=?
                    ORDER BY rank LIMIT ?
                """, (expression, assessment_id, record["latest_extraction_id"], count)).fetchall()
        rows = run(" AND ", limit)
        if rows or not partial or len(terms) < 2:
            return [{**json.loads(row[0]), "search_rank": row[1], "matched_terms": terms} for row in rows]
        wanted = [t.lower() for t in terms]
        hits = []
        for row in run(" OR ", limit * 10):
            element = json.loads(row[0])
            words = set(re.findall(r"\w+", element["text"].lower()))
            matched = [t for t, w in zip(terms, wanted) if set(re.findall(r"\w+", w)) <= words]
            hits.append({**element, "search_rank": row[1], "matched_terms": matched})
        hits.sort(key=lambda h: (-len(h["matched_terms"]), h["search_rank"]))
        return hits[:limit]

    def context(self, assessment_id, evidence_id):
        element = self.evidence(assessment_id, evidence_id)
        candidates = self.elements(element["run_id"], page=element["page"])
        required = set(element.get("context_ids", [])) | {element.get("parent_id")}
        linked = [item for item in candidates if item["id"] in required]
        paragraphs = [item for item in candidates if item.get("coverable")]
        unit_context=[p for p in paragraphs if re.search(r"\b(?:RM|MYR|group|year|thousands|millions)\b",p["text"],re.I)][:4]
        context=[]
        seen={element["id"]}
        for item in [*unit_context,*linked,*paragraphs]:
            if item["id"] not in seen:
                context.append(item)
                seen.add(item["id"])
        return {"element": element, "context": context[:20], "truncated": len(context)>20}

    def traces(self, assessment_id):
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM traces WHERE assessment_id=? ORDER BY started_at", (assessment_id,)).fetchall()
        return [{**dict(r), "metadata": json.loads(r["metadata"])} for r in rows]

    def trace(self, assessment_id, trace_id):
        row = next((r for r in self.traces(assessment_id) if r["id"] == trace_id), None)
        if row is None:
            raise KeyError(trace_id)
        with self.store.connect() as db:
            steps = [{**dict(r), "data": json.loads(r["data"])} for r in db.execute("SELECT * FROM trace_steps WHERE trace_id=? ORDER BY id", (trace_id,))]
        return {**row, "steps": steps,
                "input": self.read_artifact(assessment_id, row["input_artifact_id"])["content"] if row["input_artifact_id"] else None,
                "output": self.read_artifact(assessment_id, row["output_artifact_id"])["content"] if row["output_artifact_id"] else None}
