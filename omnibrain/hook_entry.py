"""Cross-platform zero-dependency entry point for Antigravity lifecycle hooks."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from omnibrain.hooks import run_hook_cli  # noqa: E402

if __name__ == "__main__":
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit(run_hook_cli(event))
