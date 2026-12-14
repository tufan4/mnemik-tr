"""Configuration and auto-discovery of local AI client history stores."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def get_home_dir() -> Path:
    """Return OmniBrain's private data directory (outside any public git repo)."""
    env = os.environ.get("OMNIBRAIN_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".omni-brain").resolve()


@dataclass
class BrainConfig:
    home: Path = field(default_factory=get_home_dir)
    antigravity_roots: list[str] = field(default_factory=list)
    codex_roots: list[str] = field(default_factory=list)
    project_roots: list[str] = field(default_factory=list)
    vault_path: str = ""
    auto_recall: bool = True
    max_inject_chars: int = 1200

    @property
    def db_path(self) -> Path:
        return self.home / "memory.sqlite3"

    @property
    def notes_dir(self) -> Path:
        return self.home / "notes"

    @property
    def vault_dir(self) -> Path:
        if self.vault_path.strip():
            return Path(self.vault_path).expanduser().resolve()
        return self.home / "vault"

    @property
    def config_path(self) -> Path:
        return self.home / "config.json"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "antigravity_roots": self.antigravity_roots,
            "codex_roots": self.codex_roots,
            "project_roots": self.project_roots,
            "vault_path": str(self.vault_dir),
            "auto_recall": self.auto_recall,
            "max_inject_chars": self.max_inject_chars,
        }

    def save(self) -> None:
        self.ensure_dirs()
        self.config_path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def discover_antigravity_roots() -> list[str]:
    """Auto-discover active and archived Antigravity data dirs (e.g. .gemini, .gemini_eski)."""
    home = Path.home()
    found: list[str] = []
    try:
        for entry in sorted(home.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name_l = entry.name.lower()
            if name_l == ".gemini" or name_l.startswith(".gemini_") or name_l.startswith(".gemini-"):
                ag_dir = entry / "antigravity"
                if ag_dir.is_dir() and (
                    (ag_dir / "conversation_summaries.db").exists()
                    or (ag_dir / "brain").is_dir()
                ):
                    found.append(str(ag_dir.resolve()))
    except OSError:
        pass
    return found


def discover_codex_roots() -> list[str]:
    """Auto-discover local Codex history directories."""
    home = Path.home()
    found: list[str] = []
    for candidate in [home / ".codex"]:
        if candidate.is_dir():
            found.append(str(candidate.resolve()))
    return found


def load_config(home: Path | None = None) -> BrainConfig:
    """Load config from ~/.omni-brain/config.json or initialize with auto-discovered roots."""
    base = (home or get_home_dir()).resolve()
    cfg = BrainConfig(home=base)
    cfg.ensure_dirs()

    if cfg.config_path.exists():
        try:
            raw = json.loads(cfg.config_path.read_text(encoding="utf-8"))
            cfg.antigravity_roots = list(raw.get("antigravity_roots", []))
            cfg.codex_roots = list(raw.get("codex_roots", []))
            cfg.project_roots = list(raw.get("project_roots", []))
            cfg.vault_path = str(raw.get("vault_path", "") or "")
            if "auto_recall" in raw:
                cfg.auto_recall = bool(raw["auto_recall"])
            if "max_inject_chars" in raw:
                try:
                    cfg.max_inject_chars = int(raw["max_inject_chars"])
                except (TypeError, ValueError):
                    pass
        except (OSError, ValueError):
            pass

    # Merge newly discovered roots without duplicates
    changed = False
    for r in discover_antigravity_roots():
        if r not in cfg.antigravity_roots:
            cfg.antigravity_roots.append(r)
            changed = True
    for r in discover_codex_roots():
        if r not in cfg.codex_roots:
            cfg.codex_roots.append(r)
            changed = True

    if changed or not cfg.config_path.exists():
        cfg.save()

    return cfg
