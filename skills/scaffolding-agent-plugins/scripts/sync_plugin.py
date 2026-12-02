"""Deterministic multi-harness manifest and runtime config sync for plugins."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402

_ANTIGRAVITY_GROUPED_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PreInvocation", "PostInvocation"})
_YAML_SPECIAL_PREFIXES = ("-", "?", ":", "[", "]", "{", "}", "#", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`")
_YAML_NUMBER_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")


def _dedupe_str_list(items: object, allowed: tuple[str, ...], field_name: str) -> list[str]:
    if not isinstance(items, list):
        raise ValueError(f"{field_name!r} must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"{field_name!r} entries must be strings, got {type(item).__name__}")
        if item not in allowed:
            raise ValueError(f"Unsupported {field_name} value: {item!r}")
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _normalize_rel_path(rel_path: str) -> str:
    cleaned = rel_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def load_canonical_config(plugin_root: Path) -> dict[str, object]:
    """Load and validate *plugin_root*/agent-plugin.json, resolving mcpServers.$ref safely."""
    root = Path(plugin_root)
    manifest_path = root / "agent-plugin.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing canonical manifest: {manifest_path}")

    raw = _common.load_json(manifest_path)

    name = raw.get("name")
    if not isinstance(name, str) or not _common.is_valid_slug(name):
        raise ValueError(f"Invalid plugin slug 'name': {name!r}")

    version = raw.get("version")
    if not isinstance(version, str) or not _common.is_valid_semver(version):
        raise ValueError(f"Invalid SemVer 'version': {version!r}")

    if "targets" in raw and raw["targets"] is not None:
        targets = _dedupe_str_list(raw["targets"], _common.PRIORITY_TARGETS, "targets")
    else:
        targets = list(_common.PRIORITY_TARGETS)

    if "capabilities" in raw and raw["capabilities"] is not None:
        capabilities = _dedupe_str_list(raw["capabilities"], _common.ALL_CAPABILITIES, "capabilities")
    else:
        capabilities = []

    mcp_raw = raw.get("mcpServers")
    resolved_mcp: dict[str, object] = {}
    if mcp_raw is not None:
        if not isinstance(mcp_raw, dict):
            raise ValueError("'mcpServers' must be a JSON object")
        if "$ref" in mcp_raw:
            ref_rel = mcp_raw["$ref"]
            ref_path = _common.safe_resolve_inside(root, ref_rel)
            if ref_path.is_file():
                ref_data = _common.load_json(ref_path)
                if isinstance(ref_data.get("mcpServers"), dict) and set(ref_data.keys()) <= {"mcpServers", "$schema"}:
                    resolved_mcp = dict(ref_data["mcpServers"])
                else:
                    resolved_mcp = dict(ref_data)
            elif ref_path.exists():
                raise ValueError(f"mcpServers $ref is not a file: {ref_rel!r}")
        else:
            resolved_mcp = dict(mcp_raw)

    for srv_name, srv_cfg in resolved_mcp.items():
        if not isinstance(srv_cfg, dict):
            raise ValueError(f"MCP server {srv_name!r} configuration must be an object")

    hooks_raw = raw.get("hooks", [])
    if hooks_raw is None:
        hooks_raw = []
    if not isinstance(hooks_raw, list):
        raise ValueError("'hooks' must be a list")

    normalized_hooks: list[dict[str, object]] = []
    for idx, entry in enumerate(hooks_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"Hook entry at index {idx} must be an object")
        event = entry.get("event")
        handler = entry.get("handler")
        if not isinstance(event, str) or not event.strip():
            raise ValueError(f"Hook entry at index {idx} is missing a valid 'event'")
        if not isinstance(handler, str) or not handler.strip():
            raise ValueError(f"Hook entry at index {idx} is missing a valid 'handler'")
        _common.safe_resolve_inside(root, handler)

        hook_id = entry.get("id")
        if not isinstance(hook_id, str) or not hook_id.strip():
            hook_id = f"{event.strip().lower()}-{idx + 1}"

        timeout_raw = entry.get("timeout", 10)
        if not isinstance(timeout_raw, (int, float)) or isinstance(timeout_raw, bool) or timeout_raw <= 0:
            raise ValueError(f"Hook {hook_id!r} has invalid timeout: {timeout_raw!r}")

        norm_entry: dict[str, object] = {
            "id": hook_id.strip(),
            "event": event.strip(),
            "handler": _normalize_rel_path(handler),
            "timeout": int(timeout_raw) if float(timeout_raw).is_integer() else float(timeout_raw),
            "enabled": bool(entry.get("enabled", True)),
        }
        matcher = entry.get("matcher")
        if isinstance(matcher, str) and matcher.strip():
            norm_entry["matcher"] = matcher.strip()
        normalized_hooks.append(norm_entry)

    config = dict(raw)
    config["targets"] = targets
    config["capabilities"] = capabilities
    config["mcpServers"] = resolved_mcp
    config["hooks"] = normalized_hooks
    return config


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _base_manifest(config: dict[str, object], *, include_display_name: bool = False) -> dict[str, object]:
    out: dict[str, object] = {
        "name": config["name"],
        "version": config["version"],
    }
    if include_display_name and isinstance(config.get("displayName"), str) and config["displayName"]:
        out["displayName"] = config["displayName"]
    for key in ("description", "author", "license", "homepage", "repository", "keywords"):
        val = config.get(key)
        if val is not None:
            out[key] = val
    return out


def _format_standard_mcp_server(cfg: dict[str, object], *, include_http_type: bool) -> dict[str, object]:
    if "command" in cfg:
        out: dict[str, object] = {"command": cfg["command"]}
        if isinstance(cfg.get("args"), list):
            out["args"] = list(cfg["args"])
        if isinstance(cfg.get("env"), dict) and cfg["env"]:
            out["env"] = dict(cfg["env"])
        return out

    if "url" in cfg:
        out = {}
        if include_http_type:
            out["type"] = "http"
        out["url"] = cfg["url"]
        headers = dict(cfg["headers"]) if isinstance(cfg.get("headers"), dict) else {}
        bearer = cfg.get("bearerTokenEnvVar")
        if isinstance(bearer, str) and bearer.strip() and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer ${{{bearer.strip()}}}"
        if headers:
            out["headers"] = headers
        return out

    return dict(cfg)


def _format_standard_mcp_doc(
    mcp_servers: dict[str, object], *, include_http_type: bool
) -> dict[str, object]:
    servers: dict[str, object] = {}
    for srv_name, srv_cfg in mcp_servers.items():
        if isinstance(srv_cfg, dict):
            servers[srv_name] = _format_standard_mcp_server(srv_cfg, include_http_type=include_http_type)
    return {"mcpServers": servers}


def _format_opencode_mcp(mcp_servers: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}
    for srv_name, srv_cfg in mcp_servers.items():
        if not isinstance(srv_cfg, dict):
            continue
        enabled = bool(srv_cfg.get("enabled", True))
        if "command" in srv_cfg:
            args = [str(a) for a in srv_cfg.get("args", [])] if isinstance(srv_cfg.get("args"), list) else []
            entry: dict[str, object] = {
                "type": "local",
                "command": [str(srv_cfg["command"]), *args],
                "enabled": enabled,
            }
            if isinstance(srv_cfg.get("env"), dict) and srv_cfg["env"]:
                entry["environment"] = dict(srv_cfg["env"])
            out[srv_name] = entry
        elif "url" in srv_cfg:
            entry = {
                "type": "remote",
                "url": srv_cfg["url"],
                "enabled": enabled,
            }
            cfg_headers = srv_cfg.get("headers")
            headers = dict(cfg_headers) if isinstance(cfg_headers, dict) else {}
            bearer = srv_cfg.get("bearerTokenEnvVar")
            if isinstance(bearer, str) and bearer.strip() and "Authorization" not in headers:
                headers["Authorization"] = f"Bearer ${{{bearer.strip()}}}"
            if headers:
                entry["headers"] = headers
            out[srv_name] = entry
    return out


def _sync_bridge_script(root: Path, written: list[str], preserved: list[str]) -> None:
    dest = root / "hooks" / "bridge.py"
    src_candidates = [_SCRIPT_DIR / "bridge.py", root / "scripts" / "bridge.py"]
    src = next((p for p in src_candidates if p.is_file()), None)
    if src is None:
        if dest.is_file():
            preserved.append("hooks/bridge.py")
        return
    if src.resolve() == dest.resolve():
        preserved.append("hooks/bridge.py")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    written.append("hooks/bridge.py")


def _emit_claude_code(
    root: Path,
    config: dict[str, object],
    capabilities: set[str],
    written: list[str],
) -> None:
    _common.write_json(root / ".claude-plugin" / "plugin.json", _base_manifest(config))
    written.append(".claude-plugin/plugin.json")

    if "hooks" in capabilities:
        grouped: dict[str, list[dict[str, object]]] = {}
        group_index: dict[tuple[str, str | None], dict[str, object]] = {}
        for hook in config["hooks"]:  # type: ignore[index]
            if not hook.get("enabled", True):
                continue
            event = str(hook["event"])
            handler = str(hook["handler"])
            matcher = hook.get("matcher")
            matcher_str = str(matcher) if isinstance(matcher, str) and matcher else None
            cmd = (
                'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/bridge.py" '
                f'--harness claude-code --handler "${{CLAUDE_PLUGIN_ROOT}}/{handler}" --event {event}'
            )
            handler_obj: dict[str, object] = {
                "type": "command",
                "command": cmd,
                "timeout": hook["timeout"],
            }
            key = (event, matcher_str)
            if key not in group_index:
                group_obj: dict[str, object] = {}
                if matcher_str is not None:
                    group_obj["matcher"] = matcher_str
                group_obj["hooks"] = []
                group_index[key] = group_obj
                grouped.setdefault(event, []).append(group_obj)
            group_index[key]["hooks"].append(handler_obj)  # type: ignore[union-attr]

        hooks_doc: dict[str, object] = {}
        if isinstance(config.get("description"), str) and config["description"]:
            hooks_doc["description"] = config["description"]
        hooks_doc["hooks"] = grouped
        _common.write_json(root / "hooks" / "hooks.json", hooks_doc)
        written.append("hooks/hooks.json")

    if "mcp" in capabilities:
        _common.write_json(
            root / ".mcp.json",
            _format_standard_mcp_doc(config["mcpServers"], include_http_type=True),  # type: ignore[arg-type]
        )
        written.append(".mcp.json")


def _emit_antigravity(
    root: Path,
    config: dict[str, object],
    capabilities: set[str],
    written: list[str],
) -> None:
    ag_manifest = _base_manifest(config, include_display_name=True)
    _common.write_json(root / ".antigravity-plugin" / "plugin.json", ag_manifest)
    written.append(".antigravity-plugin/plugin.json")
    _common.write_json(root / "plugin.json", ag_manifest)
    written.append("plugin.json")

    if "hooks" in capabilities:
        named_hooks: dict[str, dict[str, object]] = {}
        for hook in config["hooks"]:  # type: ignore[index]
            if not hook.get("enabled", True):
                continue
            hook_id = str(hook["id"])
            event = str(hook["event"])
            handler = str(hook["handler"])
            cmd = (
                "python3 ./hooks/bridge.py "
                f"--harness antigravity --handler ./{handler} --event {event}"
            )
            handler_obj: dict[str, object] = {
                "type": "command",
                "command": cmd,
                "timeout": hook["timeout"],
            }
            if event in _ANTIGRAVITY_GROUPED_EVENTS:
                group_obj: dict[str, object] = {}
                if isinstance(hook.get("matcher"), str) and hook["matcher"]:
                    group_obj["matcher"] = hook["matcher"]
                group_obj["hooks"] = [handler_obj]
                event_entry: object = [group_obj]
            else:
                event_entry = [handler_obj]

            named_hooks.setdefault(hook_id, {})[event] = event_entry

        _common.write_json(root / "hooks.json", named_hooks)
        written.append("hooks.json")

    if "mcp" in capabilities:
        _common.write_json(
            root / "mcp_config.json",
            _format_standard_mcp_doc(config["mcpServers"], include_http_type=False),  # type: ignore[arg-type]
        )
        written.append("mcp_config.json")


def _emit_codex(
    root: Path,
    config: dict[str, object],
    capabilities: set[str],
    written: list[str],
) -> None:
    codex_manifest = _base_manifest(config)
    if "skills" in capabilities:
        codex_manifest["skills"] = "./skills/"
    if "mcp" in capabilities:
        codex_manifest["mcpServers"] = "./mcp.json"
    _common.write_json(root / ".codex-plugin" / "plugin.json", codex_manifest)
    written.append(".codex-plugin/plugin.json")

    if "mcp" in capabilities:
        _common.write_json(
            root / "mcp.json",
            _format_standard_mcp_doc(config["mcpServers"], include_http_type=False),  # type: ignore[arg-type]
        )
        written.append("mcp.json")


def _yaml_scalar(val: object) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    text = str(val)
    if (
        not text
        or "\n" in text
        or "\r" in text
        or text != text.strip()
        or text in ("true", "false", "null", "~")
        or bool(_YAML_NUMBER_RE.fullmatch(text))
        or text[0] in _YAML_SPECIAL_PREFIXES
        or ": " in text
        or text.endswith(":")
        or " #" in text
    ):
        return json.dumps(text, ensure_ascii=False)
    return text


def _dump_yaml_lines(obj: object, indent: int = 0) -> list[str]:
    prefix = " " * indent
    lines: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = _yaml_scalar(str(k))
            if isinstance(v, dict):
                if not v:
                    lines.append(f"{prefix}{key_str}: {{}}")
                else:
                    lines.append(f"{prefix}{key_str}:")
                    lines.extend(_dump_yaml_lines(v, indent + 2))
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{prefix}{key_str}: []")
                else:
                    lines.append(f"{prefix}{key_str}:")
                    lines.extend(_dump_yaml_lines(v, indent + 2))
            else:
                lines.append(f"{prefix}{key_str}: {_yaml_scalar(v)}")
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict) and item:
                nested = _dump_yaml_lines(item, indent + 2)
                first = nested[0].lstrip(" ")
                lines.append(f"{prefix}- {first}")
                lines.extend(nested[1:])
            elif isinstance(item, list):
                lines.append(f"{prefix}-")
                lines.extend(_dump_yaml_lines(item, indent + 2))
            else:
                lines.append(f"{prefix}- {_yaml_scalar(item)}")
    return lines


def _render_markdown_with_frontmatter(meta: dict[str, object], body: str) -> str:
    yaml_lines = _dump_yaml_lines(meta)
    fm = "---\n" + "\n".join(yaml_lines) + "\n---\n"
    clean_body = body.lstrip("\n")
    if not clean_body:
        return fm
    if not clean_body.endswith("\n"):
        clean_body += "\n"
    return fm + clean_body


def _parse_optional_frontmatter(text: str) -> tuple[dict[str, object], str]:
    stripped = text.lstrip("\ufeff")
    if stripped.startswith("---\n") or stripped.startswith("---\r\n"):
        return _common.parse_frontmatter(text)
    return {}, text


def _normalize_opencode_tools(raw_tools: object) -> dict[str, object] | None:
    if isinstance(raw_tools, dict):
        return {str(k).strip().lower(): v for k, v in raw_tools.items() if str(k).strip()}
    if isinstance(raw_tools, list):
        out: dict[str, object] = {}
        for item in raw_tools:
            if isinstance(item, str) and item.strip():
                out[item.strip().lower()] = True
        return out
    if isinstance(raw_tools, str) and raw_tools.strip():
        out = {}
        for part in raw_tools.split(","):
            cleaned = part.strip()
            if cleaned:
                out[cleaned.lower()] = True
        return out
    return None


def _sync_opencode_markdown_dirs(
    root: Path,
    capabilities: set[str],
    written: list[str],
) -> set[str]:
    expected_rel_paths: set[str] = set()

    if "commands" in capabilities:
        src_dir = root / "commands"
        if src_dir.is_dir():
            for md_file in sorted(src_dir.glob("*.md")):
                if not md_file.is_file():
                    continue
                src_rel = md_file.relative_to(root).as_posix()
                safe_src = _common.safe_resolve_inside(root, src_rel)
                meta, body = _parse_optional_frontmatter(safe_src.read_text(encoding="utf-8"))
                norm_meta: dict[str, object] = {}
                for key in ("description", "agent", "model", "subtask"):
                    if key in meta and meta[key] is not None:
                        norm_meta[key] = meta[key]
                rel = f".opencode/commands/{md_file.name}"
                _write_text(
                    root / rel,
                    _render_markdown_with_frontmatter(norm_meta, body) if norm_meta else body,
                )
                written.append(rel)
                expected_rel_paths.add(rel)

    if "agents" in capabilities:
        src_dir = root / "agents"
        if src_dir.is_dir():
            for md_file in sorted(src_dir.glob("*.md")):
                if not md_file.is_file():
                    continue
                src_rel = md_file.relative_to(root).as_posix()
                safe_src = _common.safe_resolve_inside(root, src_rel)
                meta, body = _parse_optional_frontmatter(safe_src.read_text(encoding="utf-8"))
                norm_meta = {}
                for key in ("description", "mode", "model", "temperature", "steps", "hidden", "disable"):
                    if key in meta and meta[key] is not None:
                        norm_meta[key] = meta[key]
                if "mode" not in norm_meta:
                    norm_meta["mode"] = "subagent"
                tools_norm = _normalize_opencode_tools(meta.get("tools"))
                if tools_norm is not None:
                    norm_meta["tools"] = tools_norm
                if "permission" in meta and isinstance(meta["permission"], dict):
                    norm_meta["permission"] = meta["permission"]
                elif "permissions" in meta and isinstance(meta["permissions"], dict):
                    norm_meta["permission"] = meta["permissions"]
                rel = f".opencode/agents/{md_file.name}"
                _write_text(root / rel, _render_markdown_with_frontmatter(norm_meta, body))
                written.append(rel)
                expected_rel_paths.add(rel)

    return expected_rel_paths


def _render_opencode_generated_js(
    name: str,
    capabilities: set[str],
    hooks: list[dict[str, object]],
) -> str:
    enabled_hooks = [h for h in hooks if h.get("enabled", True)] if "hooks" in capabilities else []
    has_skills = "skills" in capabilities
    has_rules = "rules" in capabilities
    hooks_json = json.dumps(enabled_hooks, indent=2)

    return f'''// Generated by sync_plugin.py — do not edit directly; customize {name}.js instead.
import fs from "node:fs";
import path from "node:path";
import {{ execFileSync }} from "node:child_process";
import {{ fileURLToPath }} from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const PLUGIN_NAME = {json.dumps(name)};
export const PLUGIN_ROOT = path.resolve(__dirname, "../..");
export const HAS_SKILLS = {"true" if has_skills else "false"};
export const HAS_RULES = {"true" if has_rules else "false"};
export const HOOKS = {hooks_json};

export function readRulesText() {{
  if (!HAS_RULES) return "";
  const rulesPath = path.join(PLUGIN_ROOT, "rules/AGENTS.md");
  if (!fs.existsSync(rulesPath)) return "";
  return fs.readFileSync(rulesPath, "utf8").trim();
}}

export function runHookBridge(handlerRelPath, eventName, payload = {{}}) {{
  const bridgePath = path.join(PLUGIN_ROOT, "hooks/bridge.py");
  const handlerPath = path.join(PLUGIN_ROOT, handlerRelPath);
  if (!fs.existsSync(bridgePath) || !fs.existsSync(handlerPath)) {{
    return {{}};
  }}
  try {{
    const stdout = execFileSync(
      "python3",
      [bridgePath, "--harness", "opencode", "--handler", handlerPath, "--event", eventName],
      {{
        input: JSON.stringify(payload ?? {{}}),
        encoding: "utf8",
        stdio: ["pipe", "pipe", "pipe"],
      }}
    );
    const trimmed = stdout.trim();
    return trimmed ? JSON.parse(trimmed) : {{}};
  }} catch (err) {{
    const out = typeof err?.stdout === "string" ? err.stdout.trim() : "";
    if (out) {{
      try {{
        return JSON.parse(out);
      }} catch {{
        return {{}};
      }}
    }}
    return {{}};
  }}
}}

function matchingHooks(eventName, toolName = "") {{
  return HOOKS.filter((hook) => {{
    if (hook.event !== eventName) return false;
    if (!hook.matcher) return true;
    try {{
      return new RegExp(hook.matcher).test(toolName);
    }} catch {{
      return false;
    }}
  }});
}}

function runEventHooks(eventName, payload = {{}}) {{
  const toolName = String(payload?.tool ?? payload?.toolName ?? "");
  const merged = {{}};
  const injectTexts = [];
  const appendTexts = [];
  for (const hook of matchingHooks(eventName, toolName)) {{
    const res = runHookBridge(hook.handler, eventName, payload);
    if (!res || typeof res !== "object") continue;
    const prevDecision = merged.decision;
    const prevReason = merged.reason;
    Object.assign(merged, res);
    if (res.injectText !== undefined && res.injectText !== null && String(res.injectText) !== "") {{
      injectTexts.push(String(res.injectText));
    }}
    if (res.appendText !== undefined && res.appendText !== null && String(res.appendText) !== "") {{
      appendTexts.push(String(res.appendText));
    }}
    if (injectTexts.length) {{
      merged.injectText = injectTexts.join("\\n\\n");
    }}
    if (appendTexts.length) {{
      merged.appendText = appendTexts.join("\\n");
    }}
    if (prevDecision === "deny" || prevDecision === "block") {{
      merged.decision = prevDecision;
      if (prevReason !== undefined) {{
        merged.reason = prevReason;
      }} else {{
        delete merged.reason;
      }}
    }}
    if (eventName === "PreToolUse" && (merged.decision === "deny" || merged.decision === "block")) {{
      return merged;
    }}
  }}
  return merged;
}}

export function generatedPlugin(ctx = {{}}) {{
  const skillsDir = path.join(PLUGIN_ROOT, "skills");
  let cachedBootstrapText;

  function getSessionBootstrapText() {{
    if (cachedBootstrapText === undefined) {{
      const snippets = [];
      const rulesText = readRulesText();
      if (rulesText) snippets.push(rulesText);
      const startRes = runEventHooks("SessionStart", {{ cwd: PLUGIN_ROOT }});
      if (startRes.injectText) snippets.push(String(startRes.injectText));
      cachedBootstrapText = snippets.join("\\n\\n");
    }}
    return cachedBootstrapText;
  }}

  return {{
    async config(cfg) {{
      if (HAS_SKILLS && fs.existsSync(skillsDir) && cfg && typeof cfg === "object") {{
        const current = Array.isArray(cfg.skills) ? cfg.skills : [];
        if (!current.includes(skillsDir)) {{
          cfg.skills = [...current, skillsDir];
        }}
      }}
    }},

    async "experimental.chat.messages.transform"(_input, output) {{
      const bootstrapText = getSessionBootstrapText();
      if (bootstrapText && output && Array.isArray(output.messages) && output.messages.length > 0) {{
        const alreadyInjected = output.messages.some(
          (msg) =>
            Array.isArray(msg?.parts) &&
            msg.parts.some((part) => part && part.type === "text" && part.text === bootstrapText)
        );
        if (!alreadyInjected) {{
          const first = output.messages[0];
          if (first && Array.isArray(first.parts)) {{
            first.parts.unshift({{ type: "text", text: bootstrapText }});
          }}
        }}
      }}
    }},

    async "tool.execute.before"(input, output) {{
      const res = runEventHooks("PreToolUse", {{
        tool: input?.tool ?? "",
        args: output?.args ?? input?.args ?? {{}},
        cwd: PLUGIN_ROOT,
      }});
      if (res.updatedArgs && output && typeof output === "object") {{
        output.args = res.updatedArgs;
      }}
      if (res.decision === "deny" || res.decision === "block") {{
        throw new Error(res.reason || "Blocked by plugin PreToolUse hook");
      }}
    }},

    async "tool.execute.after"(input, output) {{
      const res = runEventHooks("PostToolUse", {{
        tool: input?.tool ?? "",
        args: input?.args ?? {{}},
        result: output?.output,
        cwd: PLUGIN_ROOT,
      }});
      if (res.replaceResult !== undefined && output && typeof output === "object") {{
        output.output = res.replaceResult;
      }} else if (res.appendText && output && typeof output === "object" && typeof output.output === "string") {{
        output.output = `${{output.output}}\\n${{res.appendText}}`;
      }}
    }},

    async event({{ event }}) {{
      const eventType = event?.type ?? "";
      if (eventType === "session.created") {{
        runEventHooks("SessionStart", event);
      }} else if (eventType === "session.idle") {{
        runEventHooks("Stop", event);
      }}
    }},

    setup(v2Ctx) {{
      const targetCtx = v2Ctx || ctx;
      if (HAS_SKILLS && targetCtx?.skill?.transform && fs.existsSync(skillsDir)) {{
        targetCtx.skill.transform((skills) => [...(skills || []), skillsDir]);
      }}
      if (targetCtx?.session?.hook) {{
        targetCtx.session.hook("SessionStart", () => ({{
          injectText: [readRulesText(), runEventHooks("SessionStart", {{ cwd: PLUGIN_ROOT }}).injectText]
            .filter(Boolean)
            .join("\\n\\n"),
        }}));
      }}
    }},
  }};
}}

export default generatedPlugin;
'''


def _render_opencode_user_js() -> str:
    return (
        'import { generatedPlugin } from "./_generated.js";\n\n'
        "export default function plugin(ctx) {\n"
        '  const base = typeof generatedPlugin === "function" ? generatedPlugin(ctx) : generatedPlugin;\n'
        "  return {\n"
        "    ...base,\n"
        "  };\n"
        "}\n"
    )


def _emit_opencode(
    root: Path,
    config: dict[str, object],
    capabilities: set[str],
    *,
    force: bool,
    prune: bool,
    written: list[str],
    preserved: list[str],
    warnings: list[str],
    pruned: list[str],
) -> set[str]:
    name = str(config["name"])
    version = str(config["version"])

    pkg_path = root / "package.json"
    pkg_data: dict[str, object] = _common.load_json(pkg_path) if pkg_path.is_file() else {}
    pkg_data["name"] = name
    pkg_data["version"] = version
    if isinstance(config.get("description"), str):
        pkg_data["description"] = config["description"]
    pkg_data["type"] = "module"
    pkg_data["main"] = f".opencode/plugins/{name}.js"
    _common.write_json(pkg_path, pkg_data)
    written.append("package.json")

    _write_text(root / "index.js", f'export {{ default }} from "./.opencode/plugins/{name}.js";\n')
    written.append("index.js")

    _write_text(
        root / ".opencode" / "plugins" / "_generated.js",
        _render_opencode_generated_js(name, capabilities, config["hooks"]),  # type: ignore[arg-type]
    )
    written.append(".opencode/plugins/_generated.js")

    user_plugin_rel = f".opencode/plugins/{name}.js"
    user_plugin_path = root / user_plugin_rel
    if user_plugin_path.exists() and not force:
        preserved.append(user_plugin_rel)
    else:
        _write_text(user_plugin_path, _render_opencode_user_js())
        written.append(user_plugin_rel)

    oc_path = root / "opencode.json"
    oc_data: dict[str, object] = (
        _common.load_json(oc_path) if oc_path.is_file() else {"$schema": "https://opencode.ai/config.json"}
    )
    if "$schema" not in oc_data:
        oc_data["$schema"] = "https://opencode.ai/config.json"
    if "mcp" in capabilities:
        oc_data["mcp"] = _format_opencode_mcp(config["mcpServers"])  # type: ignore[arg-type]
    elif "mcp" in oc_data:
        if prune:
            oc_data.pop("mcp", None)
            pruned.append("opencode.json#mcp")
        else:
            warnings.append("Stale 'mcp' block in opencode.json while 'mcp' capability is disabled (run with --prune to remove)")
    _common.write_json(oc_path, oc_data)
    written.append("opencode.json")

    return _sync_opencode_markdown_dirs(root, capabilities, written)


def _record_preserved_user_content(root: Path, preserved: list[str]) -> None:
    for folder in ("skills", "commands", "agents", "rules", "hooks/handlers"):
        folder_path = root / folder
        if folder_path.is_dir():
            for file_path in sorted(folder_path.rglob("*")):
                if file_path.is_file():
                    preserved.append(file_path.relative_to(root).as_posix())
    mcp_ref = root / "mcp" / "servers.json"
    if mcp_ref.is_file():
        preserved.append("mcp/servers.json")


def _cleanup_empty_parents(path: Path, stop_root: Path) -> None:
    parent = path.parent
    stop_resolved = stop_root.resolve()
    while parent.resolve() != stop_resolved:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def _handle_stale_artifacts(
    root: Path,
    expected_managed: set[str],
    name: str,
    *,
    prune: bool,
    force: bool,
    warnings: list[str],
    preserved: list[str],
    pruned: list[str],
) -> None:
    user_editable_opencode = f".opencode/plugins/{name}.js"
    static_managed_candidates = [
        "hooks/bridge.py",
        ".claude-plugin/plugin.json",
        "hooks/hooks.json",
        ".mcp.json",
        ".codex-plugin/plugin.json",
        "mcp.json",
        ".antigravity-plugin/plugin.json",
        "plugin.json",
        "hooks.json",
        "mcp_config.json",
        "index.js",
        ".opencode/plugins/_generated.js",
        user_editable_opencode,
    ]
    candidates: list[str] = list(static_managed_candidates)
    for sub in (".opencode/commands", ".opencode/agents"):
        sub_dir = root / sub
        if sub_dir.is_dir():
            for md_file in sorted(sub_dir.glob("*.md")):
                if md_file.is_file():
                    candidates.append(md_file.relative_to(root).as_posix())

    seen: set[str] = set()
    for rel in candidates:
        if rel in seen or rel in expected_managed:
            continue
        seen.add(rel)
        target = root / rel
        if not target.exists():
            continue
        if rel == user_editable_opencode:
            if prune and force:
                target.unlink()
                _cleanup_empty_parents(target, root)
                pruned.append(rel)
            else:
                preserved.append(rel)
                warnings.append(
                    f"Preserved user-editable {rel!r} while 'opencode' target is disabled (run with --prune --force to remove)"
                )
            continue
        if prune:
            target.unlink()
            _cleanup_empty_parents(target, root)
            pruned.append(rel)
        else:
            warnings.append(
                f"Stale generated artifact {rel!r} for disabled target/capability (run with --prune to remove)"
            )


def sync_plugin(plugin_root: Path, prune: bool = False, force: bool = False) -> dict[str, list[str]]:
    """Sync all enabled target manifests/configs in *plugin_root* from agent-plugin.json."""
    root = Path(plugin_root)
    config = load_canonical_config(root)
    targets = set(config["targets"])  # type: ignore[arg-type]
    capabilities = set(config["capabilities"])  # type: ignore[arg-type]
    name = str(config["name"])

    written: list[str] = []
    preserved: list[str] = []
    warnings: list[str] = []
    pruned: list[str] = []

    _record_preserved_user_content(root, preserved)

    expected_managed: set[str] = set()
    if "hooks" in capabilities:
        _sync_bridge_script(root, written, preserved)
        expected_managed.add("hooks/bridge.py")

    if "claude-code" in targets:
        _emit_claude_code(root, config, capabilities, written)
        expected_managed.add(".claude-plugin/plugin.json")
        if "hooks" in capabilities:
            expected_managed.add("hooks/hooks.json")
        if "mcp" in capabilities:
            expected_managed.add(".mcp.json")

    if "opencode" in targets:
        oc_md = _emit_opencode(
            root,
            config,
            capabilities,
            force=force,
            prune=prune,
            written=written,
            preserved=preserved,
            warnings=warnings,
            pruned=pruned,
        )
        expected_managed.update(
            {
                "index.js",
                ".opencode/plugins/_generated.js",
                f".opencode/plugins/{name}.js",
                *oc_md,
            }
        )

    if "codex" in targets:
        _emit_codex(root, config, capabilities, written)
        expected_managed.add(".codex-plugin/plugin.json")
        if "mcp" in capabilities:
            expected_managed.add("mcp.json")

    if "antigravity" in targets:
        _emit_antigravity(root, config, capabilities, written)
        expected_managed.update({".antigravity-plugin/plugin.json", "plugin.json"})
        if "hooks" in capabilities:
            expected_managed.add("hooks.json")
        if "mcp" in capabilities:
            expected_managed.add("mcp_config.json")

    _handle_stale_artifacts(
        root,
        expected_managed,
        name,
        prune=prune,
        force=force,
        warnings=warnings,
        preserved=preserved,
        pruned=pruned,
    )

    return {
        "written": written,
        "preserved": preserved,
        "warnings": warnings,
        "pruned": pruned,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync multi-harness plugin artifacts from agent-plugin.json.")
    parser.add_argument("--root", default=".", help="Path to plugin root directory (default: .)")
    parser.add_argument("--prune", action="store_true", help="Remove stale generated files for disabled targets/capabilities.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting or pruning user-editable .opencode/plugins/<name>.js.",
    )
    args = parser.parse_args(argv)

    try:
        result = sync_plugin(Path(args.root), prune=args.prune, force=args.force)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"sync_plugin error: {exc}\n")
        return 1

    print(
        f"Synced plugin: {len(result['written'])} written, "
        f"{len(result['preserved'])} preserved, "
        f"{len(result['pruned'])} pruned, "
        f"{len(result['warnings'])} warnings."
    )
    for warning in result["warnings"]:
        sys.stderr.write(f"warning: {warning}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
