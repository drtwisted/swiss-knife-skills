# Design: `scaffolding-agent-plugins` Skill & Deterministic Tooling

**Date:** 2026-12-02  
**Workspace:** `/home/shyguy/playground/swiss-knife-skills`  
**Status:** Ready for Partner Approval

## Intent & Why

Building a plugin that works across multiple coding-agent harnesses requires stitching together incompatible directory layouts, manifest schemas, hook payload contracts, MCP server configs, and packaging formats. Even experienced agents routinely miss per-harness constraints (such as Antigravity requiring `hooks.json` at the plugin root for native discovery, OpenCode V2 requiring a directory-form `index.js` entrypoint, Claude Code forbidding component folders inside `.claude-plugin/`, or Codex portal archives rejecting foreign dotdirs).

This project delivers a reusable, harness-agnostic skill (`scaffolding-agent-plugins`) backed by deterministic, zero-dependency Python 3 (stdlib-only) scripts. It lets an agent scaffold a new polyglot plugin repository—or harvest existing user/project customizations into a standalone plugin—and deterministically sync, bridge, package, and validate every priority harness.

## Goals, Non-Goals, and Anti-Goals

### Goals
- **Priority harnesses (full capability parity + deterministic validation):**
  1. `claude-code`
  2. `opencode` (V1 and V2)
  3. `codex`
  4. `antigravity` (`agy` CLI)
- **Other harnesses (passive compatibility only):** No dedicated emitters, generators, or test matrices for non-priority harnesses. Other tools (Cursor, Copilot CLI, Gemini CLI, etc.) simply consume whatever standard files already exist in the repo (`skills/`, `AGENTS.md`, `hooks/hooks.json`, `.mcp.json`).
- **Full capability coverage across the 4 priority harnesses:** Skills (`SKILL.md`), slash commands, subagents, lifecycle hooks (via a small runtime bridge), MCP servers (stdio and Streamable HTTP), and rules/instructions (`rules/AGENTS.md` + root `AGENTS.md` option).
- **Two primary workflows:**
  1. **Scaffold mode (primary):** Initialize an empty or existing project directory into an installable multi-harness plugin repo.
  2. **Harvest mode (secondary):** Scan and import selected local/user customizations (from `~/.claude/`, `~/.config/opencode/`, `~/.codex/`, `~/.gemini/config/`, `.agents/`, etc.) into a clean, standalone, portable plugin, letting the user choose how to handle detected secrets or hardcoded home paths.
- **Zero-dependency Python 3 stdlib tooling:** All scaffolding, harvesting, syncing, hook bridging, Codex packaging, and validation run on Python 3.10+ stdlib (`python3`) with zero third-party packages.
- **Dogfooding *(our call)*:** Apply the scaffolded polyglot layout to `swiss-knife-skills` itself so this repository is directly installable in Claude Code, OpenCode, Codex, and Antigravity CLI.

### Non-Goals
- Generating custom manifests or maintaining test suites for non-priority harnesses (Gemini CLI, Cursor, pi, Kimi Code, etc.).
- Automatically rewriting arbitrary imperative hook business logic written in Node/TS/Go into Python—the runtime bridge standardizes hook I/O for canonical shell/Python handlers (`hooks/handlers/`), while custom OpenCode JS extensions remain editable alongside the generated bridge.
- Editing a user's global personal config (`~/.claude/settings.json`, `~/.gemini/config/AGENTS.md`, etc.) during plugin installation.

### Anti-Goals
- **Silent partial compliance:** Never declare a scaffold or harvest valid when deterministic checks fail or were skipped.
- **Silent secret/path rewriting or leakage:** Never silently leak `/home/<user>` paths or raw tokens, and never rewrite them without letting the user choose.
- **Harness-specific edits to shared `SKILL.md` bodies:** Skills under `skills/` stay harness-agnostic (describing actions, not single-harness tool names).

## Approaches Considered

