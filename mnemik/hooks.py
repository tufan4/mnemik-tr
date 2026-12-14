"""Event-driven, zero-idle, zero-token Antigravity lifecycle hooks for Mnemik.

Runs strictly on user turn boundaries (PreInvocation with invocationNum==0 and Stop):
- 0% CPU / 0 RAM / 0 LLM tokens while idle.
- Strict character budget + per-conversation deduplication to prevent context bloat.
- Explicit #remember / #hatirla zero-token capture on Stop without polluting memory.
- Strict camelCase protojson stdout contract for Antigravity hooks.json.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from .config import BrainConfig, load_config
from .indexer import index_single_conversation, index_single_project_root
from .store import BrainStore
from .vault import sync_vault_to_store

_TRIVIAL_PROMPTS = frozenset({
    "ok", "okay", "evet", "hayir", "hayır", "tamam", "devam", "devam et",
    "yes", "no", "thanks", "thank you", "tesekkurler", "teşekkürler",
    "sagol", "sağol", "eyvallah", "eyw", "olur", "super", "süper",
    "guzel", "güzel", "anladim", "anladım", "peki", "aynen", "continue",
})

_TAG_STRIP_RE = re.compile(r"</?USER_REQUEST>", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")
_REMEMBER_RE = re.compile(
    r"(?:^|\s)(?:#remember|#hatirla|#hatırla|#kural|#rule)\s*[:\-]?\s*(.+)",
    re.IGNORECASE,
)


def _clean_prompt(raw: str) -> str:
    txt = _TAG_STRIP_RE.sub(" ", raw or "")
    return _SPACE_RE.sub(" ", txt).strip()


def _detect_workspace(payload: dict[str, Any]) -> Path | None:
    ws_list = payload.get("workspacePaths")
    if isinstance(ws_list, list):
        for item in ws_list:
            if isinstance(item, str) and item.strip():
                p = Path(item.strip())
                if p.is_dir():
                    return p
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        p = Path(cwd.strip())
        if p.is_dir():
            return p
    return None


def _state_file(cfg: BrainConfig, payload: dict[str, Any]) -> Path:
    art_dir = payload.get("artifactDirectoryPath")
    if isinstance(art_dir, str) and art_dir.strip():
        p = Path(art_dir.strip()) / "scratch" / ".mnemik_hook_state.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    conv_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(payload.get("conversationId") or "default"))[:64]
    p = cfg.home / "hook_state" / f"{conv_id}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_injected_ids(state_path: Path) -> set[str]:
    if not state_path.exists():
        return set()
    try:
        data = json.loads(state_path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict) and isinstance(data.get("injectedIds"), list):
            return {str(x) for x in data["injectedIds"]}
    except (OSError, ValueError):
        pass
    return set()


def _save_injected_ids(state_path: Path, ids: set[str]) -> None:
    try:
        state_path.write_text(
            json.dumps({"injectedIds": sorted(ids)[-200:]}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _compact(text: str, max_len: int) -> str:
    flat = _SPACE_RE.sub(" ", text or "").strip()
    if len(flat) <= max_len:
        return flat
    return flat[: max(20, max_len - 3)].rstrip() + "..."


def _capture_explicit_remember(store: BrainStore, raw_input: str, project: str) -> bool:
    """Save explicit #remember / #hatirla / #kural / #rule statements with 0 LLM tokens."""
    prompt = _clean_prompt(raw_input)
    m = _REMEMBER_RE.search(prompt)
    if not m:
        return False
    captured = m.group(1).strip()
    if len(captured) < 6:
        return False
    lowered = prompt.lower()
    kind = "rule" if ("#kural" in lowered or "#rule" in lowered) else "note"
    rec_id = f"{kind}-cap-" + hashlib.sha1(f"{project}:{captured}".encode("utf-8")).hexdigest()[:10]
    if store.get_memory(rec_id) is not None:
        return False
    title = _compact(captured, 64)
    store.save_memory(
        title=title,
        body=captured,
        kind=kind,
        project=project,
        tags=["auto-capture"],
        source="hook:remember",
        record_id=rec_id,
    )
    return True


