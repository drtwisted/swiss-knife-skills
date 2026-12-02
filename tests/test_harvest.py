import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import harvest  # noqa: E402
import validate_plugin  # noqa: E402


class TestHarvest(unittest.TestCase):
    def _make_sample_roots(self, base: Path) -> dict[str, Path]:
        claude_dir = base / "claude-user"
        codex_dir = base / "codex-user"
        opencode_dir = base / "opencode-user"
        ag_dir = base / "antigravity-user"
        agents_dir = base / "agents-project"

        # Claude skill (collides with codex-user/skills/shared-skill)
        c_skill = claude_dir / "skills" / "shared-skill"
        (c_skill / "references").mkdir(parents=True)
        (c_skill / "SKILL.md").write_text(
            "---\n"
            "name: shared-skill\n"
            "description: Use when running shared skill from Claude.\n"
            "---\n\n"
            "# Shared Skill\n\n"
            "See [note](references/note.md).\n",
            encoding="utf-8",
        )
        (c_skill / "references" / "note.md").write_text(
            "Workspace path: /home/alice/work/project\n",
            encoding="utf-8",
        )

        # Claude command and agent
        (claude_dir / "commands").mkdir(parents=True)
        (claude_dir / "commands" / "review.md").write_text(
            "---\n"
            "description: Review current changes\n"
            "---\n\n"
            "Review staged changes carefully.\n",
            encoding="utf-8",
        )
        (claude_dir / "agents").mkdir(parents=True)
        (claude_dir / "agents" / "auditor.md").write_text(
            "---\n"
            "description: Security auditor agent\n"
            "mode: subagent\n"
            "---\n\n"
            "Audit diffs for security issues.\n",
            encoding="utf-8",
        )

        # Claude hook script + settings.json (with nested MCP env secret and hook)
        (claude_dir / "hooks").mkdir(parents=True)
        hook_script = claude_dir / "hooks" / "guard.py"
        hook_script.write_text(
            "import json\n"
            "import sys\n\n"
            'API_KEY = "sk-testsecret1234567890abcd"\n'
            'CACHE_DIR = "/Users/alice/.cache/guard"\n'
            "def main():\n"
            "    _ = sys.stdin.read()\n"
            '    print(json.dumps({"decision": "allow"}))\n'
            'if __name__ == "__main__":\n'
            "    main()\n",
            encoding="utf-8",
        )
        (claude_dir / "settings.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "github": {
                            "command": "npx",
                            "args": ["-y", "@modelcontextprotocol/server-github"],
                            "env": {
                                "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_1234567890abcdef1234",
                            },
                        }
                    },
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Bash|run_command",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": f"python3 {hook_script}",
                                        "timeout": 15,
                                    }
                                ],
                            }
                        ]
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # Codex skill (colliding name), config.toml with stdio + http secrets, AGENTS.md
        x_skill = codex_dir / "skills" / "shared-skill"
        x_skill.mkdir(parents=True)
        (x_skill / "SKILL.md").write_text(
            "---\n"
            "name: shared-skill\n"
            "description: Use when running shared skill from Codex.\n"
            "---\n\n"
            "# Codex Shared Skill\n",
            encoding="utf-8",
        )
        (codex_dir / "config.toml").write_text(
            '[mcp_servers.aws]\n'
            'command = "uvx"\n'
            'args = ["aws-mcp"]\n\n'
            '[mcp_servers.aws.env]\n'
            'AWS_ACCESS_KEY_ID = "AKIA1234567890ABCDEF"\n\n'
            '[mcp_servers.figma]\n'
            'url = "https://mcp.figma.com/mcp"\n'
            'bearer_token_env_var = "FIGMA_TOKEN"\n'
            'http_headers = { Authorization = "Bearer xoxb-1234567890-abcdef1234" }\n',
            encoding="utf-8",
        )
        (codex_dir / "AGENTS.md").write_text(
            "# Workspace Rules\n\nAlways run tests before committing.\n",
            encoding="utf-8",
        )

        # OpenCode MCP config
        opencode_dir.mkdir(parents=True)
        (opencode_dir / "opencode.json").write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "mcp": {
                        "local-docs": {
                            "type": "local",
                            "command": ["npx", "-y", "docs-mcp"],
                            "enabled": True,
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # Antigravity MCP + hooks.json + GEMINI.md
        ag_dir.mkdir(parents=True)
        (ag_dir / "mcp_config.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "ag-search": {
                            "url": "https://search.example.com/mcp",
                        }
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        ag_hook = ag_dir / "hooks" / "session.py"
        ag_hook.parent.mkdir(parents=True)
        ag_hook.write_text(
            'import json\nprint(json.dumps({"injectText": "AG ready"}))\n',
            encoding="utf-8",
        )
        (ag_dir / "hooks.json").write_text(
            json.dumps(
                {
                    "ag-start": {
                        "SessionStart": [
                            {
                                "type": "command",
                                "command": "python3 ./hooks/session.py",
                                "timeout": 10,
                            }
                        ]
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (ag_dir / "GEMINI.md").write_text("# Gemini Instructions\n\nBe concise.\n", encoding="utf-8")

        # Shared .agents/skills/project-skill
        p_skill = agents_dir / "skills" / "project-skill"
        p_skill.mkdir(parents=True)
        (p_skill / "SKILL.md").write_text(
            "---\n"
            "name: project-skill\n"
            "description: Use when running the project skill.\n"
            "---\n\n"
            "# Project Skill\n",
            encoding="utf-8",
        )

        return {
            "claude-user": claude_dir,
            "codex-user": codex_dir,
            "opencode-user": opencode_dir,
            "antigravity-user": ag_dir,
            "agents-project": agents_dir,
        }

    def test_scan_sources_discovers_all_harnesses_collisions_and_nested_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = self._make_sample_roots(base)

            # Add an escaping symlink inside a skill to ensure scan_sources flags/ignores it safely.
            outside_file = base / "outside-secret.txt"
            outside_file.write_text("sk-shouldnotfollow1234567890", encoding="utf-8")
            os.symlink(outside_file, roots["agents-project"] / "skills" / "project-skill" / "escape.txt")

            report = harvest.scan_sources(search_roots=roots)

            ids = {item["id"] for item in report["items"]}
            self.assertIn("skill:claude-user:shared-skill", ids)
            self.assertIn("skill:codex-user:shared-skill", ids)
            self.assertIn("skill:agents-project:project-skill", ids)
            self.assertIn("command:claude-user:review", ids)
            self.assertIn("agent:claude-user:auditor", ids)
            self.assertIn("mcp:claude-user:github", ids)
            self.assertIn("mcp:codex-user:aws", ids)
            self.assertIn("mcp:codex-user:figma", ids)
            self.assertIn("mcp:opencode-user:local-docs", ids)
            self.assertIn("mcp:antigravity-user:ag-search", ids)
            self.assertIn("rule:codex-user:AGENTS.md", ids)
            self.assertIn("rule:antigravity-user:GEMINI.md", ids)
            self.assertTrue(any(i.startswith("hook:claude-user:") for i in ids), ids)
            self.assertTrue(any(i.startswith("hook:antigravity-user:") for i in ids), ids)

            # Collision detection for shared-skill
            collisions = report["collisions"]
            self.assertTrue(
                any(
                    c["kind"] == "skill"
                    and c["name"] == "shared-skill"
                    and set(c["ids"]) == {"skill:claude-user:shared-skill", "skill:codex-user:shared-skill"}
                    for c in collisions
                ),
                collisions,
            )

            # Sensitive findings must include nested MCP env/headers, TOML, skill file, and hook script contents
            findings = report["findings"]
            matches_text = "\n".join(str(f["match"]) for f in findings)
            self.assertIn("/home/alice", matches_text)
            self.assertIn("/Users/alice", matches_text)
            self.assertIn("ghp_1234567890abcdef1234", matches_text)
            self.assertIn("sk-testsecret1234567890abcd", matches_text)
            self.assertIn("AKIA1234567890ABCDEF", matches_text)
            self.assertIn("xoxb-1234567890-abcdef1234", matches_text)
            # Must not follow escaping symlink
            self.assertNotIn("sk-shouldnotfollow1234567890", matches_text)
            self.assertTrue(report["symlink_issues"], report)

    def test_import_harvest_block_aborts_without_writing_tainted_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = self._make_sample_roots(base)
            out_dir = base / "out-blocked"

            result = harvest.import_harvest(
                out_dir=out_dir,
                name="blocked-plugin",
                search_roots=roots,
                on_sensitive="block",
                include_ids=[
                    "skill:claude-user:shared-skill",
                    "mcp:claude-user:github",
                ],
            )

            self.assertFalse(result["ok"])
            self.assertTrue(result["blocked"])
            self.assertTrue(result["findings"])
            self.assertFalse(out_dir.exists())

    def test_import_harvest_sanitize_rewrites_writes_env_example_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = self._make_sample_roots(base)
            out_dir = base / "out-sanitized"

            scan = harvest.scan_sources(search_roots=roots)
            claude_hook_ids = [i["id"] for i in scan["items"] if i["source"] == "claude-user" and i["kind"] == "hook"]
            ag_hook_ids = [i["id"] for i in scan["items"] if i["source"] == "antigravity-user" and i["kind"] == "hook"]

            selected = [
                "skill:claude-user:shared-skill",
                "skill:agents-project:project-skill",
                "command:claude-user:review",
                "agent:claude-user:auditor",
                "rule:codex-user:AGENTS.md",
                "rule:antigravity-user:GEMINI.md",
                "mcp:claude-user:github",
                "mcp:codex-user:aws",
                "mcp:codex-user:figma",
                "mcp:opencode-user:local-docs",
                "mcp:antigravity-user:ag-search",
                *claude_hook_ids,
                *ag_hook_ids,
            ]

            result = harvest.import_harvest(
                out_dir=out_dir,
                name="clean-plugin",
                search_roots=roots,
                on_sensitive="sanitize",
                include_ids=selected,
            )

            self.assertTrue(result["ok"], result)
            self.assertFalse(result["blocked"])
            self.assertEqual(result["sensitive_action"], "sanitize")
            self.assertTrue(result["validation"]["ok"], result["validation"])

            # .env.example must exist and declare distinct secret placeholders + bearerTokenEnvVar
            env_example = out_dir / ".env.example"
            self.assertTrue(env_example.is_file())
            env_text = env_example.read_text(encoding="utf-8")
            self.assertIn("FIGMA_TOKEN=", env_text)
            self.assertIn("HARVEST_SECRET_1=", env_text)
            self.assertIn("HARVEST_SECRET_2=", env_text)
            self.assertIn("HARVEST_SECRET_3=", env_text)
            self.assertIn("HARVEST_SECRET_4=", env_text)

            # Verify sanitized contents & no raw secrets/home paths remain
            note_text = (out_dir / "skills/shared-skill/references/note.md").read_text(encoding="utf-8")
            self.assertIn("$HOME/work/project", note_text)
            self.assertNotIn("/home/alice", note_text)

            guard_text = (out_dir / "hooks/handlers/guard.py").read_text(encoding="utf-8")
            self.assertIn("$HOME/.cache/guard", guard_text)
            self.assertNotIn("/Users/alice", guard_text)
            self.assertNotIn("sk-testsecret1234567890abcd", guard_text)

            mcp_servers = json.loads((out_dir / "mcp/servers.json").read_text(encoding="utf-8"))["mcpServers"]
            self.assertIn("github", mcp_servers)
            self.assertIn("aws", mcp_servers)
            self.assertIn("figma", mcp_servers)
            self.assertIn("local-docs", mcp_servers)
            self.assertIn("ag-search", mcp_servers)
            self.assertNotIn("ghp_1234567890abcdef1234", json.dumps(mcp_servers))
            self.assertNotIn("AKIA1234567890ABCDEF", json.dumps(mcp_servers))
            self.assertNotIn("xoxb-1234567890-abcdef1234", json.dumps(mcp_servers))

            # Escaping symlink must NOT have been copied
            self.assertFalse((out_dir / "skills/project-skill/escape.txt").exists())

            # Synced files and validate_plugin pass
            self.assertTrue((out_dir / ".claude-plugin/plugin.json").is_file())
            self.assertTrue((out_dir / "hooks/hooks.json").is_file())
            self.assertTrue((out_dir / "hooks.json").is_file())
            self.assertTrue((out_dir / "hooks/bridge.py").is_file())
            self.assertTrue((out_dir / ".codex-plugin/plugin.json").is_file())
            self.assertTrue((out_dir / "opencode.json").is_file())

            readme_text = (out_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("- **Capabilities:** skills, commands, agents, hooks, mcp, rules", readme_text)
            self.assertNotIn("- **Capabilities:** none", readme_text)

            val = validate_plugin.validate_plugin(out_dir)
            self.assertTrue(val["ok"], val)

    def test_import_harvest_prompt_supports_abort_sanitize_keep_and_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = self._make_sample_roots(base)
            selected = ["skill:claude-user:shared-skill", "mcp:claude-user:github"]

            # 1. Abort via prompt_fn
            out_abort = base / "out-abort"
            seen_findings = []

            def choose_abort(findings):
                seen_findings.extend(findings)
                return "abort"

            res_abort = harvest.import_harvest(
                out_dir=out_abort,
                name="prompt-abort",
                search_roots=roots,
                on_sensitive="prompt",
                include_ids=selected,
                prompt_fn=choose_abort,
            )
            self.assertFalse(res_abort["ok"])
            self.assertTrue(res_abort["blocked"])
            self.assertTrue(seen_findings)
            self.assertFalse(out_abort.exists())

            # 2. Sanitize via prompt_fn
            out_san = base / "out-san"
            res_san = harvest.import_harvest(
                out_dir=out_san,
                name="prompt-san",
                search_roots=roots,
                on_sensitive="prompt",
                include_ids=selected,
                prompt_fn=lambda _f: "sanitize",
            )
            self.assertTrue(res_san["ok"], res_san)
            self.assertEqual(res_san["sensitive_action"], "sanitize")
            self.assertTrue((out_san / ".env.example").is_file())

            # 3. Keep via prompt_fn (preserves literals, warns, and validator catches unredacted secrets)
            out_keep = base / "out-keep"
            res_keep = harvest.import_harvest(
                out_dir=out_keep,
                name="prompt-keep",
                search_roots=roots,
                on_sensitive="prompt",
                include_ids=selected,
                prompt_fn=lambda _f: "keep",
            )
            self.assertEqual(res_keep["sensitive_action"], "keep")
            self.assertTrue(res_keep["warnings"])
            self.assertIn(
                "/home/alice",
                (out_keep / "skills/shared-skill/references/note.md").read_text(encoding="utf-8"),
            )
            self.assertFalse(res_keep["validation"]["ok"])

            # 4. Stdin fallback when prompt_fn is None
            out_stdin = base / "out-stdin"
            stderr_buf = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO("sanitize\n")), mock.patch("sys.stderr", stderr_buf):
                res_stdin = harvest.import_harvest(
                    out_dir=out_stdin,
                    name="prompt-stdin",
                    search_roots=roots,
                    on_sensitive="prompt",
                    include_ids=selected,
                )
            self.assertTrue(res_stdin["ok"], res_stdin)
            self.assertIn("Detected", stderr_buf.getvalue())

    def test_collision_without_selection_raises_and_cli_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = self._make_sample_roots(base)
            out_dir = base / "out-collision"

            with self.assertRaises(ValueError):
                harvest.import_harvest(
                    out_dir=out_dir,
                    name="collide-plugin",
                    search_roots=roots,
                    on_sensitive="sanitize",
                )
            self.assertFalse(out_dir.exists())

            # CLI --scan --json
            scan_cmd = [
                sys.executable,
                str(SCRIPTS_DIR / "harvest.py"),
                "--scan",
                "--json",
            ]
            for k, v in roots.items():
                scan_cmd.extend(["--source-root", f"{k}={v}"])
            scan_proc = subprocess.run(scan_cmd, capture_output=True, text=True, check=False)
            self.assertEqual(scan_proc.returncode, 0, scan_proc.stderr)
            scan_payload = json.loads(scan_proc.stdout)
            self.assertTrue(scan_payload["collisions"])

            # CLI --import --on-sensitive block fails non-zero without writing out_dir
            cli_out = base / "out-cli"
            block_cmd = [
                sys.executable,
                str(SCRIPTS_DIR / "harvest.py"),
                "--import",
                "--out",
                str(cli_out),
                "--name",
                "cli-harvest",
                "--on-sensitive",
                "block",
                "--select",
                "skill:claude-user:shared-skill",
                "mcp:claude-user:github",
                "--json",
            ]
            for k, v in roots.items():
                block_cmd.extend(["--source-root", f"{k}={v}"])
            block_proc = subprocess.run(block_cmd, capture_output=True, text=True, check=False)
            self.assertNotEqual(block_proc.returncode, 0)
            self.assertFalse(cli_out.exists())

            # CLI --import --on-sensitive sanitize succeeds
            san_cmd = [
                sys.executable,
                str(SCRIPTS_DIR / "harvest.py"),
                "--import",
                "--out",
                str(cli_out),
                "--name",
                "cli-harvest",
                "--on-sensitive",
                "sanitize",
                "--include",
                "skill:claude-user:shared-skill",
                "mcp:claude-user:github",
                "--json",
            ]
            for k, v in roots.items():
                san_cmd.extend(["--source-root", f"{k}={v}"])
            san_proc = subprocess.run(san_cmd, capture_output=True, text=True, check=False)
            self.assertEqual(san_proc.returncode, 0, san_proc.stdout + san_proc.stderr)
            san_payload = json.loads(san_proc.stdout)
            self.assertTrue(san_payload["ok"], san_payload)
            self.assertTrue((cli_out / ".env.example").is_file())


if __name__ == "__main__":
    unittest.main()
