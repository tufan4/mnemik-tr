"""Run a single local watcher while at least one MCP host is connected."""

import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .config import load_config
from .store import utc_now
from .takeout import TARGET_FILENAMES, import_takeout_path, redact_sensitive
from .vault import sync_vault_to_store


def stamp(paths):
    h = hashlib.sha256()
    for p in sorted(paths):
        if p.is_file() and not p.is_symlink():
            stat = p.stat()
            h.update(f"{p}:{stat.st_size}:{stat.st_mtime_ns}".encode())
    return h.hexdigest()


def export_stamp(path):
    files = (
        [path]
        if path.is_file()
        else (p for p in path.rglob("*") if p.name.lower() in TARGET_FILENAMES or p.suffix.lower() == ".zip")
    )
    return stamp(files)


def refresh_exports(cfg, store):
    reports = []
    for name in cfg.takeout_roots:
        path = Path(name)
        if not path.exists():
            reports.append({"missing": name})
            continue
        key = "export:" + str(path)
        sig = export_stamp(path)
        if store.meta(key) != sig:
            report = import_takeout_path(store, path)
            reports.append(report)
            if report["scanned_files"]:
                store.set_meta(key, sig)
    return reports


def index_rollout(store, root, path):
    """Only message text. Ignore tools, images, system and developer instructions."""
    key = "rollout:" + str(path)
    sig = stamp([path])
    if store.meta(key) == sig:
        return False
    parts = []
    sid, workspace, last = path.stem[-36:], "", ""
    with path.open("rb") as stream:
        for line in stream:
            if len(line) > 4_000_000 or not (b'"message"' in line[:1024] or b'"session_meta"' in line[:128]):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            msg = obj.get("payload") or {}
            if obj.get("type") == "session_meta":
                sid, workspace = msg.get("id") or sid, msg.get("cwd") or ""
                continue
            if obj.get("type") != "response_item" or msg.get("type") != "message":
                continue
            role = msg.get("role")
            if role != "user" and not (role == "assistant" and msg.get("phase") in (None, "final_answer")):
                continue
            content = " ".join(
                str(p.get("text", ""))
                for p in msg.get("content", [])
                if isinstance(p, dict) and p.get("type") in ("input_text", "output_text")
            ).strip()
            if not content or content.startswith(
                ("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>")
            ):
                continue
            parts.append(f"[{role}] " + redact_sensitive(content[:3200]))
            last = obj.get("timestamp") or last
    change = False
    if parts:
        change = store.upsert_history_item(
            item_id=f"codex:rollout:{sid}",
            source_client="codex",
            source_root=str(root),
            conversation_id=sid,
            title=parts[0][:140],
            workspace=workspace,
            body="\n".join(parts),
            full_path=str(path),
            updated_at=last or utc_now(),
        )
    store.set_meta(key, sig)
    return change


def snapshot(store, force=False):
    """Three rotating UTC daily SQLite backups. No automatic removal of user notes."""
    day = datetime.now(UTC).date()
    folder = store.db_path.parent / "backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    out = folder / f"daily-{day.toordinal() % 3}.sqlite3"
    if not force and out.is_file() and datetime.fromtimestamp(out.stat().st_mtime, UTC).date() == day:
        return str(out)
    tmp = folder / f"tmp-{os.getpid()}-{threading.get_ident()}.sqlite3"
    with store._connect() as src, closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Backup verification failed")
    os.replace(tmp, out)
    return str(out)


@contextmanager
def leader(home):
    """OS releases the lock automatically if the host exits."""
    with (home / "watch.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def watch(cfg, store, stop, bridge=False):
    from .indexer import index_antigravity_root, index_codex_root, index_project_roots

    start = time.time()
    previous = {}
    due = {}
    while not stop.is_set() and cfg.home.is_dir():
        if (cfg.home / "disabled").exists():
            return
        if bridge and float(store.meta("mcp_started") or 0) >= start:
            return
        with leader(cfg.home) as elected:
            if not elected:
                stop.wait(3)
                continue
            while not stop.is_set() and cfg.home.is_dir():
                try:
                    if bridge and float(store.meta("mcp_started") or 0) >= start:
                        return
                    if (cfg.home / "disabled").exists():
                        return
                    now = time.monotonic()
                    if now >= due.get("settings", 0):
                        cfg = load_config(cfg.home)
                        if not cfg.watch:
                            return
                        due["settings"] = now + 10
                    sig = stamp(cfg.vault_dir.rglob("*.md"))
                    if previous.get("vault") != sig:
                        sync_vault_to_store(store, cfg.vault_dir)
                        previous["vault"] = sig
                    if now >= due.get("sources", 0):
                        due["sources"] = now + 15
                        for root in map(Path, cfg.codex_roots):
                            files = [
                                root / "session_index.jsonl",
                                root / "history.jsonl",
                                *(root / "sessions").rglob("*.jsonl"),
                            ]
                            sig = stamp(files)
                            if previous.get(root) != sig:
                                index_codex_root(store, root)
                                previous[root] = sig
                        for root in map(Path, cfg.antigravity_roots):
                            files = [
                                root / "conversation_summaries.db",
                                root / "conversation_summaries.db-wal",
                                *(root / "brain").glob("*/.system_generated/logs/transcript*.jsonl"),
                                *(root / "brain").glob("*/*.md"),
                            ]
                            sig = stamp(files)
                            if previous.get(root) != sig:
                                index_antigravity_root(store, root)
                                previous[root] = sig
                        index_project_roots(store, cfg.project_roots)
                    if now >= due.get("backup", 0):
                        due["backup"] = now + 300
                        snapshot(store)
                    if now >= due.get("exports", 0):
                        due["exports"] = now + 60
                        refresh_exports(cfg, store)
                    if now >= due.get("heartbeat", 0):
                        store.set_meta("watch", utc_now())
                        due["heartbeat"] = now + 15
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    sqlite3.Error,
                ) as exc:
                    try:
                        store.set_meta("watch_error", utc_now() + " " + type(exc).__name__)
                    except sqlite3.Error:
                        return
                    stop.wait(3)
                stop.wait(1)
