"""Command-line interface for Mnemik."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .hooks import run_hook_cli
from .indexer import sync_all
from .installer import (
    inspect_install_status,
    install_clients,
    install_obsidian_vault,
    uninstall_antigravity,
    uninstall_antigravity_hooks,
    uninstall_claude,
    uninstall_codex,
    uninstall_memory_rule,
)
from .mcp_server import MnemikMCPServer
from .store import BrainStore
from .takeout import import_takeout_path
from .vault import export_all_memories_to_vault, sync_vault_to_store


def _print_json(data: object) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mnemik",
        description="Sıfır boşta tüketimli, kota dostu yerel hafıza, çift yönlü Obsidian Kasası ve çoklu ajan bağlam motoru.",
    )
    parser.add_argument("--version", action="version", version=f"mnemik {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sync", help="Antigravity, Codex, proje dokümanları ve Obsidian Kasasını artımlı indeksle.")
    sub.add_parser("doctor", help="Sistem sağlığı, kayıt durumları, kural bütçesi ve keşfedilen kaynakları denetle.")
    sub.add_parser("mcp", help="JSON-RPC 2.0 MCP stdio sunucusunu çalıştır.")

    p_search = sub.add_parser("search", help="Kayıtlı hafıza, kural ve kararlarda ara.")
    p_search.add_argument("query", nargs="*", help="Arama sorgusu")
    p_search.add_argument("--kind", default="", help="rule | decision | fix | project | note")
    p_search.add_argument("--project", default="", help="Proje filtresi")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--include-retired", action="store_true")

    p_list = sub.add_parser("list", help="Kayıtlı hafıza girdilerini listele.")
    p_list.add_argument("--kind", default="", help="rule | decision | fix | project | note")
    p_list.add_argument("--project", default="", help="Proje filtresi")
    p_list.add_argument("--status", default="active", choices=["active", "superseded", "archived", "all"])
    p_list.add_argument("--limit", type=int, default=30)

    p_forget = sub.add_parser("forget", help="Verilen ID'li hafıza kaydını arşivle.")
    p_forget.add_argument("id", help="Arşivlenecek kayıt ID'si")

    p_hist = sub.add_parser("history", help="Geçmiş Antigravity/Codex sohbetlerinde ve artifact'larda ara.")
    p_hist.add_argument("query", nargs="*", help="Arama sorgusu")
    p_hist.add_argument("--source", default="", help="Kaynak filtresi")
    p_hist.add_argument("--limit", type=int, default=8)

    p_save = sub.add_parser("save", help="Yapılandırılmış hafıza/kural/karar kaydet.")
    p_save.add_argument("--title", required=True)
    p_save.add_argument("--body", required=True)
    p_save.add_argument("--kind", default="note", choices=["rule", "decision", "fix", "project", "note"])
    p_save.add_argument("--project", default="")
    p_save.add_argument("--tags", default="", help="Virgülle ayrılmış etiketler")
    p_save.add_argument("--supersedes", default="", help="Emekliye ayrılacak eski kayıt ID'si")

    p_proj = sub.add_parser("add-project", help="Harici proje klasörünü salt-okunur doküman indeksine ekle.")
    p_proj.add_argument("path", help="Proje klasör yolu")

    p_inst = sub.add_parser("install", help="Global MCP sunucusu, sıfır boşta tüketimli hook'lar, kurallar ve Obsidian Kasası kur.")
    p_inst.add_argument(
        "--clients",
        nargs="+",
        default=["antigravity", "codex"],
        choices=["antigravity", "codex", "claude"],
    )
    p_inst.add_argument("--no-hooks", action="store_true", help="Antigravity yaşam döngüsü hook kurulumunu atla.")
    p_inst.add_argument("--no-obsidian", action="store_true", help="Obsidian Kasa kaydını atla.")
    p_inst.add_argument("--rules", action="store_true", help="İstemci kural dosyalarına kısa Mnemik protokolünü ekle.")

    p_uninst = sub.add_parser("uninstall", help="Global MCP, hook ve kural kayıtlarını kaldır.")
    p_uninst.add_argument(
        "--clients",
        nargs="+",
        default=["antigravity", "codex"],
        choices=["antigravity", "codex", "claude"],
    )
    p_uninst.add_argument("--keep-hooks", action="store_true", help="Antigravity hook kayıtlarını koru.")
    p_uninst.add_argument("--keep-rules", action="store_true", help="İstemci global hafıza kurallarını koru.")

    p_hook = sub.add_parser("hook", help="Stdin'den JSON okuyarak Antigravity yaşam döngüsü hook'unu çalıştır.")
    p_hook.add_argument("event", choices=["pre-invocation", "stop"])

    p_vault = sub.add_parser("vault", help="Çift yönlü Obsidian Kasasını yönet.")
    p_vault.add_argument("action", choices=["sync", "export", "register", "path"])

    p_takeout = sub.add_parser(
        "import-takeout",
        help="Google Takeout (Gemini, AI Modu, Arama) verilerini artımlı olarak FTS5 geçmişine aktar.",
    )
    p_takeout.add_argument("path", help="Takeout dışa aktarımlarını içeren klasör, JSON, HTML veya ZIP yolu")
    p_takeout.add_argument("--gap-hours", type=float, default=6.0, help="Konu segmenti bölme zaman boşluğu (saat, varsayılan: 6.0)")
    p_takeout.add_argument("--digest-dir", default="", help="İsteğe bağlı 30-40 KB sıkıştırılmış özet paket klasörü")

    args = parser.parse_args(argv)

    if args.cmd == "mcp":
        MnemikMCPServer().run_stdio()
        return 0

    if args.cmd == "hook":
        return run_hook_cli(args.event)

    cfg = load_config()
    store = BrainStore(cfg.db_path, cfg.notes_dir, cfg.vault_dir)

    if args.cmd == "sync":
        report = sync_all(cfg, store)
        _print_json({"sync": report, "stats": store.stats()})
        return 0

    if args.cmd == "doctor":
        st = store.stats()
        inst = inspect_install_status(cfg.vault_dir)
        warnings: list[str] = []
        if st["active_rules_chars"] > 8000:
            warnings.append(
                f"Active rules total {st['active_rules_chars']} chars (>8000). Retire stale rules to avoid context bloat."
            )
        if not cfg.antigravity_roots and not cfg.codex_roots:
            warnings.append("No Antigravity or Codex history directories discovered.")
        if not any((inst["antigravity_mcp"], inst["codex_mcp"], inst["claude_mcp"])):
            warnings.append("No AI client MCP registration detected. Run `python -m mnemik install`.")
        _print_json({
            "version": __version__,
            "home": str(cfg.home),
            "config": cfg.to_dict(),
            "registrations": inst,
            "stats": st,
            "warnings": warnings,
            "healthy": len(warnings) == 0,
        })
        return 0

    if args.cmd == "search":
        sync_vault_to_store(store, cfg.vault_dir)
        q = " ".join(args.query).strip()
        rows = store.search_memories(
            q,
            kind=args.kind,
            project=args.project,
            include_retired=args.include_retired,
            limit=args.limit,
        )
        _print_json({"query": q, "count": len(rows), "results": rows})
        return 0

    if args.cmd == "list":
        status_filter = "" if args.status == "all" else args.status
        rows = store.list_memories(status=status_filter, kind=args.kind, project=args.project, limit=args.limit)
        _print_json({"count": len(rows), "results": rows})
        return 0

    if args.cmd == "forget":
        rec = store.archive_memory(args.id)
        if not rec:
            _print_json({"archived": False, "error": f"Record not found: {args.id}"})
            return 1
        _print_json({"archived": True, "record": rec})
        return 0

    if args.cmd == "history":
        q = " ".join(args.query).strip()
        rows = store.search_history(q, source_client=args.source, limit=args.limit)
        _print_json({"query": q, "count": len(rows), "results": rows})
        return 0

    if args.cmd == "save":
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        rec = store.save_memory(
            title=args.title,
            body=args.body,
            kind=args.kind,
            project=args.project,
            tags=tags,
            supersedes=args.supersedes,
        )
        _print_json({"saved": True, "record": rec})
        return 0

    if args.cmd == "add-project":
        p = str(Path(args.path).expanduser().resolve())
        if not Path(p).is_dir():
            sys.stderr.write(f"Directory not found: {p}\n")
            return 1
        if p not in cfg.project_roots:
            cfg.project_roots.append(p)
            cfg.save()
        report = sync_all(cfg, store)
        _print_json({"added": p, "projects_sync": report["projects"]})
        return 0

    if args.cmd == "install":
        res = install_clients(
            args.clients,
            with_hooks=not args.no_hooks,
            with_obsidian=not args.no_obsidian,
            with_rules=args.rules,
            vault_dir=cfg.vault_dir,
        )
        export_all_memories_to_vault(store, cfg.vault_dir)
        _print_json({"installed": res})
        return 0

    if args.cmd == "uninstall":
        res = []
        for c in args.clients:
            if c == "antigravity":
                res.append(uninstall_antigravity())
                if not args.keep_hooks:
                    res.append(uninstall_antigravity_hooks())
                if not args.keep_rules:
                    res.append(uninstall_memory_rule("antigravity"))
            elif c == "codex":
                res.append(uninstall_codex())
                if not args.keep_rules:
                    res.append(uninstall_memory_rule("codex"))
            elif c == "claude":
                res.append(uninstall_claude())
                if not args.keep_rules:
                    res.append(uninstall_memory_rule("claude"))
        _print_json({"uninstalled": res})
        return 0

    if args.cmd == "vault":
        if args.action == "path":
            _print_json({"vault_dir": str(cfg.vault_dir)})
        elif args.action == "register":
            _print_json(install_obsidian_vault(cfg.vault_dir))
        elif args.action == "export":
            n = export_all_memories_to_vault(store, cfg.vault_dir)
            _print_json({"exported": n, "vault_dir": str(cfg.vault_dir)})
        elif args.action == "sync":
            rep = sync_vault_to_store(store, cfg.vault_dir)
            _print_json({"vault_sync": rep, "vault_dir": str(cfg.vault_dir)})
        return 0

    if args.cmd == "import-takeout":
        try:
            rep = import_takeout_path(
                store,
                Path(args.path),
                gap_hours=args.gap_hours,
                digest_dir=Path(args.digest_dir) if args.digest_dir else None,
            )
        except FileNotFoundError as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
        _print_json({"takeout": rep, "stats": store.stats()})
        return 0

    return 0
