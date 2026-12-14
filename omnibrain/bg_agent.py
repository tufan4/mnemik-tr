"""Antigravity native ConversationService client for spawning and tracking background chats."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def _service_env() -> tuple[str, str]:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    return addr, token


def _call_service(method: str, payload: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    addr, token = _service_env()
    if not addr or not token:
        return {
            "ok": False,
            "error": (
                "Antigravity ConversationService environment variables "
                "(ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN) are not present in this process."
            ),
        }
    url = f"http://{addr}/product.v1.ConversationService/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {"ok": True, "data": json.loads(raw) if raw else {}}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:400]
        return {"ok": False, "error": f"HTTP {exc.code}: {body}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def create_background_chat(
    prompt: str,
    *,
    title: str = "",
    model: str = "flash",
    tags: list[str] | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Spawn a new background Antigravity conversation with an initial prompt."""
    payload: dict[str, Any] = {
        "model": model or "flash",
        "tags": tags or ["omnibrain-bg"],
        "prompt": [{"text": prompt}],
    }
    if title.strip():
        payload["title"] = title.strip()
    pid = project_id.strip() or os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if pid:
        payload["projectId"] = pid
    return _call_service("CreateConversation", payload)


def list_background_chats(page_size: int = 15, tag: str = "") -> dict[str, Any]:
    """List recent Antigravity conversations, optionally filtered by tag."""
    payload: dict[str, Any] = {"pageSize": max(1, min(page_size, 50)), "includeArchived": False}
    if tag.strip():
        payload["tags"] = [tag.strip()]
    return _call_service("ListConversations", payload)


def get_background_chat(conversation_id: str) -> dict[str, Any]:
    """Inspect runState and summary of a specific background conversation."""
    return _call_service("GetConversation", {"conversationId": conversation_id.strip()})
