"""Unit and integration tests for Mnemik."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mnemik.config import BrainConfig
from mnemik.hooks import handle_pre_invocation, handle_stop
from mnemik.indexer import index_antigravity_root, index_codex_root, index_project_roots
from mnemik.installer import (
    install_antigravity,
    install_antigravity_hooks,
    install_claude,
    install_codex,
    install_memory_rule,
    uninstall_antigravity,
    uninstall_antigravity_hooks,
    uninstall_claude,
    uninstall_codex,
    uninstall_memory_rule,
)
from mnemik.mcp_server import MnemikMCPServer
from mnemik.store import BrainStore
from mnemik.takeout import import_takeout_path
from mnemik.textnorm import build_fts_query, fold_tr, stem_token
from mnemik.vault import (
    DASHBOARD_NAME,
    INBOX_FOLDER,
    export_all_memories_to_vault,
    is_vault_registered,
    register_obsidian_vault,
    sync_vault_to_store,
)


class MnemikTests(unittest.TestCase):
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

    def test_memory_save_search_supersedes_and_archive(self) -> None:
        old = self.store.save_memory(
            title="Deploy target",
            body="App runs on Vercel.",
            kind="decision",
            project="web-app",
            tags=["deploy", "vercel"],
        )
        new = self.store.save_memory(
            title="Deploy target updated",
            body="App migrated to Cloudflare Workers.",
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

        archived = self.store.archive_memory(new["id"])
        self.assertIsNotNone(archived)
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(len(self.store.search_memories("deploy", project="web-app")), 0)

    def test_indexers_and_query_centered_fts_snippet(self) -> None:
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

        # Put target keyword deep in the transcript (>1500 chars) to verify FTS5 snippet() extraction
        padding = "intro line filler text " * 90
        tr = ag / "brain" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
        tr.write_text(
            json.dumps({"type": "USER_INPUT", "content": f"<USER_REQUEST>\n{padding}\n</USER_REQUEST>"})
            + "\n"
            + json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "content": "Kritik cozum: DaVinci ses senkronizasyonunda 48kHz PCM kullan.",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        (ag / "brain" / "conv-1" / "plan.md").write_text(
            "# Render Plan\nFFmpeg + DaVinci Python API", encoding="utf-8"
        )

        ag_counts = index_antigravity_root(self.store, ag)
        self.assertEqual(ag_counts["summaries"], 1)
        self.assertEqual(ag_counts["transcripts"], 1)
        self.assertEqual(ag_counts["artifacts"], 1)

        cx = self.root / ".codex"
        cx.mkdir()
        (cx / "session_index.jsonl").write_text(
            json.dumps({"id": "cx-1", "thread_name": "Binance Scalp Terminal", "cwd": "C:/src/scalp"}) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(index_codex_root(self.store, cx)["sessions"], 1)

        proj = self.root / "my-proj"
        proj.mkdir()
        (proj / "STATE.md").write_text("# STATE\nPCB gerber üretimi tamamlandı.", encoding="utf-8")
        self.assertEqual(index_project_roots(self.store, [str(proj)])["docs"], 1)

        deep_hits = self.store.search_history("48kHz PCM", deep=True)
        self.assertTrue(len(deep_hits) >= 1)
        self.assertIn("48khz", deep_hits[0]["snippet"].lower())
        self.assertTrue(len(self.store.search_history("Binance Scalp")) >= 1)
        self.assertTrue(len(self.store.search_history("PCB gerber")) >= 1)

    def test_mcp_protocol_roundtrip(self) -> None:
        from unittest.mock import patch

        with patch.dict("os.environ", {"MNEMIK_HOME": str(self.root)}):
            srv = MnemikMCPServer()
        srv.cfg = BrainConfig(home=self.root)
        srv.store = self.store

        init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "mnemik")

        list_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertEqual(tool_names, ["memory_search", "memory_save", "history_search", "brain_sync"])

        save_resp = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "memory_save",
                    "arguments": {"title": "Test rule", "body": "Use PowerShell 5.1 syntax", "kind": "rule"},
                },
            }
        )
        self.assertFalse(save_resp["result"]["isError"])

        search_resp = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "memory_search", "arguments": {"query": "PowerShell"}},
            }
        )
        payload = json.loads(search_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["count"], 1)

    def test_installer_multi_client_hooks_and_rules_roundtrip(self) -> None:
        ag_cfg = self.root / "mcp_config.json"
        cx_cfg = self.root / "config.toml"
        cl_cfg = self.root / "claude.json"
        cx_cfg.write_text('model = "gpt-5.3"\n', encoding="utf-8")

        install_antigravity(ag_cfg, self.root)
        install_antigravity(ag_cfg, self.root)
        self.assertIn("mnemik", json.loads(ag_cfg.read_text(encoding="utf-8"))["mcpServers"])

        install_codex(cx_cfg, self.root)
        install_codex(cx_cfg, self.root)
        toml_text = cx_cfg.read_text(encoding="utf-8")
        self.assertEqual(toml_text.count("[mcp_servers.mnemik]"), 1)
        self.assertIn('model = "gpt-5.3"', toml_text)

        install_claude(cl_cfg, self.root)
        self.assertIn("mnemik", json.loads(cl_cfg.read_text(encoding="utf-8"))["mcpServers"])

        uninstall_antigravity(ag_cfg)
        self.assertNotIn("mnemik", json.loads(ag_cfg.read_text(encoding="utf-8"))["mcpServers"])
        uninstall_codex(cx_cfg)
        self.assertNotIn("[mcp_servers.mnemik]", cx_cfg.read_text(encoding="utf-8"))
        uninstall_claude(cl_cfg)
        self.assertNotIn("mnemik", json.loads(cl_cfg.read_text(encoding="utf-8"))["mcpServers"])

        hooks_cfg = self.root / "hooks.json"
        install_antigravity_hooks(hooks_cfg, self.root)
        install_antigravity_hooks(hooks_cfg, self.root)
        hdata = json.loads(hooks_cfg.read_text(encoding="utf-8"))
        self.assertIn("mnemik-memory", hdata)
        self.assertTrue(hdata["mnemik-memory"]["enabled"])
        uninstall_antigravity_hooks(hooks_cfg)
        self.assertNotIn("mnemik-memory", json.loads(hooks_cfg.read_text(encoding="utf-8")))

        agents_md = self.root / "AGENTS.md"
        agents_md.write_text("# Codex Rules\nBe concise.\n", encoding="utf-8")
        install_memory_rule("codex", agents_md)
        install_memory_rule("codex", agents_md)
        atext = agents_md.read_text(encoding="utf-8")
        self.assertEqual(atext.count("BEGIN MNEMIK MEMORY"), 1)
        self.assertIn("# Codex Rules", atext)
        uninstall_memory_rule("codex", agents_md)
        self.assertNotIn("BEGIN MNEMIK MEMORY", agents_md.read_text(encoding="utf-8"))

    def test_obsidian_two_way_sync_and_deleted_note_archiving(self) -> None:
        self.store.save_memory(
            title="Cloudflare DNS",
            body="Use Cloudflare Pages for zero-cost static hosting.",
            kind="decision",
            project="agency-engine",
            tags=["cloudflare", "hosting"],
        )
        self.assertTrue((self.vault_dir / DASHBOARD_NAME).is_file())
        self.assertTrue((self.vault_dir / "04-Projects" / "Project - agency-engine.md").is_file())

        inbox_note = self.vault_dir / INBOX_FOLDER / "Klima Nisi.md"
        inbox_note.write_text(
            "# Klima Servisi Fikri\nTeklif formu + Google Harita paketi 12000 TL.\n", encoding="utf-8"
        )

        rep = sync_vault_to_store(self.store, self.vault_dir)
        self.assertEqual(rep["imported"], 1)
        self.assertEqual(len(self.store.search_memories("Klima Servisi Google Harita")), 1)

        # Re-export must NOT duplicate user inbox notes into 05-Notes
        export_all_memories_to_vault(self.store, self.vault_dir)
        self.assertEqual(len(list((self.vault_dir / "05-Notes").glob("*.md"))), 0)

        # Deleting the note in Obsidian archives it cleanly on next sync
        inbox_note.unlink()
        rep_del = sync_vault_to_store(self.store, self.vault_dir)
        self.assertEqual(rep_del["archived"], 1)
        self.assertEqual(len(self.store.search_memories("Klima Servisi Google Harita")), 0)

        obs_cfg = self.root / "obsidian.json"
        r1 = register_obsidian_vault(self.vault_dir, config_path=obs_cfg)
        r2 = register_obsidian_vault(self.vault_dir, config_path=obs_cfg)
        self.assertEqual(r1["status"], "registered")
        self.assertEqual(r2["status"], "already_registered")
        self.assertTrue(is_vault_registered(self.vault_dir, config_path=obs_cfg))

    def test_zero_idle_hooks_recall_dedup_stop_and_explicit_remember(self) -> None:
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

        self.assertEqual(
            handle_pre_invocation(
                {
                    "invocationNum": 2,
                    "lastUserInput": "WhatsApp limiti",
                    "conversationId": "c1",
                    "artifactDirectoryPath": str(art_dir),
                },
                cfg=cfg,
                store=self.store,
            ),
            {},
        )
        self.assertEqual(
            handle_pre_invocation(
                {
                    "invocationNum": 0,
                    "lastUserInput": "tamam",
                    "conversationId": "c1",
                    "artifactDirectoryPath": str(art_dir),
                },
                cfg=cfg,
                store=self.store,
            ),
            {},
        )

        res_hit = handle_pre_invocation(
            {
                "invocationNum": 0,
                "lastUserInput": "WhatsApp limiti neydi?",
                "conversationId": "c1",
                "artifactDirectoryPath": str(art_dir),
            },
            cfg=cfg,
            store=self.store,
        )
        self.assertIn("injectSteps", res_hit)
        self.assertIn("WhatsApp Limit Kurali", res_hit["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Same topic in same conversation -> deduplicated
        self.assertEqual(
            handle_pre_invocation(
                {
                    "invocationNum": 0,
                    "lastUserInput": "WhatsApp limiti neydi?",
                    "conversationId": "c1",
                    "artifactDirectoryPath": str(art_dir),
                },
                cfg=cfg,
                store=self.store,
            ),
            {},
        )

        # Stop hook indexes active transcript AND captures explicit #kural / #remember with 0 LLM tokens
        tr = self.root / "transcript.jsonl"
        tr.write_text(
            json.dumps(
                {"type": "USER_INPUT", "content": "<USER_REQUEST>Obsidian entegrasyonu</USER_REQUEST>"}
            )
            + "\n",
            encoding="utf-8",
        )
        stop_res = handle_stop(
            {
                "conversationId": "c-live",
                "lastUserInput": "#kural: Tum API yanitlarinda UTF-8 kullan.",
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
        captured = self.store.search_memories("UTF-8 kullan", kind="rule")
        self.assertEqual(len(captured), 1)

    def test_takeout_json_html_time_gap_idempotency_and_digest(self) -> None:
        # Outer folder intentionally contains 'Gemini' to ensure Arama/AI Modu are never misclassified
        tdir = self.root / "Butun_Gemini_Verileri"
        g_dir = tdir / "Takeout2" / "Etkinliğim" / "Gemini Uygulamaları"
        a_dir = tdir / "Takeout2" / "Etkinliğim" / "AI Modu"
        s_dir = tdir / "Takeout2" / "Etkinliğim" / "Arama"
        h_dir = tdir / "Takeout4" / "Etkinliğim" / "Gemini Uygulamaları"
        for d in (g_dir, a_dir, s_dir, h_dir):
            d.mkdir(parents=True)

        # Two Gemini turns 10 minutes apart, then a third turn 8 hours later -> must split into 2 segments
        (g_dir / "Etkinliğim.json").write_text(
            json.dumps(
                [
                    {
                        "header": "Gemini Uygulamaları",
                        "title": "PLC ladder diyagrami nasil kurulur sorgusuna yanıt istendi",
                        "time": "2026-11-10T08:00:00Z",
                        "safeHtmlItem": [
                            {"html": "<p>Harika bir soru! TIA Portal OB1 icinde NO kontak kullanin.</p>"}
                        ],
                    },
                    {
                        "header": "Gemini Uygulamaları",
                        "title": "Zamanlayici TON blogu ekle sorgusuna yanıt istendi",
                        "time": "2026-11-10T08:10:00Z",
                        "safeHtmlItem": [
                            {
                                "html": "<p>TON blogunu PT=T#5S ile ayarlayin. API key: sk-secret1234567890abcd</p>"
                            }
                        ],
                    },
                    {
                        "header": "Gemini Uygulamaları",
                        "title": "Blender Eevee golge ayarlari sorgusuna yanıt istendi",
                        "time": "2026-11-10T16:30:00Z",
                        "safeHtmlItem": [{"html": "<p>Shadow pool boyutunu 512MB yapin.</p>"}],
                    },
                ]
            ),
            encoding="utf-8",
        )
        (a_dir / "Etkinliğim.json").write_text(
            json.dumps(
                [
                    {
                        "header": "AI Modu",
                        "title": "50 mbps upload hizi",
                        "time": "2026-11-12T06:00:00Z",
                        "safeHtmlItem": [
                            {
                                "html": "<p><strong>İsteminiz:</strong><br>50 mbps VDSL upload limiti</p><p><strong>Arama'nın yanıtı:</strong><br>Genellikle 8-15 Mbps arasindadir.</p>"
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )
        (s_dir / "Etkinliğim.json").write_text(
            json.dumps(
                [
                    {
                        "header": "Arama",
                        "title": "Google Arama sayfasını ziyaret ettiniz",
                        "time": "2026-11-11T10:00:00Z",
                    },
                    {"header": "Arama", "title": "youtube araması yaptınız", "time": "2026-11-11T10:01:00Z"},
                    {
                        "header": "Arama",
                        "title": "davinci resolve python api araması yaptınız",
                        "time": "2026-11-11T10:02:00Z",
                    },
                    {
                        "header": "Arama",
                        "title": "davinci resolve fusion script araması yaptınız",
                        "time": "2026-11-11T10:05:00Z",
                    },
                    {
                        "header": "Arama",
                        "title": "davinci resolve render preset json araması yaptınız",
                        "time": "2026-11-11T10:09:00Z",
                    },
                ]
            ),
            encoding="utf-8",
        )
        (h_dir / "Etkinliğim.html").write_text(
            '<html><body><div class="outer-cell mdl-cell"><div class="mdl-grid">'
            '<div class="header-cell"><p>Gemini Uygulamaları</p></div>'
            '<div class="content-cell mdl-typography--body-1">Remotion root dosyasi hatasi sorgusuna yanıt istendi<br>'
            "6 Ara 2026 12:42:26 GMT+03:00<br><p>Isimsiz suslu parantez dosyasini silin.</p></div>"
            "</div></div></body></html>",
            encoding="utf-8",
        )

        digest_dir = self.root / "digests"
        r1 = import_takeout_path(self.store, tdir, gap_hours=6.0, digest_dir=digest_dir)
        self.assertEqual(r1["indexed_by_source"]["gemini_web"], 3)
        self.assertEqual(r1["indexed_by_source"]["google_ai_mode"], 1)
        self.assertEqual(r1["indexed_by_source"]["google_search"], 1)
        self.assertEqual(r1["segments_updated"], 5)
        self.assertTrue((digest_dir / "digest_01.md").is_file())
        self.assertNotIn("sk-secret1234567890abcd", (digest_dir / "digest_01.md").read_text(encoding="utf-8"))

        # Second run must be 100% idempotent (0 updates)
        r2 = import_takeout_path(self.store, tdir, gap_hours=6.0)
        self.assertEqual(r2["segments_updated"], 0)
        self.assertTrue(len(self.store.search_history("TIA Portal TON", source_client="gemini_web")) >= 1)
        self.assertTrue(len(self.store.search_history("Remotion root", source_client="gemini_web")) >= 1)
        self.assertTrue(
            len(self.store.search_history("davinci resolve fusion", source_client="google_search")) >= 1
        )


class HookGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = BrainStore(self.root / "memory.sqlite3", self.root / "notes", self.root / "vault")
        self.cfg = BrainConfig(home=self.root, max_inject_chars=1200)
        self.ws_a = self.root / "proj_a"
        self.ws_b = self.root / "proj_b"
        self.ws_a.mkdir()
        self.ws_b.mkdir()
        for title, body, kind in [
            ("Havit mikrofon DSP cakismasi", "Havit H2002P mikrofon kisilmasi equalizer APO cakisiyor.", "fix"),
            ("Binance scalp terminal", "FastAPI websocket order flow tarayici.", "project"),
            ("Video render hatti", "Blender DaVinci ffmpeg nvenc render.", "project"),
            ("Obsidian kasa senkron", "Kasa notlari sqlite ile esitlenir.", "decision"),
            ("Parfum muadil fikri", "Evde muadil parfum uretimi dusuk sermaye.", "note"),
        ]:
            self.store.save_memory(title=title, body=body, kind=kind, project="t")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _turn(self, text: str, ws: Path, conv: str = "c1") -> dict:
        return handle_pre_invocation(
            {"invocationNum": 0, "lastUserInput": text, "conversationId": conv, "workspacePaths": [str(ws)], "initialNumSteps": 9},
            cfg=self.cfg,
            store=self.store,
        )

    def test_z_score_and_coverage_gate_blocks_coincidental_overlap(self) -> None:
        # One generic overlapping word must not trigger recall
        self.assertEqual(self._turn("bu hooklar tutarli degil render hakkinda ne dusunuyorsun", self.ws_a, "g1"), {})
        # Strong multi-concept match is injected
        hit = self._turn("Havit mikrofon DSP cakismasi nasil cozulmustu", self.ws_a, "g2")
        self.assertIn("Havit mikrofon", hit["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_brain_off_directive_scoped_to_workspace_and_conversation(self) -> None:
        q = "Havit mikrofon DSP cakismasi nasil cozulmustu"
        off = self._turn("Beyni kullanma, sifirdan ozgun bir motor yazalim", self.ws_a, "n1")
        self.assertIn("Beyin KAPALI", off["injectSteps"][0]["systemMessage"]["systemMessage"])
        # Same workspace + conversation: recall stays silent
        self.assertEqual(self._turn(q, self.ws_a, "n1"), {})
        # Different conversation: unaffected
        self.assertIn("injectSteps", self._turn(q, self.ws_a, "n2"))
        # Same conversation but a different folder: unaffected
        self.assertIn("injectSteps", self._turn(q, self.ws_b, "n1"))
        # Re-enable
        on = self._turn("beyni kullan", self.ws_a, "n1")
        self.assertIn("Beyin ACIK", on["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn(
            "injectSteps", self._turn("Binance scalp terminal FastAPI websocket nasil calisiyordu", self.ws_a, "n1")
        )


if __name__ == "__main__":
    unittest.main()