1. **Approach A — Polyglot Root + Zero-Dependency Sync/Validate/Package Scripts + Small Hook Runtime *(Selected)***
   - One canonical source (`agent-plugin.json`, `skills/`, `agents/`, `commands/`, `hooks/`, `mcp/`, `rules/`) lives at the repo root alongside generated per-harness entrypoints.
   - Zero-dependency Python scripts handle scaffolding, harvesting, deterministic manifest/config syncing (`sync_plugin.py`), strict validation (`validate_plugin.py`), Codex rootless archive packaging (`package_codex.py`), and runtime hook payload translation (`hooks/bridge.py`).
   - *Trade-off:* More manifest files at repo root, in exchange for direct `git` installability across all 4 priority harnesses without manual config drift or duplicate hook handlers.
2. **Approach B — Pure Static Polyglot Templates (No Sync Scripts / No Hook Runtime)**
   - Rejected because hook contracts, MCP schemas, and version fields drift across 4 harnesses when edited manually.
3. **Approach C — Canonical `src/` Compiled to `dist/<harness>/`**
   - Rejected because direct `git` URL installation from the repo root breaks unless compiled artifacts are committed anyway.

## Architecture & File Layout

### 1. Skill Package Layout (`skills/scaffolding-agent-plugins/`)
```text
skills/scaffolding-agent-plugins/
├── SKILL.md                      # Concise workflow, rules, invocation via `python3 scripts/...`
├── references/
│   └── harness-specs.md          # Authoritative schemas, hook contracts, MCP & packaging notes for the 4 priority harnesses
└── scripts/
    ├── _common.py                # Shared stdlib helpers (JSON/YAML-frontmatter/TOML parsing, path safety, semver)
    ├── scaffold.py               # Initialize new or existing project into polyglot plugin
    ├── harvest.py                # Scan & import local customizations with user-selectable sensitive-data policy
    ├── sync_plugin.py            # Generate/sync manifests, MCP, hooks, commands, agents, OpenCode bridge, versions
    ├── validate_plugin.py        # Deterministic structural, schema, cross-harness, and hygiene checks
    └── package_codex.py          # Build clean rootless .zip / .tar.gz archive for Codex
```

> **Script invocation rule:** `SKILL.md` must always invoke scripts via `python3 scripts/...` (never bare `scripts/foo.py` or `./scripts/foo.py`) because some harness packagers strip executable bits on install.

### 2. Canonical Source of Truth (`agent-plugin.json`) *(our call on exact schema)*
`agent-plugin.json` sits at the root of every scaffolded plugin (chosen so it does not collide with root `plugin.json`):

```json
{
  "name": "my-plugin",
  "displayName": "My Plugin",
  "version": "0.1.0",
  "description": "Short plugin description",
  "author": {
    "name": "Author Name",
    "email": "author@example.com",
    "url": "https://example.com"
  },
  "license": "MIT",
  "homepage": "https://github.com/org/my-plugin",
  "repository": "https://github.com/org/my-plugin",
  "targets": ["claude-code", "opencode", "codex", "antigravity"],
  "capabilities": ["skills", "commands", "agents", "hooks", "mcp", "rules"],
  "mcpServers": {
    "$ref": "mcp/servers.json"
  },
  "hooks": [
    {
      "id": "session-start",
      "event": "SessionStart",
      "handler": "hooks/handlers/session_start.py",
      "timeout": 10,
      "enabled": true
    },
    {
      "id": "pre-shell-guard",
      "event": "PreToolUse",
      "matcher": "Bash|run_command|bash",
      "handler": "hooks/handlers/pre_tool.py",
      "timeout": 10,
      "enabled": true
    }
  ]
}
```
- `mcpServers` may be either an inline object `{ "<server>": { ... } }` or `{"$ref": "mcp/servers.json"}` (default created by `scaffold.py` when `mcp` capability is enabled). Each server entry uses either stdio (`{"command": "...", "args": [...], "env": {...}}`) or Streamable HTTP (`{"url": "https://...", "bearerTokenEnvVar": "..."}`).
- `hooks` entries support canonical events `SessionStart`, `PreToolUse`, `PostToolUse`, `Stop` (plus optional `PreInvocation`/`PostInvocation`/`UserPromptSubmit` mapped where supported), `matcher` (regex for tool events), `handler` (relative path to script), `timeout` (seconds, default `10`), and `enabled` (bool, default `true`).

