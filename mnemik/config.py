"""Configuration and auto-discovery of local AI client history stores."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def get_home_dir() -> Path:
    """Return Mnemik's private data directory (strictly outside any public git repo)."""
    env = os.environ.get("MNEMIK_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".mnemik").resolve()


@dataclass
class BrainConfig:
    home: Path = field(default_factory=get_home_dir)
    antigravity_roots: list[str] = field(default_factory=list)
    codex_roots: list[str] = field(default_factory=list)
    project_roots: list[str] = field(default_factory=list)
    vault_path: str = ""
    auto_recall: bool = True
    watch: bool = True
    takeout_roots: list[str] = field(default_factory=list)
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
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "antigravity_roots": self.antigravity_roots,
            "codex_roots": self.codex_roots,
            "project_roots": self.project_roots,
            "vault_path": str(self.vault_dir),
            "auto_recall": self.auto_recall,
            "watch": self.watch,
            "takeout_roots": self.takeout_roots,
            "max_inject_chars": self.max_inject_chars,
        }

    def save(self) -> None:
        self.ensure_dirs()
        from .managed import atomic, encode

        existing = (
            json.loads(self.config_path.read_text(encoding="utf-8-sig")) if self.config_path.exists() else {}
        )
        atomic(self.config_path, encode({**existing, **self.to_dict()}))


def discover_antigravity_roots() -> list[str]:
    """Auto-discover active and archived Antigravity data dirs (e.g. .gemini, .gemini_eski)."""
    home = Path.home()
    found: list[str] = []
    try:
        for entry in sorted(home.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name_l = entry.name.lower()
            if name_l == ".gemini" or name_l.startswith((".gemini_", ".gemini-")):
                ag_dir = entry / "antigravity"
                if ag_dir.is_dir() and (
                    (ag_dir / "conversation_summaries.db").exists() or (ag_dir / "brain").is_dir()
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
    """Only index source roots explicitly registered during installation or setup."""
    base = (home or get_home_dir()).resolve()
    cfg = BrainConfig(home=base)
    cfg.ensure_dirs()

    if cfg.config_path.exists():
        try:
            raw = json.loads(cfg.config_path.read_text(encoding="utf-8-sig"))
            cfg.antigravity_roots = list(raw.get("antigravity_roots", []))
            cfg.codex_roots = list(raw.get("codex_roots", []))
            cfg.watch = raw.get("watch", True) is True
            cfg.takeout_roots = list(raw.get("takeout_roots", []))
            cfg.project_roots = list(raw.get("project_roots", []))
            cfg.vault_path = str(raw.get("vault_path", "") or "")
            if "auto_recall" in raw:
                cfg.auto_recall = bool(raw["auto_recall"])
            if "max_inject_chars" in raw:
                try:
                    cfg.max_inject_chars = int(raw["max_inject_chars"])
                except (TypeError, ValueError):
                    pass
        except (OSError, ValueError) as exc:
            raise ValueError("Invalid config.json, preserved original") from exc
    else:
        cfg.save()

    return cfg
