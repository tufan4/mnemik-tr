"""Opt-in, offline text archive. Preserve the source files as the authority."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from .takeout import redact_sensitive


def import_text(store, source):
    root = Path(source).expanduser().resolve(strict=True)
    paths = [root] if root.is_file() else root.rglob("*")
    counts = {"files": 0, "chunks": 0, "changed": 0, "skipped": 0}
    for path in paths:
        if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".srt", ".vtt"}:
            continue
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(root)
            or any(part.startswith(".") for part in path.relative_to(root).parts)
        ):
            counts["skipped"] += 1
            continue
        stat = path.stat()
        key = hashlib.sha256(str(path).encode()).hexdigest()[:20]
        when = datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()
        counts["files"] += 1
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            pos = 0
            while chunk := stream.read(16000):
                body = redact_sensitive(chunk)
                counts["chunks"] += 1
                counts["changed"] += int(
                    store.upsert_history_item(
                        item_id=f"text:{key}:{pos}",
                        source_client="text_archive",
                        source_root=str(root),
                        conversation_id=key,
                        title=f"{path.name} · {pos + 1}",
                        workspace="",
                        body=body,
                        full_path=str(path),
                        updated_at=when,
                    )
                )
                pos += 1
    return counts
