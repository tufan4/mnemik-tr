"""Zero-token read-only indexers for Antigravity, GPT Codex, project docs, and Obsidian Vault."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import BrainConfig
from .live import index_rollout, refresh_exports
from .store import BrainStore, utc_now
from .takeout import redact_sensitive
from .vault import sync_vault_to_store


def _iso_from_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return utc_now()


def _extract_transcript_text(path: Path) -> tuple[str, str]:
    """Read compact transcript.jsonl extracting user requests and final model text."""
    first_user = ""
    parts: list[str] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                step_type = obj.get("type", "")
                content = obj.get("content", "")
                if not isinstance(content, str) or not content.strip():
                    continue
                if step_type == "USER_INPUT":
                    clean = (
                        content.split("</USER_REQUEST>", 1)[0]
                        .replace("<USER_REQUEST>", "")
                        .replace("</USER_REQUEST>", "")
                        .strip()
                    )
                    if not first_user and clean:
                        first_user = clean.splitlines()[0][:140]
                    chunk = f"[USER] {clean[:1500]}"
                elif step_type in {"PLANNER_RESPONSE", "ASSISTANT_RESPONSE", "MODEL_RESPONSE"}:
                    chunk = f"[AI] {content[:1200]}"
                else:
                    continue
                parts.append(redact_sensitive(chunk))

    except OSError:
        return "", ""
    return redact_sensitive(first_user), "\n".join(parts)


def index_antigravity_root(store: BrainStore, ag_root: Path) -> dict[str, int]:
    """Read-only index of an Antigravity directory (active .gemini or archived .gemini_eski)."""
    counts = {"summaries": 0, "transcripts": 0, "artifacts": 0, "updated": 0}
    if not ag_root.is_dir():
        return counts

    parent_name = ag_root.parent.name.lower()
    source_client = "antigravity" if parent_name == ".gemini" else f"antigravity:{ag_root.parent.name}"

    db_file = ag_root / "conversation_summaries.db"
    titles_by_id: dict[str, str] = {}
    workspaces_by_id: dict[str, str] = {}
    if db_file.exists():
        con = None
        try:
            con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=2.0)
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT conversation_id, title, preview, workspace_uris, last_modified_time FROM conversation_summaries"
            ).fetchall()
            fts_bodies: dict[str, list[str]] = {}
            try:
                for frow in con.execute(
                    "SELECT conversation_id, title, workspace, user_body, agent_body FROM conversations_fts"
                ).fetchall():
                    cid = frow["conversation_id"]
                    bits = [x for x in (frow["user_body"], frow["agent_body"]) if x]
                    if bits:
                        fts_bodies.setdefault(cid, []).append("\n".join(bits))
            except sqlite3.Error:
                pass

            for r in rows:
                cid = r["conversation_id"]
                title = (r["title"] or r["preview"] or cid).strip()
                ws = (r["workspace_uris"] or "").strip()
                titles_by_id[cid] = title
                workspaces_by_id[cid] = ws
                extra_body = "\n".join(fts_bodies.get(cid, []))
                body = "\n".join(x for x in (r["preview"], extra_body) if x)
                if not body.strip():
                    body = title
                updated = store.upsert_history_item(
                    item_id=f"ag:{parent_name}:conv:{cid}",
                    source_client=source_client,
                    source_root=str(ag_root),
                    conversation_id=cid,
                    title=title,
                    workspace=ws,
                    body=body,
                    full_path=str(ag_root / "brain" / cid),
                    updated_at=str(r["last_modified_time"] or ""),
                )
                counts["summaries"] += 1
                if updated:
                    counts["updated"] += 1
        except sqlite3.Error:
            pass
        finally:
            if con is not None:
                con.close()

    brain_dir = ag_root / "brain"
    if brain_dir.is_dir():
        for conv_dir in brain_dir.iterdir():
            if not conv_dir.is_dir() or conv_dir.is_symlink():
                continue
            cid = conv_dir.name
            tr_path = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
            full = tr_path.with_name("transcript_full.jsonl")
            if full.is_file():
                tr_path = full
            if tr_path.is_file():
                key = "transcript:" + str(tr_path)
                stat = tr_path.stat()
                sig = f"{stat.st_mtime_ns}/{stat.st_size}"
                if store.meta(key) == sig:
                    counts["transcripts"] += 1
                    first_user, text = "", ""
                else:
                    first_user, text = _extract_transcript_text(tr_path)
                if text:
                    title = titles_by_id.get(cid) or first_user or cid
                    ws = workspaces_by_id.get(cid, "")
                    updated = store.upsert_history_item(
                        item_id=f"ag:{parent_name}:tr:{cid}",
                        source_client=source_client,
                        source_root=str(ag_root),
                        conversation_id=cid,
                        title=title,
                        workspace=ws,
                        body=text,
                        full_path=str(tr_path),
                        updated_at=_iso_from_mtime(tr_path),
                    )
                    store.set_meta(key, sig)
                    counts["transcripts"] += 1
                    if updated:
                        counts["updated"] += 1

            for md in conv_dir.glob("*.md"):
                if not md.is_file() or md.stat().st_size > 256_000:
                    continue
                try:
                    md_text = md.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                updated = store.upsert_history_item(
                    item_id=f"ag:{parent_name}:art:{cid}:{md.name}",
                    source_client=f"{source_client}:artifact",
                    source_root=str(ag_root),
                    conversation_id=cid,
                    title=f"{titles_by_id.get(cid, cid)} / {md.name}",
                    workspace=workspaces_by_id.get(cid, ""),
                    body=md_text,
                    full_path=str(md),
                    updated_at=_iso_from_mtime(md),
                )
                counts["artifacts"] += 1
                if updated:
                    counts["updated"] += 1

    return counts


def index_codex_root(store: BrainStore, codex_root: Path) -> dict[str, int]:
    """Read-only index of GPT Codex session_index.jsonl and history.jsonl."""
    counts = {"sessions": 0, "updated": 0}
    if not codex_root.is_dir():
        return counts

    for path in (codex_root / "sessions").rglob("*.jsonl"):
        if path.is_file() and not path.is_symlink():
            counts["sessions"] += 1
            counts["updated"] += int(index_rollout(store, codex_root, path))
    idx_file = codex_root / "session_index.jsonl"
    if idx_file.is_file():
        try:
            for line_no, line in enumerate(
                idx_file.read_text(encoding="utf-8", errors="replace").splitlines()
            ):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                sid = str(obj.get("id") or obj.get("session_id") or f"line-{line_no}")
                title = str(obj.get("thread_name") or obj.get("title") or sid)
                body = json.dumps(obj, ensure_ascii=False)
                updated = store.upsert_history_item(
                    item_id=f"codex:session:{sid}",
                    source_client="codex",
                    source_root=str(codex_root),
                    conversation_id=sid,
                    title=title,
                    workspace=str(obj.get("cwd") or ""),
                    body=body,
                    full_path=str(idx_file),
                    updated_at=str(obj.get("updated_at") or _iso_from_mtime(idx_file)),
                )
                counts["sessions"] += 1
                if updated:
                    counts["updated"] += 1
        except OSError:
            pass

    hist_file = codex_root / "history.jsonl"
    if hist_file.is_file():
        try:
            lines = hist_file.read_text(encoding="utf-8", errors="replace").splitlines()
            grouped: dict[str, list[str]] = {}
            for line in lines:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                sid = str(obj.get("session_id") or "default")
                txt = str(obj.get("text") or "").strip()
                if txt:
                    grouped.setdefault(sid, []).append(txt)
            for sid, prompts in grouped.items():
                updated = store.upsert_history_item(
                    item_id=f"codex:hist:{sid}",
                    source_client="codex",
                    source_root=str(codex_root),
                    conversation_id=sid,
                    title=prompts[0][:140],
                    workspace="",
                    body="\n".join(prompts),
                    full_path=str(hist_file),
                    updated_at=_iso_from_mtime(hist_file),
                )
                counts["sessions"] += 1
                if updated:
                    counts["updated"] += 1
        except OSError:
            pass

    return counts


def index_single_conversation(
    store: BrainStore,
    *,
    conversation_id: str,
    transcript_path: Path | None = None,
    artifact_dir: Path | None = None,
    workspace: str = "",
) -> dict[str, int]:
    """Fast incremental index of a single active conversation (used by the Stop hook)."""
    counts = {"transcripts": 0, "artifacts": 0, "updated": 0}
    if not conversation_id:
        return counts

    title = conversation_id
    if transcript_path and transcript_path.is_file():
        first_user, text = _extract_transcript_text(transcript_path)
        if text:
            title = first_user or conversation_id
            updated = store.upsert_history_item(
                item_id=f"ag:.gemini:tr:{conversation_id}",
                source_client="antigravity",
                source_root=str(transcript_path.parent),
                conversation_id=conversation_id,
                title=title,
                workspace=workspace,
                body=text,
                full_path=str(transcript_path),
                updated_at=_iso_from_mtime(transcript_path),
            )
            counts["transcripts"] += 1
            if updated:
                counts["updated"] += 1

    if artifact_dir and artifact_dir.is_dir():
        for md in artifact_dir.glob("*.md"):
            if not md.is_file() or md.stat().st_size > 256_000:
                continue
            try:
                md_text = md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            updated = store.upsert_history_item(
                item_id=f"ag:.gemini:art:{conversation_id}:{md.name}",
                source_client="antigravity:artifact",
                source_root=str(artifact_dir),
                conversation_id=conversation_id,
                title=f"{title} / {md.name}",
                workspace=workspace,
                body=md_text,
                full_path=str(md),
                updated_at=_iso_from_mtime(md),
            )
            counts["artifacts"] += 1
            if updated:
                counts["updated"] += 1

    return counts


def index_single_project_root(store: BrainStore, root: Path) -> dict[str, int]:
    """Incrementally index docs inside a single project folder."""
    return index_project_roots(store, [str(root)])


def index_project_roots(store: BrainStore, project_roots: list[str]) -> dict[str, int]:
    """Index STATE.md, ARCHITECTURE.md, README.md, AGENTS.md, and GEMINI.md from project folders."""
    counts = {"docs": 0, "updated": 0}
    target_names = ("STATE.md", "ARCHITECTURE.md", "README.md", "AGENTS.md", "GEMINI.md")
    for root_str in project_roots:
        root = Path(root_str)
        if not root.is_dir():
            continue
        for fname in target_names:
            doc = root / fname
            if not doc.is_file() or doc.stat().st_size > 256_000:
                continue
            try:
                text = doc.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            updated = store.upsert_history_item(
                item_id=f"project:{root.name}:{fname}",
                source_client="project_doc",
                source_root=str(root),
                conversation_id="",
                title=f"{root.name} / {fname}",
                workspace=str(root),
                body=text,
                full_path=str(doc),
                updated_at=_iso_from_mtime(doc),
            )
            counts["docs"] += 1
            if updated:
                counts["updated"] += 1
    return counts


def sync_all(cfg: BrainConfig, store: BrainStore) -> dict[str, Any]:
    """Run incremental zero-token sync across all configured sources and Obsidian Vault."""
    report: dict[str, Any] = {"antigravity": {}, "codex": {}, "projects": {}, "vault": {}}
    for ag in cfg.antigravity_roots:
        report["antigravity"][ag] = index_antigravity_root(store, Path(ag))
    for cx in cfg.codex_roots:
        report["codex"][cx] = index_codex_root(store, Path(cx))
    report["exports"] = refresh_exports(cfg, store)
    report["projects"] = index_project_roots(store, cfg.project_roots)
    report["vault"] = sync_vault_to_store(store, cfg.vault_dir)
    from .vault import rebuild_dashboard

    store.set_meta("last_sync", utc_now())
    rebuild_dashboard(store, cfg.vault_dir)
    return report
