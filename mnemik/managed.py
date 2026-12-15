"""Plan, validate and back up client configuration before replacing any file."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import tomllib
import uuid
from pathlib import Path

from . import __version__
from . import installer as legacy
from .config import discover_antigravity_roots, discover_codex_roots
from .live import snapshot
from .vault import obsidian_config_path, register_obsidian_vault

CLIENTS = {
    "codex": ".codex/config.toml",
    "antigravity": ".gemini/config/mcp_config.json",
    "claude": ".claude.json",
    "cursor": ".cursor/mcp.json",
    "windsurf": ".codeium/windsurf/mcp_config.json",
}


def detect():
    home = Path.home()
    return [
        c
        for c, path in CLIENTS.items()
        if (home / path).is_file()
        or (home / (".claude" if c == "claude" else str(Path(path).parent))).is_dir()
        or (c == "antigravity" and (home / ".gemini/antigravity").is_dir())
    ]


def targets(clients, hooks=True, rules=True, obsidian=False):
    result = {}
    for client in clients:
        result[client] = Path.home() / CLIENTS[client]
        if rules and client in legacy._CLIENT_RULE_PATHS:
            result[client + ":rule"] = legacy._CLIENT_RULE_PATHS[client]()
        if hooks and client == "antigravity":
            result["antigravity:hooks"] = Path.home() / ".gemini/config/hooks.json"
    if obsidian:
        result["obsidian"] = obsidian_config_path()
    return result


def read(path):
    if path.is_symlink():
        raise ValueError(f"Refusing symlink: {path}")
    return path.read_bytes() if path.exists() else None


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is None:
        if path.is_file():
            path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def section(key, raw, vault):
    """Extract only our registration; ignore unrelated client settings."""
    text = (raw or b"").decode("utf-8-sig")
    if key.endswith(":rule"):
        match = legacy._RULES_BLOCK_RE.search(text)
        return match.group().strip() if match else None
    if key == "codex":
        return tomllib.loads(text).get("mcp_servers", {}).get("mnemik")
    data = json.loads(text or "{}")
    if key == "obsidian":
        return {
            k: v
            for k, v in data.get("vaults", {}).items()
            if isinstance(v, dict) and v.get("path") == str(vault)
        }
    if key.endswith(":hooks"):
        return data.get("mnemik-memory")
    return data.get("mcpServers", {}).get("mnemik")


def detach(key, raw, vault):
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    if key.endswith(":rule") or key == "codex":
        pattern = legacy._RULES_BLOCK_RE if key.endswith(":rule") else legacy._CODEX_BLOCK_RE
        if len(pattern.findall(text)) != 1:
            raise ValueError(f"Missing or ambiguous managed block: {key}")
        result = pattern.sub("\n", text)
        if key == "codex":
            tomllib.loads(result)
        return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + result.encode()
    data = json.loads(text)
    if key == "obsidian":
        for vid in section(key, raw, vault):
            data["vaults"].pop(vid)
    elif key.endswith(":hooks"):
        data.pop("mnemik-memory", None)
    else:
        data["mcpServers"].pop("mnemik", None)
    return encode(data)


def stage(key, raw, cfg):
    original = section(key, raw, cfg.vault_dir)
    if (
        original
        and key in CLIENTS
        and original.get("args") not in (["-m", "mnemik", "mcp"], ["-P", "-m", "mnemik", "mcp"])
    ):
        raise ValueError(f"Unrecognized registration: {key}")
    if original and key.endswith(":hooks") and "hook_entry.py" not in str(original):
        raise ValueError("Unrecognized hooks")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "stage"
        if raw is not None:
            p.write_text(raw.decode("utf-8-sig"), encoding="utf-8", newline="")
        if key == "codex":
            legacy.install_codex(p)
        elif key.endswith(":rule"):
            legacy.install_memory_rule(key.split(":")[0], p)
        elif key.endswith(":hooks"):
            legacy.install_antigravity_hooks(p)
        elif key == "obsidian":
            register_obsidian_vault(cfg.vault_dir, p)
        else:
            legacy.install_antigravity(p)
        new = p.read_bytes()
        if raw and raw.startswith(b"\xef\xbb\xbf"):
            new = b"\xef\xbb\xbf" + new
        if not section(key, new, cfg.vault_dir):
            raise ValueError(f"Registration failed: {key}")
        return new


def digest(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def journal(cfg):
    return cfg.home / "installation.json"


def load_journal(cfg):
    data = read(journal(cfg))
    return json.loads(data) if data else {}


def commit(cfg, changes, state):
    """Record every pre-image privately. Restore written files on ordinary exceptions."""
    root = cfg.home / "restore" / uuid.uuid4().hex
    root.mkdir(mode=0o700, parents=True)
    for key, (path, old, new) in changes.items():
        if old is not None:
            atomic(root / key.replace(":", "_"), old)
    atomic(root / "paths.json", encode({k: str(v[0]) for k, v in changes.items()}))
    done = []
    try:
        for path, old, new in changes.values():
            if read(path) != old:
                raise ValueError(f"Changed during setup: {path}")
            if new != old:
                atomic(path, new)
                done.append((path, old, new))
        atomic(journal(cfg), encode(state))
    except Exception:
        for path, old, new in reversed(done):
            if read(path) == new:
                atomic(path, old)
        raise


def install(cfg, store, clients, *, rules=True, hooks=True, obsidian=True):
    if not clients:
        raise ValueError("No supported client found. Use --clients NAME.")
    state = load_journal(cfg)
    changes = {}
    paths = targets(clients, hooks, rules, obsidian)
    for key, path in paths.items():
        old = read(path)
        before = section(key, old, cfg.vault_dir)
        if key == "obsidian" and before and key not in state:
            # Adopt only the deterministic v2 registration in a dedicated Mnemik vault.
            old_id = hashlib.sha1(str(cfg.vault_dir).encode()).hexdigest()[:16]
            if (
                cfg.vault_dir != cfg.home / "vault"
                or set(before) != {old_id}
                or not (cfg.home / "installation.json").exists()
                and not (Path.home() / ".codex/config.toml.mnemik.bak").exists()
                and not (Path.home() / ".gemini/config/mcp_config.json.mnemik.bak").exists()
            ):
                continue
        if key != "obsidian" and key in state and before and digest(encode(before)) != state[key]["section"]:
            raise ValueError(f"Edited registration, inspect before updating: {path}")
        new = stage(key, old, cfg)
        changes[key] = (path, old, new)
        if key not in state:
            # A v2 installation has no journal. Remove only the recognized old block.
            baseline = detach(key, old, cfg.vault_dir) if before else old
            legacy_copy = path.with_suffix(path.suffix + ".mnemik.bak")
            if before and legacy_copy.is_file() and not legacy_copy.is_symlink():
                saved = read(legacy_copy)
                try:
                    if key == "codex":
                        matches = tomllib.loads(saved.decode("utf-8-sig")) == tomllib.loads(
                            baseline.decode("utf-8-sig")
                        )
                    elif key.endswith(":rule"):
                        matches = (
                            saved.decode("utf-8-sig").strip().splitlines()
                            == baseline.decode("utf-8-sig").strip().splitlines()
                        )
                    else:
                        matches = json.loads(saved) == json.loads(baseline)
                    if matches:
                        baseline = saved
                except ValueError:
                    pass
            name = uuid.uuid4().hex
            if baseline is not None:
                atomic(cfg.home / "restore" / name, baseline)
            state[key] = {"baseline": name, "hash": digest(baseline), "path": str(path)}
        state[key].update(after=digest(new), section=digest(encode(section(key, new, cfg.vault_dir))))
    snapshot(store)
    commit(cfg, changes, state)
    if "antigravity" in clients:
        cfg.antigravity_roots = list(dict.fromkeys(cfg.antigravity_roots + discover_antigravity_roots()))
    if "codex" in clients:
        cfg.codex_roots = list(dict.fromkeys(cfg.codex_roots + discover_codex_roots()))
    cfg.save()
    (cfg.home / "disabled").unlink(missing_ok=True)
    return list(paths)


def verify(cfg, clients):
    """Probe the expected interpreter and module only. Never execute arbitrary config commands."""
    results = {}
    for key, path in targets(clients, hooks=False, rules=False).items():
        try:
            entry = section(key, read(path), cfg.vault_dir)
            expected = legacy._json_mcp_entry(legacy._repo_root())
            if (
                not entry
                or any(entry.get(k) != v for k, v in expected.items())
                or entry.get("enabled") is False
            ):
                raise ValueError("Missing, disabled or different configuration")
            env = {**os.environ, **expected["env"], "MNEMIK_PROBE": "1"}
            req = [
                {"id": 1, "method": "initialize"},
                {"id": 2, "method": "tools/list"},
                {"id": 3, "method": "ping"},
            ]
            proc = subprocess.run(
                [expected["command"], *expected["args"]],
                env=env,
                input="".join(json.dumps(r) + "\n" for r in req),
                capture_output=True,
                cwd=cfg.home,
                timeout=15,
                encoding="utf-8",
                check=True,
            )
            hello, listing, pong = map(json.loads, proc.stdout.splitlines())
            names = {t["name"] for t in listing["result"]["tools"]}
            if (
                hello["result"]["serverInfo"]["version"] != __version__
                or "result" not in pong
                or names != {"memory_search", "memory_save", "history_search", "brain_sync"}
            ):
                raise ValueError("Unexpected MCP response")
            checks = {"stdio": True, "version": __version__}
            for k, p in targets([key]).items():
                if ":" in k:
                    val = section(k, read(p), cfg.vault_dir)
                    checks[k] = bool(val and (not k.endswith(":hooks") or val.get("enabled")))
            results[key] = checks
        except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as exc:
            results[key] = {"stdio": False, "error": str(exc)[:160]}
    return results


def removal(cfg, clients, confirm="", reason="", retire=False):
    state = load_journal(cfg)
    if not state:
        raise ValueError("No managed install. No changes.")
    keys = [k for k in state if not clients or k.split(":")[0] in clients]
    if not keys or (retire and clients):
        raise ValueError("Use --retire only for a full installation")
    if retire and (cfg.home != Path.home() / ".mnemik" or cfg.home.is_symlink()):
        raise ValueError("Custom data folder preserved. Use disconnect only.")
    allowed = targets(list(CLIENTS), obsidian=True)
    changes = {}
    for key in keys:
        path = allowed[key]
        entry = state[key]
        if entry["path"] != str(path):
            raise ValueError("Path changed. No changes.")
        raw = read(path)
        value = section(key, raw, cfg.vault_dir)
        if not value:
            continue
        if key != "obsidian" and digest(encode(value)) != entry["section"]:
            raise ValueError(f"Managed registration changed: {path}. No changes.")
        if digest(raw) == entry["after"]:
            name = entry["baseline"]
            if len(name) != 32 or not name.isalnum():
                raise ValueError("Invalid backup reference")
            new = read(cfg.home / "restore" / name)
            if digest(new) != entry["hash"]:
                raise ValueError("Missing or damaged backup")
        else:
            new = detach(key, raw, cfg.vault_dir)
        changes[key] = (path, raw, new)
    dest = cfg.home.with_name(".mnemik-retired-" + digest(encode(state))[:12]) if retire else None
    plan = {
        "change": [str(p) for p, _, _ in changes.values()],
        "disconnect": keys,
        "preserve": "Source chats, exports, project files, backups, external vaults",
        "move_entire_home": str(cfg.home) if retire else None,
        "recoverable_at": str(dest) if dest else None,
        "home_contents": sorted(p.name for p in cfg.home.iterdir() if not p.name.endswith(("-wal", "-shm")))
        if retire
        else [],
        "question": "Why remove Mnemik? / Mnemik’i neden kaldırmak istiyorsunuz?",
        "cancel": "Do nothing to cancel / Vazgeçmek için onay vermeyin.",
    }
    code = digest(encode([plan, state, [digest(r) for _, r, _ in changes.values()]]))[:12]
    if not confirm:
        return {**plan, "preview_only": True, "confirmation": code}
    if confirm != code or not reason.strip():
        raise ValueError("Review current plan and supply reason plus exact confirmation. No changes.")
    if dest:
        from .live import leader

        with leader(cfg.home) as free:
            if not free:
                raise ValueError("Close MCP hosts and watcher before retiring. No changes.")
    if dest and dest.exists():
        raise ValueError("Recovery path occupied")
    original_state = state.copy()
    for key in keys:
        state.pop(key)
    commit(cfg, changes, state)
    if not state:
        atomic(cfg.home / "disabled", b"Disconnected\n")
    if dest:
        try:
            cfg.home.rename(dest)
        except OSError:
            atomic(journal(cfg), encode(original_state))
            raise
    return {**plan, "disconnected": True}
