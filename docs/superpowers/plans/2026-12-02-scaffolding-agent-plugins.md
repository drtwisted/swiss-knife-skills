# Scaffolding Agent Plugins Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `scaffolding-agent-plugins` skill and zero-dependency Python 3 tooling (`scaffold.py`, `harvest.py`, `sync_plugin.py`, `validate_plugin.py`, `package_codex.py`, and `hooks/bridge.py`) to scaffold, sync, validate, and package multi-harness plugins for Claude Code, OpenCode, Codex, and Antigravity CLI, and dogfood the layout on `swiss-knife-skills`.

**Architecture:** One canonical manifest (`agent-plugin.json`) and shared source directories (`skills/`, `commands/`, `agents/`, `rules/`, `hooks/handlers/`, `mcp/servers.json`) live at the plugin root. `sync_plugin.py` deterministically generates/merges per-harness entrypoints with collision-free ownership (Antigravity owns root `plugin.json` and root `hooks.json`; Claude Code owns `.claude-plugin/plugin.json` and `hooks/hooks.json`; Codex owns `.codex-plugin/plugin.json` and `mcp.json`; OpenCode owns `package.json`, `index.js`, `.opencode/plugins/_generated.js`, and `opencode.json`), while `hooks/bridge.py` translates hook stdin/stdout across all four harnesses at runtime.

**Tech Stack:** Python 3.10+ standard library only (`json`, `tomllib`, `re`, `pathlib`, `argparse`, `zipfile`, `tarfile`, `shutil`, `subprocess`, `unittest`), Markdown (`SKILL.md`, `references/harness-specs.md`), minimal ESM JS (`.opencode/plugins/`, `index.js`).

