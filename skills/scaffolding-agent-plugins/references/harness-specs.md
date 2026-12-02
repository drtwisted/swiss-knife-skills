# Multi-Harness Plugin Specifications

Authoritative layouts, schemas, hook contracts, MCP formats, and packaging rules implemented by the scripts in `skills/scaffolding-agent-plugins/scripts/`.

## 1. Canonical Source Layout & `agent-plugin.json`

A polyglot plugin stores shared, harness-agnostic source at the repository root alongside generated per-harness entrypoints:

```text
<plugin-root>/
├── agent-plugin.json          # Canonical manifest (source of truth)
├── skills/<slug>/SKILL.md     # Shared skills (plus optional references/, scripts/, assets/, agents/openai.yaml)
├── commands/<name>.md         # Canonical slash commands
├── agents/<name>.md           # Canonical subagents
├── rules/AGENTS.md            # Shared instructions/rules
├── hooks/
│   ├── bridge.py              # Zero-dep runtime I/O translator (synced automatically)
│   └── handlers/*.py|sh       # Canonical hook handlers
├── mcp/servers.json           # Canonical MCP servers (when using {"$ref": "mcp/servers.json"})
└── scripts/                   # Bundled zero-dep Python maintenance scripts
```

### `agent-plugin.json` Schema

- `name` (required): lowercase kebab-case slug (`^[a-z0-9]+(?:-[a-z0-9]+)*$`).
- `version` (required): SemVer 2.0.0 string (`X.Y.Z`, optional prerelease/build).
- `displayName`, `description`, `author`, `license`, `homepage`, `repository`, `keywords`: propagated to target manifests (`displayName` emitted on Antigravity manifests).
- `targets`: subset of `["claude-code", "opencode", "codex", "antigravity"]` (defaults to all 4).
- `capabilities`: subset of `["skills", "commands", "agents", "hooks", "mcp", "rules"]`.
- `mcpServers`: either an inline `{ "<server>": { ... } }` map or `{"$ref": "mcp/servers.json"}` (where `mcp/servers.json` contains `{"mcpServers": {...}}` or a flat server map).
  - Stdio server: `{"command": "...", "args": [...], "env": {...}}`
  - Streamable HTTP server: `{"url": "https://...", "headers"?: {...}, "bearerTokenEnvVar"?: "ENV_VAR"}`
- `hooks`: list of objects:
  - `id`: optional string (defaults to `<event-lower>-<index>`)
  - `event`: canonical event (`SessionStart`, `PreToolUse`, `PostToolUse`, `Stop`, `PreInvocation`, `PostInvocation`, `UserPromptSubmit`)
  - `matcher`: optional regex string for tool events
  - `handler`: relative path inside plugin root (e.g. `hooks/handlers/pre_tool.py`)
  - `timeout`: positive number in seconds (default `10`)
  - `enabled`: boolean (default `true`)

---

## 2. Canonical Hook Bridge (`hooks/bridge.py`)

`sync_plugin.py` copies `bridge.py` to `hooks/bridge.py` whenever `"hooks"` is enabled. Harnesses invoke `bridge.py` with `--harness <target> --handler <path> --event <Event>`. Handlers do **not** require `+x` executable bits (`.py` runs via `sys.executable`, `.sh`/`.bash` via `bash`, others inspect shebang).

### Canonical Handler Stdin (JSON)

```json
{
  "harness": "claude-code|antigravity|codex|opencode",
  "event": "SessionStart|PreToolUse|PostToolUse|Stop|PreInvocation|PostInvocation|UserPromptSubmit",
  "cwd": "...",
  "sessionId": "...",
  "tool": { "name": "...", "args": {}, "result": null, "error": null },
  "raw": {}
}
```

### Canonical Handler Stdout (JSON)

- **`SessionStart`:** `{"injectText": "..."}` (also accepts `additionalContext` or `systemMessage`).
- **`PreToolUse`:** `{"decision": "allow|deny|block|ask", "reason": "...", "updatedArgs": {...}}`.
- **`PostToolUse`:** `{"appendText": "...", "replaceResult": "...", "decision"?: "block|deny", "reason"?: "..."}`.
- **`Stop`:** `{"decision": "allow|continue|block", "reason": "..."}`.

**Fail-safe behavior:** Empty stdout is treated as `{}`. Exit code `2` propagates exit `2` with translated output. Unexpected non-zero exits (without an explicit `deny`/`block`/`continue`/`ask` decision) fail open as exit `0` + `{}` + a single-line stderr diagnostic.

---

## 3. Priority Harness Specifications

### A. Claude Code (`claude-code`)

- **Files:**
  - `.claude-plugin/plugin.json`: base manifest (`name`, `version`, metadata).
  - `hooks/hooks.json` (if `hooks` enabled): `{"description"?: "...", "hooks": {"<Event>": [{"matcher"?: "...", "hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hooks/bridge.py\" --harness claude-code --handler \"${CLAUDE_PLUGIN_ROOT}/<handler>\" --event <Event>", "timeout": 10}]}]}}`.
  - `.mcp.json` (if `mcp` enabled): `{"mcpServers": {...}}`. HTTP servers include `"type": "http"`. `bearerTokenEnvVar` expands to `"Authorization": "Bearer ${<ENV_VAR>}"`.
  - Uses root `skills/`, `commands/`, `agents/` directly.
