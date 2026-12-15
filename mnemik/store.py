"""SQLite FTS5 local storage for memories, decisions, and indexed conversation history."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import recall
from .textnorm import build_fts_query, normalize_for_index
from .vault import rebuild_dashboard, write_memory_to_vault


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 3000;

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'note',          -- rule | decision | fix | project | note
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',            -- JSON array
    project TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',      -- active | superseded | archived
    supersedes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED,
    title,
    body,
    tags,
    project,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS history_items (
    id TEXT PRIMARY KEY,
    source_client TEXT NOT NULL,                -- antigravity | antigravity_archive | codex | project_doc
    source_root TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    workspace TEXT NOT NULL DEFAULT '',
    snippet TEXT NOT NULL,
    full_path TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    content_hash TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(
    id UNINDEXED,
    title,
    workspace,
    body,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS usage_daily (
    day TEXT, channel TEXT, calls INTEGER, chars INTEGER, PRIMARY KEY(day, channel)
);
CREATE TABLE IF NOT EXISTS sync_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class BrainStore:
    """Thread/process-safe local SQLite FTS5 store with zero external dependencies."""

    def __init__(self, db_path: Path, notes_dir: Path | None = None, vault_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.notes_dir = Path(notes_dir) if notes_dir else (self.db_path.parent / "notes")
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir = Path(vault_dir) if vault_dir else (self.db_path.parent / "vault")
        self._local = threading.local()
        self._init_db()

    @contextmanager
    def batch(self):
        """Reuse a connection within a bounded index batch on this thread."""
        with self._connect() as con:
            self._local.con = con
            try:
                yield
            finally:
                del self._local.con

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if hasattr(self._local, "con"):
            yield self._local.con
            return
        con = sqlite3.connect(str(self.db_path), timeout=5.0)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _init_db(self) -> None:
        with self._connect() as con:
            con.executescript(SCHEMA_SQL)

    def _write_markdown_mirror(self, rec: dict[str, Any]) -> None:
        """Keep a lightweight Markdown mirror under notes/ alongside the Obsidian Vault."""
        kind_dir = self.notes_dir / rec["kind"]
        kind_dir.mkdir(parents=True, exist_ok=True)
        md_path = kind_dir / f"{rec['id']}.md"
        tags = ", ".join(rec["tags"]) if isinstance(rec["tags"], list) else str(rec["tags"])
        front = [
            "---",
            f"id: {rec['id']}",
            f"kind: {rec['kind']}",
            f"title: {rec['title']}",
            f"project: {rec['project']}",
            f"status: {rec['status']}",
            f"tags: [{tags}]",
            f"supersedes: {rec['supersedes']}",
            f"updated_at: {rec['updated_at']}",
            f"verified_at: {rec['verified_at']}",
            "---",
            "",
            f"# {rec['title']}",
            "",
            rec["body"].strip(),
            "",
        ]
        md_path.write_text("\n".join(front), encoding="utf-8")

    def save_memory(
        self,
        title: str,
        body: str,
        *,
        kind: str = "note",
        tags: list[str] | None = None,
        project: str = "",
        supersedes: str = "",
        source: str = "",
        record_id: str | None = None,
        mirror_to_vault: bool = True,
    ) -> dict[str, Any]:
        """Save or update a structured memory and optionally retire a superseded record."""
        if record_id and not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", record_id):
            raise ValueError("Unsafe record id")
        if record_id and record_id == supersedes.strip():
            raise ValueError("Cannot supersede self")
        kind_clean = kind.strip().lower()
        if kind_clean not in {"rule", "decision", "fix", "project", "note"}:
            kind_clean = "note"
        now = utc_now()
        possible = [
            i
            for i in recall.conflicts(self, title, body, project, kind_clean)
            if i not in (supersedes, record_id)
        ]
        tags_list = [t.strip() for t in (tags or []) if t and t.strip()]
        if not record_id:
            digest = hashlib.sha1(f"{kind_clean}:{title}:{time.time_ns()}".encode()).hexdigest()[:10]
            record_id = f"{kind_clean}-{digest}"

        with self._connect() as con:
            existing = con.execute("SELECT created_at FROM memories WHERE id = ?", (record_id,)).fetchone()
            created_at = existing["created_at"] if existing else now

            con.execute(
                """
                INSERT INTO memories (id, kind, title, body, tags, project, status, supersedes, source, created_at, updated_at, verified_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kind=excluded.kind,
                    title=excluded.title,
                    body=excluded.body,
                    tags=excluded.tags,
                    project=excluded.project,
                    status='active',
                    supersedes=excluded.supersedes,
                    source=excluded.source,
                    updated_at=excluded.updated_at,
                    verified_at=excluded.verified_at
                """,
                (
                    record_id,
                    kind_clean,
                    title.strip(),
                    body.strip(),
                    json.dumps(tags_list, ensure_ascii=False),
                    project.strip(),
                    supersedes.strip(),
                    source.strip(),
                    created_at,
                    now,
                    now,
                ),
            )
            con.execute("DELETE FROM memories_fts WHERE id = ?", (record_id,))
            con.execute(
                "INSERT INTO memories_fts (id, title, body, tags, project) VALUES (?, ?, ?, ?, ?)",
                (
                    record_id,
                    normalize_for_index(title),
                    normalize_for_index(body),
                    normalize_for_index(" ".join(tags_list)),
                    normalize_for_index(project),
                ),
            )

            retired: list[str] = []
            if supersedes.strip():
                sup_id = supersedes.strip()
                cur = con.execute(
                    "UPDATE memories SET status = 'superseded', updated_at = ? WHERE id = ? AND status = 'active'",
                    (now, sup_id),
                )
                if cur.rowcount:
                    retired.append(sup_id)
                    row = con.execute("SELECT * FROM memories WHERE id = ?", (sup_id,)).fetchone()
                    if row:
                        retired_rec = self._row_to_memory(row)
                        self._write_markdown_mirror(retired_rec)
                        if mirror_to_vault and not retired_rec["source"].startswith("obsidian:"):
                            write_memory_to_vault(self.vault_dir, retired_rec)

        rec = {
            "id": record_id,
            "kind": kind_clean,
            "title": title.strip(),
            "body": body.strip(),
            "tags": tags_list,
            "project": project.strip(),
            "status": "active",
            "supersedes": supersedes.strip(),
            "source": source.strip(),
            "created_at": created_at,
            "updated_at": now,
            "verified_at": now,
            "retired": retired,
            "possible_conflicts": possible,
        }
        self._write_markdown_mirror(rec)
        if mirror_to_vault:
            write_memory_to_vault(self.vault_dir, rec)
            rebuild_dashboard(self, self.vault_dir)
        return rec

    def archive_memory(self, record_id: str) -> dict[str, Any] | None:
        """Archive a memory record so it no longer appears in active recall."""
        now = utc_now()
        with self._connect() as con:
            cur = con.execute(
                "UPDATE memories SET status = 'archived', updated_at = ? WHERE id = ?",
                (now, record_id.strip()),
            )
            if not cur.rowcount:
                return None
            row = con.execute("SELECT * FROM memories WHERE id = ?", (record_id.strip(),)).fetchone()
            rec = self._row_to_memory(row) if row else None
        if rec:
            self._write_markdown_mirror(rec)
            if not str(rec.get("source", "")).startswith("obsidian:"):
                write_memory_to_vault(self.vault_dir, rec)
            rebuild_dashboard(self, self.vault_dir)
        return rec

    def archive_missing_obsidian_sources(self, present_rel_paths: set[str]) -> int:
        """Mark previously imported obsidian:* memories archived if their source file was deleted."""
        now = utc_now()
        archived = 0
        with self._connect() as con:
            rows = con.execute(
                "SELECT id, source FROM memories WHERE status = 'active' AND source LIKE 'obsidian:%'"
            ).fetchall()
            for r in rows:
                rel = str(r["source"])[len("obsidian:") :]
                if rel not in present_rel_paths:
                    con.execute(
                        "UPDATE memories SET status = 'archived', updated_at = ? WHERE id = ?",
                        (now, r["id"]),
                    )
                    archived += 1
        return archived

    def _row_to_memory(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "title": row["title"],
            "body": row["body"],
            "tags": json.loads(row["tags"] or "[]"),
            "project": row["project"],
            "status": row["status"],
            "supersedes": row["supersedes"],
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "verified_at": row["verified_at"],
        }

    def get_memory(self, record_id: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM memories WHERE id = ?", (record_id,)).fetchone()
            return self._row_to_memory(row) if row else None

    def list_memories(
        self, *, status: str = "active", kind: str = "", project: str = "", limit: int = 200
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 1000))
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if kind.strip():
            clauses.append("kind = ?")
            params.append(kind.strip().lower())
        if project.strip():
            clauses.append("LOWER(project) = LOWER(?)")
            params.append(project.strip())
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as con:
            rows = con.execute(
                f"SELECT * FROM memories {where_sql} ORDER BY updated_at DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def get_vault_hashes(self) -> dict[str, str]:
        with self._connect() as con:
            row = con.execute("SELECT value FROM sync_meta WHERE key = 'vault_hashes'").fetchone()
            if not row:
                return {}
            try:
                parsed = json.loads(row["value"])
                return parsed if isinstance(parsed, dict) else {}
            except ValueError:
                return {}

    def set_vault_hashes(self, hashes: dict[str, str]) -> None:
        self.set_meta("vault_hashes", json.dumps(hashes, ensure_ascii=False))

    def search_memories(
        self,
        query: str,
        *,
        kind: str = "",
        project: str = "",
        include_retired: bool = False,
        active_only: bool = False,
        deep: bool = False,
        semantic: bool = True,
        limit: int = 8,
        budget_chars: int = 4000,
    ) -> list[dict[str, Any]]:
        """BM25-ranked search over curated memories, excluding retired records by default."""
        limit = max(1, min(limit, 25))
        fts_q = build_fts_query(query)
        params: list[Any] = []
        where_clauses = []
        if not include_retired:
            where_clauses.append("m.status = 'active'")
        if not deep and not include_retired:
            where_clauses.append("NOT EXISTS (SELECT 1 FROM json_each(m.tags) WHERE value='cold')")
        if kind.strip():
            where_clauses.append("m.kind = ?")
            params.append(kind.strip().lower())
        if project.strip():
            where_clauses.append("LOWER(m.project) = LOWER(?)")
            params.append(project.strip())

        where_sql = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

        with self._connect() as con:
            if not fts_q:
                sql = f"SELECT m.* FROM memories m WHERE 1=1 {where_sql} ORDER BY m.updated_at DESC LIMIT ?"
                rows = con.execute(sql, [*params, 500]).fetchall()
            else:
                sql = f"""
                    SELECT m.*, bm25(memories_fts, 0, 4, 1.5, 2, 2.5) AS rank
                    FROM memories_fts f JOIN memories m ON m.id = f.id
                    WHERE memories_fts MATCH ? {where_sql} ORDER BY rank LIMIT 100
                """
                extra = recall.expand(query, self.db_path.parent) if semantic else ""
                if extra:
                    fts_q = f"({fts_q}) OR ({build_fts_query(extra)})"
                rows = con.execute(sql, [fts_q, *params]).fetchall()

        candidates = [self._row_to_memory(row) for row in rows]
        results = []
        for item in sorted(candidates, key=lambda r: recall.rank(r, query), reverse=True):
            item["layer"] = recall.layer(item)
            if active_only and item["layer"] != "active":
                continue
            item["importance"] = recall.importance(item)
            item["title"] = item["title"][: max(1, min(300, budget_chars // 2))]
            room = budget_chars - len(item["title"])
            if room < 1 or len(results) >= limit:
                break
            item["body"] = (
                item["body"][: min(room, max(320, budget_chars // 2))]
                if len(candidates) > 1
                else item["body"][:room]
            )
            budget_chars -= len(item["body"]) + len(item["title"])
            results.append(item)
        return results

    def upsert_history_item(
        self,
        *,
        item_id: str,
        source_client: str,
        source_root: str,
        conversation_id: str,
        title: str,
        workspace: str,
        body: str,
        full_path: str,
        updated_at: str,
    ) -> bool:
        """Incrementally upsert an indexed history item; returns True if inserted/updated."""
        body_clean = body.strip()
        snippet = body_clean[-1200:] if source_client in {"codex", "antigravity"} else body_clean[:1200]
        content_hash = hashlib.sha1(
            (
                f"{title}\n{workspace}\n{body_clean}\n{snippet}"
                if source_client in {"codex", "antigravity"}
                else f"{title}\n{workspace}\n{body_clean}"
            ).encode("utf-8", errors="ignore")
        ).hexdigest()

        with self._connect() as con:
            if not con.in_transaction:
                con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT content_hash FROM history_items WHERE id = ?", (item_id,)).fetchone()
            if row and row["content_hash"] == content_hash:
                return False

            con.execute(
                """
                INSERT INTO history_items (id, source_client, source_root, conversation_id, title, workspace, snippet, full_path, updated_at, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    source_client=excluded.source_client,
                    source_root=excluded.source_root,
                    conversation_id=excluded.conversation_id,
                    title=excluded.title,
                    workspace=excluded.workspace,
                    snippet=excluded.snippet,
                    full_path=excluded.full_path,
                    updated_at=excluded.updated_at,
                    content_hash=excluded.content_hash
                """,
                (
                    item_id,
                    source_client,
                    source_root,
                    conversation_id,
                    title.strip()[:300],
                    workspace.strip()[:300],
                    snippet,
                    full_path,
                    updated_at,
                    content_hash,
                ),
            )
            if row:
                con.execute("DELETE FROM history_fts WHERE id = ?", (item_id,))
            con.execute(
                "INSERT INTO history_fts (id, title, workspace, body) VALUES (?, ?, ?, ?)",
                (
                    item_id,
                    normalize_for_index(title[:300]),
                    normalize_for_index(workspace[:300]),
                    normalize_for_index(
                        body_clean
                        if len(body_clean) <= 30000
                        else body_clean[:10000] + "\n" + body_clean[-20000:]
                    ),
                ),
            )
            return True

    def search_history(
        self,
        query: str,
        *,
        source_client: str = "",
        deep: bool = False,
        limit: int = 8,
        budget_chars: int = 4500,
    ) -> list[dict[str, Any]]:
        """Search indexed Antigravity (active + archived), Codex, and project docs with query-centered snippets."""
        limit = max(1, min(limit, 25))
        fts_q = build_fts_query(query)
        params: list[Any] = []
        where_sql = ""
        if source_client.strip():
            where_sql = " AND h.source_client = ?"
            params.append(source_client.strip())
        elif not deep:
            where_sql = """ AND h.source_client IN ('codex','antigravity','project_doc')
                AND julianday(h.updated_at) >= julianday('now','-180 days')"""

        with self._connect() as con:
            if not fts_q:
                rows = con.execute(
                    f"SELECT h.*, '' AS matched_excerpt FROM history_items h WHERE 1=1 {where_sql} ORDER BY julianday(h.updated_at) DESC LIMIT ?",
                    [*params, limit],
                ).fetchall()
            else:
                rows = con.execute(
                    f"""
                    SELECT h.*,
                           snippet(history_fts, 3, '', '', '...', 36) AS matched_excerpt,
                           bm25(history_fts, 0, 4.0, 2.0, 1.0) AS rank
                    FROM history_fts f
                    JOIN history_items h ON h.id = f.id
                    WHERE history_fts MATCH ? {where_sql}
                    ORDER BY rank / (1 + max(0, coalesce(julianday('now') - julianday(h.updated_at), 0))/365.0), h.updated_at DESC
                    LIMIT ?
                    """,
                    [fts_q, *params, limit],
                ).fetchall()

        results: list[dict[str, Any]] = []
        used = 0
        for row in rows:
            excerpt = (row["matched_excerpt"] or "").strip()
            snippet = excerpt if len(excerpt) >= 24 else (row["snippet"] or "")
            room = budget_chars - used - len(row["title"])
            if room < 1:
                break
            snippet = snippet[: min(900, room)]
            used += len(row["title"]) + len(snippet)
            results.append(
                {
                    "id": row["id"],
                    "source_client": row["source_client"],
                    "conversation_id": row["conversation_id"],
                    "title": row["title"],
                    "workspace": row["workspace"],
                    "updated_at": row["updated_at"],
                    "full_path": row["full_path"],
                    "snippet": snippet,
                    "tail": not fts_q and row["source_client"] in {"codex", "antigravity"},
                }
            )
        return results

    def meta(self, key):
        with self._connect() as con:
            row = con.execute("SELECT value FROM sync_meta WHERE key=?", (key,)).fetchone()
            return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as con:
            con.execute(
                "INSERT INTO sync_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def stats(self) -> dict[str, Any]:
        with self._connect() as con:
            mem_active = con.execute("SELECT COUNT(*) FROM memories WHERE status='active'").fetchone()[0]
            mem_retired = con.execute("SELECT COUNT(*) FROM memories WHERE status!='active'").fetchone()[0]
            hist_rows = con.execute(
                "SELECT source_client, COUNT(*) as c FROM history_items GROUP BY source_client"
            ).fetchall()
            last_sync = con.execute("SELECT value FROM sync_meta WHERE key='last_sync'").fetchone()
            rules_chars = con.execute(
                "SELECT COALESCE(SUM(LENGTH(body)), 0) FROM memories WHERE kind='rule' AND status='active'"
            ).fetchone()[0]
        return {
            "db_path": str(self.db_path),
            "vault_dir": str(self.vault_dir),
            "db_size_kb": round(self.db_path.stat().st_size / 1024, 1) if self.db_path.exists() else 0,
            "active_memories": mem_active,
            "retired_memories": mem_retired,
            "active_rules_chars": rules_chars,
            "history_by_source": {r["source_client"]: r["c"] for r in hist_rows},
            "last_sync": last_sync["value"] if last_sync else None,
        }
