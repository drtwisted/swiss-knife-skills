"""Deterministic structural, schema, cross-harness, and hygiene validator for plugins."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402

_ANTIGRAVITY_GROUPED_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PreInvocation", "PostInvocation"})
_SKIP_DIR_NAMES = frozenset({"tests", "docs", ".git", ".superpowers", "__pycache__"})
_PLUGIN_SCAN_FILES = (
    "agent-plugin.json",
    "plugin.json",
    "hooks.json",
    "mcp.json",
    ".mcp.json",
    "mcp_config.json",
    "opencode.json",
    "package.json",
    "index.js",
    "AGENTS.md",
)
_PLUGIN_SCAN_DIRS = (
    ".claude-plugin",
    ".codex-plugin",
    ".antigravity-plugin",
    ".opencode",
    "skills",
    "commands",
    "agents",
    "hooks",
    "mcp",
    "rules",
)
_CODEX_FORBIDDEN_PREFIXES = (
    ".claude-plugin",
    ".antigravity-plugin",
    ".opencode",
    ".git",
    "dist",
    "tests",
    "docs",
    "index.js",
    "package.json",
    "opencode.json",
    "plugin.json",
    "hooks.json",
    "hooks/hooks.json",
    ".mcp.json",
    "agent-plugin.json",
)

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_FENCE_OPEN_RE = re.compile(r"^\s*(```+|~~~+)(.*)$")
_BARE_SCRIPT_RE = re.compile(r"(?<![A-Za-z0-9_./}-])(?:\./)?scripts/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*(?!/)")
_INTERPRETER_PREFIX_RE = re.compile(
    r"(?:^|[\s;|&(`\"'])(?:python3|python|bash|sh|node)(?:\s+-[A-Za-z0-9_=-]+)*\s+[\"']?$"
)
_SKIP_EXTERNAL_SCHEMES = ("http://", "https://", "mailto:", "file://", "tel:", "data:", "javascript:")
_NON_SHELL_FENCE_LANGS = frozenset({"markdown", "md", "json", "yaml", "yml", "toml"})


class _Diagnostics:
    """Collects validation errors and warnings and applies strictness promotion."""

    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def error(self, code: str, path: str, message: str) -> None:
        self.errors.append(
            {
                "code": code,
                "severity": "error",
                "path": path,
                "message": message,
            }
        )

    def warning(self, code: str, path: str, message: str) -> None:
        self.warnings.append(
            {
                "code": code,
                "severity": "warning",
                "path": path,
                "message": message,
            }
        )

    def build_result(self, checked_targets: list[str], *, strict: bool) -> dict[str, object]:
        errors = list(self.errors)
        warnings = list(self.warnings)
        if strict and warnings:
            for item in warnings:
                errors.append(
                    {
                        "code": item["code"],
                        "severity": "error",
                        "path": item["path"],
                        "message": item["message"],
                    }
                )
            warnings = []
        return {
            "ok": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "checked_targets": list(checked_targets),
        }


def _load_json_checked(
    root: Path,
    rel_path: str,
    missing_code: str,
    diags: _Diagnostics,
    *,
    required: bool = True,
) -> dict[str, object] | None:
    path = root / rel_path
    if not path.is_file():
        if required:
            diags.error(missing_code, rel_path, f"Missing required file: {rel_path}")
        return None
    try:
        return _common.load_json(path)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        diags.error("INVALID_JSON", rel_path, f"Invalid JSON object in {rel_path}: {exc}")
        return None


def _validate_str_enum_list(
    raw_value: object,
    allowed: tuple[str, ...],
    field_name: str,
    error_code: str,
    default: list[str],
    diags: _Diagnostics,
) -> tuple[list[str], bool]:
    if raw_value is None:
        return list(default), True
    if not isinstance(raw_value, list):
        diags.error(error_code, "agent-plugin.json", f"'{field_name}' must be a list of strings")
        return list(default), False

    deduped: list[str] = []
    seen: set[str] = set()
    valid = True
    for item in raw_value:
        if not isinstance(item, str) or item not in allowed:
            diags.error(error_code, "agent-plugin.json", f"Unsupported {field_name} entry: {item!r}")
            valid = False
            continue
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped, valid


def _resolve_requested_targets(
    targets_arg: list[str] | None,
    manifest_targets: list[str],
    diags: _Diagnostics,
) -> list[str]:
    if targets_arg is None:
        return list(manifest_targets)

    checked: list[str] = []
    seen: set[str] = set()
    for target in targets_arg:
        cleaned = target.strip()
        if not cleaned:
            continue
        if cleaned not in _common.PRIORITY_TARGETS:
            diags.error("INVALID_TARGETS", "agent-plugin.json", f"Unsupported target filter: {cleaned!r}")
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            checked.append(cleaned)
    if not checked:
        diags.error("INVALID_TARGETS", "agent-plugin.json", "No valid targets selected")
    return checked


def _check_manifest(
    root: Path,
    targets_arg: list[str] | None,
    diags: _Diagnostics,
) -> tuple[dict[str, object] | None, list[str], set[str], dict[str, object], list[dict[str, object]]]:
    raw = _load_json_checked(root, "agent-plugin.json", "MISSING_MANIFEST", diags, required=True)
    if raw is None:
        checked = _resolve_requested_targets(targets_arg, list(_common.PRIORITY_TARGETS), diags)
        return None, checked, set(), {}, []

    name = raw.get("name")
    if not isinstance(name, str) or not _common.is_valid_slug(name):
        diags.error("INVALID_PLUGIN_NAME", "agent-plugin.json", f"Invalid kebab-case slug 'name': {name!r}")

    version = raw.get("version")
    if not isinstance(version, str) or not _common.is_valid_semver(version):
        diags.error("INVALID_PLUGIN_VERSION", "agent-plugin.json", f"Invalid SemVer 'version': {version!r}")

    manifest_targets, _ = _validate_str_enum_list(
        raw.get("targets"),
        _common.PRIORITY_TARGETS,
        "targets",
        "INVALID_TARGETS",
        list(_common.PRIORITY_TARGETS),
        diags,
    )
    capabilities_list, _ = _validate_str_enum_list(
        raw.get("capabilities"),
        _common.ALL_CAPABILITIES,
        "capabilities",
        "INVALID_CAPABILITIES",
        [],
        diags,
    )
    capabilities = set(capabilities_list)
    checked_targets = _resolve_requested_targets(targets_arg, manifest_targets, diags)

    resolved_mcp: dict[str, object] = {}
    mcp_raw = raw.get("mcpServers")
    if mcp_raw is not None:
        if not isinstance(mcp_raw, dict):
            diags.error("INVALID_MCP_CONFIG", "agent-plugin.json", "'mcpServers' must be a JSON object")
        elif "$ref" in mcp_raw:
            ref_rel = mcp_raw["$ref"]
            if not isinstance(ref_rel, str):
                diags.error("INVALID_MCP_REF", "agent-plugin.json", "'mcpServers.$ref' must be a string path")
            else:
                try:
                    ref_path = _common.safe_resolve_inside(root, ref_rel)
                except ValueError as exc:
                    diags.error("INVALID_MCP_REF", "agent-plugin.json", f"Unsafe mcpServers.$ref: {exc}")
                else:
                    if not ref_path.is_file():
                        if "mcp" in capabilities:
                            diags.error("MISSING_MCP_REF", ref_rel, f"Referenced MCP file does not exist: {ref_rel}")
                    else:
                        try:
                            ref_data = _common.load_json(ref_path)
                        except (ValueError, json.JSONDecodeError, OSError) as exc:
                            diags.error("INVALID_JSON", ref_rel, f"Invalid JSON in {ref_rel}: {exc}")
                        else:
                            if isinstance(ref_data.get("mcpServers"), dict) and set(ref_data.keys()) <= {
                                "mcpServers",
                                "$schema",
                            }:
                                resolved_mcp = dict(ref_data["mcpServers"])
                            else:
                                resolved_mcp = dict(ref_data)
        else:
            resolved_mcp = dict(mcp_raw)

    for srv_name, srv_cfg in resolved_mcp.items():
        if not isinstance(srv_cfg, dict):
            diags.error(
                "INVALID_MCP_CONFIG",
                "agent-plugin.json",
                f"MCP server {srv_name!r} configuration must be a JSON object",
            )

    hooks: list[dict[str, object]] = []
    hooks_raw = raw.get("hooks", [])
    if hooks_raw is not None:
        if not isinstance(hooks_raw, list):
            diags.error("INVALID_HOOKS_CONFIG", "agent-plugin.json", "'hooks' must be a list")
        else:
            for idx, entry in enumerate(hooks_raw):
                if not isinstance(entry, dict):
                    diags.error("INVALID_HOOKS_CONFIG", "agent-plugin.json", f"Hook at index {idx} must be an object")
                    continue
                event = entry.get("event")
                handler = entry.get("handler")
                if not isinstance(event, str) or not event.strip():
                    diags.error("INVALID_HOOKS_CONFIG", "agent-plugin.json", f"Hook at index {idx} missing 'event'")
                    continue
                if not isinstance(handler, str) or not handler.strip():
                    diags.error("INVALID_HOOKS_CONFIG", "agent-plugin.json", f"Hook at index {idx} missing 'handler'")
                    continue
                try:
                    _common.safe_resolve_inside(root, handler)
                except ValueError as exc:
                    diags.error("INVALID_HOOK_HANDLER", "agent-plugin.json", f"Unsafe hook handler {handler!r}: {exc}")
                    continue
                timeout_raw = entry.get("timeout", 10)
                if not isinstance(timeout_raw, (int, float)) or isinstance(timeout_raw, bool) or timeout_raw <= 0:
                    diags.error(
                        "INVALID_HOOKS_CONFIG",
                        "agent-plugin.json",
                        f"Hook at index {idx} has invalid timeout: {timeout_raw!r}",
                    )
                hooks.append(entry)

    return raw, checked_targets, capabilities, resolved_mcp, hooks


def _check_version_lockstep(
    rel_path: str,
    manifest_data: dict[str, object] | None,
    canonical_version: str | None,
    diags: _Diagnostics,
) -> None:
    if manifest_data is None or not canonical_version or not _common.is_valid_semver(canonical_version):
        return
    found_version = manifest_data.get("version")
    if found_version != canonical_version:
        diags.error(
            "VERSION_MISMATCH",
            rel_path,
            f"Version {found_version!r} in {rel_path} does not match agent-plugin.json ({canonical_version!r})",
        )


def _strip_code_for_links(text: str) -> str:
    """Blank out fenced code blocks and inline code spans while preserving line breaks."""
    out_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in text.splitlines():
        fence_match = _FENCE_OPEN_RE.match(line)
        if not in_fence and fence_match:
            marker = fence_match.group(1)
            in_fence = True
            fence_char = marker[0]
            fence_len = len(marker)
            out_lines.append("")
            continue
        if in_fence:
            stripped = line.strip()
            if stripped.startswith(fence_char * fence_len) and set(stripped) == {fence_char}:
                in_fence = False
            out_lines.append("")
            continue
        out_lines.append(_INLINE_CODE_RE.sub("", line))
    return "\n".join(out_lines)


def _check_skill_links(
    root: Path,
    skill_dir: Path,
    rel_skill_md: str,
    body: str,
    diags: _Diagnostics,
) -> None:
    root_resolved = root.resolve()
    cleaned_body = _strip_code_for_links(body)

    for match in _MD_LINK_RE.finditer(cleaned_body):
        raw_target = match.group(1).strip()
        if not raw_target:
            continue
        if raw_target.startswith("<") and ">" in raw_target:
            target = raw_target[1 : raw_target.index(">")].strip()
        else:
            target = raw_target.split()[0]

        lower = target.lower()
        if target.startswith("#") or lower.startswith(_SKIP_EXTERNAL_SCHEMES):
            continue

        path_part = target.split("#", 1)[0].split("?", 1)[0].strip()
        if not path_part:
            continue

        if Path(path_part).is_absolute() or re.match(r"^[A-Za-z]:", path_part):
            diags.error(
                "BROKEN_SKILL_LINK",
                rel_skill_md,
                f"Skill link must be relative inside plugin root: {target!r}",
            )
            continue

        candidate = (skill_dir / path_part).resolve(strict=False)
        if not candidate.is_relative_to(root_resolved):
            diags.error(
                "BROKEN_SKILL_LINK",
                rel_skill_md,
                f"Relative link escapes plugin root: {target!r}",
            )
            continue
        if not candidate.exists():
            diags.error(
                "BROKEN_SKILL_LINK",
                rel_skill_md,
                f"Broken relative markdown link {target!r}",
            )


def _has_bare_script_in_segment(segment: str) -> str | None:
    for match in _BARE_SCRIPT_RE.finditer(segment):
        prefix = segment[: match.start()]
        if not _INTERPRETER_PREFIX_RE.search(prefix):
            return match.group(0)
    return None


def _check_skill_scripts(rel_skill_md: str, body: str, diags: _Diagnostics) -> None:
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_lang = ""

    for line_no, line in enumerate(body.splitlines(), start=1):
        fence_match = _FENCE_OPEN_RE.match(line)
        if not in_fence and fence_match:
            marker = fence_match.group(1)
            in_fence = True
            fence_char = marker[0]
            fence_len = len(marker)
            fence_lang = fence_match.group(2).strip().split()[0].lower() if fence_match.group(2).strip() else ""
            continue
        if in_fence:
            stripped = line.strip()
            if stripped.startswith(fence_char * fence_len) and set(stripped) == {fence_char}:
                in_fence = False
                fence_lang = ""
                continue
            if fence_lang in _NON_SHELL_FENCE_LANGS:
                continue
            if any(ch in line for ch in ("├", "└", "│")):
                continue
            bare = _has_bare_script_in_segment(line)
            if bare:
                diags.error(
                    "BARE_SCRIPT_INVOCATION",
                    rel_skill_md,
                    f"Line {line_no}: bare script invocation {bare!r} in code block must specify an interpreter (e.g. python3/bash)",
                )
            continue

        # Outside fenced code blocks: ignore markdown links, headings, and table rows.
        if re.match(r"^\s*#{1,6}\s", line) or re.match(r"^\s*\|", line):
            continue

        without_links = _MD_LINK_RE.sub(" ", line)
        for inline_match in _INLINE_CODE_RE.finditer(without_links):
            bare = _has_bare_script_in_segment(inline_match.group(1))
            if bare:
                diags.error(
                    "BARE_SCRIPT_INVOCATION",
                    rel_skill_md,
                    f"Line {line_no}: bare script invocation `{bare}` must specify an interpreter (e.g. python3/bash)",
                )

        prose_without_inline = _INLINE_CODE_RE.sub(" ", without_links)
        bare_prose = _has_bare_script_in_segment(prose_without_inline)
        if bare_prose:
            diags.error(
                "BARE_SCRIPT_INVOCATION",
                rel_skill_md,
                f"Line {line_no}: bare script invocation {bare_prose!r} must specify an interpreter (e.g. python3/bash)",
            )


def _check_skills(root: Path, diags: _Diagnostics) -> None:
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return

    for entry in sorted(skills_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        rel_skill_md = f"skills/{entry.name}/SKILL.md"
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            diags.error("MISSING_SKILL_MD", rel_skill_md, f"Skill directory {entry.name!r} is missing SKILL.md")
            continue

        try:
            text = skill_md.read_text(encoding="utf-8")
        except OSError as exc:
            diags.error("UNREADABLE_FILE", rel_skill_md, f"Cannot read {rel_skill_md}: {exc}")
            continue

        try:
            meta, body = _common.parse_frontmatter(text)
        except ValueError as exc:
            diags.error("INVALID_FRONTMATTER", rel_skill_md, f"Invalid YAML frontmatter: {exc}")
            continue

        skill_name = meta.get("name")
        if not isinstance(skill_name, str) or not _common.is_valid_slug(skill_name):
            diags.error(
                "INVALID_SKILL_NAME",
                rel_skill_md,
                f"Skill frontmatter 'name' must match kebab-case [a-z0-9-]+, got {skill_name!r}",
            )
        elif skill_name != entry.name:
            diags.error(
                "SKILL_NAME_MISMATCH",
                rel_skill_md,
                f"Skill frontmatter name {skill_name!r} does not match directory name {entry.name!r}",
            )

        desc = meta.get("description")
        if not isinstance(desc, str) or not desc.strip():
            diags.error("MISSING_SKILL_DESCRIPTION", rel_skill_md, "Skill frontmatter 'description' must be non-empty")
        else:
            if len(desc) > 1024:
                diags.error(
                    "SKILL_DESCRIPTION_TOO_LONG",
                    rel_skill_md,
                    f"Skill description exceeds 1024 characters ({len(desc)})",
                )
            if not desc.lstrip().startswith("Use when"):
                diags.warning(
                    "SKILL_DESCRIPTION_PREFIX",
                    rel_skill_md,
                    "Skill description should start with 'Use when'",
                )

        _check_skill_links(root, entry, rel_skill_md, body, diags)
        _check_skill_scripts(rel_skill_md, body, diags)


def _check_claude_code(
    root: Path,
    capabilities: set[str],
    canonical_version: str | None,
    diags: _Diagnostics,
) -> dict[str, object] | None:
    claude_dir = root / ".claude-plugin"
    manifest = _load_json_checked(root, ".claude-plugin/plugin.json", "MISSING_CLAUDE_MANIFEST", diags)
    _check_version_lockstep(".claude-plugin/plugin.json", manifest, canonical_version, diags)

    if claude_dir.is_dir():
        for entry in sorted(claude_dir.iterdir()):
            if entry.name != "plugin.json":
                diags.error(
                    "CLAUDE_NESTED_COMPONENT",
                    f".claude-plugin/{entry.name}",
                    f".claude-plugin/ must contain only plugin.json; found {entry.name!r}",
                )

    if "hooks" in capabilities:
        hooks_data = _load_json_checked(root, "hooks/hooks.json", "MISSING_CLAUDE_HOOKS", diags)
        if hooks_data is not None:
            hooks_map = hooks_data.get("hooks")
            if not isinstance(hooks_map, dict):
                diags.error("INVALID_CLAUDE_HOOKS", "hooks/hooks.json", "hooks/hooks.json must contain a 'hooks' object")
            else:
                for event_name, groups in hooks_map.items():
                    if not isinstance(groups, list):
                        diags.error(
                            "INVALID_CLAUDE_HOOKS",
                            "hooks/hooks.json",
                            f"Event {event_name!r} must map to a list of hook groups",
                        )
                        continue
                    for group in groups:
                        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                            continue
                        for handler in group["hooks"]:
                            if not isinstance(handler, dict):
                                continue
                            cmd = handler.get("command")
                            if isinstance(cmd, str) and "${CLAUDE_PLUGIN_ROOT}" not in cmd:
                                diags.error(
                                    "CLAUDE_HOOK_MISSING_ROOT",
                                    "hooks/hooks.json",
                                    f"Hook command for {event_name!r} must reference ${{CLAUDE_PLUGIN_ROOT}}: {cmd!r}",
                                )

    claude_mcp: dict[str, object] | None = None
    if "mcp" in capabilities:
        claude_mcp = _load_json_checked(root, ".mcp.json", "MISSING_CLAUDE_MCP", diags)
        if claude_mcp is not None and not isinstance(claude_mcp.get("mcpServers"), dict):
            diags.error("INVALID_CLAUDE_MCP", ".mcp.json", ".mcp.json must contain an 'mcpServers' object")
    return claude_mcp


def _check_opencode(
    root: Path,
    plugin_name: str | None,
    capabilities: set[str],
    canonical_version: str | None,
    diags: _Diagnostics,
) -> dict[str, object] | None:
    pkg = _load_json_checked(root, "package.json", "MISSING_OPENCODE_PACKAGE", diags)
    _check_version_lockstep("package.json", pkg, canonical_version, diags)
    if pkg is not None:
        if pkg.get("type") != "module":
            diags.error("OPENCODE_PACKAGE_NOT_ESM", "package.json", 'package.json must set "type": "module"')
        main_entry = pkg.get("main")
        if not isinstance(main_entry, str) or not main_entry.strip():
            diags.error("OPENCODE_INVALID_MAIN", "package.json", 'package.json must set a valid "main" entrypoint')
        else:
            try:
                main_path = _common.safe_resolve_inside(root, main_entry)
            except ValueError as exc:
                diags.error("OPENCODE_INVALID_MAIN", "package.json", f"Invalid package.json 'main': {exc}")
            else:
                if not main_path.is_file():
                    diags.error(
                        "OPENCODE_INVALID_MAIN",
                        "package.json",
                        f"package.json 'main' target does not exist: {main_entry!r}",
                    )

    index_path = root / "index.js"
    if not index_path.is_file():
        diags.error("MISSING_OPENCODE_INDEX", "index.js", "Missing OpenCode root entrypoint index.js")
    else:
        try:
            index_text = index_path.read_text(encoding="utf-8")
        except OSError as exc:
            diags.error("UNREADABLE_FILE", "index.js", f"Cannot read index.js: {exc}")
        else:
            if "export" not in index_text:
                diags.error("INVALID_OPENCODE_INDEX", "index.js", "index.js must export the OpenCode plugin")

    gen_js = root / ".opencode" / "plugins" / "_generated.js"
    if not gen_js.is_file():
        diags.error(
            "MISSING_OPENCODE_PLUGIN",
            ".opencode/plugins/_generated.js",
            "Missing generated OpenCode plugin module .opencode/plugins/_generated.js",
        )

    if isinstance(plugin_name, str) and _common.is_valid_slug(plugin_name):
        user_js_rel = f".opencode/plugins/{plugin_name}.js"
        if not (root / user_js_rel).is_file():
            diags.error(
                "MISSING_OPENCODE_PLUGIN",
                user_js_rel,
                f"Missing OpenCode user plugin module {user_js_rel}",
            )

    oc_json = _load_json_checked(root, "opencode.json", "MISSING_OPENCODE_CONFIG", diags)
    if oc_json is not None and "mcp" in capabilities and not isinstance(oc_json.get("mcp"), dict):
        diags.error("MISSING_OPENCODE_MCP", "opencode.json", "opencode.json must contain an 'mcp' object")

    if "commands" in capabilities and (root / "commands").is_dir():
        for src in sorted((root / "commands").glob("*.md")):
            if src.is_file() and not (root / ".opencode" / "commands" / src.name).is_file():
                diags.error(
                    "UNSYNCED_OPENCODE_COMMAND",
                    f".opencode/commands/{src.name}",
                    f"Missing synced OpenCode command .opencode/commands/{src.name}",
                )

    if "agents" in capabilities and (root / "agents").is_dir():
        for src in sorted((root / "agents").glob("*.md")):
            if src.is_file() and not (root / ".opencode" / "agents" / src.name).is_file():
                diags.error(
                    "UNSYNCED_OPENCODE_AGENT",
                    f".opencode/agents/{src.name}",
                    f"Missing synced OpenCode agent .opencode/agents/{src.name}",
                )

    return oc_json


def _check_codex(
    root: Path,
    capabilities: set[str],
    canonical_version: str | None,
    diags: _Diagnostics,
) -> dict[str, object] | None:
    codex_manifest = _load_json_checked(root, ".codex-plugin/plugin.json", "MISSING_CODEX_MANIFEST", diags)
    _check_version_lockstep(".codex-plugin/plugin.json", codex_manifest, canonical_version, diags)

    if codex_manifest is not None:
        skills_ref = codex_manifest.get("skills")
        if isinstance(skills_ref, str) and skills_ref.strip():
            try:
                _common.safe_resolve_inside(root, skills_ref)
            except ValueError as exc:
                diags.error("INVALID_CODEX_MANIFEST", ".codex-plugin/plugin.json", f"Invalid 'skills' path: {exc}")

    codex_mcp: dict[str, object] | None = None
    if "mcp" in capabilities:
        codex_mcp = _load_json_checked(root, "mcp.json", "MISSING_CODEX_MCP", diags)
        if codex_mcp is not None and not isinstance(codex_mcp.get("mcpServers"), dict):
            diags.error("INVALID_CODEX_MCP", "mcp.json", "mcp.json must contain an 'mcpServers' object")

    if (_SCRIPT_DIR / "package_codex.py").is_file():
        try:
            import package_codex  # type: ignore[import-not-found]
        except ImportError:
            package_codex = None
        if package_codex is not None and hasattr(package_codex, "package_codex"):
            try:
                pkg_result = package_codex.package_codex(root, check_only=True)
            except (ValueError, FileNotFoundError, OSError) as exc:
                diags.error("CODEX_PACKAGE_CHECK_FAILED", ".codex-plugin/plugin.json", str(exc))
            else:
                files = pkg_result.get("files") if isinstance(pkg_result, dict) else None
                if isinstance(files, list):
                    for rel in files:
                        rel_str = str(rel).lstrip("./")
                        if any(
                            rel_str == prefix or rel_str.startswith(f"{prefix}/")
                            for prefix in _CODEX_FORBIDDEN_PREFIXES
                        ):
                            diags.error(
                                "CODEX_FOREIGN_FILE_INCLUDED",
                                rel_str,
                                f"Codex package check included forbidden path {rel_str!r}",
                            )
    return codex_mcp


def _is_legacy_sse_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/")
    return path == "/sse" or path.endswith("/sse")


def _check_antigravity(
    root: Path,
    capabilities: set[str],
    canonical_version: str | None,
    diags: _Diagnostics,
) -> dict[str, object] | None:
    ag_sub = _load_json_checked(
        root, ".antigravity-plugin/plugin.json", "MISSING_ANTIGRAVITY_MANIFEST", diags
    )
    ag_root = _load_json_checked(root, "plugin.json", "MISSING_ANTIGRAVITY_MANIFEST", diags)
    _check_version_lockstep(".antigravity-plugin/plugin.json", ag_sub, canonical_version, diags)
    _check_version_lockstep("plugin.json", ag_root, canonical_version, diags)

    if (root / "hooks" / "hooks.json").is_file() and not (root / "hooks.json").is_file():
        diags.error(
            "ANTIGRAVITY_MISSING_ROOT_HOOKS",
            "hooks.json",
            "hooks/hooks.json exists without root hooks.json required by Antigravity",
        )

    if "hooks" in capabilities:
        ag_hooks = _load_json_checked(root, "hooks.json", "MISSING_ANTIGRAVITY_HOOKS", diags)
        if ag_hooks is not None:
            if "hooks" in ag_hooks and isinstance(ag_hooks["hooks"], dict) and len(ag_hooks) <= 2:
                diags.error(
                    "INVALID_ANTIGRAVITY_HOOKS",
                    "hooks.json",
                    "Root hooks.json appears to use Claude-style {'hooks': ...} wrapper instead of named-hook map",
                )
            else:
                for hook_id, events_obj in ag_hooks.items():
                    if not isinstance(events_obj, dict):
                        diags.error(
                            "INVALID_ANTIGRAVITY_HOOKS",
                            "hooks.json",
                            f"Hook {hook_id!r} in hooks.json must map to an event object",
                        )
                        continue
                    for event_name, entries in events_obj.items():
                        if not isinstance(entries, list) or not entries:
                            diags.error(
                                "INVALID_ANTIGRAVITY_HOOKS",
                                "hooks.json",
                                f"Hook {hook_id!r} event {event_name!r} must be a non-empty list",
                            )
                            continue
                        if event_name in _ANTIGRAVITY_GROUPED_EVENTS:
                            for entry in entries:
                                if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
                                    diags.error(
                                        "INVALID_ANTIGRAVITY_HOOKS",
                                        "hooks.json",
                                        f"Grouped event {event_name!r} under {hook_id!r} must use {{matcher?, hooks: [...]}}",
                                    )

    ag_mcp: dict[str, object] | None = None
    if "mcp" in capabilities:
        ag_mcp = _load_json_checked(root, "mcp_config.json", "MISSING_ANTIGRAVITY_MCP", diags)
        if ag_mcp is not None:
            servers = ag_mcp.get("mcpServers")
            if not isinstance(servers, dict):
                diags.error("INVALID_ANTIGRAVITY_MCP", "mcp_config.json", "mcp_config.json must contain 'mcpServers'")
            else:
                for srv_name, srv_cfg in servers.items():
                    if isinstance(srv_cfg, dict) and isinstance(srv_cfg.get("url"), str):
                        if _is_legacy_sse_url(srv_cfg["url"]):
                            diags.warning(
                                "ANTIGRAVITY_LEGACY_SSE_URL",
                                "mcp_config.json",
                                f"MCP server {srv_name!r} uses legacy /sse URL ({srv_cfg['url']!r}); prefer Streamable HTTP",
                            )
    return ag_mcp


def _summarize_standard_mcp(servers_obj: object) -> dict[str, tuple[str, str]]:
    summary: dict[str, tuple[str, str]] = {}
    if not isinstance(servers_obj, dict):
        return summary
    for name, cfg in servers_obj.items():
        if not isinstance(cfg, dict):
            continue
        if isinstance(cfg.get("command"), str):
            summary[str(name)] = ("stdio", str(cfg["command"]))
        elif isinstance(cfg.get("url"), str):
            summary[str(name)] = ("http", str(cfg["url"]))
        else:
            summary[str(name)] = ("unknown", "")
    return summary


def _summarize_opencode_mcp(mcp_obj: object) -> dict[str, tuple[str, str]]:
    summary: dict[str, tuple[str, str]] = {}
    if not isinstance(mcp_obj, dict):
        return summary
    for name, cfg in mcp_obj.items():
        if not isinstance(cfg, dict):
            continue
        srv_type = cfg.get("type")
        cmd = cfg.get("command")
        if srv_type == "local" and isinstance(cmd, list) and cmd:
            summary[str(name)] = ("stdio", str(cmd[0]))
        elif srv_type == "remote" and isinstance(cfg.get("url"), str):
            summary[str(name)] = ("http", str(cfg["url"]))
        else:
            summary[str(name)] = ("unknown", "")
    return summary


def _check_cross_harness_consistency(
    root: Path,
    capabilities: set[str],
    canonical_mcp: dict[str, object],
    hooks: list[dict[str, object]],
    target_mcps: dict[str, tuple[str, dict[str, tuple[str, str]]]],
    diags: _Diagnostics,
) -> None:
    if "hooks" in capabilities:
        if not (root / "hooks" / "bridge.py").is_file():
            diags.error("MISSING_HOOK_BRIDGE", "hooks/bridge.py", "Missing hooks/bridge.py runtime bridge")
        for hook in hooks:
            if not hook.get("enabled", True):
                continue
            handler = hook.get("handler")
            if isinstance(handler, str) and handler.strip():
                try:
                    handler_path = _common.safe_resolve_inside(root, handler)
                except ValueError:
                    continue
                if not handler_path.is_file():
                    diags.error(
                        "MISSING_HOOK_HANDLER",
                        handler,
                        f"Referenced enabled hook handler does not exist: {handler}",
                    )

    if "mcp" not in capabilities or not target_mcps:
        return

    reference = _summarize_standard_mcp(canonical_mcp)
    if not reference:
        # Fallback reference from union if canonical map was empty
        for _, (_, srv_map) in target_mcps.items():
            for srv_name, spec in srv_map.items():
                reference.setdefault(srv_name, spec)

    all_server_names = set(reference.keys())
    for _, (_, srv_map) in target_mcps.items():
        all_server_names.update(srv_map.keys())

    for _, (rel_path, srv_map) in target_mcps.items():
        missing = sorted(all_server_names - set(srv_map.keys()))
        for srv_name in missing:
            diags.error(
                "MCP_SERVER_MISMATCH",
                rel_path,
                f"{rel_path} is missing MCP server {srv_name!r}",
            )
        extra = sorted(set(srv_map.keys()) - set(reference.keys())) if reference else []
        for srv_name in extra:
            diags.error(
                "MCP_SERVER_MISMATCH",
                rel_path,
                f"{rel_path} defines unexpected MCP server {srv_name!r} not in canonical config",
            )
        for srv_name, ref_spec in reference.items():
            if srv_name in srv_map and srv_map[srv_name] != ref_spec:
                diags.error(
                    "MCP_TRANSPORT_MISMATCH",
                    rel_path,
                    f"MCP server {srv_name!r} in {rel_path} ({srv_map[srv_name]}) mismatches canonical ({ref_spec})",
                )


def _check_symlink_safety(
    path: Path,
    rel_path: str,
    root_resolved: Path,
    diags: _Diagnostics,
) -> bool:
    """Return False (and record error) if *path* is an escaping or broken symlink."""
    if not path.is_symlink():
        return True
    resolved = path.resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        diags.error("SYMLINK_ESCAPE", rel_path, f"Symlink escapes plugin root: {rel_path}")
        return False
    if not path.exists():
        diags.error("BROKEN_SYMLINK", rel_path, f"Broken symlink: {rel_path}")
        return False
    return True


def _scan_path_hygiene(root: Path, root_resolved: Path, path: Path, diags: _Diagnostics) -> None:
    rel_path = path.relative_to(root).as_posix()
    if not _check_symlink_safety(path, rel_path, root_resolved, diags):
        return

    if path.is_dir():
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            current_dir = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname in _SKIP_DIR_NAMES:
                    continue
                sub = current_dir / dname
                sub_rel = sub.relative_to(root).as_posix()
                if sub.is_symlink():
                    _check_symlink_safety(sub, sub_rel, root_resolved, diags)
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if fname.endswith(".pyc"):
                    continue
                _scan_file_hygiene(root, root_resolved, current_dir / fname, diags)
    elif path.is_file():
        _scan_file_hygiene(root, root_resolved, path, diags)


def _scan_file_hygiene(root: Path, root_resolved: Path, file_path: Path, diags: _Diagnostics) -> None:
    rel_path = file_path.relative_to(root).as_posix()
    if not _check_symlink_safety(file_path, rel_path, root_resolved, diags):
        return

    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        diags.error("UNREADABLE_FILE", rel_path, f"Cannot read {rel_path}: {exc}")
        return

    if b"\x00" in raw_bytes:
        return
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return

    for finding in _common.scan_sensitive_text(text, rel_path):
        kind = finding["kind"]
        line_no = finding["line"]
        match_text = finding["match"]
        suggested = finding["suggested_env"]
        if kind == "home_path":
            diags.error(
                "HARDCODED_HOME_PATH",
                rel_path,
                f"Line {line_no}: hardcoded home path {match_text!r}; use ${suggested} instead",
            )
        else:
            diags.error(
                "HARDCODED_SECRET",
                rel_path,
                f"Line {line_no}: hardcoded secret literal {match_text!r}; use ${{{suggested}}} instead",
            )


def _check_portability_and_hygiene(root: Path, diags: _Diagnostics) -> None:
    root_resolved = root.resolve()
    for rel in _PLUGIN_SCAN_FILES:
        candidate = root / rel
        if candidate.exists() or candidate.is_symlink():
            _scan_path_hygiene(root, root_resolved, candidate, diags)
    for rel_dir in _PLUGIN_SCAN_DIRS:
        candidate_dir = root / rel_dir
        if candidate_dir.exists() or candidate_dir.is_symlink():
            _scan_path_hygiene(root, root_resolved, candidate_dir, diags)


def validate_plugin(
    plugin_root: Path,
    targets: list[str] | None = None,
    strict: bool = False,
) -> dict[str, object]:
    """Run all deterministic structural, schema, cross-harness, and hygiene checks."""
    root = Path(plugin_root)
    diags = _Diagnostics()

    if not root.is_dir():
        checked = _resolve_requested_targets(targets, list(_common.PRIORITY_TARGETS), diags)
        diags.error("MISSING_ROOT", ".", f"Plugin root directory does not exist: {root}")
        return diags.build_result(checked, strict=strict)

    raw_manifest, checked_targets, capabilities, canonical_mcp, hooks = _check_manifest(root, targets, diags)
    plugin_name = raw_manifest.get("name") if isinstance(raw_manifest, dict) else None
    canonical_version = (
        str(raw_manifest["version"])
        if isinstance(raw_manifest, dict) and isinstance(raw_manifest.get("version"), str)
        else None
    )

    _check_skills(root, diags)

    target_mcps: dict[str, tuple[str, dict[str, tuple[str, str]]]] = {}
    if "claude-code" in checked_targets:
        claude_mcp = _check_claude_code(root, capabilities, canonical_version, diags)
        if claude_mcp is not None:
            target_mcps["claude-code"] = (".mcp.json", _summarize_standard_mcp(claude_mcp.get("mcpServers")))

    if "opencode" in checked_targets:
        oc_json = _check_opencode(
            root,
            plugin_name if isinstance(plugin_name, str) else None,
            capabilities,
            canonical_version,
            diags,
        )
        if oc_json is not None and "mcp" in capabilities:
            target_mcps["opencode"] = ("opencode.json", _summarize_opencode_mcp(oc_json.get("mcp")))

    if "codex" in checked_targets:
        codex_mcp = _check_codex(root, capabilities, canonical_version, diags)
        if codex_mcp is not None:
            target_mcps["codex"] = ("mcp.json", _summarize_standard_mcp(codex_mcp.get("mcpServers")))

    if "antigravity" in checked_targets:
        ag_mcp = _check_antigravity(root, capabilities, canonical_version, diags)
        if ag_mcp is not None:
            target_mcps["antigravity"] = ("mcp_config.json", _summarize_standard_mcp(ag_mcp.get("mcpServers")))

    _check_cross_harness_consistency(root, capabilities, canonical_mcp, hooks, target_mcps, diags)
    _check_portability_and_hygiene(root, diags)

    return diags.build_result(checked_targets, strict=strict)


def _format_human_report(result: dict[str, object]) -> str:
    lines: list[str] = []
    targets = ", ".join(result["checked_targets"])  # type: ignore[arg-type]
    status = "PASS" if result["ok"] else "FAIL"
    lines.append(
        f"Validation {status} (targets: {targets or 'none'}; "
        f"errors: {len(result['errors'])}, warnings: {len(result['warnings'])})"  # type: ignore[arg-type]
    )
    for err in result["errors"]:  # type: ignore[attr-defined]
        lines.append(f"ERROR [{err['code']}] {err['path']}: {err['message']}")
    for warn in result["warnings"]:  # type: ignore[attr-defined]
        lines.append(f"WARNING [{warn['code']}] {warn['path']}: {warn['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a multi-harness agent plugin directory.")
    parser.add_argument("--root", default=".", help="Path to plugin root directory (default: .)")
    parser.add_argument(
        "--targets",
        default=None,
        help="Comma-separated list of targets to validate (default: from agent-plugin.json)",
    )
    parser.add_argument("--strict", action="store_true", help="Promote warnings to errors.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)

    targets_list = None if args.targets is None else [part.strip() for part in args.targets.split(",")]
    result = validate_plugin(Path(args.root), targets=targets_list, strict=args.strict)

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(_format_human_report(result))

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