### 3. File Ownership & Collision-Free Polyglot Layout *(resolves Codex vs Antigravity root files)*

To prevent schema collisions at the repository root:
- **Root `plugin.json` and root `hooks.json` belong to Antigravity CLI** (Antigravity native plugin discovery strictly requires `hooks.json` at the plugin root using its named-hook camelCase contract; `.antigravity-plugin/plugin.json` mirrors `plugin.json`).
- **`.claude-plugin/plugin.json` and `hooks/hooks.json` belong to Claude Code** (`.claude-plugin/` contains only `plugin.json`, never component directories; `hooks/hooks.json` uses `${CLAUDE_PLUGIN_ROOT}`).
- **`.codex-plugin/plugin.json` and `mcp.json` belong to Codex** at repo root. When building a distributable Codex archive, `package_codex.py` stages a clean rootless `.zip` / `.tar.gz` containing `.codex-plugin/plugin.json`, `skills/`, `mcp.json`, `hooks/` (transformed Codex-compatible hook config if enabled), `assets/`, `README.md`, and `LICENSE`, while excluding Antigravity's root `plugin.json`/`hooks.json`, `.antigravity-plugin/`, `.claude-plugin/`, `.opencode/`, `tests/`, etc.
- **OpenCode files** (`package.json`, `index.js`, `.opencode/plugins/`, `.opencode/commands/`, `.opencode/agents/`, `opencode.json`) live alongside without colliding with any other target.

#### Per-Target Generated Artifacts
1. **Shared Content (user-authored, never overwritten by `sync_plugin.py`):**
   - `skills/<skill-name>/SKILL.md` (with optional `references/`, `scripts/`, `assets/`)
   - `commands/<name>.md` (canonical slash commands with YAML frontmatter `description`, optional `agent`/`model`)
   - `agents/<name>.md` (canonical subagents with YAML frontmatter `description`, optional `mode`, `model`, `tools`/`permissions`)
   - `rules/AGENTS.md` (shared rules/instructions)
   - `hooks/handlers/*.py` (canonical hook handlers)
   - `mcp/servers.json` (canonical MCP server definitions when `$ref` is used)
   - `scripts/sync_plugin.py`, `scripts/validate_plugin.py`, `scripts/package_codex.py` (self-contained copies installed into scaffolded plugins)
2. **Claude Code (`claude-code`):**
   - `.claude-plugin/plugin.json`
   - `hooks/hooks.json` invoking `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/bridge.py" --harness claude-code --handler "${CLAUDE_PLUGIN_ROOT}/<handler>"` (plus `hooks/run-hook.cmd` polyglot wrapper when needed)
   - `.mcp.json`
   - Uses root `skills/`, `commands/`, `agents/` directly
3. **OpenCode (`opencode`):**
   - `package.json`: non-destructively updates `name`, `version`, `description`, `"type": "module"`, `"main": ".opencode/plugins/<name>.js"` while preserving existing `scripts`, `dependencies`, etc.
   - `index.js`: V2 directory-form entrypoint re-exporting `./.opencode/plugins/<name>.js`
   - `.opencode/plugins/_generated.js`: generated runtime module exporting skill-dir registration, `rules/AGENTS.md` bootstrap injection, and hook dispatch calls into `hooks/bridge.py --harness opencode` for both OpenCode V1 (`config`, `experimental.chat.messages.transform`, `tool.execute.before`/`after`) and V2 (`setup()` + `ctx.skill.transform`, `ctx.session.hook`)
   - `.opencode/plugins/<name>.js`: scaffolded once (never overwritten unless `--force`), importing and composing `_generated.js` so users can add custom JS hooks safely
   - `opencode.json`: non-destructively merges the `"mcp"` block from canonical MCP config while preserving user keys
   - `.opencode/commands/*.md` and `.opencode/agents/*.md`: synced from root `commands/` and `agents/` with OpenCode frontmatter normalization
4. **Codex (`codex`):**
   - `.codex-plugin/plugin.json`
   - `mcp.json`
   - Optional `skills/<name>/agents/openai.yaml` template when requested via `--with-openai-yaml` (or preserved if present)
   - `package_codex.py` outputs clean rootless archive for Codex distribution
