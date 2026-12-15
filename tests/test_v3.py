import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mnemik import live, managed, recall
from mnemik.config import load_config
from mnemik.hooks import handle_pre_invocation
from mnemik.indexer import index_antigravity_root
from mnemik.mcp_server import MnemikMCPServer
from mnemik.store import BrainStore, utc_now
from mnemik.vault import sync_vault_to_store


class LocalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "USERPROFILE": str(self.root),
                "APPDATA": str(self.root),
                "MNEMIK_HOME": str(self.root / ".mnemik"),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.cfg = load_config()
        self.db = BrainStore(self.cfg.db_path)

    def test_clients_probe_idempotence_and_exact_restore(self):
        clients = list(managed.CLIENTS)
        paths = managed.targets(clients, obsidian=True)
        cx = paths["codex"]
        cx.parent.mkdir(parents=True)
        original = b'\xef\xbb\xbfmodel="local"\r\n# note\r\n'
        cx.write_bytes(original)
        for _ in range(2):
            managed.install(self.cfg, self.db, clients)
        self.assertEqual(cx.read_text().count("[mcp_servers.mnemik]"), 1)
        checks = managed.verify(self.cfg, clients)
        self.assertTrue(all(c["stdio"] for c in checks.values()), checks)
        before = cx.read_bytes()
        plan = managed.removal(self.cfg, None)
        self.assertEqual(before, cx.read_bytes())
        with self.assertRaises(ValueError):
            managed.removal(self.cfg, None, "wrong", "test")
        with self.assertRaises(ValueError):
            managed.removal(self.cfg, None, plan["confirmation"])
        managed.removal(self.cfg, None, plan["confirmation"], "test")
        self.assertEqual(cx.read_bytes(), original)
        self.assertFalse(paths["claude"].exists())
        self.assertTrue(self.cfg.db_path.exists())

    def test_concurrent_changes_and_retire(self):
        outside = self.root / "keep.md"
        outside.write_text("keep")
        managed.install(self.cfg, self.db, ["codex"], obsidian=False)
        path = self.root / ".codex/config.toml"
        plan = managed.removal(self.cfg, None, retire=True)
        with path.open("a") as f:
            f.write("\n[other]\nx=1\n")
        with self.assertRaises(ValueError):
            managed.removal(self.cfg, None, plan["confirmation"], "test", True)
        plan = managed.removal(self.cfg, None, retire=True)
        managed.removal(self.cfg, None, plan["confirmation"], "test", True)
        self.assertTrue((Path(plan["recoverable_at"]) / "memory.sqlite3").exists())
        self.assertIn("[other]", path.read_text())
        self.assertNotIn("mnemik", path.read_text())
        self.assertEqual(outside.read_text(), "keep")

    def test_malformed_preflight(self):
        path = self.root / ".claude.json"
        path.write_bytes(b"{bad")
        with self.assertRaises(ValueError):
            managed.install(self.cfg, self.db, ["codex", "claude"])
        self.assertEqual(path.read_bytes(), b"{bad")
        self.assertFalse((self.root / ".codex/config.toml").exists())

    def test_layers_relevance_and_conflicts(self):
        a = self.db.save_memory("Database backup", "snapshot", kind="decision", project="A")
        b = self.db.save_memory("Database backup", "off", kind="decision", project="A")
        self.assertIn(a["id"], b["possible_conflicts"])
        self.db.save_memory("Veritabani yedekleme", "snapshot", kind="project", project="B")
        self.assertTrue(recall.related(self.db, a["id"]))
        self.assertTrue(any(i["project"] == "A" for i in self.db.search_memories("yedekleme")))
        self.db.save_memory("coldmatch", "snapshot", tags=["cold"])
        self.assertFalse(self.db.search_memories("coldmatch"))
        self.assertTrue(self.db.search_memories("coldmatch", deep=True))
        self.db.save_memory("ordinary", "test")
        self.assertFalse(self.db.search_memories("ordinary", active_only=True))

    def test_history_age_and_search_isolation(self):
        for src, ts in [("google_search", utc_now()), ("codex", "2010-01-01T00:00:00Z")]:
            self.db.upsert_history_item(
                item_id=src,
                source_client=src,
                source_root="",
                conversation_id="",
                title="foo",
                workspace="",
                body="uniqueword",
                full_path="",
                updated_at=ts,
            )
        self.assertFalse(self.db.search_history("uniqueword"))
        self.assertEqual(len(self.db.search_history("uniqueword", deep=True)), 2)

    def test_transcript_tail_and_codex(self):
        ag = self.root / ".gemini/antigravity"
        transcript = ag / "brain/1/.system_generated/logs/transcript_full.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text(
            (json.dumps({"type": "USER_INPUT", "content": "lorem " * 200}) + "\n") * 37
            + json.dumps({"type": "USER_INPUT", "content": "endkeyword"})
        )
        index_antigravity_root(self.db, ag)
        self.assertTrue(self.db.search_history("endkeyword"))
        p = self.root / "session.jsonl"
        p.write_text(
            "\n".join(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": role,
                            "content": [{"type": "input_text", "text": word}],
                        },
                    }
                )
                for role, word in [("user", "rolloutkeyword"), ("developer", "excludedkeyword")]
            )
        )
        self.assertTrue(live.index_rollout(self.db, self.root, p))
        self.assertFalse(live.index_rollout(self.db, self.root, p))
        self.assertTrue(self.db.search_history("rolloutkeyword"))
        self.assertFalse(self.db.search_history("excludedkeyword"))

    def test_text_archive_cold_only(self):
        from mnemik.archive import import_text

        src = self.root / "data"
        src.mkdir()
        (src / "clip.srt").write_text("subtitleword")
        (src / "audio.wav").write_text("ignoredword")
        self.assertEqual(import_text(self.db, src)["changed"], 1)
        self.assertEqual(import_text(self.db, src)["changed"], 0)
        self.assertFalse(self.db.search_history("subtitleword"))
        self.assertTrue(self.db.search_history("subtitleword", deep=True))
        self.assertFalse(self.db.search_history("ignoredword", deep=True))

    def test_archive_cannot_be_reactivated_by_mirror(self):
        rec = self.db.save_memory("oldrecord", "body")
        sync_vault_to_store(self.db, self.cfg.vault_dir)
        self.db.archive_memory(rec["id"])
        self.db.set_vault_hashes({})
        sync_vault_to_store(self.db, self.cfg.vault_dir)
        self.assertFalse(self.db.search_memories("oldrecord"))

    def test_no_network_for_local_operations(self):
        with patch("socket.socket", side_effect=AssertionError("network disabled")):
            srv = MnemikMCPServer()
            srv.handle_tool_call("memory_save", {"title": "offline", "body": "fixture"})
            self.assertEqual(srv.handle_tool_call("memory_search", {"query": "offline"})["count"], 1)
            srv.handle_tool_call("brain_sync", {})
            self.assertEqual(srv.handle_tool_call("history_search", {"query": "offline"})["count"], 0)

    def test_caps_and_counter(self):
        self.cfg.max_inject_chars = 200
        self.db.save_memory("longtitle" * 100, "xx" * 10000, kind="rule", mirror_to_vault=False)
        result = handle_pre_invocation(
            {"lastUserInput": "longtitle", "conversationId": "test"}, cfg=self.cfg, store=self.db
        )
        self.assertLessEqual(len(result["injectSteps"][0]["systemMessage"]["systemMessage"]), 200)
        srv = MnemikMCPServer()
        r = srv.handle_request(
            {
                "id": 1,
                "method": "tools/call",
                "params": {"name": "memory_search", "arguments": {"query": "longtitle"}},
            }
        )
        self.assertFalse(r["result"]["isError"])
        self.assertLessEqual(len(r["result"]["content"][0]["text"]), 1800)
        self.assertEqual(len(recall.usage(self.db)), 2)

    def test_watch_and_snapshot(self):
        stop = threading.Event()
        thread = threading.Thread(target=live.watch, args=(self.cfg, self.db, stop))
        thread.start()
        try:
            note = self.cfg.vault_dir / "inbox.md"
            note.write_text("# Check\nwatchme")
            for i in range(50):
                if self.db.search_memories("watchme"):
                    break
                time.sleep(0.1)
            self.assertTrue(self.db.search_memories("watchme"))
            self.assertFalse(self.db.meta("watch_error"))
        finally:
            stop.set()
            thread.join(5)
        db = sqlite3.connect(live.snapshot(self.db, True))
        try:
            self.assertEqual(db.execute("pragma quick_check").fetchone()[0], "ok")
        finally:
            db.close()

    def test_vault_unsafe_frontmatter(self):
        (self.cfg.vault_dir / "bad.md").write_text("---\nid: ../../escape\n---\nmalicious")
        sync_vault_to_store(self.db, self.cfg.vault_dir)
        self.assertFalse((self.cfg.home / "escape.md").exists())
