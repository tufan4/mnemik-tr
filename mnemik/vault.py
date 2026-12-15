"""Two-way, zero-token Obsidian Vault engine for Mnemik.

Keeps SQLite FTS5 and a human-browsable Obsidian Vault (~/.mnemik/vault)
strictly synchronized without any background daemon or LLM calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .store import BrainStore

KIND_FOLDERS: dict[str, str] = {
    "rule": "01-Rules",
    "decision": "02-Decisions",
    "fix": "03-Fixes",
    "project": "04-Projects",
    "note": "05-Notes",
}

FOLDER_TO_KIND: dict[str, str] = {v.lower(): k for k, v in KIND_FOLDERS.items()}
INBOX_FOLDER = "06-Inbox"
DASHBOARD_NAME = "00-Dashboard.md"

_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n)?", re.DOTALL)
_SLUG_SAFE_RE = re.compile(r"[^a-zA-Z0-9\u00C0-\u024F\u011E\u011F\u0130\u0131\u015E\u015F _-]+")


def _safe_filename(title: str, record_id: str) -> str:
    """Create a clean, readable Obsidian filename anchored by the record's short ID."""
    short_id = record_id.split("-")[-1][:10]
    cleaned = _SLUG_SAFE_RE.sub("", title).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)[:64].strip(" .-_")
    if not cleaned:
        return f"{record_id}.md"
    return f"{cleaned} ({short_id}).md"


