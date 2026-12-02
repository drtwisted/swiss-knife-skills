# Swiss Knife Skills Rules

- Keep skills under `skills/` harness-agnostic and portable across Claude Code, OpenCode, Codex, and Antigravity CLI.
- Always invoke Python tooling with explicit `python3` (never bare script paths).
- After editing `agent-plugin.json` or shared components, run:
  - `python3 skills/scaffolding-agent-plugins/scripts/sync_plugin.py --root .`
  - `python3 skills/scaffolding-agent-plugins/scripts/validate_plugin.py --root . --strict`
  - `python3 skills/scaffolding-agent-plugins/scripts/package_codex.py --root . --check`
  - `python3 -m unittest discover -s tests -v`
