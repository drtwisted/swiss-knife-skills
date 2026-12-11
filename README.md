# Swiss Knife Skills

Portable multi-harness agent skills and zero-dependency Python 3 tooling for **Claude Code**, **OpenCode** (V1 & V2), **Codex**, and **Antigravity CLI (`agy`)**.

This repository is both a skill collection and a dogfooded multi-harness plugin configured via [`agent-plugin.json`](./agent-plugin.json).

## Included Skills

### `scaffolding-agent-plugins`

Scaffolds empty or existing repositories into portable multi-harness plugins—or scans and harvests existing local customizations (`~/.claude`, `~/.config/opencode`, `~/.codex`, `~/.gemini/config`, `.agents/`)—using zero-dependency Python 3.10+ stdlib scripts:

- `skills/scaffolding-agent-plugins/scripts/scaffold.py` — Initialize a project with canonical `agent-plugin.json`, starter capabilities (`skills`, `commands`, `agents`, `hooks`, `mcp`, `rules`), self-contained maintenance scripts, and runtime hook bridge.
- `skills/scaffolding-agent-plugins/scripts/harvest.py` — Read-only `--scan` and `--import` across local agent configs with explicit user choice (`--on-sensitive {block,sanitize,prompt}`) for secrets and hardcoded home paths.
- `skills/scaffolding-agent-plugins/scripts/sync_plugin.py` — Deterministically generate/merge per-harness manifests, OpenCode V1/V2 runtime modules, MCP configs, and hook configs from `agent-plugin.json`.
- `skills/scaffolding-agent-plugins/scripts/validate_plugin.py` — Strict deterministic checks for manifest parity, SemVer lockstep, skill frontmatter/links, explicit interpreter invocations, hook/MCP consistency, and portability/secret hygiene.
- `skills/scaffolding-agent-plugins/scripts/package_codex.py` — Build clean, deterministic rootless `.zip` or `.tar.gz` Codex archives excluding non-Codex files.
- `skills/scaffolding-agent-plugins/scripts/bridge.py` — Standalone runtime stdin/stdout hook adapter (`hooks/bridge.py`) translating between Claude Code, Antigravity, Codex, and OpenCode.

See [`skills/scaffolding-agent-plugins/SKILL.md`](./skills/scaffolding-agent-plugins/SKILL.md) and [`skills/scaffolding-agent-plugins/references/harness-specs.md`](./skills/scaffolding-agent-plugins/references/harness-specs.md) for usage and harness contracts.

## Installation

- **Antigravity CLI (`agy`):**
  ```bash
  agy plugin install https://github.com/drtwisted/swiss-knife-skills.git
  ```
- **Claude Code:** Install via marketplace / plugin directory pointing at this repository (`.claude-plugin/plugin.json` + `skills/`).
- **OpenCode (V1 / V2):** Add `"swiss-knife-skills@git+https://github.com/drtwisted/swiss-knife-skills.git"` to `plugin` (V1) or `plugins` (V2) in `opencode.json`, or point at a local clone directory containing `index.js`.
- **Codex:** Package a clean rootless Codex archive with:
  ```bash
  python3 skills/scaffolding-agent-plugins/scripts/package_codex.py --root . --format zip
  ```

## Development & Verification

Requires Python 3.10+ (stdlib only) and Node.js (for OpenCode ESM runtime tests):

```bash
python3 -m unittest discover -s tests -v
python3 skills/scaffolding-agent-plugins/scripts/sync_plugin.py --root .
python3 skills/scaffolding-agent-plugins/scripts/validate_plugin.py --root . --strict
python3 skills/scaffolding-agent-plugins/scripts/package_codex.py --root . --check
```

## License

[Apache-2.0](./LICENSE)
