"""Unit and integration tests for OmniBrain."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from omnibrain.config import BrainConfig
from omnibrain.hooks import handle_pre_invocation, handle_stop
from omnibrain.indexer import index_antigravity_root, index_codex_root, index_project_roots
from omnibrain.installer import (
    install_antigravity,
    install_antigravity_hooks,
    install_codex,
    install_global_memory_rule,
    uninstall_antigravity,
    uninstall_antigravity_hooks,
    uninstall_codex,
)
from omnibrain.mcp_server import OmniBrainMCPServer
from omnibrain.store import BrainStore
from omnibrain.textnorm import build_fts_query, fold_tr, stem_token
from omnibrain.vault import (
    DASHBOARD_NAME,
    INBOX_FOLDER,
    export_all_memories_to_vault,
    register_obsidian_vault,
    sync_vault_to_store,
)


class OmniBrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault_dir = self.root / "vault"
        self.store = BrainStore(self.root / "memory.sqlite3", self.root / "notes", self.vault_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_turkish_normalization_and_stemming(self) -> None:
        self.assertEqual(fold_tr("İstanbul Şehir Öğrenci"), "istanbul sehir ogrenci")
        self.assertEqual(stem_token("notlarindan"), "not")
        self.assertEqual(stem_token("ornekleri"), "ornek")
        q = build_fts_query("Hafıza notlarından proje kuralları")
        self.assertIn("hafiza", q)
        self.assertIn("not", q)

    def test_memory_save_search_and_supersedes(self) -> None:
        old = self.store.save_memory(
            title="Deploy hedefi",
            body="Uygulama Vercel üzerinde çalışıyor.",
            kind="decision",
            project="web-app",
            tags=["deploy", "vercel"],
        )
        new = self.store.save_memory(
            title="Deploy hedefi güncellendi",
            body="Uygulama Cloudflare Workers üzerine taşındı.",
            kind="decision",
            project="web-app",
            tags=["deploy", "cloudflare"],
            supersedes=old["id"],
        )
        self.assertEqual(new["retired"], [old["id"]])

        hits = self.store.search_memories("deploy", project="web-app")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], new["id"])

        all_hits = self.store.search_memories("deploy", project="web-app", include_retired=True)
        self.assertEqual(len(all_hits), 2)

    def test_antigravity_and_codex_indexers(self) -> None:
        # Synthetic archived Antigravity root
        ag = self.root / ".gemini_archive" / "antigravity"
        (ag / "brain" / "conv-1" / ".system_generated" / "logs").mkdir(parents=True)
        db = ag / "conversation_summaries.db"
        con = sqlite3.connect(str(db))
        con.execute(
            "CREATE TABLE conversation_summaries (conversation_id text, title text, preview text, workspace_uris text, last_modified_time text)"
        )
        con.execute(
            "INSERT INTO conversation_summaries VALUES ('conv-1', 'DaVinci Otomasyon', 'video render pipeline', '[\"file:///D:/video\"]', '2026-12-01T10:00:00Z')"
        )
        con.commit()
        con.close()

        tr = ag / "brain" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
        tr.write_text(
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nDaVinci ses senkron hatasını çöz\n</USER_REQUEST>"}) + "\n",
            encoding="utf-8",
        )
        (ag / "brain" / "conv-1" / "plan.md").write_text("# Render Plan\nFFmpeg + DaVinci Python API", encoding="utf-8")

        ag_counts = index_antigravity_root(self.store, ag)
        self.assertEqual(ag_counts["summaries"], 1)
        self.assertEqual(ag_counts["transcripts"], 1)
        self.assertEqual(ag_counts["artifacts"], 1)

        # Synthetic Codex root
        cx = self.root / ".codex"
        cx.mkdir()
        (cx / "session_index.jsonl").write_text(
            json.dumps({"id": "cx-1", "thread_name": "Binance Scalp Terminal", "cwd": "C:/src/scalp"}) + "\n",
            encoding="utf-8",
        )
        cx_counts = index_codex_root(self.store, cx)
        self.assertEqual(cx_counts["sessions"], 1)

        # Synthetic project doc
        proj = self.root / "my-proj"
        proj.mkdir()
        (proj / "STATE.md").write_text("# STATE\nPCB gerber üretimi tamamlandı.", encoding="utf-8")
        p_counts = index_project_roots(self.store, [str(proj)])
        self.assertEqual(p_counts["docs"], 1)

        # Verify searches
        self.assertTrue(len(self.store.search_history("DaVinci ses senkron")) >= 1)
        self.assertTrue(len(self.store.search_history("Binance Scalp")) >= 1)
        self.assertTrue(len(self.store.search_history("PCB gerber")) >= 1)

    def test_mcp_protocol_roundtrip(self) -> None:
        srv = OmniBrainMCPServer()
        srv.cfg = BrainConfig(home=self.root)
        srv.store = self.store

        init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "omnibrain")

        list_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertEqual(tool_names, ["memory_search", "memory_save", "history_search", "bg_chat", "brain_sync"])

        save_resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "memory_save", "arguments": {"title": "Test kural", "body": "PowerShell 5.1 kullan", "kind": "rule"}},
        })
        self.assertFalse(save_resp["result"]["isError"])

        search_resp = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "memory_search", "arguments": {"query": "PowerShell"}},
        })
        payload = json.loads(search_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["count"], 1)

    def test_installer_idempotent_and_uninstall(self) -> None:
        ag_cfg = self.root / "mcp_config.json"
        cx_cfg = self.root / "config.toml"
        cx_cfg.write_text('model = "gpt-6.3-astra"\n', encoding="utf-8")

        install_antigravity(ag_cfg, self.root)
        install_antigravity(ag_cfg, self.root)
        parsed = json.loads(ag_cfg.read_text(encoding="utf-8"))
        self.assertIn("omnibrain", parsed["mcpServers"])

        install_codex(cx_cfg, self.root)
        install_codex(cx_cfg, self.root)
        toml_text = cx_cfg.read_text(encoding="utf-8")
        self.assertEqual(toml_text.count("[mcp_servers.omnibrain]"), 1)
        self.assertIn('model = "gpt-6.3-astra"', toml_text)

        uninstall_antigravity(ag_cfg)
        self.assertNotIn("omnibrain", json.loads(ag_cfg.read_text(encoding="utf-8"))["mcpServers"])
        uninstall_codex(cx_cfg)
        self.assertNotIn("[mcp_servers.omnibrain]", cx_cfg.read_text(encoding="utf-8"))

        # Hooks and rules installer idempotency
        hooks_cfg = self.root / "hooks.json"
        install_antigravity_hooks(hooks_cfg, self.root)
        install_antigravity_hooks(hooks_cfg, self.root)
        hdata = json.loads(hooks_cfg.read_text(encoding="utf-8"))
        self.assertIn("omnibrain-memory", hdata)
        self.assertTrue(hdata["omnibrain-memory"]["enabled"])
        uninstall_antigravity_hooks(hooks_cfg)
        self.assertNotIn("omnibrain-memory", json.loads(hooks_cfg.read_text(encoding="utf-8")))

        gemini_md = self.root / "GEMINI.md"
        gemini_md.write_text("# User Rules\nKeep it clean.\n", encoding="utf-8")
        install_global_memory_rule(gemini_md)
        install_global_memory_rule(gemini_md)
        gtext = gemini_md.read_text(encoding="utf-8")
        self.assertEqual(gtext.count("BEGIN OMNIBRAIN MEMORY"), 1)
        self.assertIn("# User Rules", gtext)

    def test_obsidian_two_way_vault_sync_and_registration(self) -> None:
        self.store.save_memory(
            title="Cloudflare DNS",
            body="Use Cloudflare Pages for zero-cost static hosting.",
            kind="decision",
            project="agency-engine",
            tags=["cloudflare", "hosting"],
        )
        # Dashboard & project hub generated automatically
        self.assertTrue((self.vault_dir / DASHBOARD_NAME).is_file())
        self.assertTrue((self.vault_dir / "04-Projects" / "Project - agency-engine.md").is_file())

        # User creates a manual note in Obsidian 06-Inbox/
        inbox_note = self.vault_dir / INBOX_FOLDER / "Klima Nisi.md"
        inbox_note.write_text("# Klima Servisi Fikri\nTeklif formu + Google Harita paketi 12000 TL.\n", encoding="utf-8")

        rep = sync_vault_to_store(self.store, self.vault_dir)
        self.assertEqual(rep["imported"], 1)

        hits = self.store.search_memories("Klima Servisi Google Harita")
        self.assertEqual(len(hits), 1)
        self.assertIn("12000 TL", hits[0]["body"])

        # Re-export must NOT duplicate the user's inbox note into 05-Notes
        export_all_memories_to_vault(self.store, self.vault_dir)
        self.assertEqual(len(list((self.vault_dir / "05-Notes").glob("*.md"))), 0)

        # Register vault idempotently in synthetic obsidian.json
        obs_cfg = self.root / "obsidian.json"
        r1 = register_obsidian_vault(self.vault_dir, config_path=obs_cfg)
        r2 = register_obsidian_vault(self.vault_dir, config_path=obs_cfg)
        self.assertEqual(r1["status"], "registered")
        self.assertEqual(r2["status"], "already_registered")

    def test_zero_idle_hooks_recall_dedup_and_stop(self) -> None:
        cfg = BrainConfig(home=self.root, max_inject_chars=900)
        self.store.save_memory(
            title="WhatsApp Limit Kurali",
            body="Gunde 20-30 soguk mesajdan fazlasini atma, hesap kisitlanir.",
            kind="rule",
            project="outreach",
            tags=["whatsapp", "outreach"],
        )
        art_dir = self.root / "artifacts"
        art_dir.mkdir()

        # 1. invocationNum != 0 -> zero injection
        res_skip_round = handle_pre_invocation(
            {"invocationNum": 2, "lastUserInput": "WhatsApp mesaj limiti", "conversationId": "c1", "artifactDirectoryPath": str(art_dir)},
            cfg=cfg,
            store=self.store,
        )
        self.assertEqual(res_skip_round, {})

        # 2. Trivial prompt -> zero injection
        res_trivial = handle_pre_invocation(
            {"invocationNum": 0, "lastUserInput": "tamam", "conversationId": "c1", "artifactDirectoryPath": str(art_dir)},
            cfg=cfg,
            store=self.store,
        )
        self.assertEqual(res_trivial, {})

        # 3. Relevant prompt -> strict PreInvocationHookResult with recall
        res_hit = handle_pre_invocation(
            {"invocationNum": 0, "lastUserInput": "WhatsApp limiti neydi?", "conversationId": "c1", "artifactDirectoryPath": str(art_dir)},
            cfg=cfg,
            store=self.store,
        )
        self.assertIn("injectSteps", res_hit)
        msg = res_hit["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("WhatsApp Limit Kurali", msg)

        # 4. Repeating same topic in same conversation -> deduplicated (zero repeat bloat)
        res_dup = handle_pre_invocation(
            {"invocationNum": 0, "lastUserInput": "WhatsApp limiti neydi?", "conversationId": "c1", "artifactDirectoryPath": str(art_dir)},
            cfg=cfg,
            store=self.store,
        )
        self.assertEqual(res_dup, {})

        # 5. Stop hook indexes active transcript & allows stop
        tr = self.root / "transcript.jsonl"
        tr.write_text(
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>Obsidian entegrasyonu</USER_REQUEST>"}) + "\n",
            encoding="utf-8",
        )
        stop_res = handle_stop(
            {
                "conversationId": "c-live",
                "transcriptPath": str(tr),
                "artifactDirectoryPath": str(art_dir),
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
            },
            cfg=cfg,
            store=self.store,
        )
        self.assertEqual(stop_res, {"decision": "allow"})
        self.assertTrue(len(self.store.search_history("Obsidian entegrasyonu")) >= 1)


if __name__ == "__main__":
    unittest.main()