5. **Antigravity CLI (`antigravity`):**
   - `.antigravity-plugin/plugin.json` and root `plugin.json`
   - Root `hooks.json` (named-hook map, camelCase contract, invoking `python3 ./hooks/bridge.py --harness antigravity --handler ./<handler>`)
   - `mcp_config.json` (`mcpServers` schema)
   - Uses `skills/` and `rules/AGENTS.md` directly

### 4. Small Runtime Hook Bridge (`hooks/bridge.py`)
`hooks/bridge.py` (zero-dependency Python 3 stdlib) normalizes stdin/stdout between each harness and canonical Python/command handlers:
- **Canonical input JSON passed to handler on stdin:**
  `{"harness": "claude-code|antigravity|codex|opencode", "event": "SessionStart|PreToolUse|PostToolUse|Stop", "cwd": "...", "sessionId": "...", "tool": {"name": "...", "args": {...}, "result": "...", "error": "..."}, "raw": {...}}`
- **Canonical output JSON read from handler stdout:**
  - `SessionStart`: `{"injectText": "..."}` -> translated to Claude `hookSpecificOutput.additionalContext`, Antigravity `injectSteps` (`systemMessage`), Codex hook output, or OpenCode bootstrap injection.
  - `PreToolUse`: `{"decision": "allow|deny|ask", "reason": "...", "updatedArgs": {...}}` -> translated to Claude `permissionDecision`/`updatedInput`, Antigravity `decision`/`reason`/`overwrite`, or OpenCode throw/args mutation.
  - `PostToolUse`: `{"appendText": "...", "replaceResult": "..."}` -> translated to each harness's post-tool output schema.
  - `Stop`: `{"decision": "allow|continue", "reason": "..."}` -> translated to Antigravity `"continue"` / Claude `"block"` (`reason`).
- Handles handler exit errors fail-safely (clear stderr message, non-zero exit only when blocking/failing intentionally).

### 5. Non-Destructive `sync_plugin.py` Rules *(our call)*
- Never modifies files in `skills/`, `commands/`, `agents/`, `rules/`, `hooks/handlers/`, or `mcp/servers.json`.
- Merges managed fields in `package.json` and `opencode.json` rather than clobbering user keys.
- Writes generated OpenCode logic to `.opencode/plugins/_generated.js` so user edits in `.opencode/plugins/<name>.js` survive re-syncs.
- When a target or capability is removed from `agent-plugin.json`, `sync_plugin.py` leaves stale target files untouched and prints a warning by default; passing `--prune` removes stale generated target files explicitly.

