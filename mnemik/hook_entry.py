"""Cross-platform zero-dependency entry point for Antigravity lifecycle hooks."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from mnemik.hooks import run_hook_cli

if __name__ == "__main__":
    if len(sys.argv) > 2:
        os.environ["MNEMIK_HOME"] = sys.argv[2]
    if (Path(os.environ.get("MNEMIK_HOME", Path.home() / ".mnemik")) / "disabled").exists():
        raise SystemExit(0)
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit(run_hook_cli(event))
