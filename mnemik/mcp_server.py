"""Local stdio memory service. No network clients."""

from __future__ import annotations

import json
import os
import sys
import threading
from typing import Any

from . import __version__, recall
from .config import load_config
from .indexer import sync_all
from .live import watch
from .store import BrainStore
from .vault import sync_vault_to_store

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "memory_search",
        "description": (
            "Kalıcı kişisel hafıza kayıtları, kurallar, mimari kararlar, hata çözümleri ve Obsidian notları üzerinde arama yapar. "
            "Emekliye ayrılmış (superseded/archived) kayıtları otomatik hariç tutar."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Arama sorgusu (Türkçe veya İngilizce)."},
                "kind": {
                    "type": "string",
                    "description": "İsteğe bağlı tür filtresi: rule | decision | fix | project | note",
                },
                "project": {"type": "string", "description": "İsteğe bağlı proje adı filtresi."},
                "limit": {"type": "integer", "description": "Azami sonuç sayısı (varsayılan 6)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_save",
        "description": (
            "Kısa ve net bir kural, mimari karar, hata çözümü veya proje notu kaydeder ve anında Obsidian Kasasına yansıtır. "
            "Eski bir kaydı geçersiz kılmak için supersedes=<eski_id> geçin."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Kısa ve açık başlık."},
                "body": {"type": "string", "description": "Özlü, gerçeklere dayalı içerik."},
                "kind": {
                    "type": "string",
                    "description": "rule | decision | fix | project | note (varsayılan: note)",
                },
                "project": {"type": "string", "description": "İsteğe bağlı proje adı."},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "İsteğe bağlı etiketler.",
                },
                "supersedes": {
                    "type": "string",
                    "description": "Bu kaydın yerine geçtiği eski hafıza ID'si.",
                },
            },
            "required": ["title", "body"],
        },
    },
    {
        "name": "history_search",
        "description": (
            "Yakın tarihli sohbetleri ara. Arşiv ve Takeout için deep kullan. "
            "Boş sorgu son bölümleri getirir. İstemci seçimi için source_client kullan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Aranacak konu, proje veya anahtar kelime."},
                "source_client": {
                    "type": "string",
                    "description": "Arşiv dahil belirli kaynak: codex, antigravity, google_search, google_ai_mode, gemini_web, project_doc, text_archive",
                },
                "limit": {"type": "integer", "description": "Azami sonuç sayısı (varsayılan 6)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "brain_sync",
        "description": ("Kayıtlı Takeout dahil yerel dosyaları yeniler ve durum bilgisi döndürür."),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


for spec in TOOLS_SPEC:
    if spec["name"].endswith("_search"):
        spec["inputSchema"]["properties"].update(
            {
                "deep": {"type": "boolean", "description": "Yalnızca istenirse soğuk arşivi dahil et."},
                "detail": {"type": "boolean", "description": "Odaklı arama için daha uzun alıntı ver."},
            }
        )


class MnemikMCPServer:
    """Minimal, rock-solid JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self) -> None:
        self.cfg = load_config()
        self.store = BrainStore(self.cfg.db_path, self.cfg.notes_dir, self.cfg.vault_dir)

    def handle_tool_call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if (self.cfg.home / "disabled").exists() or not self.cfg.home.is_dir():
            raise ValueError("Mnemik disconnected")
        detail = args.get("detail") is True
        if name == "memory_search":
            sync_vault_to_store(self.store, self.cfg.vault_dir)
            rows = self.store.search_memories(
                str(args.get("query", "")),
                kind=str(args.get("kind", "")),
                project=str(args.get("project", "")),
                deep=args.get("deep") is True,
                limit=int(args.get("limit", 6)),
            )
            return recall.compact(rows, detail, 4000 if detail else 1800)

        if name == "memory_save":
            rec = self.store.save_memory(
                title=str(args.get("title", "")).strip(),
                body=str(args.get("body", "")).strip(),
                kind=str(args.get("kind", "note")),
                project=str(args.get("project", "")),
                tags=args.get("tags") if isinstance(args.get("tags"), list) else [],
                supersedes=str(args.get("supersedes", "")),
            )
            return {
                "saved": True,
                "id": rec["id"],
                "possible_conflicts": rec["possible_conflicts"],
                "retired": rec["retired"],
            }

        if name == "history_search":
            rows = self.store.search_history(
                str(args.get("query", "")),
                source_client=str(args.get("source_client", "")),
                deep=args.get("deep") is True,
                limit=int(args.get("limit", 6)),
            )
            return recall.compact(rows, detail, 4000 if detail else 1800)

        if name == "brain_sync":
            self.cfg = load_config(self.cfg.home)
            sync_report = sync_all(self.cfg, self.store)
            return {"sync": sync_report, "stats": self.store.stats()}

        raise ValueError(f"Unknown tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        if req_id is None:
            return None

        if method == "initialize":
            proto = params.get("protocolVersion") or "2024-11-05"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mnemik", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}

        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                result_obj = self.handle_tool_call(tool_name, tool_args)
                rendered = json.dumps(result_obj, ensure_ascii=False)
                recall.meter(self.store, "mcp:" + tool_name, len(rendered))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": rendered}],
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001
                rendered = json.dumps(result_obj, ensure_ascii=False)
                recall.meter(self.store, "mcp:" + tool_name, len(rendered))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def run_stdio(self) -> None:
        stop = threading.Event()
        thread = threading.Thread(target=watch, args=(self.cfg, self.store, stop), daemon=True)
        if self.cfg.watch and not os.getenv("MNEMIK_PROBE"):
            import time

            self.store.set_meta("mcp_started", str(time.time()))
            thread.start()
        try:
            self._listen()
        finally:
            stop.set()
            if thread.is_alive():
                thread.join(timeout=2)

    def _listen(self):
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
