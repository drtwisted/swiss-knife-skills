---
name: scaffolding-agent-plugins
description: Use when initializing a new agent plugin, converting a repo into a multi-harness plugin for Claude Code, OpenCode, Codex, or Antigravity, harvesting local ~/.claude or ~/.gemini/config customizations, or debugging broken plugin manifests, hooks, or packaging.
---

# Scaffolding Agent Plugins

Build and maintain portable, multi-harness plugins (`claude-code`, `opencode` V1/V2, `codex`, `antigravity`) from one canonical `agent-plugin.json` source using zero-dep Python 3 scripts. **Violating the letter of these rules is violating their spirit.**

For schemas, hook payload contracts, MCP formats, and passive-compatibility notes, read [harness-specs.md](references/harness-specs.md).

## Mode Selection

Run scripts with `python3` from this skill's directory (or `python3 scripts/...` inside a scaffolded plugin):

- **New or existing repo -> Scaffold Mode**
- **Local `~/.claude`, `~/.config/opencode`, `~/.codex`, `~/.gemini/config` -> Harvest Mode**
- **Edited `agent-plugin.json` or shared files -> Sync + Validate**

## 1. Scaffold Mode

1. **Initialize via script (never hand-write manifests):**
   ```bash
   python3 scripts/scaffold.py --dir <target-dir> --name <slug> --description "<desc>" \
     --targets claude-code opencode codex antigravity \
     --capabilities skills commands agents hooks mcp rules
   ```
   Pass `--with-openai-yaml` for Codex skill UI metadata; omit unneeded `--capabilities`.
2. **Customize shared source files only:** edit `skills/`, `commands/`, `agents/`, `rules/AGENTS.md`, `hooks/handlers/`, `mcp/servers.json`, and `agent-plugin.json`. Keep `skills/*/SKILL.md` harness-agnostic (`description` starts with `"Use when"`). Write `hooks/handlers/` against the canonical stdin/stdout contract so `hooks/bridge.py` translates all harnesses.
3. **Sync, validate, and check Codex archive before claiming done:**
   ```bash
   python3 scripts/sync_plugin.py --root <target-dir>
   python3 scripts/validate_plugin.py --root <target-dir> --strict
   python3 scripts/package_codex.py --root <target-dir> --check
   ```

## 2. Harvest Mode

1. **Read-only scan first:**
   ```bash
   python3 scripts/harvest.py --scan --json
   ```
2. **Surface findings and let the user choose (no exceptions):**
   If `--scan` reports collisions, hardcoded home paths, or secrets (`sk-`, `ghp_`, `Bearer` tokens, etc.), show exact paths/lines and **ask the user** to choose: sanitize (`--on-sensitive sanitize`, writing `$HOME`/`${VAR}` + `.env.example`), abort/clean manually (`--on-sensitive block`), or resolve collisions (`--include <id>`). **NEVER silently rewrite secrets or ship raw home paths.**
3. **Import, sync, and strictly validate:**
   ```bash
   python3 scripts/harvest.py --import --out <target-dir> --name <slug> --on-sensitive <choice>
   python3 scripts/sync_plugin.py --root <target-dir>
   python3 scripts/validate_plugin.py --root <target-dir> --strict
   python3 scripts/package_codex.py --root <target-dir> --check
   ```

## Non-Negotiable Rules & Red Flags

- **No hand-rolled configs or absolute paths:** Always use `scaffold.py`, `sync_plugin.py`, and `hooks/bridge.py`. Never hardcode `/home/<user>` or `/tmp/...` paths.
- **Explicit interpreters only:** Write `python3` or `bash` before script paths in commands, hooks, and docs — installers strip `+x`.
- **No ad-hoc checks:** `json.tool` or `grep` never replaces `validate_plugin.py --strict` and `package_codex.py --check`.

| Excuse | Reality |
|--------|---------|
| "Quick demo; hand-writing 4 manifests is faster" | Causes Antigravity `hooks.json`, OpenCode `index.js`, and version drift bugs. Scripts take seconds. |
| "In a rush; I'll auto-sanitize secrets silently" | Silent rewrites break or mask credentials without consent. Scan and ask first. |
| "Marked `chmod +x`; bare path is fine" | Archives/installers strip `+x`. Always specify `python3` or `bash`. |
| "Antigravity reads `.claude-plugin` / `hooks/hooks.json`" | Antigravity requires root `plugin.json`, root named-hook `hooks.json`, and `mcp_config.json`. |
| "OpenCode only needs `.opencode/plugins/`" | OpenCode V2 requires root `index.js` + ESM `package.json` (`"type": "module"`). |