def handle_pre_invocation(
    payload: dict[str, Any],
    *,
    cfg: BrainConfig | None = None,
    store: BrainStore | None = None,
) -> dict[str, Any]:
    """Inject compact, deduplicated, zero-token memory recall once per user turn."""
    if int(payload.get("invocationNum") or 0) != 0:
        return {}

    prompt = _clean_prompt(str(payload.get("lastUserInput") or ""))
    if len(prompt) < 4 or prompt.lower() in _TRIVIAL_PROMPTS:
        return {}

    cfg = cfg or load_config()
    if not cfg.auto_recall:
        return {}

    store = store or BrainStore(cfg.db_path, cfg.notes_dir, cfg.vault_dir)

    # Fast hash-gated Obsidian vault check (<5ms when unchanged)
    sync_vault_to_store(store, cfg.vault_dir)

    conv_id = str(payload.get("conversationId") or "")
    ws = _detect_workspace(payload)
    project_name = ws.name if ws else ""
    state_path = _state_file(cfg, payload)
    already_injected = _load_injected_ids(state_path)

    max_chars = max(400, min(int(cfg.max_inject_chars), 2400))
    lines: list[str] = []
    newly_injected: set[str] = set()
    used_chars = 0

    def try_add(item_id: str, line: str) -> bool:
        nonlocal used_chars
        if item_id in already_injected or item_id in newly_injected:
            return False
        if used_chars + len(line) + 1 > max_chars and lines:
            return False
        lines.append(line)
        newly_injected.add(item_id)
        used_chars += len(line) + 1
        return True

    initial_steps = int(payload.get("initialNumSteps") or 0)
    if project_name and initial_steps <= 2:
        proj_hits = store.search_memories("", project=project_name, limit=4, budget_chars=max_chars)
        for rec in proj_hits:
            line = f"- [{rec['kind']}|{rec['project']}] {rec['title']}: {_compact(rec['body'], 220)}"
            try_add(rec["id"], line)

    mem_hits = store.search_memories(prompt, limit=4, budget_chars=max_chars)
    for rec in mem_hits:
        proj_tag = f"|{rec['project']}" if rec.get("project") else ""
        line = f"- [{rec['kind']}{proj_tag}] {rec['title']}: {_compact(rec['body'], 240)}"
        try_add(rec["id"], line)

    if len(lines) < 3 and used_chars < max_chars - 240:
        hist_hits = store.search_history(prompt, limit=3, budget_chars=900)
        for h in hist_hits:
            if conv_id and h.get("conversation_id") == conv_id:
                continue
            line = f"- [history|{h['source_client']}] {h['title']}: {_compact(h['snippet'], 200)}"
            try_add(f"hist:{h['id']}", line)
            if len(lines) >= 4:
                break

    if not lines:
        return {}

    _save_injected_ids(state_path, already_injected | newly_injected)

    header = "[Mnemik Auto-Recall | 0-token local memory]"
    footer = "(Call mnemik memory_search/history_search only if deeper detail is needed; save durable decisions via memory_save.)"
    block = "\n".join([header, *lines, footer])

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": block,
                }
            }
        ],
        "terminationBehavior": "",
    }


def handle_stop(
    payload: dict[str, Any],
    *,
    cfg: BrainConfig | None = None,
    store: BrainStore | None = None,
) -> dict[str, Any]:
    """Incrementally index the just-finished conversation, capture explicit #remember tags, and sync Obsidian."""
    reason = str(payload.get("terminationReason") or "")
    if reason == "USER_CANCELED" or payload.get("fullyIdle") is False:
        return {"decision": "allow"}

    cfg = cfg or load_config()
    store = store or BrainStore(cfg.db_path, cfg.notes_dir, cfg.vault_dir)

    conv_id = str(payload.get("conversationId") or "").strip()
    transcript_raw = str(payload.get("transcriptPath") or "").strip()
    artifact_raw = str(payload.get("artifactDirectoryPath") or "").strip()
    ws = _detect_workspace(payload)
    ws_str = str(ws) if ws else ""
    project_name = ws.name if ws else ""

    # 1. Capture explicit #remember / #hatirla / #kural tags with 0 LLM tokens
    last_input = str(payload.get("lastUserInput") or "")
    if last_input:
        _capture_explicit_remember(store, last_input, project_name)

    # 2. Index only the active conversation's transcript & artifacts (<20ms)
    if conv_id and (transcript_raw or artifact_raw):
        index_single_conversation(
            store,
            conversation_id=conv_id,
            transcript_path=Path(transcript_raw) if transcript_raw else None,
            artifact_dir=Path(artifact_raw) if artifact_raw else None,
            workspace=ws_str,
        )

    # 3. Index active workspace docs (STATE.md, ARCHITECTURE.md, README.md) if present
    if ws and ws.is_dir():
        index_single_project_root(store, ws)

    # 4. Sync any Obsidian edits/deletions back into SQLite
    sync_vault_to_store(store, cfg.vault_dir)

    return {"decision": "allow"}


def run_hook_cli(event: str) -> int:
    """Read camelCase JSON payload from stdin, execute hook, emit strict JSON on stdout."""
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
        if not isinstance(payload, dict):
            payload = {}
    except ValueError:
        payload = {}

    try:
        if event == "pre-invocation":
            result = handle_pre_invocation(payload)
        elif event == "stop":
            result = handle_stop(payload)
        else:
            result = {}
    except Exception:  # noqa: BLE001 — Fail-open so hooks never disrupt the agent loop
        result = {"decision": "allow"} if event == "stop" else {}

    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0