### 6. Harvest Mode (`harvest.py`) with User Choice
`harvest.py` supports two phases:
1. **`--scan`:** Read-only discovery across Claude Code (`~/.claude/`, `.claude/`), OpenCode (`~/.config/opencode/`, `.opencode/`), Codex (`~/.codex/`, `.codex/`), and Antigravity/shared (`~/.gemini/config/`, `.agents/`). Reports discovered skills, commands, agents, hooks, MCP servers, rules, name conflicts, and any detected sensitive/non-portable findings (hardcoded `/home/<user>` / `/Users/<user>` / `C:\Users\`, secret prefixes like `sk-`, `ghp_`, `xoxb-`, `AIza`, `AKIA`, bearer tokens, machine-local socket paths).
2. **`--import`:** Lets the user choose how to handle detected sensitive or non-portable findings via `--on-sensitive`:
   - `prompt` (default when stdin is a TTY): displays each finding and lets the user choose per-item or globally between sanitizing (`$HOME`, `${ENV_VAR}` placeholders + generating `.env.example` checklist), keeping as-is (with warning), or aborting.
   - `sanitize`: rewrites home paths to `$HOME` (or `${PLUGIN_ROOT}` if inside plugin) and replaces secret literals with `${SUGGESTED_ENV_VAR}` placeholders, writing `.env.example` and a migration summary.
   - `block` (default when non-interactive and `--on-sensitive` not provided): aborts before writing tainted files and lists exact file/line findings so the user or agent decides how to clean them up.

### 7. Deterministic Validator (`validate_plugin.py`)
Returns exit code `0` on pass (`--strict` promotes warnings to exit `1`), `1` on any error, with `--json` output support. Checks:
1. `agent-plugin.json` valid JSON, valid kebab-case `name`, valid semver `version`, valid `targets` (subset of priority targets) and `capabilities`.
2. Target manifest & entrypoint presence for every enabled target, plus **version lockstep** across `agent-plugin.json`, `package.json`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, `.antigravity-plugin/plugin.json`, and `plugin.json`.
3. `skills/*/SKILL.md`: deterministic stdlib YAML frontmatter parse; `name` matches folder name and `[a-z0-9-]+`; `description` non-empty, `<= 1024` chars, starts with `"Use when"`; relative links resolve; prose script invocations use an explicit interpreter (`python3 `, `bash `, `sh `, `node `) instead of bare `scripts/...` or `./scripts/...`.
4. `claude-code`: `.claude-plugin/` contains only `plugin.json` (no `skills/`, `agents/`, `commands/`, `hooks/` inside it); `hooks/hooks.json` uses `${CLAUDE_PLUGIN_ROOT}`; `.mcp.json` valid JSON if `mcp` enabled.
5. `opencode`: `package.json` has `"type": "module"` and valid `"main"`; root `index.js` exists and exports plugin; `.opencode/plugins/_generated.js` and `.opencode/plugins/<name>.js` exist; `opencode.json` valid JSON with `mcp` matching canonical servers; `.opencode/commands/` & `.opencode/agents/` synced if enabled.
6. `codex`: `.codex-plugin/plugin.json` valid JSON; `mcp.json` valid if `mcp` enabled; `package_codex.py --check` confirms Codex archive excludes foreign dotdirs.
7. `antigravity`: `.antigravity-plugin/plugin.json` and root `plugin.json` valid; if `hooks` enabled, root `hooks.json` exists with valid named-hook map (errors if `hooks/hooks.json` exists without root `hooks.json`); `mcp_config.json` uses `mcpServers` and flags legacy `/sse` endpoints.
8. Cross-harness consistency: referenced hook handlers exist; MCP server names and transports match across `.mcp.json`, `mcp.json`, `mcp_config.json`, and `opencode.json`.
9. Portability & hygiene: scans for hardcoded home directories, raw secret patterns, and broken symlinks.

## Skill Development & Verification Plan

1. **Deterministic Python Unit & Integration Tests (`tests/`):**
   - `unittest` suite covering `scaffold.py`, `harvest.py`, `sync_plugin.py`, `validate_plugin.py`, `package_codex.py`, and `hooks/bridge.py` across positive and negative fixtures (Antigravity missing root `hooks.json`, `.claude-plugin/` nesting components, missing OpenCode `index.js`, version drift, bare script path in `SKILL.md`, secret/home-path `block` vs `sanitize` vs `prompt` policies, Codex archive exclusion rules, and round-trip hook bridge stdin/stdout translation for all 4 harnesses).
2. **Skill TDD (`superpowers:writing-skills`):**
   - **RED:** Run baseline pressure scenarios with fresh subagents *without* `scaffolding-agent-plugins` (scaffolding a full multi-harness plugin under speed/simplicity pressure, and harvesting local configs) and document verbatim rationalizations/mistakes.
   - **GREEN:** Author `skills/scaffolding-agent-plugins/SKILL.md` and `references/harness-specs.md` targeting observed failures; re-run scenarios with the skill loaded.
   - **REFACTOR:** Plug any remaining loopholes, update Red Flags / Rationalization table, and re-verify compliance.

## What Is Left to the Builder

- Exact CLI flags/aliases beyond the core commands (`scaffold.py`, `harvest.py`, `sync_plugin.py`, `validate_plugin.py`, `package_codex.py`).
- Exact starter templates for generated `SKILL.md`, `commands/*.md`, `agents/*.md`, `hooks/handlers/*.py`, and `rules/AGENTS.md`.
- Internal module layout in `scripts/_common.py` and test fixture organization under `tests/`.