- **Bridge translation:**
  - Input reads `tool_name` / `tool_input` / `tool_response` (or camelCase equivalents), `cwd`, `session_id`.
  - Output emits `hookSpecificOutput` (`hookEventName`, `permissionDecision`, `permissionDecisionReason`, `updatedInput`, `additionalContext`, `updatedMCPToolOutput`) and top-level `decision: "block"` / `reason` on `PostToolUse`/`Stop`.
- **Gotchas:**
  - `.claude-plugin/` MUST contain **only** `plugin.json` — never nest `skills/`, `commands/`, `agents/`, or `hooks/` inside `.claude-plugin/`.
  - Every hook command in `hooks/hooks.json` MUST reference `${CLAUDE_PLUGIN_ROOT}`.
- **Harvest roots:** `~/.claude`, `.claude` (`skills/`, `commands/`, `agents/`, `settings.json`, `.mcp.json`, `hooks/hooks.json`).

### B. OpenCode (`opencode` V1 & V2)

- **Files:**
  - `package.json`: non-destructively merges `name`, `version`, `description`, `"type": "module"`, `"main": ".opencode/plugins/<name>.js"`.
  - `index.js`: V2 directory entrypoint: `export { default } from "./.opencode/plugins/<name>.js";`.
  - `.opencode/plugins/_generated.js`: generated ESM module exporting `generatedPlugin(ctx)` and `default`.
  - `.opencode/plugins/<name>.js`: user-editable wrapper importing `generatedPlugin` from `./_generated.js` (created once; preserved on re-sync unless `--force`).
  - `opencode.json`: `$schema: "https://opencode.ai/config.json"`, non-destructively merges `"mcp"` block.
  - `.opencode/commands/*.md` and `.opencode/agents/*.md`: synced from `commands/` and `agents/`.
- **V1 & V2 Runtime Hooks in `_generated.js`:**
  - **V1 hooks:** `config(cfg)` (registers `skills/` path in `cfg.skills`), `"experimental.chat.messages.transform"` (prepends `rules/AGENTS.md` + `SessionStart` `injectText`), `"tool.execute.before"` (runs `PreToolUse` via `bridge.py --harness opencode`; applies `updatedArgs` to `output.args`; throws `Error` on `deny`/`block`), `"tool.execute.after"` (runs `PostToolUse`; applies `replaceResult` or appends `appendText` to `output.output`), `event({ event })` (`session.created` -> `SessionStart`, `session.idle` -> `Stop`).
  - **V2 `setup(v2Ctx)`:** calls `v2Ctx.skill.transform(...)` to register `skills/` and `v2Ctx.session.hook("SessionStart", ...)` to inject `rules/AGENTS.md` + `SessionStart` `injectText`.
- **MCP Format (`opencode.json` `"mcp"`):**
  - Local (stdio): `{"type": "local", "command": ["<cmd>", ...args], "enabled": true, "environment"?: {...}}` (uses `"environment"`, not `"env"`, and argv list in `"command"`).
  - Remote (HTTP): `{"type": "remote", "url": "...", "enabled": true, "headers"?: {...}}`.
- **Commands & Agents Frontmatter Normalization:**
  - Commands keep `description`, `agent`, `model`, `subtask`.
  - Agents keep `description`, `mode` (defaults to `"subagent"`), `model`, `temperature`, `steps`, `hidden`, `disable`, `tools` (normalized to lowercase boolean map `{read: true, ...}`), and `permission` (from `permission` or `permissions`).
- **Gotchas:** Omitting `index.js` breaks V2 directory loading; `package.json` without `"type": "module"` breaks ESM imports; pointing `opencode.json` at an absolute local `file://` path fails portability checks.
- **Harvest roots:** `~/.config/opencode`, `.opencode`.

### C. Codex (`codex`)

- **Files:**
  - `.codex-plugin/plugin.json`: base manifest plus `"skills": "./skills/"` (if `skills` enabled) and `"mcpServers": "./mcp.json"` (if `mcp` enabled).
  - `mcp.json` (if `mcp` enabled): `{"mcpServers": {...}}` (standard `command`/`args`/`env` or `url`/`headers`, without `"type": "http"`).
  - `hooks/bridge.py` and `hooks/handlers/` (if `hooks` enabled): shipped so Codex CLI hooks configured via `.codex/hooks.json` / `config.toml` can invoke `hooks/bridge.py --harness codex`. Claude's `hooks/hooks.json` (`${CLAUDE_PLUGIN_ROOT}`) is excluded from Codex archives.
  - Optional `skills/<name>/agents/openai.yaml`: `interface` (`display_name`, `short_description`, `default_prompt`), created when `scaffold.py --with-openai-yaml` is passed.
