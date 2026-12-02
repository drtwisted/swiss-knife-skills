"""Deterministic multi-harness project scaffolder for agent plugins."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402
import sync_plugin  # noqa: E402
import validate_plugin  # noqa: E402

_BUNDLED_SCRIPTS: tuple[str, ...] = (
    "_common.py",
    "sync_plugin.py",
    "validate_plugin.py",
    "package_codex.py",
    "bridge.py",
)


def _dedupe_validate(items: list[str], allowed: tuple[str, ...], field_name: str) -> list[str]:
    if not isinstance(items, list):
        raise ValueError(f"{field_name!r} must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"{field_name!r} entries must be strings, got {type(item).__name__}")
        cleaned = item.strip()
        if cleaned not in allowed:
            raise ValueError(f"Unsupported {field_name} value: {item!r}")
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _display_name(slug: str) -> str:
    return " ".join(part.capitalize() for part in slug.split("-") if part)


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _skill_description(name: str, description: str) -> str:
    single_line = " ".join(description.split())
    if single_line.startswith("Use when"):
        text = single_line
    else:
        text = f"Use when working with {name}: {single_line}"
    if len(text) > 1024:
        text = text[:1021].rstrip() + "..."
    return text


def _build_manifest(
    *,
    name: str,
    description: str,
    version: str,
    author_name: str,
    targets: list[str],
    capabilities: list[str],
) -> dict[str, object]:
    cap_set = set(capabilities)
    manifest: dict[str, object] = {
        "name": name,
        "displayName": _display_name(name),
        "version": version,
        "description": description,
        "author": {"name": author_name},
        "license": "MIT",
        "targets": targets,
        "capabilities": capabilities,
    }
    if "mcp" in cap_set:
        manifest["mcpServers"] = {"$ref": "mcp/servers.json"}
    if "hooks" in cap_set:
        manifest["hooks"] = [
            {
                "id": "session-start",
                "event": "SessionStart",
                "handler": "hooks/handlers/session_start.py",
                "timeout": 10,
                "enabled": True,
            },
            {
                "id": "pre-shell-guard",
                "event": "PreToolUse",
                "matcher": "Bash|run_command|bash",
                "handler": "hooks/handlers/pre_tool.py",
                "timeout": 10,
                "enabled": True,
            },
        ]
    return manifest


def _render_readme(name: str, description: str, targets: list[str], capabilities: list[str]) -> str:
    display = _display_name(name)
    targets_list = ", ".join(targets)
    caps_list = ", ".join(capabilities) if capabilities else "none"
    return (
        f"# {display}\n\n"
        f"{description}\n\n"
        f"- **Targets:** {targets_list}\n"
        f"- **Capabilities:** {caps_list}\n\n"
        "## Maintenance\n\n"
        "Edit `agent-plugin.json` and shared components (`skills/`, `commands/`, `agents/`, `rules/`, "
        "`hooks/handlers/`, `mcp/servers.json`), then run:\n\n"
        "```bash\n"
        "python3 scripts/sync_plugin.py\n"
        "python3 scripts/validate_plugin.py --strict\n"
        "```\n"
    )


def _render_skill_md(name: str, description: str) -> str:
    display = _display_name(name)
    skill_desc = _skill_description(name, description)
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {_yaml_quote(skill_desc)}\n"
        "---\n\n"
        f"# {display}\n\n"
        f"{description}\n\n"
        "## Workflow\n\n"
        "1. Update shared plugin source files and `agent-plugin.json`.\n"
        "2. Sync generated harness configurations:\n\n"
        "```bash\n"
        "python3 scripts/sync_plugin.py\n"
        "python3 scripts/validate_plugin.py --strict\n"
        "```\n"
    )


def _render_openai_yaml(name: str, description: str) -> str:
    display = _display_name(name)
    short_desc = " ".join(description.split())
    if len(short_desc) > 200:
        short_desc = short_desc[:197].rstrip() + "..."
    return (
        "interface:\n"
        f"  display_name: {_yaml_quote(display)}\n"
        f"  short_description: {_yaml_quote(short_desc)}\n"
        f"  default_prompt: {_yaml_quote(f'Use ${name} for this task.')}\n"
    )


def _render_starter_command(name: str) -> str:
    return (
        "---\n"
        f"description: Show status and available capabilities for {name}\n"
        "---\n\n"
        f"Summarize the workspace configuration and active capabilities for `{name}`.\n"
    )


def _render_starter_agent(name: str) -> str:
    return (
        "---\n"
        f"description: Focused helper subagent for {name}\n"
        "mode: subagent\n"
        "tools:\n"
        "  read: true\n"
        "  grep: true\n"
        "  glob: true\n"
        "---\n\n"
        f"Inspect relevant repository files for `{name}` and return concise, verified findings.\n"
    )


def _render_rules_md(name: str) -> str:
    display = _display_name(name)
    return (
        f"# {display} Rules\n\n"
        "- Keep shared `skills/`, `commands/`, `agents/`, and `rules/` harness-agnostic.\n"
        "- Run `python3 scripts/sync_plugin.py` and `python3 scripts/validate_plugin.py --strict` after edits.\n"
    )


def _render_session_start_handler(name: str) -> str:
    display = _display_name(name)
    return (
        '"""Canonical SessionStart hook handler."""\n\n'
        "from __future__ import annotations\n\n"
        "import json\n"
        "import sys\n\n\n"
        "def main() -> int:\n"
        "    raw = sys.stdin.read().strip()\n"
        "    _payload = json.loads(raw) if raw else {}\n"
        f'    print(json.dumps({{"injectText": "{display} plugin active."}}))\n'
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def _render_pre_tool_handler() -> str:
    return (
        '"""Canonical PreToolUse hook handler."""\n\n'
        "from __future__ import annotations\n\n"
        "import json\n"
        "import sys\n\n\n"
        "def main() -> int:\n"
        "    raw = sys.stdin.read().strip()\n"
        "    _payload = json.loads(raw) if raw else {}\n"
        '    print(json.dumps({"decision": "allow"}))\n'
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def _write_managed_template(
    root: Path,
    rel_path: str,
    content: str,
    *,
    force: bool,
    created: list[str],
    preserved: list[str],
) -> None:
    dest = _common.safe_resolve_inside(root, rel_path)
    if dest.exists() and not force:
        preserved.append(rel_path)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    created.append(rel_path)


def _copy_bundled_scripts(
    root: Path,
    *,
    force: bool,
    created: list[str],
    preserved: list[str],
) -> None:
    for filename in _BUNDLED_SCRIPTS:
        src = _SCRIPT_DIR / filename
        if not src.is_file():
            raise FileNotFoundError(f"Missing bundled tooling script: {src}")
        rel_path = f"scripts/{filename}"
        dest = _common.safe_resolve_inside(root, rel_path)
        if dest.exists() and (src.resolve() == dest.resolve() or not force):
            preserved.append(rel_path)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        created.append(rel_path)


def scaffold_project(
    target_dir: Path,
    name: str,
    description: str,
    targets: list[str],
    capabilities: list[str],
    version: str = "0.1.0",
    author_name: str = "Plugin Author",
    with_openai_yaml: bool = False,
    force: bool = False,
) -> dict[str, object]:
    """Initialize an empty or existing directory into a validated multi-harness plugin."""
    if not _common.is_valid_slug(name):
        raise ValueError(f"Invalid kebab-case plugin slug 'name': {name!r}")
    if not _common.is_valid_semver(version):
        raise ValueError(f"Invalid SemVer 'version': {version!r}")
    if not isinstance(description, str):
        raise ValueError("'description' must be a string")
    if not isinstance(author_name, str) or not author_name.strip():
        raise ValueError("'author_name' must be a non-empty string")

    norm_targets = _dedupe_validate(targets, _common.PRIORITY_TARGETS, "targets")
    if not norm_targets:
        raise ValueError("At least one target must be selected")
    norm_capabilities = _dedupe_validate(capabilities, _common.ALL_CAPABILITIES, "capabilities")
    cap_set = set(norm_capabilities)

    clean_description = description.strip() or f"Multi-harness plugin for {name}."
    clean_author = author_name.strip()

    root = Path(target_dir)
    root.mkdir(parents=True, exist_ok=True)

    created: list[str] = []
    preserved: list[str] = []

    manifest = _build_manifest(
        name=name,
        description=clean_description,
        version=version,
        author_name=clean_author,
        targets=norm_targets,
        capabilities=norm_capabilities,
    )
    _write_managed_template(
        root,
        "agent-plugin.json",
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        force=force,
        created=created,
        preserved=preserved,
    )
    _write_managed_template(
        root,
        "README.md",
        _render_readme(name, clean_description, norm_targets, norm_capabilities),
        force=force,
        created=created,
        preserved=preserved,
    )

    if "skills" in cap_set:
        _write_managed_template(
            root,
            f"skills/{name}/SKILL.md",
            _render_skill_md(name, clean_description),
            force=force,
            created=created,
            preserved=preserved,
        )
        if with_openai_yaml:
            _write_managed_template(
                root,
                f"skills/{name}/agents/openai.yaml",
                _render_openai_yaml(name, clean_description),
                force=force,
                created=created,
                preserved=preserved,
            )

    if "commands" in cap_set:
        _write_managed_template(
            root,
            f"commands/{name}.md",
            _render_starter_command(name),
            force=force,
            created=created,
            preserved=preserved,
        )

    if "agents" in cap_set:
        _write_managed_template(
            root,
            "agents/helper.md",
            _render_starter_agent(name),
            force=force,
            created=created,
            preserved=preserved,
        )

    if "rules" in cap_set:
        _write_managed_template(
            root,
            "rules/AGENTS.md",
            _render_rules_md(name),
            force=force,
            created=created,
            preserved=preserved,
        )

    if "hooks" in cap_set:
        _write_managed_template(
            root,
            "hooks/handlers/session_start.py",
            _render_session_start_handler(name),
            force=force,
            created=created,
            preserved=preserved,
        )
        _write_managed_template(
            root,
            "hooks/handlers/pre_tool.py",
            _render_pre_tool_handler(),
            force=force,
            created=created,
            preserved=preserved,
        )

    if "mcp" in cap_set:
        _write_managed_template(
            root,
            "mcp/servers.json",
            json.dumps({"mcpServers": {}}, indent=2) + "\n",
            force=force,
            created=created,
            preserved=preserved,
        )

    _copy_bundled_scripts(root, force=force, created=created, preserved=preserved)

    sync_result = sync_plugin.sync_plugin(root, force=force)
    validation = validate_plugin.validate_plugin(root, strict=True)

    return {
        "ok": bool(validation["ok"]),
        "root": str(root.resolve()),
        "name": name,
        "version": version,
        "targets": norm_targets,
        "capabilities": norm_capabilities,
        "created": created,
        "preserved": preserved,
        "sync": sync_result,
        "validation": validation,
    }


def _parse_multi_arg(values: list[str] | None, default: list[str]) -> list[str]:
    if values is None:
        return list(default)
    parsed: list[str] = []
    for raw in values:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                parsed.append(cleaned)
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scaffold a new or existing directory into a multi-harness agent plugin."
    )
    parser.add_argument("--dir", default=".", dest="target_dir", help="Target directory path (default: .)")
    parser.add_argument("--name", required=True, help="Kebab-case plugin slug")
    parser.add_argument("--description", default=None, help="Short plugin description")
    parser.add_argument(
        "--targets",
        nargs="+",
        default=None,
        help="Target harnesses (comma or space separated; default: all priority targets)",
    )
    parser.add_argument(
        "--capabilities",
        nargs="*",
        default=None,
        help="Capabilities to enable (comma or space separated; default: all 6 capabilities)",
    )
    parser.add_argument("--version", default="0.1.0", help="SemVer version (default: 0.1.0)")
    parser.add_argument("--author-name", default="Plugin Author", help="Author name (default: Plugin Author)")
    parser.add_argument(
        "--with-openai-yaml",
        action="store_true",
        help="Generate skills/<name>/agents/openai.yaml when skills are enabled.",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing starter and user-editable files.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)

    targets = _parse_multi_arg(args.targets, list(_common.PRIORITY_TARGETS))
    capabilities = _parse_multi_arg(args.capabilities, list(_common.ALL_CAPABILITIES))
    description = args.description if args.description is not None else f"Multi-harness plugin for {args.name}."

    try:
        result = scaffold_project(
            target_dir=Path(args.target_dir),
            name=args.name,
            description=description,
            targets=targets,
            capabilities=capabilities,
            version=args.version,
            author_name=args.author_name,
            with_openai_yaml=args.with_openai_yaml,
            force=args.force,
        )
    except (ValueError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"scaffold error: {exc}\n")
        return 1

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        status = "OK" if result["ok"] else "FAILED_VALIDATION"
        print(
            f"Scaffolded {result['name']} ({status}) at {result['root']}: "
            f"{len(result['created'])} created, {len(result['preserved'])} preserved."
        )
        validation = result["validation"]
        if not validation["ok"]:  # type: ignore[index]
            for err in validation["errors"]:  # type: ignore[index]
                sys.stderr.write(f"ERROR [{err['code']}] {err['path']}: {err['message']}\n")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