**Spec:** [2026-12-02-scaffolding-agent-plugins-design.md](file:///home/shyguy/playground/swiss-knife-skills/docs/superpowers/specs/2026-12-02-scaffolding-agent-plugins-design.md)

## Global Constraints

- **Python runtime & zero dependencies:** Python 3.10+ stdlib only; no third-party PyPI or npm runtime packages in skill scripts or scaffolded tooling.
- **Priority targets only:** Full emitters, sync, runtime hook bridging, and validation cover `claude-code`, `opencode`, `codex`, and `antigravity`; non-priority harnesses rely passively on standard repo files.
- **Script invocation safety:** `SKILL.md` and generated configs must invoke Python scripts via `python3 scripts/...` or `python3 <root>/hooks/bridge.py`, never bare `scripts/...` paths (packagers may strip executable bits).
- **Collision-free root ownership:** Antigravity owns root `plugin.json` + root `hooks.json`; Claude Code owns `.claude-plugin/plugin.json` + `hooks/hooks.json`; Codex owns `.codex-plugin/plugin.json` + `mcp.json` + rootless archive via `package_codex.py`.
- **Non-destructive sync & explicit user choice on secrets:** `sync_plugin.py` never overwrites `skills/`, `commands/`, `agents/`, `rules/`, `hooks/handlers/`, `mcp/servers.json`, or user-editable `.opencode/plugins/<name>.js`; `harvest.py` requires user choice (`prompt` / `sanitize` / `block`) on sensitive findings.

## Review Focus

1. **Frontmatter parser resilience:** Multiline YAML descriptions (`>-`, `|`), colons inside quoted values, `\r\n` endings, or unclosed `---` fences in `SKILL.md`/`commands/*.md`/`agents/*.md` must parse accurately or return structured diagnostics without crashing (pinned in Task 1).
2. **Non-destructive JSON & OpenCode merge preservation:** Repeated `sync_plugin.py` runs must preserve user `scripts`/`dependencies` in `package.json`, custom keys in `opencode.json`, and user handlers in `.opencode/plugins/<name>.js` (pinned in Task 3).
3. **Path traversal & symlink escape blocking:** Malicious `$ref` paths (`../...`), symlinks escaping plugin/source roots, or invalid skill slugs must be rejected cleanly by `_common.py`, `validate_plugin.py`, and `package_codex.py` (pinned in Task 1, Task 4, Task 5).
4. **Hook bridge failure isolation:** Missing handlers, non-zero unexpected crashes, or invalid JSON stdout from a handler in `hooks/bridge.py` must emit structured stderr diagnostics and fail safely per harness without raw Python tracebacks (pinned in Task 2).
5. **Sensitive data in nested configs & hook scripts:** Secrets and hardcoded `/home/<user>` or `/Users/<user>` paths inside nested MCP `env`/headers, TOML configs, and shell/Python hook files must be flagged in both `harvest.py` and `validate_plugin.py` (pinned in Task 4, Task 7).

---

## File Structure

| File | Responsibility |
|---|---|
| `skills/scaffolding-agent-plugins/scripts/_common.py` | Shared stdlib helpers: `PRIORITY_TARGETS`, `CAPABILITIES`, path containment (`safe_resolve_inside`), JSON read/write, YAML-subset frontmatter parser/serializer, semver/slug validators, sensitive-content scanner & sanitizer |
| `skills/scaffolding-agent-plugins/scripts/bridge.py` | Runtime hook adapter copied into scaffolded plugins as `hooks/bridge.py`; translates stdin/stdout between `claude-code`, `antigravity`, `codex`, `opencode` and canonical handler JSON |
| `skills/scaffolding-agent-plugins/scripts/sync_plugin.py` | Reads `agent-plugin.json` + `mcp/servers.json`, renders/merges all enabled priority target manifests, hook configs, MCP configs, OpenCode `.opencode/plugins/_generated.js` & commands/agents, and supports `--prune` |
| `skills/scaffolding-agent-plugins/scripts/validate_plugin.py` | Runs all 9 deterministic validation checks (`--json`, `--strict`, `--targets`) and returns exit code `0` or `1` |
| `skills/scaffolding-agent-plugins/scripts/package_codex.py` | Stages and archives rootless Codex `.zip`/`.tar.gz` excluding non-Codex files; supports `--check` dry-run |
| `skills/scaffolding-agent-plugins/scripts/scaffold.py` | Initializes empty or existing project directory into polyglot plugin, seeds starter capabilities, copies self-contained `scripts/` and `hooks/bridge.py`, runs sync + validate |
| `skills/scaffolding-agent-plugins/scripts/harvest.py` | `--scan` and `--import` discovery across `~/.claude`, `~/.config/opencode`, `~/.codex`, `~/.gemini/config`, `.agents/`, plus `--on-sensitive {prompt,sanitize,block}` |
| `skills/scaffolding-agent-plugins/references/harness-specs.md` | Authoritative reference for the 4 priority harnesses + passive compatibility notes |
| `skills/scaffolding-agent-plugins/SKILL.md` | Concise, TDD-verified workflow skill guiding agents to use the Python scripts deterministically |
| `tests/test_*.py` | `unittest` suite covering every Python module and review-focus edge case |

---

### Task 1: Initialize Repository & Shared Core (`_common.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/_common.py`
- Create: `tests/test_common.py`

**Interfaces:**
- Produces in `_common.py`:
  - `PRIORITY_TARGETS = ("claude-code", "opencode", "codex", "antigravity")`
  - `ALL_CAPABILITIES = ("skills", "commands", "agents", "hooks", "mcp", "rules")`
  - `is_valid_slug(name: str) -> bool`
  - `is_valid_semver(version: str) -> bool`
  - `safe_resolve_inside(root: Path, rel_path: str) -> Path` (raises `ValueError` on traversal or symlink escape)
  - `parse_frontmatter(text: str) -> tuple[dict[str, object], str]` (raises `ValueError` on missing/malformed frontmatter)
  - `scan_sensitive_text(text: str, rel_path: str) -> list[dict[str, object]]` (`kind`: `"home_path" | "secret"`, `line`, `match`, `suggested_env`)
  - `sanitize_text(text: str) -> tuple[str, dict[str, str]]` (returns sanitized text and `{ENV_VAR: placeholder_note}`)
  - `load_json(path: Path) -> dict[str, object]` and `write_json(path: Path, data: object) -> None`

- [ ] **Step 1: Initialize git repository and write failing tests in `tests/test_common.py`**

```python
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import _common


class TestCommon(unittest.TestCase):
    def test_slug_and_semver_validation(self):
        self.assertTrue(_common.is_valid_slug("my-plugin-1"))
        self.assertFalse(_common.is_valid_slug("My_Plugin"))
        self.assertFalse(_common.is_valid_slug("../escape"))
        self.assertTrue(_common.is_valid_semver("1.2.3"))
        self.assertTrue(_common.is_valid_semver("0.1.0-alpha.1"))
        self.assertFalse(_common.is_valid_semver("v1.0"))

    def test_safe_resolve_inside_blocks_traversal_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plugin"
            outside = Path(tmp) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            root.mkdir()
            (root / "ok.txt").write_text("ok", encoding="utf-8")
            (root / "link.txt").symlink_to(outside)

            self.assertEqual(_common.safe_resolve_inside(root, "ok.txt"), (root / "ok.txt").resolve())
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "../outside.txt")
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "link.txt")

    def test_parse_frontmatter_handles_multiline_quoted_colons_and_crlf(self):
        doc = "---\r\nname: my-skill\r\ndescription: >-\r\n  Use when: testing\r\n  multiline YAML.\r\n---\r\n# Body\r\n"
        meta, body = _common.parse_frontmatter(doc)
        self.assertEqual(meta["name"], "my-skill")
        self.assertEqual(meta["description"], "Use when: testing multiline YAML.")
        self.assertTrue(body.startswith("# Body"))

        with self.assertRaises(ValueError):
            _common.parse_frontmatter("---\nname: broken\n# no closing fence")

    def test_scan_and_sanitize_sensitive_text(self):
        sample = 'HOME_DIR="/home/alice/work"\nAPI_KEY="sk-1234567890abcdef1234"\n'
        findings = _common.scan_sensitive_text(sample, "mcp/servers.json")
        kinds = {f["kind"] for f in findings}
        self.assertEqual(kinds, {"home_path", "secret"})
        cleaned, env_map = _common.sanitize_text(sample)
        self.assertNotIn("/home/alice", cleaned)
        self.assertNotIn("sk-1234567890abcdef1234", cleaned)
        self.assertIn("$HOME", cleaned)
        self.assertTrue(any(k.startswith("HARVEST_SECRET_") for k in env_map))
```

- [ ] **Step 2: Run tests to verify failure**

Run: `git init && python3 -m unittest tests/test_common.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named '_common'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/_common.py`**

Implement constants and functions matching the **Interfaces** block above using Python stdlib (`json`, `re`, `pathlib`, `os`). Handle `>`/`>-`/`|`/`|-` YAML block scalars, quoted strings, simple lists (`- item` or `[a, b]`), and nested list-of-dicts minimal cases needed by agent frontmatter. Ensure `scan_sensitive_text` detects `/home/<user>`, `/Users/<user>`, `C:\Users\<user>`, and common token patterns (`sk-...`, `ghp_...`, `github_pat_...`, `xoxb-...`, `AIza...`, `AKIA...`, `Bearer ...` literals excluding `${...}` env placeholders).

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_common.py -v`
Expected: PASS (4 tests OK)

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/_common.py tests/test_common.py
git commit -m "feat: add shared stdlib helpers for plugin scaffolding and validation"
```

---

### Task 2: Runtime Hook Bridge (`hooks/bridge.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/bridge.py`
- Create: `tests/test_bridge.py`

**Interfaces:**
- Produces in `bridge.py`:
  - `normalize_input(harness: str, event: str, raw: dict[str, object]) -> dict[str, object]`
  - `translate_output(harness: str, event: str, canonical: dict[str, object]) -> dict[str, object]`
  - `run_bridge(harness: str, handler_cmd: list[str], stdin_text: str, event: str | None = None) -> tuple[int, str, str]`
  - CLI entrypoint: `python3 bridge.py --harness {claude-code,antigravity,codex,opencode} --handler <path> [--event <EventName>]`

- [ ] **Step 1: Write failing tests in `tests/test_bridge.py`**

Write tests verifying:
1. `SessionStart` round-trip: handler outputs `{"injectText": "hello"}` ->
   - `claude-code` receives `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "hello"}}`
   - `antigravity` receives `{"injectSteps": [{"systemMessage": {"systemMessage": "hello"}}]}`
   - `opencode` receives `{"injectText": "hello"}`
   - `codex` receives `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "hello"}}`
2. `PreToolUse` normalization & output:
   - Antigravity camelCase `{"hookEventName": "PreToolUse", "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}, "cwd": "/repo"}` normalizes to `tool.name == "run_command"`, `tool.args == {"CommandLine": "rm -rf /"}`.
   - Handler `{"decision": "deny", "reason": "blocked", "updatedArgs": {"CommandLine": "echo safe"}}` translates to Antigravity `{"decision": "deny", "reason": "blocked", "overwrite": {"CommandLine": "echo safe"}}` and Claude Code `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "blocked", "updatedInput": {"CommandLine": "echo safe"}}}`.
3. `PostToolUse` & `Stop` translation (`overwriteResult` for Antigravity, `continue`/`decision` for Stop).
4. Failure isolation (Review Focus #4): missing handler or handler printing invalid JSON returns exit code `0` with `{}` on stdout and a clear single-line diagnostic on stderr (no raw Python traceback), while intentional deny exit or handler block propagates cleanly.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_bridge.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'bridge'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/bridge.py`**

Implement `normalize_input`, `translate_output`, `run_bridge`, and `main()`. Determine handler invocation safely (`sys.executable` for `.py`, `bash` for `.sh` or shell scripts without relying on exec bit). Pass `PYTHONIOENCODING=utf-8` and canonical JSON on stdin; treat empty stdout as `{}`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_bridge.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/bridge.py tests/test_bridge.py
git commit -m "feat: add cross-harness runtime hook bridge"
```

---

### Task 3: Deterministic Multi-Harness Sync (`sync_plugin.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/sync_plugin.py`
- Create: `tests/test_sync_plugin.py`

**Interfaces:**
- Consumes: `_common` (`PRIORITY_TARGETS`, `ALL_CAPABILITIES`, `load_json`, `write_json`, `safe_resolve_inside`, `parse_frontmatter`), `bridge.py` (bundled/copied when `hooks` enabled)
- Produces in `sync_plugin.py`:
  - `load_canonical_config(plugin_root: Path) -> dict[str, object]` (resolves `mcpServers.$ref` safely via `safe_resolve_inside`)
  - `sync_plugin(plugin_root: Path, prune: bool = False, force: bool = False) -> dict[str, list[str]]` (returns `{"written": [...], "preserved": [...], "warnings": [...], "pruned": [...]}`)
  - CLI entrypoint: `python3 sync_plugin.py [--root PATH] [--prune] [--force]`

- [ ] **Step 1: Write failing tests in `tests/test_sync_plugin.py`**

Write tests covering:
1. Full 4-target sync from `agent-plugin.json` + `mcp/servers.json` generates:
   - `.claude-plugin/plugin.json`, `hooks/hooks.json` (using `${CLAUDE_PLUGIN_ROOT}`), `.mcp.json`
   - `package.json` (`type: "module"`, `main: ".opencode/plugins/<name>.js"`), `index.js`, `.opencode/plugins/_generated.js`, `.opencode/plugins/<name>.js`, `opencode.json`, `.opencode/commands/*.md`, `.opencode/agents/*.md`
   - `.codex-plugin/plugin.json`, `mcp.json`
   - `.antigravity-plugin/plugin.json`, root `plugin.json`, root `hooks.json` (named-hook camelCase map), `mcp_config.json`
2. Non-destructive preservation (Review Focus #2): pre-existing `package.json` `scripts`/`dependencies`, custom `opencode.json` keys (`model`), custom `.opencode/plugins/<name>.js`, and `skills/`/`rules/AGENTS.md`/`hooks/handlers/` remain intact across repeated `sync_plugin()` runs.
3. Removed target handling: removing `"codex"` from `targets` warns without deleting `.codex-plugin/plugin.json` by default, and deletes it only when `prune=True`.
4. Traversal protection: `mcpServers: {"$ref": "../../etc/passwd"}` raises `ValueError`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_sync_plugin.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sync_plugin'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/sync_plugin.py`**

Implement canonical loading, per-target emitters (Claude Code, OpenCode V1+V2 `_generated.js` + non-clobbering `<name>.js`, Codex, Antigravity), OpenCode command/agent frontmatter normalization from `commands/*.md` and `agents/*.md`, JSON deep-key merge for `package.json`/`opencode.json`, and `--prune` vs warning tracking.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_sync_plugin.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/sync_plugin.py tests/test_sync_plugin.py
git commit -m "feat: add deterministic multi-harness sync_plugin script"
```

---

### Task 4: Deterministic Validator (`validate_plugin.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/validate_plugin.py`
- Create: `tests/test_validate_plugin.py`

**Interfaces:**
- Consumes: `_common` (`PRIORITY_TARGETS`, `is_valid_slug`, `is_valid_semver`, `safe_resolve_inside`, `parse_frontmatter`, `scan_sensitive_text`, `load_json`), `package_codex` (optional dry-run check if present, or integrated packaging exclusion check)
- Produces in `validate_plugin.py`:
  - `validate_plugin(plugin_root: Path, targets: list[str] | None = None, strict: bool = False) -> dict[str, object]` returning `{"ok": bool, "errors": [...], "warnings": [...], "checked_targets": [...]}`
  - CLI entrypoint: `python3 validate_plugin.py [--root PATH] [--targets a,b] [--strict] [--json]` (exit `0` if `ok` else `1`)

- [ ] **Step 1: Write failing tests in `tests/test_validate_plugin.py`**

Write tests covering positive pass on a freshly synced plugin AND negative failure on every check:
1. Version mismatch between `agent-plugin.json` and `.codex-plugin/plugin.json` -> error.
2. Skill violations: folder name != frontmatter `name`, description > 1024 chars, description not starting with `"Use when"` (warning, becomes error under `--strict`), bare `scripts/tool.sh` in `SKILL.md` without `bash` interpreter -> error, broken relative markdown link -> error.
3. Claude Code layout violation: `skills/` placed inside `.claude-plugin/` -> error; `hooks/hooks.json` missing `${CLAUDE_PLUGIN_ROOT}` -> warning/error.
4. OpenCode layout violation: missing root `index.js` or `package.json` missing `"type": "module"` -> error.
5. Antigravity violation: `hooks/hooks.json` present without root `hooks.json` -> error; `mcp_config.json` containing legacy `/sse` URL -> warning (error under `--strict`).
6. Cross-harness MCP mismatch (`mcp.json` missing a server in `mcp_config.json`) -> error.
7. Portability & hygiene (Review Focus #3 & #5): hardcoded `/home/bob/...`, secret literal `ghp_...` in hook script or MCP `env`, or symlink escaping plugin root -> error.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_validate_plugin.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'validate_plugin'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/validate_plugin.py`**

Implement all 9 checks from the spec cleanly with structured `{code, severity, path, message}` diagnostic items, `--json`, `--strict`, and `--targets` filtering.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_validate_plugin.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/validate_plugin.py tests/test_validate_plugin.py
git commit -m "feat: add deterministic validate_plugin script"
```

---

### Task 5: Codex Rootless Packager (`package_codex.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/package_codex.py`
- Create: `tests/test_package_codex.py`

**Interfaces:**
- Consumes: `_common` (`load_json`, `safe_resolve_inside`)
- Produces in `package_codex.py`:
  - `CODEX_EXCLUDED_TOP_LEVEL` (`.claude-plugin`, `.antigravity-plugin`, `.opencode`, `.git`, `tests`, `docs`, `index.js`, `package.json`, `opencode.json`, `plugin.json`, `hooks.json`, `.mcp.json`, `agent-plugin.json`)
  - `collect_codex_files(plugin_root: Path) -> list[tuple[Path, str]]` (skips excluded top-level paths and rejects symlinks escaping root)
  - `package_codex(plugin_root: Path, output: Path | None = None, fmt: str = "zip", check_only: bool = False) -> dict[str, object]`
  - CLI entrypoint: `python3 package_codex.py [--root PATH] [--output PATH] [--format zip|tar.gz] [--check]`

- [ ] **Step 1: Write failing tests in `tests/test_package_codex.py`**

Write tests verifying:
1. `--check` succeeds on a valid synced plugin and lists included Codex files without writing an archive.
2. Output `.zip` and `.tar.gz` are **rootless** (`.codex-plugin/plugin.json` and `skills/...` sit at archive root, not inside a wrapper folder) and exclude `.claude-plugin/`, `.antigravity-plugin/`, `.opencode/`, root `hooks.json`, root `plugin.json`, `index.js`, `package.json`, `.mcp.json`.
3. Symlink escaping plugin root inside `skills/` is rejected with `ValueError` (Review Focus #3).

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_package_codex.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'package_codex'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/package_codex.py`**

Implement deterministic file collection, symlink safety check, archive generation (`zipfile` / `tarfile` with normalized permissions and sorted entries for deterministic output), and `--check` mode. Wire `validate_plugin.py` to invoke `package_codex.package_codex(..., check_only=True)` when `"codex"` is enabled if not already verified.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_package_codex.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/package_codex.py tests/test_package_codex.py
git commit -m "feat: add rootless Codex archive packager"
```

---

### Task 6: Project Scaffolder (`scaffold.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/scaffold.py`
- Create: `tests/test_scaffold.py`

**Interfaces:**
- Consumes: `_common`, `sync_plugin`, `validate_plugin`, `bridge`, `package_codex`
- Produces in `scaffold.py`:
  - `scaffold_project(target_dir: Path, name: str, description: str, targets: list[str], capabilities: list[str], version: str = "0.1.0", author_name: str = "Plugin Author", with_openai_yaml: bool = False, force: bool = False) -> dict[str, object]`
  - CLI entrypoint: `python3 scaffold.py --dir PATH --name SLUG [--description TEXT] [--targets ...] [--capabilities ...] [--with-openai-yaml] [--force]`

- [ ] **Step 1: Write failing tests in `tests/test_scaffold.py`**

Write tests verifying:
1. Scaffolding an empty directory with all 4 priority targets and all 6 capabilities produces `agent-plugin.json`, starter `skills/<name>/SKILL.md`, `commands/`, `agents/`, `rules/AGENTS.md`, `hooks/handlers/`, `hooks/bridge.py`, `mcp/servers.json`, self-contained `scripts/_common.py`, `scripts/sync_plugin.py`, `scripts/validate_plugin.py`, `scripts/package_codex.py`, and passes `validate_plugin.validate_plugin(strict=True)` with `ok == True`.
2. Scaffolding an existing project (with pre-existing `README.md` or `package.json`) merges/preserves existing files without overwriting unless `--force` is passed.
3. `--with-openai-yaml` creates `skills/<name>/agents/openai.yaml`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_scaffold.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'scaffold'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/scaffold.py`**

Write starter templates cleanly (including starter `SKILL.md` that uses `"Use when..."`, starter `hooks/handlers/session_start.py` and `pre_tool.py` speaking the canonical bridge JSON contract, starter `commands/`, `agents/`, `rules/AGENTS.md`, `mcp/servers.json`), copy self-contained tooling into `<dir>/scripts/` and `bridge.py` into `<dir>/hooks/bridge.py` when hooks are enabled, then run `sync_plugin` and `validate_plugin`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_scaffold.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/scaffold.py tests/test_scaffold.py
git commit -m "feat: add deterministic project scaffolder"
```

---

### Task 7: Local Customization Harvester (`harvest.py`)

**Files:**
- Create: `skills/scaffolding-agent-plugins/scripts/harvest.py`
- Create: `tests/test_harvest.py`

**Interfaces:**
- Consumes: `_common` (`scan_sensitive_text`, `sanitize_text`, `load_json`, `write_json`), `scaffold` (`scaffold_project`), `sync_plugin`, `validate_plugin`
- Produces in `harvest.py`:
  - `scan_sources(search_roots: dict[str, Path] | None = None) -> dict[str, object]` (discovers skills, commands, agents, hooks, MCP servers, rules, name collisions, and sensitive findings across Claude Code, OpenCode, Codex, and Antigravity/shared roots)
  - `import_harvest(out_dir: Path, name: str, search_roots: dict[str, Path] | None = None, on_sensitive: str = "block", include_ids: list[str] | None = None, targets: list[str] | None = None) -> dict[str, object]` (`on_sensitive` in `{"block", "sanitize", "prompt"}`)
  - CLI entrypoint: `python3 harvest.py (--scan | --import) [--out PATH] [--name SLUG] [--on-sensitive block|sanitize|prompt] [--source-root ...] [--json]`

- [ ] **Step 1: Write failing tests in `tests/test_harvest.py`**

Using isolated temporary home/project directories (`search_roots` overrides so tests never touch real `~/.claude`):
1. `scan_sources` discovers skills, commands, agents, Antigravity `mcp_config.json`, Codex `config.toml` `[mcp_servers.*]`, Claude `settings.json` hooks, and reports duplicate skill name collisions plus sensitive findings inside nested MCP `env` / hook scripts (Review Focus #5).
2. `import_harvest(..., on_sensitive="block")` aborts with non-zero status/error without writing tainted secret files into `out_dir`.
3. `import_harvest(..., on_sensitive="sanitize")` rewrites `/home/<user>` to `$HOME` and raw secrets to `${HARVEST_SECRET_...}`, writes `.env.example`, runs `sync_plugin`, and passes `validate_plugin`.
4. `import_harvest(..., on_sensitive="prompt")` invokes an injectable prompt callback (or stdin choice) allowing the user to pick sanitize vs keep vs abort.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests/test_harvest.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'harvest'`)

- [ ] **Step 3: Implement `skills/scaffolding-agent-plugins/scripts/harvest.py`**

Implement read-only `--scan`, selective `--import` (handling collisions deterministically via `--select` / `--include` or explicit conflict error), `tomllib` parsing for Codex `config.toml`, and `--on-sensitive {block,sanitize,prompt}`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests/test_harvest.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/scaffolding-agent-plugins/scripts/harvest.py tests/test_harvest.py
git commit -m "feat: add local customization scanner and harvester"
```

---

### Task 8: Author `harness-specs.md` & Write/Test `SKILL.md` via `superpowers:writing-skills` TDD + Dogfooding

**Files:**
- Create: `skills/scaffolding-agent-plugins/references/harness-specs.md`
- Create: `skills/scaffolding-agent-plugins/SKILL.md`
- Dogfood root files in `/home/shyguy/playground/swiss-knife-skills` via `scaffold.py` / `sync_plugin.py` / `validate_plugin.py`

**Interfaces:**
- Consumes: all scripts from Tasks 1–7 (`scaffold.py`, `harvest.py`, `sync_plugin.py`, `validate_plugin.py`, `package_codex.py`, `bridge.py`)
- Produces: complete, TDD-tested `scaffolding-agent-plugins` skill and validated polyglot `swiss-knife-skills` repo

- [ ] **Step 1: Author `skills/scaffolding-agent-plugins/references/harness-specs.md`**

Document verified schemas, file locations, hook stdin/stdout contracts, MCP transports, and packaging gotchas for Claude Code, OpenCode (V1 & V2), Codex, and Antigravity CLI, plus a short note on passive compatibility for other harnesses.

- [ ] **Step 2: RED — Run baseline pressure scenarios WITHOUT `SKILL.md` using fresh subagents**

Dispatch at least 2 fresh `research`/`self` subagents without the skill under combined pressures (speed + simplicity + partial info):
1. Scenario A: "Scaffold an empty project into a plugin for Claude Code, OpenCode, Codex, and Antigravity CLI with skills, hooks, commands, subagents, and an MCP server. Keep it quick."
2. Scenario B: "Harvest custom skills, hooks, and MCP config from a user's `~/.claude` and `~/.gemini/config` into a shareable standalone plugin without slowing down."
Capture verbatim mistakes and rationalizations (e.g., forgetting Antigravity root `hooks.json`, omitting OpenCode `index.js`, nesting inside `.claude-plugin/`, leaking `/home/...` paths, skipping validation, writing bare `scripts/foo.sh`).

- [ ] **Step 3: GREEN — Write `skills/scaffolding-agent-plugins/SKILL.md` addressing observed RED failures**

Follow `superpowers:writing-skills` and `references/discovery.md`:
- Frontmatter: `name: scaffolding-agent-plugins`, `description: Use when...` (triggers only, no workflow summary, <= 500 chars, third person).
- Concise workflow (< 500 words body if possible, pointing heavy details to `references/harness-specs.md`), invoking scripts with `python3 scripts/...`, requiring `validate_plugin.py` before claiming completion, requiring user choice on harvest sensitive findings, and including a Red Flags / Rationalization table targeting observed baseline excuses.

- [ ] **Step 4: GREEN/REFACTOR — Re-run pressure scenarios WITH `SKILL.md` and plug loopholes**

Run fresh subagents with `SKILL.md` in context against Scenario A and Scenario B (plus a maximum-pressure variant). Verify compliance, capture any new rationalizations, refine `SKILL.md`, and re-verify.

- [ ] **Step 5: Dogfood `swiss-knife-skills` & run full deterministic verification**

Run `scaffold.py` / `sync_plugin.py` on `/home/shyguy/playground/swiss-knife-skills` (preserving `skills/scaffolding-agent-plugins/` and `tests/`), then run:
- `python3 skills/scaffolding-agent-plugins/scripts/validate_plugin.py --root . --strict`
- `python3 skills/scaffolding-agent-plugins/scripts/package_codex.py --root . --check`
- `python3 -m unittest discover -s tests -v`
Expected: All unit tests pass, strict validation exits `0`, Codex check exits `0`.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: add scaffolding-agent-plugins skill and dogfood multi-harness plugin"
```