- **Packaging Gotchas (`package_codex.py`):**
  - Archives (`.zip` or `.tar.gz`) MUST be **rootless** (entries start directly with `.codex-plugin/plugin.json`, `skills/...`, etc., no top-level wrapper folder) and deterministic (normalized modes, fixed timestamps).
  - `package_codex.py` excludes foreign target/dev top-level entries: `.claude-plugin`, `.antigravity-plugin`, `.opencode`, `.git`, `.superpowers`, `.worktrees`, `dist`, `tests`, `docs`, `index.js`, `package.json`, `opencode.json`, `plugin.json`, `hooks.json`, `.mcp.json`, `mcp_config.json`, `agent-plugin.json`, `__pycache__`, `.DS_Store`, plus `hooks/hooks.json` and any-depth `__pycache__/`, `.DS_Store`, `.git/`, `*.pyc`, `*.pyo`.
  - Symlink escapes and broken symlinks fail packaging.
- **Harvest roots:** `~/.codex`, `.codex` (also reads `config.toml` `[mcp_servers.*]` including `http_headers` and `bearer_token_env_var`).

### D. Antigravity CLI (`antigravity`)

- **Files:**
  - `.antigravity-plugin/plugin.json` and root `plugin.json`: both emitted with base manifest + `displayName` (when set).
  - Root `hooks.json` (if `hooks` enabled): **must** live at plugin root (NOT `hooks/hooks.json`).
  - `mcp_config.json` (if `mcp` enabled): `{"mcpServers": {...}}` (standard schema without `"type": "http"`).
  - Uses root `skills/` and `rules/AGENTS.md`.
- **Root `hooks.json` Named-Hook CamelCase Contract:**
  - Top-level keys are hook IDs (not `{"hooks": {...}}`):
    - Grouped events (`PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`) wrap handlers in `[{"matcher"?: "...", "hooks": [{"type": "command", "command": "python3 ./hooks/bridge.py --harness antigravity --handler ./<handler> --event <Event>", "timeout": 10}]}]`.
    - Ungrouped events (`SessionStart`, `Stop`, `UserPromptSubmit`) use a flat array `[{"type": "command", "command": "...", "timeout": 10}]`.
  - Input payload reads `toolCall.name` / `toolCall.args` (`input`/`arguments`), `hookEventName`, `workingDirectory`, `conversationId`.
  - Bridge output emits camelCase fields: `decision`, `reason`, `overwrite` (PreToolUse args), `overwriteResult` (PostToolUse result), `injectSteps: [{"systemMessage": {"systemMessage": "..."}}]`. On `Stop`, canonical `"block"`/`"continue"` maps to `"continue"`.
- **Gotchas:**
  - Antigravity does **not** read `.claude-plugin/plugin.json`, `hooks/hooks.json`, or `.mcp.json`.
  - Using Claude-style `{"hooks": {...}}` inside root `hooks.json` fails validation.
  - Legacy `/sse` MCP URLs trigger a warning (`ANTIGRAVITY_LEGACY_SSE_URL`); prefer Streamable HTTP.
- **Harvest roots:** `~/.gemini/config`, `~/.agents`, `.agents` (`skills/`, `commands/`, `agents/`, `rules/`, `AGENTS.md`, `GEMINI.md`, `mcp_config.json`, `hooks.json`).

---

## 4. Passive Compatibility (Other Harnesses)

Harnesses outside the 4 priority targets (e.g., Cursor, Copilot CLI, Gemini CLI, pi, etc.) have no custom emitters or validation rules. They work passively by consuming the standard root artifacts already present in the plugin (`skills/*/SKILL.md`, `rules/AGENTS.md` or root `AGENTS.md`, `hooks/hooks.json`, `.mcp.json`).

---

## 5. Cross-Cutting Validation & Portability Rules

`validate_plugin.py --strict` enforces:
1. **Version lockstep:** `version` in `agent-plugin.json`, `package.json`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, `.antigravity-plugin/plugin.json`, and `plugin.json` must match identically.
2. **Skill hygiene (`skills/*/SKILL.md`):** valid YAML frontmatter; `name` matches folder slug (`[a-z0-9-]+`); `description` <= 1024 chars and starts with `"Use when"`; relative markdown links resolve inside root; script invocations in prose/code blocks use an explicit interpreter (`python3`, `bash`, `sh`, `node`), never bare `scripts/...` or `./scripts/...`.
3. **Cross-harness parity:** referenced hook handlers and `hooks/bridge.py` exist; MCP server names and transports (`stdio` vs `http`) match across `agent-plugin.json`, `.mcp.json`, `mcp.json`, `mcp_config.json`, and `opencode.json`.
4. **Portability & secrets:** no hardcoded `/home/<user>`, `/Users/<user>`, `C:\Users\<user>`, no raw secret literals (`sk-`, `ghp_`, `github_pat_`, `xoxb-`, `AIza`, `AKIA`, raw `Bearer` tokens), and no broken or escaping symlinks.