def _yaml_quote(value: str) -> str:
    val = str(value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()
    return f'"{val}"'


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Minimal zero-dependency YAML frontmatter parser for Obsidian notes."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw_meta = m.group(1)
    body = text[m.end() :]
    meta: dict[str, Any] = {}
    for line in raw_meta.splitlines():
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        k, v = line.split(":", 1)
        key = k.strip().lower()
        val = v.strip()
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            if not inner:
                meta[key] = []
            else:
                items = [x.strip().strip('"').strip("'") for x in inner.split(",")]
                meta[key] = [x for x in items if x]
        else:
            meta[key] = val.strip('"').strip("'")
    return meta, body


def _strip_generated_sections(body: str, title: str) -> str:
    """Strip auto-generated H1 header and wikilink footer when syncing back."""
    text = body.strip()
    if title and text.startswith(f"# {title}"):
        text = text[len(f"# {title}") :].lstrip()
    for marker in ("\n<!-- mnemik:links -->", "\n<!-- omnibrain:links -->"):
        if marker in text:
            text = text.split(marker, 1)[0].rstrip()
    return text.strip()


def ensure_obsidian_vault(vault_dir: Path) -> None:
    """Initialize Obsidian vault folders and lightweight .obsidian settings (non-destructive)."""
    vault_dir.mkdir(parents=True, exist_ok=True)
    for folder in (*KIND_FOLDERS.values(), INBOX_FOLDER):
        (vault_dir / folder).mkdir(parents=True, exist_ok=True)

    obs_dir = vault_dir / ".obsidian"
    obs_dir.mkdir(parents=True, exist_ok=True)

    app_json = obs_dir / "app.json"
    if not app_json.exists():
        app_json.write_text(
            json.dumps(
                {
                    "useMarkdownLinks": False,
                    "newFileLocation": "folder",
                    "newFileFolderPath": INBOX_FOLDER,
                    "showFrontmatter": True,
                    "strictLineBreaks": False,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    graph_json = obs_dir / "graph.json"
    if not graph_json.exists():
        graph_json.write_text(
            json.dumps(
                {
                    "showTags": True,
                    "showAttachments": False,
                    "hideUnresolved": False,
                    "showOrphans": True,
                    "colorGroups": [
                        {"query": "path:01-Rules", "color": {"a": 1, "rgb": 15418782}},
                        {"query": "path:02-Decisions", "color": {"a": 1, "rgb": 5814783}},
                        {"query": "path:03-Fixes", "color": {"a": 1, "rgb": 5294200}},
                        {"query": "path:04-Projects", "color": {"a": 1, "rgb": 16098851}},
                        {"query": "path:05-Notes", "color": {"a": 1, "rgb": 10395294}},
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def obsidian_config_path() -> Path:
    """Return the OS-standard path to Obsidian's obsidian.json registry."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "obsidian" / "obsidian.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    return Path.home() / ".config" / "obsidian" / "obsidian.json"


def is_vault_registered(vault_dir: Path, config_path: Path | None = None) -> bool:
    target = config_path or obsidian_config_path()
    if not target.exists():
        return False
    try:
        raw = json.loads(target.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return False
    vaults = raw.get("vaults") if isinstance(raw, dict) else None
    if not isinstance(vaults, dict):
        return False
    resolved_l = str(vault_dir.resolve()).lower()
    return any(isinstance(v, dict) and str(v.get("path", "")).lower() == resolved_l for v in vaults.values())


def register_obsidian_vault(vault_dir: Path, config_path: Path | None = None) -> dict[str, Any]:
    """Register the Mnemik vault inside Obsidian's global vault list without disturbing existing vaults."""
    ensure_obsidian_vault(vault_dir)
    target = config_path or obsidian_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    data: dict[str, Any] = {"vaults": {}}
    if target.exists():
        data = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise TypeError("Invalid Obsidian config")

    vaults = data.setdefault("vaults", {})
    resolved_str = str(vault_dir.resolve())

    for vid, vinfo in vaults.items():
        if isinstance(vinfo, dict):
            existing_path = str(vinfo.get("path", ""))
            if existing_path.lower() == resolved_str.lower():
                return {
                    "status": "already_registered",
                    "vault_id": vid,
                    "path": resolved_str,
                    "config": str(target),
                }

    vault_id = hashlib.sha1(resolved_str.encode("utf-8")).hexdigest()[:16]
    vaults[vault_id] = {
        "path": resolved_str,
        "ts": int(time.time() * 1000),
        "open": True,
    }
    target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"status": "registered", "vault_id": vault_id, "path": resolved_str, "config": str(target)}


def write_memory_to_vault(vault_dir: Path, rec: dict[str, Any]) -> Path:
    """Write or update a curated memory note inside the Obsidian Vault with YAML frontmatter and wikilinks."""
    ensure_obsidian_vault(vault_dir)
    kind = rec.get("kind", "note")
    folder = vault_dir / KIND_FOLDERS.get(kind, KIND_FOLDERS["note"])
    folder.mkdir(parents=True, exist_ok=True)

    record_id = rec["id"]
    target_path = folder / _safe_filename(rec["title"], record_id)

    if target_path.exists():
        meta, _ = _parse_frontmatter(target_path.read_text(encoding="utf-8"))
        if meta.get("id") != record_id:
            raise ValueError("Occupied vault path, kept original")
    if not target_path.resolve().is_relative_to(vault_dir.resolve()):
        raise ValueError("Outside vault")

    tags = list(rec.get("tags") or [])
    yaml_tags = []
    for t in [kind, *tags]:
        clean_t = re.sub(r"[^a-zA-Z0-9_\-/]", "", str(t).strip().lower().replace(" ", "-"))
        if clean_t and clean_t not in yaml_tags:
            yaml_tags.append(clean_t)

    lines = [
        "---",
        f"id: {record_id}",
        f"kind: {kind}",
        f"title: {_yaml_quote(rec['title'])}",
        f"aliases: [{_yaml_quote(rec['title'])}]",
        f"project: {_yaml_quote(rec.get('project', ''))}",
        f"status: {rec.get('status', 'active')}",
        f"tags: [{', '.join(yaml_tags)}]",
        f"supersedes: {_yaml_quote(rec.get('supersedes', ''))}",
        f"updated_at: {rec.get('updated_at', '')}",
        f"verified_at: {rec.get('verified_at', '')}",
        "---",
        "",
        f"# {rec['title']}",
        "",
        rec.get("body", "").strip(),
        "",
    ]

    link_bits: list[str] = []
    project = str(rec.get("project") or "").strip()
    if project:
        link_bits.append(f"- **Project:** [[Project - {project}]]")
        _ensure_project_hub(vault_dir, project)
    supersedes = str(rec.get("supersedes") or "").strip()
    if supersedes:
        link_bits.append(f"- **Supersedes:** `{supersedes}`")
    if yaml_tags:
        link_bits.append("- **Tags:** " + " ".join(f"#{t}" for t in yaml_tags))

    if link_bits:
        lines.append("<!-- mnemik:links -->")
        lines.append("---")
        lines.extend(link_bits)
        lines.append("")

    from .managed import atomic

    atomic(target_path, "\n".join(lines).encode("utf-8"))
    return target_path


def _ensure_project_hub(vault_dir: Path, project: str) -> None:
    """Create a lightweight Obsidian project hub note so Graph View connects project memories."""
    safe_proj = _SLUG_SAFE_RE.sub("", project).strip()
    if not safe_proj:
        return
    hub = vault_dir / KIND_FOLDERS["project"] / f"Project - {safe_proj}.md"
    if hub.exists():
        return
    content = "\n".join(
        [
            "---",
            "mnemik_generated: project_hub",
            f"project: {_yaml_quote(project)}",
            "tags: [project-hub]",
            "---",
            "",
            f"# Project: {project}",
            "",
            f"Backlinks in Obsidian show all Mnemik rules, decisions, and fixes linked to `{project}`.",
            "",
            f"Back to [[{DASHBOARD_NAME[:-3]}]].",
            "",
        ]
    )
    hub.write_text(content, encoding="utf-8")


def rebuild_dashboard(store: BrainStore, vault_dir: Path) -> Path:
    """Generate 00-Dashboard.md (Map of Content) for instant navigation in Obsidian."""
    ensure_obsidian_vault(vault_dir)
    all_active = store.list_memories(status="active", limit=200)
    st = store.stats()

    by_kind: dict[str, list[dict[str, Any]]] = {k: [] for k in KIND_FOLDERS}
    projects: set[str] = set()
    for rec in all_active:
        by_kind.setdefault(rec["kind"], []).append(rec)
        if rec.get("project"):
            projects.add(rec["project"])

    lines = [
        "---",
        "mnemik_generated: dashboard",
        f"active_memories: {st['active_memories']}",
        f"last_sync: {_yaml_quote(st.get('last_sync') or '')}",
        "---",
        "",
        "# Mnemik Kontrol Paneli",
        "",
        (
            f"> **Aktif Hafıza:** `{st['active_memories']}` | "
            f"**Emekli:** `{st['retired_memories']}` | "
            f"**Kural Bütçesi:** `{st['active_rules_chars']}` karakter | "
            f"**İndeksli Geçmiş:** `{sum(st['history_by_source'].values())}` kayıt"
        ),
        "",
        "06-Inbox içinde not düzenleyin. Bağlı MCP sunucusu değişiklikleri yerel olarak denetler.",
        "",
    ]

    from .recall import usage

    lines.append("## Son çıktı hacmi (UTC)")
    lines.append("Yaklaşık değerlerdir. İstemci girdilerini ve sağlayıcı ücretlerini kapsamaz.")
    for item in usage(store)[:10]:
        lines.append(
            f"- {item['day']} · {item['channel']} · {item['chars']} chars · ~{item['rough_tokens']} tokens"
        )
    lines.append("")
    if projects:
        lines.append("## Projeler")
        for p in sorted(projects, key=str.lower):
            lines.append(f"- [[Project - {p}]]")
        lines.append("")

    section_titles = [
        ("rule", "Aktif Kurallar"),
        ("decision", "Mimari Kararlar"),
        ("fix", "Hata Çözümleri"),
        ("project", "Proje Notları"),
        ("note", "Genel Notlar"),
    ]
    for kind, heading in section_titles:
        items = by_kind.get(kind) or []
        if not items:
            continue
        lines.append(f"## {heading} ({len(items)})")
        for rec in items[:40]:
            src = str(rec.get("source") or "")
            if src.startswith("obsidian:"):
                stem = Path(src[len("obsidian:") :]).stem
            else:
                stem = _safe_filename(rec["title"], rec["id"])[:-3]
            proj_tag = f" — `{rec['project']}`" if rec.get("project") else ""
            lines.append(f"- [[{stem}|{rec['title']}]]{proj_tag}")
        lines.append("")

    dash = vault_dir / DASHBOARD_NAME
    if dash.is_symlink():
        return dash
    if dash.exists() and "generated: dashboard" not in dash.read_text(encoding="utf-8")[:200]:
        return dash
    from .managed import atomic

    atomic(dash, "\n".join(lines).encode("utf-8"))
    return dash


def export_all_memories_to_vault(store: BrainStore, vault_dir: Path) -> int:
    """Ensure every SQLite memory has an up-to-date note in the Obsidian vault without duplicating user inbox notes."""
    ensure_obsidian_vault(vault_dir)
    records = store.list_memories(status="", limit=1000)
    written = 0
    for rec in records:
        src = str(rec.get("source") or "")
        if src.startswith("obsidian:"):
            rel_path = src[len("obsidian:") :]
            if (vault_dir / rel_path).is_file():
                continue
        write_memory_to_vault(vault_dir, rec)
        written += 1
    rebuild_dashboard(store, vault_dir)
    return written


def sync_vault_to_store(store: BrainStore, vault_dir: Path) -> dict[str, int]:
    """Incrementally import user-created/edited Obsidian notes and archive deleted ones.

    Zero-token, SHA-1 hash-gated so unchanged vaults complete in a few milliseconds.
    """
    counts = {"scanned": 0, "imported": 0, "updated": 0, "archived": 0}
    if not vault_dir.is_dir():
        return counts

    existing_hashes = store.get_vault_hashes()
    new_hashes: dict[str, str] = {}
    present_rel_paths: set[str] = set()

    for md in sorted(vault_dir.rglob("*.md")):
        rel_parts = md.relative_to(vault_dir).parts
        if any(p.startswith(".") for p in rel_parts):
            continue
        if (
            md.name == DASHBOARD_NAME
            or md.is_symlink()
            or not md.resolve().is_relative_to(vault_dir.resolve())
        ):
            continue
        rel_str = "/".join(rel_parts)
        present_rel_paths.add(rel_str)
        if md.stat().st_size > 256_000:
            continue
        counts["scanned"] += 1
        try:
            raw = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        digest = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()
        new_hashes[rel_str] = digest
        if existing_hashes.get(rel_str) == digest:
            continue

        meta, raw_body = _parse_frontmatter(raw)
        if meta.get("mnemik_generated") or meta.get("omnibrain_generated"):
            continue
        if str(meta.get("status") or "active").strip().lower() != "active":
            continue

        title = str(meta.get("title") or "").strip()
        if not title:
            for line in raw_body.splitlines():
                s = line.strip()
                if s.startswith("# "):
                    title = s[2:].strip()
                    break
        if not title:
            title = md.stem

        body = _strip_generated_sections(raw_body, title)
        if not body:
            continue

        folder_kind = FOLDER_TO_KIND.get(rel_parts[0].lower(), "note") if len(rel_parts) > 1 else "note"
        kind = str(meta.get("kind") or folder_kind).strip().lower()
        if kind not in KIND_FOLDERS:
            kind = "note"

        rec_id = str(meta.get("id") or "").strip()
        if not rec_id:
            rec_id = "obs-" + hashlib.sha1(rel_str.encode("utf-8")).hexdigest()[:10]

        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", rec_id):
            continue
        previous = store.get_memory(rec_id)
        if previous and previous["status"] != "active":
            continue
        tags_raw = meta.get("tags") or []
        tags = [str(t).strip() for t in tags_raw if str(t).strip() and str(t).strip().lower() != kind]
        project = str(meta.get("project") or "").strip()
        # A pasted Markdown file cannot silently retire a different decision.
        supersedes = previous["supersedes"] if previous else ""

        is_existing = previous is not None
        if previous and previous["source"].startswith("obsidian:"):
            old = previous["source"].split(":", 1)[1]
            if old != rel_str and (vault_dir / old).is_file():
                continue
        store.save_memory(
            title=title,
            body=body,
            kind=kind,
            tags=tags,
            project=project,
            supersedes=supersedes,
            source=f"obsidian:{rel_str}",
            record_id=rec_id,
            mirror_to_vault=False,
        )
        if is_existing:
            counts["updated"] += 1
        else:
            counts["imported"] += 1

    # Archive any Obsidian-sourced notes that were deleted by the user
    counts["archived"] = store.archive_missing_obsidian_sources(present_rel_paths)

    if new_hashes != existing_hashes or counts["archived"] > 0:
        store.set_vault_hashes(new_hashes)
        rebuild_dashboard(store, vault_dir)

    return counts
