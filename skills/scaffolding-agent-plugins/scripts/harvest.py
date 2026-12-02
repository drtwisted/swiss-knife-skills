"""Read-only customization scanner and multi-harness harvester."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Callable

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402
import scaffold  # noqa: E402
import sync_plugin  # noqa: E402
import validate_plugin  # noqa: E402

VALID_SENSITIVE_POLICIES: tuple[str, ...] = ("block", "sanitize", "prompt")

_BUILTIN_ENV_VARS: frozenset[str] = frozenset(
    {
        "HOME",
        "CLAUDE_PLUGIN_ROOT",
        "PLUGIN_ROOT",
        "OPENCODE_PLUGIN_ROOT",
        "CODEX_PLUGIN_ROOT",
    }
)
_ENV_VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_HARVEST_VAR_RE = re.compile(r"\$\{(HARVEST_SECRET_\d+)\}")
_INTERPRETERS: frozenset[str] = frozenset({"python", "python3", "bash", "sh", "zsh", "node", "env"})
_SKIP_WALK_DIRS: frozenset[str] = frozenset({"__pycache__", ".git", ".DS_Store"})


def default_search_roots() -> dict[str, Path]:
    """Return default user and project customization directories."""
    home = Path.home()
    cwd = Path.cwd()
    return {
        "claude-user": home / ".claude",
        "claude-project": cwd / ".claude",
        "opencode-user": home / ".config" / "opencode",
        "opencode-project": cwd / ".opencode",
        "codex-user": home / ".codex",
        "codex-project": cwd / ".codex",
        "antigravity-user": home / ".gemini" / "config",
        "agents-user": home / ".agents",
        "agents-project": cwd / ".agents",
    }


def _resolve_search_roots(search_roots: dict[str, Path] | None) -> dict[str, Path]:
    raw = default_search_roots() if search_roots is None else search_roots
    return {str(k): Path(v) for k, v in raw.items()}


def _slugify(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    return cleaned or fallback


def _is_safe_inside(root_resolved: Path, candidate: Path, *, allow_missing: bool = False) -> bool:
    if candidate.is_symlink():
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root_resolved):
            return False
        return True if allow_missing else candidate.exists()
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        return False
    return True if allow_missing else candidate.exists()


def _read_utf8_if_text(path: Path) -> str | None:
    raw = path.read_bytes()
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _load_json_safe(
    path: Path,
    source_name: str,
    rel_label: str,
    root_resolved: Path,
    symlink_issues: list[dict[str, str]],
    parse_errors: list[dict[str, str]],
) -> dict[str, object] | None:
    if not path.exists() and not path.is_symlink():
        return None
    if not _is_safe_inside(root_resolved, path):
        symlink_issues.append(
            {"source": source_name, "path": rel_label, "reason": "symlink escapes root or is broken"}
        )
        return None
    if not path.is_file():
        return None
    try:
        return _common.load_json(path)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        parse_errors.append({"source": source_name, "path": rel_label, "error": str(exc)})
        return None


def _load_toml_safe(
    path: Path,
    source_name: str,
    rel_label: str,
    root_resolved: Path,
    symlink_issues: list[dict[str, str]],
    parse_errors: list[dict[str, str]],
) -> dict[str, object] | None:
    if not path.exists() and not path.is_symlink():
        return None
    if not _is_safe_inside(root_resolved, path):
        symlink_issues.append(
            {"source": source_name, "path": rel_label, "reason": "symlink escapes root or is broken"}
        )
        return None
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        parse_errors.append({"source": source_name, "path": rel_label, "error": str(exc)})
        return None


def _normalize_mcp_server_config(raw_cfg: dict[str, object], *, flavor: str) -> dict[str, object]:
    if flavor == "opencode":
        srv_type = raw_cfg.get("type")
        if srv_type == "local":
            cmd_val = raw_cfg.get("command")
            if isinstance(cmd_val, list) and cmd_val:
                out: dict[str, object] = {"command": str(cmd_val[0])}
                if len(cmd_val) > 1:
                    out["args"] = [str(a) for a in cmd_val[1:]]
            elif isinstance(cmd_val, str) and cmd_val.strip():
                out = {"command": cmd_val.strip()}
            else:
                out = dict(raw_cfg)
            env_obj = raw_cfg.get("environment")
            if isinstance(env_obj, dict) and env_obj:
                out["env"] = dict(env_obj)
            return out
        if srv_type == "remote" and isinstance(raw_cfg.get("url"), str):
            out = {"url": raw_cfg["url"]}
            headers = raw_cfg.get("headers")
            if isinstance(headers, dict) and headers:
                out["headers"] = dict(headers)
            return out

    if flavor == "codex-toml":
        if "command" in raw_cfg:
            out = {"command": str(raw_cfg["command"])}
            if isinstance(raw_cfg.get("args"), list):
                out["args"] = [str(a) for a in raw_cfg["args"]]
            if isinstance(raw_cfg.get("env"), dict) and raw_cfg["env"]:
                out["env"] = dict(raw_cfg["env"])
            return out
        if "url" in raw_cfg:
            out = {"url": str(raw_cfg["url"])}
            headers = raw_cfg.get("http_headers") if isinstance(raw_cfg.get("http_headers"), dict) else raw_cfg.get("headers")
            if isinstance(headers, dict) and headers:
                out["headers"] = dict(headers)
            bearer = raw_cfg.get("bearer_token_env_var") or raw_cfg.get("bearerTokenEnvVar")
            if isinstance(bearer, str) and bearer.strip():
                out["bearerTokenEnvVar"] = bearer.strip()
            return out

    # Standard MCP format (Claude / Antigravity / generic)
    if "command" in raw_cfg:
        out = {"command": raw_cfg["command"]}
        if isinstance(raw_cfg.get("args"), list):
            out["args"] = list(raw_cfg["args"])
        if isinstance(raw_cfg.get("env"), dict) and raw_cfg["env"]:
            out["env"] = dict(raw_cfg["env"])
        return out
    if "url" in raw_cfg:
        out = {"url": raw_cfg["url"]}
        if isinstance(raw_cfg.get("headers"), dict) and raw_cfg["headers"]:
            out["headers"] = dict(raw_cfg["headers"])
        bearer = raw_cfg.get("bearerTokenEnvVar") or raw_cfg.get("bearer_token_env_var")
        if isinstance(bearer, str) and bearer.strip():
            out["bearerTokenEnvVar"] = bearer.strip()
        return out
    return dict(raw_cfg)


def _scan_skills_in_root(
    source_name: str,
    root: Path,
    root_resolved: Path,
    items: list[dict[str, object]],
    symlink_issues: list[dict[str, str]],
) -> None:
    skills_dir = root / "skills"
    if not skills_dir.exists() and not skills_dir.is_symlink():
        return
    if not _is_safe_inside(root_resolved, skills_dir) or not skills_dir.is_dir():
        if skills_dir.is_symlink():
            symlink_issues.append(
                {"source": source_name, "path": f"{source_name}/skills", "reason": "symlink escapes root or is broken"}
            )
        return

    for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue
        if not _is_safe_inside(root_resolved, entry):
            symlink_issues.append(
                {
                    "source": source_name,
                    "path": f"{source_name}/skills/{entry.name}",
                    "reason": "symlink escapes root or is broken",
                }
            )
            continue
        if not entry.is_dir():
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.exists() and not skill_md.is_symlink():
            continue
        if not _is_safe_inside(root_resolved, skill_md) or not skill_md.is_file():
            symlink_issues.append(
                {
                    "source": source_name,
                    "path": f"{source_name}/skills/{entry.name}/SKILL.md",
                    "reason": "symlink escapes root or is broken",
                }
            )
            continue

        files_meta: list[dict[str, object]] = []
        findings: list[dict[str, object]] = []
        entry_resolved = entry.resolve()

        for dirpath, dirnames, filenames in os.walk(entry_resolved, followlinks=False):
            cur = Path(dirpath)
            kept: list[str] = []
            for dname in sorted(dirnames):
                if dname in _SKIP_WALK_DIRS:
                    continue
                sub = cur / dname
                if sub.is_symlink():
                    rel = sub.relative_to(entry_resolved).as_posix()
                    if not _is_safe_inside(root_resolved, sub):
                        symlink_issues.append(
                            {
                                "source": source_name,
                                "path": f"{source_name}/skills/{entry.name}/{rel}",
                                "reason": "symlink escapes root or is broken",
                            }
                        )
                    continue
                kept.append(dname)
            dirnames[:] = kept

            for fname in sorted(filenames):
                if fname.endswith(".pyc") or fname == ".DS_Store":
                    continue
                fpath = cur / fname
                rel = fpath.relative_to(entry_resolved).as_posix()
                if not _is_safe_inside(root_resolved, fpath):
                    symlink_issues.append(
                        {
                            "source": source_name,
                            "path": f"{source_name}/skills/{entry.name}/{rel}",
                            "reason": "symlink escapes root or is broken",
                        }
                    )
                    continue
                if not fpath.is_file():
                    continue
                text = _read_utf8_if_text(fpath)
                if text is not None:
                    findings.extend(
                        _common.scan_sensitive_text(text, f"{source_name}/skills/{entry.name}/{rel}")
                    )
                files_meta.append({"rel": rel, "abs_path": str(fpath), "is_text": text is not None})

        items.append(
            {
                "id": f"skill:{source_name}:{entry.name}",
                "kind": "skill",
                "source": source_name,
                "name": entry.name,
                "path": str(entry),
                "files": files_meta,
                "sensitive_findings": findings,
            }
        )


def _scan_markdown_dir(
    source_name: str,
    root: Path,
    root_resolved: Path,
    subdirs: tuple[str, ...],
    kind: str,
    items: list[dict[str, object]],
    symlink_issues: list[dict[str, str]],
) -> None:
    seen_names: set[str] = set()
    for subdir in subdirs:
        folder = root / subdir
        if not folder.exists() and not folder.is_symlink():
            continue
        if not _is_safe_inside(root_resolved, folder) or not folder.is_dir():
            if folder.is_symlink():
                symlink_issues.append(
                    {
                        "source": source_name,
                        "path": f"{source_name}/{subdir}",
                        "reason": "symlink escapes root or is broken",
                    }
                )
            continue
        for md_file in sorted(folder.glob("*.md"), key=lambda p: p.name):
            rel_label = f"{source_name}/{subdir}/{md_file.name}"
            if not _is_safe_inside(root_resolved, md_file):
                symlink_issues.append(
                    {"source": source_name, "path": rel_label, "reason": "symlink escapes root or is broken"}
                )
                continue
            if not md_file.is_file() or md_file.stem in seen_names:
                continue
            seen_names.add(md_file.stem)
            text = md_file.read_text(encoding="utf-8", errors="replace")
            findings = _common.scan_sensitive_text(text, rel_label)
            items.append(
                {
                    "id": f"{kind}:{source_name}:{md_file.stem}",
                    "kind": kind,
                    "source": source_name,
                    "name": md_file.stem,
                    "filename": md_file.name,
                    "path": str(md_file),
                    "sensitive_findings": findings,
                }
            )


def _scan_rules_in_root(
    source_name: str,
    root: Path,
    root_resolved: Path,
    items: list[dict[str, object]],
    symlink_issues: list[dict[str, str]],
) -> None:
    seen_rule_ids: set[str] = set()
    candidates: list[tuple[str, Path, str]] = []

    for root_file in ("AGENTS.md", "GEMINI.md"):
        candidates.append((root_file, root / root_file, root_file))

    rules_dir = root / "rules"
    if rules_dir.is_symlink() and not _is_safe_inside(root_resolved, rules_dir):
        symlink_issues.append(
            {"source": source_name, "path": f"{source_name}/rules", "reason": "symlink escapes root or is broken"}
        )
    elif rules_dir.is_dir() and _is_safe_inside(root_resolved, rules_dir):
        for md_file in sorted(rules_dir.glob("*.md"), key=lambda p: p.name):
            candidates.append((md_file.name, md_file, f"rules/{md_file.name}"))

    for rule_name, path, rel_in_source in candidates:
        if not path.exists() and not path.is_symlink():
            continue
        rel_label = f"{source_name}/{rel_in_source}"
        if not _is_safe_inside(root_resolved, path):
            symlink_issues.append(
                {"source": source_name, "path": rel_label, "reason": "symlink escapes root or is broken"}
            )
            continue
        if not path.is_file():
            continue
        item_id = f"rule:{source_name}:{rule_name}"
        if item_id in seen_rule_ids:
            item_id = f"rule:{source_name}:{rel_in_source}"
        seen_rule_ids.add(item_id)
        text = path.read_text(encoding="utf-8", errors="replace")
        items.append(
            {
                "id": item_id,
                "kind": "rule",
                "source": source_name,
                "name": rule_name,
                "filename": rule_name,
                "path": str(path),
                "sensitive_findings": _common.scan_sensitive_text(text, rel_label),
            }
        )


def _scan_mcp_in_root(
    source_name: str,
    root: Path,
    root_resolved: Path,
    items: list[dict[str, object]],
    symlink_issues: list[dict[str, str]],
    parse_errors: list[dict[str, str]],
) -> dict[str, dict[str, object]]:
    cached_json: dict[str, dict[str, object]] = {}
    seen_servers: set[str] = set()

    def _add_servers(
        source_file: str,
        servers_obj: object,
        *,
        flavor: str,
    ) -> None:
        if not isinstance(servers_obj, dict):
            return
        for srv_name, srv_cfg in sorted(servers_obj.items()):
            if not isinstance(srv_cfg, dict) or srv_name in seen_servers:
                continue
            seen_servers.add(srv_name)
            normalized = _normalize_mcp_server_config(srv_cfg, flavor=flavor)
            serialized = json.dumps(srv_cfg, indent=2, ensure_ascii=False)
            findings = _common.scan_sensitive_text(
                serialized, f"{source_name}/{source_file}#mcp.{srv_name}"
            )
            items.append(
                {
                    "id": f"mcp:{source_name}:{srv_name}",
                    "kind": "mcp",
                    "source": source_name,
                    "name": srv_name,
                    "path": str(root / source_file),
                    "source_file": source_file,
                    "config": normalized,
                    "raw_config": srv_cfg,
                    "sensitive_findings": findings,
                }
            )

    for json_file, container_key, flavor in (
        ("settings.json", "mcpServers", "standard"),
        (".mcp.json", "mcpServers", "standard"),
        ("mcp.json", "mcpServers", "standard"),
        ("mcp_config.json", "mcpServers", "standard"),
        ("opencode.json", "mcp", "opencode"),
    ):
        data = _load_json_safe(
            root / json_file,
            source_name,
            f"{source_name}/{json_file}",
            root_resolved,
            symlink_issues,
            parse_errors,
        )
        if data is not None:
            cached_json[json_file] = data
            _add_servers(json_file, data.get(container_key), flavor=flavor)

    toml_data = _load_toml_safe(
        root / "config.toml",
        source_name,
        f"{source_name}/config.toml",
        root_resolved,
        symlink_issues,
        parse_errors,
    )
    if toml_data is not None:
        _add_servers("config.toml", toml_data.get("mcp_servers"), flavor="codex-toml")

    return cached_json


def _resolve_hook_script(
    command: str,
    root_resolved: Path,
    source_name: str,
    symlink_issues: list[dict[str, str]],
) -> Path | None:
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()

    for tok in tokens:
        if not tok or tok.startswith("-"):
            continue
        cleaned = tok.strip("\"'")
        base_name = Path(cleaned).name.lower()
        if base_name in _INTERPRETERS:
            continue

        rel_candidate = cleaned
        for prefix in ("${CLAUDE_PLUGIN_ROOT}/", "$CLAUDE_PLUGIN_ROOT/", "${PLUGIN_ROOT}/", "./"):
            if rel_candidate.startswith(prefix):
                rel_candidate = rel_candidate[len(prefix) :]
                break

        candidate_path = Path(rel_candidate)
        if not candidate_path.is_absolute():
            candidate_path = root_resolved / candidate_path

        resolved = candidate_path.resolve(strict=False)
        if not resolved.is_relative_to(root_resolved):
            # Could be an external command (e.g., /usr/bin/env) or an escaping symlink inside root.
            if candidate_path.is_symlink() and candidate_path.parent.resolve(strict=False).is_relative_to(root_resolved):
                symlink_issues.append(
                    {
                        "source": source_name,
                        "path": f"{source_name}/{rel_candidate}",
                        "reason": "hook script symlink escapes root",
                    }
                )
            continue
        if candidate_path.is_symlink() and not candidate_path.exists():
            symlink_issues.append(
                {
                    "source": source_name,
                    "path": f"{source_name}/{rel_candidate}",
                    "reason": "broken hook script symlink",
                }
            )
            continue
        if candidate_path.is_file():
            return candidate_path
    return None


def _extract_hook_entries_from_event_map(
    events_map: dict[str, object],
    *,
    named_hook_id: str | None = None,
) -> list[dict[str, object]]:
    extracted: list[dict[str, object]] = []
    for event_name, entries in events_map.items():
        if not isinstance(event_name, str) or not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if isinstance(entry.get("hooks"), list):
                matcher = entry.get("matcher")
                matcher_str = str(matcher) if isinstance(matcher, str) and matcher.strip() else None
                for handler in entry["hooks"]:
                    if not isinstance(handler, dict):
                        continue
                    cmd = handler.get("command")
                    if isinstance(cmd, str) and cmd.strip():
                        extracted.append(
                            {
                                "event": event_name.strip(),
                                "matcher": matcher_str,
                                "command": cmd.strip(),
                                "timeout": handler.get("timeout", 10),
                                "preferred_id": named_hook_id,
                            }
                        )
            elif isinstance(entry.get("command"), str) and entry["command"].strip():
                matcher = entry.get("matcher")
                matcher_str = str(matcher) if isinstance(matcher, str) and matcher.strip() else None
                extracted.append(
                    {
                        "event": event_name.strip(),
                        "matcher": matcher_str,
                        "command": entry["command"].strip(),
                        "timeout": entry.get("timeout", 10),
                        "preferred_id": named_hook_id,
                    }
                )
    return extracted


def _scan_hooks_in_root(
    source_name: str,
    root: Path,
    root_resolved: Path,
    cached_json: dict[str, dict[str, object]],
    items: list[dict[str, object]],
    symlink_issues: list[dict[str, str]],
    parse_errors: list[dict[str, str]],
) -> None:
    raw_entries: list[tuple[str, dict[str, object]]] = []

    settings = cached_json.get("settings.json")
    if settings is not None and isinstance(settings.get("hooks"), dict):
        for entry in _extract_hook_entries_from_event_map(settings["hooks"]):  # type: ignore[arg-type]
            raw_entries.append(("settings.json", entry))

    for hook_rel in ("hooks/hooks.json", "hooks.json"):
        data = _load_json_safe(
            root / hook_rel,
            source_name,
            f"{source_name}/{hook_rel}",
            root_resolved,
            symlink_issues,
            parse_errors,
        )
        if data is None:
            continue
        if isinstance(data.get("hooks"), dict) and set(data.keys()) <= {"hooks", "description", "$schema"}:
            for entry in _extract_hook_entries_from_event_map(data["hooks"]):  # type: ignore[arg-type]
                raw_entries.append((hook_rel, entry))
        else:
            for hook_key, events_obj in sorted(data.items()):
                if isinstance(events_obj, dict):
                    for entry in _extract_hook_entries_from_event_map(events_obj, named_hook_id=hook_key):
                        raw_entries.append((hook_rel, entry))

    used_names: set[str] = set()
    for idx, (source_file, entry) in enumerate(raw_entries, start=1):
        event = str(entry["event"])
        command = str(entry["command"])
        timeout_raw = entry.get("timeout", 10)
        timeout = (
            timeout_raw
            if isinstance(timeout_raw, (int, float)) and not isinstance(timeout_raw, bool) and timeout_raw > 0
            else 10
        )

        script_path = _resolve_hook_script(command, root_resolved, source_name, symlink_issues)
        preferred = entry.get("preferred_id")
        if isinstance(preferred, str) and preferred.strip():
            base_name = _slugify(preferred)
        elif script_path is not None:
            base_name = _slugify(script_path.stem)
        else:
            base_name = f"{_slugify(event)}-{idx}"

        hook_name = base_name
        suffix = 2
        while hook_name in used_names:
            hook_name = f"{base_name}-{suffix}"
            suffix += 1
        used_names.add(hook_name)

        findings = _common.scan_sensitive_text(command, f"{source_name}/{source_file}#hook.{hook_name}")
        script_rel: str | None = None
        if script_path is not None:
            script_rel = script_path.resolve().relative_to(root_resolved).as_posix()
            script_text = _read_utf8_if_text(script_path)
            if script_text is not None:
                findings.extend(
                    _common.scan_sensitive_text(script_text, f"{source_name}/{script_rel}")
                )

        items.append(
            {
                "id": f"hook:{source_name}:{hook_name}",
                "kind": "hook",
                "source": source_name,
                "name": hook_name,
                "path": str(script_path or (root / source_file)),
                "source_file": source_file,
                "event": event,
                "matcher": entry.get("matcher"),
                "command": command,
                "timeout": timeout,
                "script_path": str(script_path) if script_path is not None else None,
                "script_filename": script_path.name if script_path is not None else f"{hook_name}.sh",
                "sensitive_findings": findings,
            }
        )


def scan_sources(search_roots: dict[str, Path] | None = None) -> dict[str, object]:
    """Scan local user/project customization roots without mutating any source files."""
    resolved_roots = _resolve_search_roots(search_roots)
    items: list[dict[str, object]] = []
    symlink_issues: list[dict[str, str]] = []
    parse_errors: list[dict[str, str]] = []

    for source_name, root in resolved_roots.items():
        if not root.is_dir():
            continue
        root_resolved = root.resolve()
        _scan_skills_in_root(source_name, root, root_resolved, items, symlink_issues)
        _scan_markdown_dir(
            source_name, root, root_resolved, ("commands", "command"), "command", items, symlink_issues
        )
        _scan_markdown_dir(
            source_name, root, root_resolved, ("agents", "agent"), "agent", items, symlink_issues
        )
        _scan_rules_in_root(source_name, root, root_resolved, items, symlink_issues)
        cached_json = _scan_mcp_in_root(
            source_name, root, root_resolved, items, symlink_issues, parse_errors
        )
        _scan_hooks_in_root(
            source_name, root, root_resolved, cached_json, items, symlink_issues, parse_errors
        )

    by_kind_name: dict[tuple[str, str], list[str]] = {}
    all_findings: list[dict[str, object]] = []
    for item in items:
        by_kind_name.setdefault((str(item["kind"]), str(item["name"])), []).append(str(item["id"]))
        for finding in item.get("sensitive_findings", []):  # type: ignore[attr-defined]
            if isinstance(finding, dict):
                all_findings.append({**finding, "item_id": item["id"]})

    collisions = [
        {"kind": kind, "name": name, "ids": ids}
        for (kind, name), ids in sorted(by_kind_name.items())
        if len(ids) > 1
    ]

    return {
        "ok": True,
        "roots": {k: str(v) for k, v in resolved_roots.items()},
        "items": items,
        "skills": [i for i in items if i["kind"] == "skill"],
        "commands": [i for i in items if i["kind"] == "command"],
        "agents": [i for i in items if i["kind"] == "agent"],
        "hooks": [i for i in items if i["kind"] == "hook"],
        "mcp_servers": [i for i in items if i["kind"] == "mcp"],
        "rules": [i for i in items if i["kind"] == "rule"],
        "collisions": collisions,
        "findings": all_findings,
        "symlink_issues": symlink_issues,
        "parse_errors": parse_errors,
    }


class _Sanitizer:
    """Applies home-path and globally deduplicated secret-literal sanitization."""

    def __init__(self) -> None:
        self.secret_to_env: dict[str, str] = {}
        self.env_vars: set[str] = set()

    def collect_env_refs(self, text: str) -> None:
        for match in _ENV_VAR_REF_RE.finditer(text):
            var_name = match.group(1)
            if var_name not in _BUILTIN_ENV_VARS:
                self.env_vars.add(var_name)

    def sanitize_text(self, text: str) -> str:
        findings = _common.scan_sensitive_text(text, "<harvest>")
        local_to_global: dict[str, str] = {}

        for finding in findings:
            if finding.get("kind") != "secret":
                continue
            local_env = str(finding["suggested_env"])
            raw_match = str(finding["match"])
            if raw_match.startswith("Bearer") and any(ch.isspace() for ch in raw_match):
                secret_val = raw_match.split(None, 1)[1]
            else:
                secret_val = raw_match
            global_env = self.secret_to_env.get(secret_val)
            if global_env is None:
                global_env = f"HARVEST_SECRET_{len(self.secret_to_env) + 1}"
                self.secret_to_env[secret_val] = global_env
            local_to_global[local_env] = global_env
            self.env_vars.add(global_env)

        sanitized, _ = _common.sanitize_text(text)
        if any(k != v for k, v in local_to_global.items()):
            sanitized = _HARVEST_VAR_RE.sub(
                lambda m: f"${{{local_to_global.get(m.group(1), m.group(1))}}}",
                sanitized,
            )
        self.collect_env_refs(sanitized)
        return sanitized

    def sanitize_value(self, value: object) -> object:
        if isinstance(value, str):
            return self.sanitize_text(value)
        if isinstance(value, list):
            return [self.sanitize_value(item) for item in value]
        if isinstance(value, dict):
            return {k: self.sanitize_value(v) for k, v in value.items()}
        return value


def _prompt_stdin(findings: list[dict[str, object]]) -> str:
    sys.stderr.write(f"Detected {len(findings)} sensitive/non-portable finding(s):\n")
    for finding in findings[:25]:
        sys.stderr.write(
            f"  - [{finding.get('kind')}] {finding.get('path')}:{finding.get('line')} "
            f"({finding.get('match')})\n"
        )
    if len(findings) > 25:
        sys.stderr.write(f"  ... and {len(findings) - 25} more\n")
    sys.stderr.write("Choose action: [s]anitize / [k]eep / [a]bort: ")
    sys.stderr.flush()
    try:
        raw = sys.stdin.readline()
    except OSError:
        return "abort"
    if not raw:
        return "abort"
    choice = raw.strip().lower()
    mapping = {
        "s": "sanitize",
        "sanitize": "sanitize",
        "k": "keep",
        "keep": "keep",
        "a": "abort",
        "abort": "abort",
    }
    return mapping.get(choice, "abort")


def _select_items(
    scan: dict[str, object],
    include_ids: list[str] | None,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = scan["items"]  # type: ignore[assignment]
    if include_ids is None:
        selected = list(items)
    else:
        by_id = {str(item["id"]): item for item in items}
        missing = [req for req in include_ids if req not in by_id]
        if missing:
            raise ValueError(f"Unknown harvest item ID(s): {', '.join(missing)}")
        seen: set[str] = set()
        selected = []
        for req in include_ids:
            if req not in seen:
                seen.add(req)
                selected.append(by_id[req])

    grouped: dict[tuple[str, str], list[str]] = {}
    for item in selected:
        grouped.setdefault((str(item["kind"]), str(item["name"])), []).append(str(item["id"]))
    collisions = [
        f"{kind} {name!r} ({', '.join(ids)})"
        for (kind, name), ids in sorted(grouped.items())
        if len(ids) > 1
    ]
    if collisions:
        raise ValueError(
            "Name collision in selected harvest items: "
            + "; ".join(collisions)
            + ". Pass include_ids (--include/--select) to choose one per colliding name."
        )
    return selected


def _resolve_sensitive_action(
    on_sensitive: str,
    selected_findings: list[dict[str, object]],
    prompt_fn: Callable[[list[dict[str, object]]], str] | None,
) -> str:
    if on_sensitive not in VALID_SENSITIVE_POLICIES:
        raise ValueError(
            f"Invalid on_sensitive policy {on_sensitive!r}; expected one of {VALID_SENSITIVE_POLICIES}"
        )
    if not selected_findings:
        return "sanitize" if on_sensitive == "sanitize" else "none"
    if on_sensitive == "block":
        return "block"
    if on_sensitive == "sanitize":
        return "sanitize"

    raw_choice = prompt_fn(selected_findings) if prompt_fn is not None else _prompt_stdin(selected_findings)
    normalized = str(raw_choice).strip().lower()
    aliases = {"s": "sanitize", "sanitize": "sanitize", "k": "keep", "keep": "keep", "a": "abort", "abort": "abort"}
    if normalized not in aliases:
        raise ValueError(
            f"Invalid prompt choice {raw_choice!r}; expected 'sanitize', 'keep', or 'abort'"
        )
    return aliases[normalized]


def _rewrite_skill_frontmatter_name(text: str, new_name: str) -> str:
    try:
        meta, body = _common.parse_frontmatter(text)
    except ValueError:
        return text
    if meta.get("name") == new_name:
        return text
    meta["name"] = new_name
    return sync_plugin._render_markdown_with_frontmatter(meta, body)  # noqa: SLF001


def _write_env_example(root: Path, env_vars: set[str], sanitizer: _Sanitizer) -> Path:
    env_path = root / ".env.example"
    lines = [
        "# Environment variables required by harvested plugin configs and handlers.",
        "# Fill in values in your local environment or .env (never commit real secrets).",
        "",
    ]
    if env_vars:
        for var_name in sorted(env_vars):
            comment = "Redacted secret literal" if var_name in sanitizer.secret_to_env.values() else "Referenced environment variable"
            lines.append(f"# {comment}")
            lines.append(f"{var_name}=")
    else:
        lines.append("# No extra secret variables required; hardcoded home paths were rewritten to $HOME.")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env_path


def import_harvest(
    out_dir: Path,
    name: str,
    search_roots: dict[str, Path] | None = None,
    on_sensitive: str = "block",
    include_ids: list[str] | None = None,
    targets: list[str] | None = None,
    prompt_fn: Callable[[list[dict[str, object]]], str] | None = None,
    description: str | None = None,
    version: str = "0.1.0",
    author_name: str = "Plugin Author",
    force: bool = False,
) -> dict[str, object]:
    """Import discovered customizations into a clean multi-harness plugin directory."""
    if not _common.is_valid_slug(name):
        raise ValueError(f"Invalid kebab-case plugin slug 'name': {name!r}")
    if not _common.is_valid_semver(version):
        raise ValueError(f"Invalid SemVer 'version': {version!r}")

    norm_targets = list(_common.PRIORITY_TARGETS) if targets is None else scaffold._dedupe_validate(  # noqa: SLF001
        targets, _common.PRIORITY_TARGETS, "targets"
    )
    if not norm_targets:
        raise ValueError("At least one target must be selected")

    scan = scan_sources(search_roots=search_roots)
    selected = _select_items(scan, include_ids)

    selected_findings: list[dict[str, object]] = []
    for item in selected:
        for finding in item.get("sensitive_findings", []):  # type: ignore[attr-defined]
            if isinstance(finding, dict):
                selected_findings.append({**finding, "item_id": item["id"]})

    action = _resolve_sensitive_action(on_sensitive, selected_findings, prompt_fn)
    if action in ("block", "abort"):
        return {
            "ok": False,
            "blocked": True,
            "aborted": action == "abort",
            "sensitive_action": action,
            "out_dir": str(out_dir),
            "findings": selected_findings,
            "selected_ids": [item["id"] for item in selected],
        }

    do_sanitize = action == "sanitize"
    sanitizer = _Sanitizer()
    warnings: list[str] = []
    if action == "keep" and selected_findings:
        warnings.append(
            f"Kept {len(selected_findings)} sensitive/non-portable finding(s) unredacted per user choice."
        )

    cap_order = list(_common.ALL_CAPABILITIES)
    present_caps: set[str] = set()
    kind_to_cap = {
        "skill": "skills",
        "command": "commands",
        "agent": "agents",
        "hook": "hooks",
        "mcp": "mcp",
        "rule": "rules",
    }
    for item in selected:
        cap = kind_to_cap.get(str(item["kind"]))
        if cap:
            present_caps.add(cap)
    capabilities = [c for c in cap_order if c in present_caps]

    out_root = Path(out_dir)
    clean_description = (description or f"Harvested multi-harness plugin for {name}.").strip()
    readme_existed = (out_root / "README.md").exists()

    scaffold.scaffold_project(
        target_dir=out_root,
        name=name,
        description=clean_description,
        targets=norm_targets,
        capabilities=[],
        version=version,
        author_name=author_name,
        force=force,
    )

    mcp_servers_map: dict[str, object] = {}
    canonical_hooks: list[dict[str, object]] = []
    copied_hook_handlers: dict[str, Path] = {}
    used_handler_names: set[str] = set()
    summary_lines: list[str] = []

    for item in selected:
        kind = str(item["kind"])
        item_name = str(item["name"])

        if kind == "skill":
            skill_slug = item_name if _common.is_valid_slug(item_name) else _slugify(item_name)
            dest_skill_dir = _common.safe_resolve_inside(out_root, f"skills/{skill_slug}")
            dest_skill_dir.mkdir(parents=True, exist_ok=True)
            for file_meta in item["files"]:  # type: ignore[attr-defined]
                rel = str(file_meta["rel"])
                src_path = Path(str(file_meta["abs_path"]))
                dest_file = _common.safe_resolve_inside(dest_skill_dir, rel)
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                if file_meta["is_text"]:
                    text = src_path.read_text(encoding="utf-8")
                    if do_sanitize:
                        text = sanitizer.sanitize_text(text)
                    else:
                        sanitizer.collect_env_refs(text)
                    if rel == "SKILL.md" and skill_slug != item_name:
                        text = _rewrite_skill_frontmatter_name(text, skill_slug)
                    dest_file.write_text(text, encoding="utf-8")
                else:
                    shutil.copyfile(src_path, dest_file)
            summary_lines.append(f"Imported skill {item['id']} -> skills/{skill_slug}/")

        elif kind in ("command", "agent"):
            folder = "commands" if kind == "command" else "agents"
            filename = str(item.get("filename") or f"{item_name}.md")
            dest_file = _common.safe_resolve_inside(out_root, f"{folder}/{filename}")
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            text = Path(str(item["path"])).read_text(encoding="utf-8", errors="replace")
            if do_sanitize:
                text = sanitizer.sanitize_text(text)
            else:
                sanitizer.collect_env_refs(text)
            dest_file.write_text(text, encoding="utf-8")
            summary_lines.append(f"Imported {kind} {item['id']} -> {folder}/{filename}")

        elif kind == "rule":
            filename = str(item.get("filename") or f"{item_name}.md")
            dest_file = _common.safe_resolve_inside(out_root, f"rules/{filename}")
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            text = Path(str(item["path"])).read_text(encoding="utf-8", errors="replace")
            if do_sanitize:
                text = sanitizer.sanitize_text(text)
            else:
                sanitizer.collect_env_refs(text)
            dest_file.write_text(text, encoding="utf-8")
            summary_lines.append(f"Imported rule {item['id']} -> rules/{filename}")

        elif kind == "mcp":
            cfg = dict(item["config"])  # type: ignore[arg-type]
            if do_sanitize:
                cfg = sanitizer.sanitize_value(cfg)  # type: ignore[assignment]
            else:
                sanitizer.collect_env_refs(json.dumps(cfg))
            bearer = cfg.get("bearerTokenEnvVar")
            if isinstance(bearer, str) and bearer.strip():
                sanitizer.env_vars.add(bearer.strip())
            mcp_servers_map[item_name] = cfg
            summary_lines.append(f"Imported MCP server {item['id']} -> mcp/servers.json#{item_name}")

        elif kind == "hook":
            hook_slug = item_name if _common.is_valid_slug(item_name) else _slugify(item_name, "hook")
            src_script_str = item.get("script_path")
            preferred_filename = str(item.get("script_filename") or f"{hook_slug}.sh")

            if isinstance(src_script_str, str) and src_script_str:
                src_script = Path(src_script_str)
                if preferred_filename in copied_hook_handlers and copied_hook_handlers[preferred_filename] == src_script:
                    handler_filename = preferred_filename
                else:
                    handler_filename = preferred_filename
                    if handler_filename in used_handler_names:
                        base_pref = f"{hook_slug}-{preferred_filename}"
                        handler_filename = base_pref
                        counter = 2
                        while handler_filename in used_handler_names:
                            handler_filename = f"{hook_slug}-{counter}-{preferred_filename}"
                            counter += 1
                    dest_handler = _common.safe_resolve_inside(out_root, f"hooks/handlers/{handler_filename}")
                    dest_handler.parent.mkdir(parents=True, exist_ok=True)
                    text = _read_utf8_if_text(src_script)
                    if text is not None:
                        if do_sanitize:
                            text = sanitizer.sanitize_text(text)
                        else:
                            sanitizer.collect_env_refs(text)
                        dest_handler.write_text(text, encoding="utf-8")
                    else:
                        shutil.copyfile(src_script, dest_handler)
                    copied_hook_handlers[handler_filename] = src_script
                    used_handler_names.add(handler_filename)
            else:
                handler_filename = f"{hook_slug}.sh"
                while handler_filename in used_handler_names:
                    handler_filename = f"{hook_slug}-{len(used_handler_names) + 1}.sh"
                used_handler_names.add(handler_filename)
                cmd_text = str(item["command"])
                if do_sanitize:
                    cmd_text = sanitizer.sanitize_text(cmd_text)
                else:
                    sanitizer.collect_env_refs(cmd_text)
                dest_handler = _common.safe_resolve_inside(out_root, f"hooks/handlers/{handler_filename}")
                dest_handler.parent.mkdir(parents=True, exist_ok=True)
                dest_handler.write_text(
                    "#!/usr/bin/env bash\nset -euo pipefail\n" + cmd_text + "\n",
                    encoding="utf-8",
                )

            hook_entry: dict[str, object] = {
                "id": hook_slug,
                "event": str(item["event"]),
                "handler": f"hooks/handlers/{handler_filename}",
                "timeout": item["timeout"],
                "enabled": True,
            }
            matcher = item.get("matcher")
            if isinstance(matcher, str) and matcher.strip():
                hook_entry["matcher"] = matcher.strip()
            canonical_hooks.append(hook_entry)
            summary_lines.append(f"Imported hook {item['id']} -> hooks/handlers/{handler_filename}")

    if "mcp" in capabilities:
        _common.write_json(out_root / "mcp" / "servers.json", {"mcpServers": mcp_servers_map})

    manifest = _common.load_json(out_root / "agent-plugin.json")
    manifest["capabilities"] = capabilities
    if "mcp" in capabilities:
        manifest["mcpServers"] = {"$ref": "mcp/servers.json"}
    else:
        manifest.pop("mcpServers", None)
    if "hooks" in capabilities:
        manifest["hooks"] = canonical_hooks
    else:
        manifest.pop("hooks", None)
    _common.write_json(out_root / "agent-plugin.json", manifest)

    if force or not readme_existed:
        (out_root / "README.md").write_text(
            scaffold._render_readme(name, clean_description, norm_targets, capabilities),  # noqa: SLF001
            encoding="utf-8",
        )

    env_example_path: Path | None = None
    if do_sanitize or sanitizer.env_vars:
        env_example_path = _write_env_example(out_root, sanitizer.env_vars, sanitizer)
        summary_lines.append("Wrote .env.example placeholder checklist")

    sync_result = sync_plugin.sync_plugin(out_root, force=force)
    validation = validate_plugin.validate_plugin(out_root, strict=False)

    return {
        "ok": bool(validation["ok"]),
        "blocked": False,
        "aborted": False,
        "out_dir": str(out_root.resolve()),
        "name": name,
        "targets": norm_targets,
        "capabilities": capabilities,
        "imported": [item["id"] for item in selected],
        "sensitive_action": action,
        "findings": selected_findings,
        "env_vars": sorted(sanitizer.env_vars),
        "env_example": str(env_example_path) if env_example_path is not None else None,
        "warnings": warnings,
        "migration_summary": summary_lines,
        "sync": sync_result,
        "validation": validation,
    }


def _parse_source_roots(raw_entries: list[str] | None) -> dict[str, Path] | None:
    if not raw_entries:
        return None
    roots: dict[str, Path] = {}
    for entry in raw_entries:
        if "=" not in entry:
            raise ValueError(f"Invalid --source-root {entry!r}; expected SOURCE_NAME=PATH")
        src_name, src_path = entry.split("=", 1)
        cleaned_name = src_name.strip()
        cleaned_path = src_path.strip()
        if not cleaned_name or not cleaned_path:
            raise ValueError(f"Invalid --source-root {entry!r}; expected SOURCE_NAME=PATH")
        roots[cleaned_name] = Path(cleaned_path)
    return roots


def _parse_multi_arg(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    parsed: list[str] = []
    for raw in values:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                parsed.append(cleaned)
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Discover and import local agent customizations into a multi-harness plugin."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true", help="Read-only scan across local customization roots.")
    mode.add_argument("--import", dest="do_import", action="store_true", help="Import discovered items into a plugin.")

    parser.add_argument("--out", default=".", help="Output plugin directory for --import (default: .)")
    parser.add_argument("--name", default=None, help="Kebab-case plugin slug for --import")
    parser.add_argument(
        "--on-sensitive",
        choices=VALID_SENSITIVE_POLICIES,
        default=None,
        help="How to handle secrets/home paths (default: prompt if TTY, else block)",
    )
    parser.add_argument(
        "--source-root",
        action="extend",
        nargs="+",
        default=None,
        help="Override discovery roots as SOURCE_NAME=PATH entries.",
    )
    parser.add_argument(
        "--include",
        "--select",
        dest="include_ids",
        action="extend",
        nargs="+",
        default=None,
        help="Specific item IDs to import (e.g. skill:claude-user:helper).",
    )
    parser.add_argument(
        "--targets",
        nargs="+",
        default=None,
        help="Target harnesses for --import (comma or space separated; default: all).",
    )
    parser.add_argument("--description", default=None, help="Plugin description for --import.")
    parser.add_argument("--version", default="0.1.0", help="SemVer version for --import (default: 0.1.0)")
    parser.add_argument("--author-name", default="Plugin Author", help="Author name for --import")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files in --out")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    args = parser.parse_args(argv)

    try:
        roots = _parse_source_roots(args.source_root)
        if args.scan:
            result = scan_sources(search_roots=roots)
            if args.as_json:
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                print(
                    f"Scanned {len(result['roots'])} root(s): "  # type: ignore[arg-type]
                    f"{len(result['items'])} item(s), "  # type: ignore[arg-type]
                    f"{len(result['collisions'])} collision(s), "  # type: ignore[arg-type]
                    f"{len(result['findings'])} sensitive finding(s)."  # type: ignore[arg-type]
                )
                for item in result["items"]:  # type: ignore[attr-defined]
                    print(f"  - {item['id']} ({item['path']})")
                for col in result["collisions"]:  # type: ignore[attr-defined]
                    print(f"  COLLISION [{col['kind']}] {col['name']}: {', '.join(col['ids'])}")
                for finding in result["findings"]:  # type: ignore[attr-defined]
                    print(
                        f"  FINDING [{finding['kind']}] {finding['path']}:{finding['line']} "
                        f"-> {finding['suggested_env']}"
                    )
            return 0

        if not args.name:
            raise ValueError("--name is required with --import")
        policy = args.on_sensitive or ("prompt" if sys.stdin.isatty() else "block")
        include_ids = _parse_multi_arg(args.include_ids)
        targets = _parse_multi_arg(args.targets)

        result = import_harvest(
            out_dir=Path(args.out),
            name=args.name,
            search_roots=roots,
            on_sensitive=policy,
            include_ids=include_ids,
            targets=targets,
            description=args.description,
            version=args.version,
            author_name=args.author_name,
            force=args.force,
        )
    except (ValueError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"harvest error: {exc}\n")
        return 1

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        if result.get("blocked"):
            sys.stderr.write(
                f"Harvest aborted ({result['sensitive_action']}): "
                f"{len(result['findings'])} sensitive finding(s) detected.\n"  # type: ignore[arg-type]
            )
            for finding in result["findings"]:  # type: ignore[attr-defined]
                sys.stderr.write(
                    f"  - [{finding['kind']}] {finding['path']}:{finding['line']} ({finding['match']})\n"
                )
        else:
            print(
                f"Harvested {len(result['imported'])} item(s) into {result['out_dir']} "  # type: ignore[arg-type]
                f"(validation={'PASS' if result['ok'] else 'FAIL'})."
            )
            for line in result["migration_summary"]:  # type: ignore[attr-defined]
                print(f"  - {line}")
            for warn in result["warnings"]:  # type: ignore[attr-defined]
                sys.stderr.write(f"WARNING: {warn}\n")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
