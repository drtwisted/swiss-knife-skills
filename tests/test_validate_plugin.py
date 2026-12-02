import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import sync_plugin  # noqa: E402
import validate_plugin  # noqa: E402


def _create_synced_plugin(root: Path, *, targets: list[str] | None = None) -> None:
    if targets is None:
        targets = ["claude-code", "opencode", "codex", "antigravity"]

    manifest = {
        "name": "demo-plugin",
        "displayName": "Demo Plugin",
        "version": "1.2.3",
        "description": "A multi-harness demo plugin",
        "author": {"name": "Demo Author", "email": "demo@example.com"},
        "license": "MIT",
        "targets": targets,
        "capabilities": ["skills", "commands", "agents", "hooks", "mcp", "rules"],
        "mcpServers": {"$ref": "mcp/servers.json"},
        "hooks": [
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
                "timeout": 15,
                "enabled": True,
            },
        ],
    }
    (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    (root / "mcp").mkdir(parents=True, exist_ok=True)
    (root / "mcp" / "servers.json").write_text(
        json.dumps(
            {
                "local-fs": {
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                    "env": {"LOG_LEVEL": "info"},
                },
                "remote-api": {
                    "url": "https://api.example.com/mcp",
                    "bearerTokenEnvVar": "DEMO_API_TOKEN",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    skill_dir = root / "skills" / "demo-skill"
    (skill_dir / "references").mkdir(parents=True, exist_ok=True)
    (skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (skill_dir / "references" / "guide.md").write_text("# Guide\nDetails.\n", encoding="utf-8")
    (skill_dir / "scripts" / "tool.py").write_text("print('ok')\n", encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: demo-skill\n"
        "description: Use when testing the demo plugin across harnesses.\n"
        "---\n"
        "# Demo Skill\n\n"
        "See [guide](references/guide.md) and [docs](https://example.com) or [self](#demo-skill).\n"
        "Run `python3 scripts/tool.py` or `bash scripts/run.sh`.\n",
        encoding="utf-8",
    )

    (root / "commands").mkdir(parents=True, exist_ok=True)
    (root / "commands" / "review.md").write_text(
        "---\ndescription: Review recent changes\n---\nReview the diff.\n",
        encoding="utf-8",
    )

    (root / "agents").mkdir(parents=True, exist_ok=True)
    (root / "agents" / "reviewer.md").write_text(
        "---\ndescription: Code reviewer\ntools:\n  - Read\n---\nInspect code.\n",
        encoding="utf-8",
    )

    (root / "rules").mkdir(parents=True, exist_ok=True)
    (root / "rules" / "AGENTS.md").write_text("# Rules\nAlways test.\n", encoding="utf-8")

    (root / "hooks" / "handlers").mkdir(parents=True, exist_ok=True)
    (root / "hooks" / "handlers" / "session_start.py").write_text(
        'import json\nprint(json.dumps({"injectText": "ready"}))\n',
        encoding="utf-8",
    )
    (root / "hooks" / "handlers" / "pre_tool.py").write_text(
        'import json\nprint(json.dumps({"decision": "allow"}))\n',
        encoding="utf-8",
    )

    sync_plugin.sync_plugin(root)


class TestValidatePlugin(unittest.TestCase):
    def test_freshly_synced_plugin_passes_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)

            res = validate_plugin.validate_plugin(root, strict=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["errors"], [])
            self.assertEqual(res["warnings"], [])
            self.assertEqual(res["checked_targets"], ["claude-code", "opencode", "codex", "antigravity"])

    def test_manifest_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            manifest_path = root / "agent-plugin.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["name"] = "Invalid_Name"
            manifest["version"] = "not-semver"
            manifest["targets"] = ["claude-code", "unknown-target"]
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            codes = {e["code"] for e in res["errors"]}
            self.assertIn("INVALID_PLUGIN_NAME", codes)
            self.assertIn("INVALID_PLUGIN_VERSION", codes)
            self.assertIn("INVALID_TARGETS", codes)

    def test_version_mismatch_across_targets_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            codex_manifest_path = root / ".codex-plugin" / "plugin.json"
            codex_manifest = json.loads(codex_manifest_path.read_text(encoding="utf-8"))
            codex_manifest["version"] = "0.9.9"
            codex_manifest_path.write_text(json.dumps(codex_manifest, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            self.assertTrue(
                any(
                    e["code"] == "VERSION_MISMATCH" and ".codex-plugin/plugin.json" in e["path"]
                    for e in res["errors"]
                ),
                res["errors"],
            )

    def test_skill_frontmatter_violations_and_strict_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            skill_md = root / "skills" / "demo-skill" / "SKILL.md"

            # Folder name != frontmatter name & description > 1024 chars
            long_desc = "Use when " + ("x" * 1025)
            skill_md.write_text(
                f"---\nname: wrong-name\ndescription: {long_desc}\n---\n# Body\n",
                encoding="utf-8",
            )
            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            codes = {e["code"] for e in res["errors"]}
            self.assertIn("SKILL_NAME_MISMATCH", codes)
            self.assertIn("SKILL_DESCRIPTION_TOO_LONG", codes)

            # Description not starting with "Use when" -> warning normally, error under strict
            skill_md.write_text(
                "---\nname: demo-skill\ndescription: Helps with demo plugin.\n---\n# Body\n",
                encoding="utf-8",
            )
            res_normal = validate_plugin.validate_plugin(root, strict=False)
            self.assertTrue(res_normal["ok"], res_normal)
            self.assertTrue(
                any(w["code"] == "SKILL_DESCRIPTION_PREFIX" for w in res_normal["warnings"]),
                res_normal["warnings"],
            )

            res_strict = validate_plugin.validate_plugin(root, strict=True)
            self.assertFalse(res_strict["ok"])
            self.assertTrue(
                any(e["code"] == "SKILL_DESCRIPTION_PREFIX" for e in res_strict["errors"]),
                res_strict["errors"],
            )

    def test_skill_bare_script_invocation_and_broken_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            skill_md = root / "skills" / "demo-skill" / "SKILL.md"

            # Valid markdown link to script and path prefix should NOT false-positive,
            # while bare inline/shell script invocations and broken links MUST fail.
            skill_md.write_text(
                "---\n"
                "name: demo-skill\n"
                "description: Use when testing script rules.\n"
                "---\n"
                "# Demo\n\n"
                "Valid link: [tool](scripts/tool.py)\n"
                "Broken link: [missing](references/does-not-exist.md)\n"
                "Inline bare: `./scripts/tool.sh --flag`\n\n"
                "```bash\n"
                "scripts/tool.sh\n"
                "```\n",
                encoding="utf-8",
            )
            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            codes = [e["code"] for e in res["errors"]]
            self.assertIn("BROKEN_SKILL_LINK", codes)
            self.assertEqual(codes.count("BARE_SCRIPT_INVOCATION"), 2, res["errors"])

            # Verify valid interpreter-prefixed invocations & markdown link pass
            skill_md.write_text(
                "---\n"
                "name: demo-skill\n"
                "description: Use when testing script rules.\n"
                "---\n"
                "# Demo\n\n"
                "Valid link: [tool](scripts/tool.py)\n"
                "Full repo path mention: skills/demo-skill/scripts/tool.py\n"
                "Inline valid: `bash scripts/tool.sh --flag`\n\n"
                "```bash\n"
                "python3 scripts/tool.py\n"
                "bash ./scripts/tool.sh\n"
                "```\n",
                encoding="utf-8",
            )
            res_ok = validate_plugin.validate_plugin(root, strict=True)
            self.assertTrue(res_ok["ok"], res_ok)

    def test_claude_code_layout_and_hook_root_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)

            # Place skills/ inside .claude-plugin/
            (root / ".claude-plugin" / "skills" / "bad").mkdir(parents=True, exist_ok=True)
            # Remove ${CLAUDE_PLUGIN_ROOT} from hooks/hooks.json
            hooks_path = root / "hooks" / "hooks.json"
            hooks_data = json.loads(hooks_path.read_text(encoding="utf-8"))
            hooks_data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "python3 ./hooks/bridge.py"
            hooks_path.write_text(json.dumps(hooks_data, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root, targets=["claude-code"])
            self.assertFalse(res["ok"])
            codes = {e["code"] for e in res["errors"]}
            self.assertIn("CLAUDE_NESTED_COMPONENT", codes)
            self.assertIn("CLAUDE_HOOK_MISSING_ROOT", codes)

    def test_opencode_layout_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            (root / "index.js").unlink()
            pkg_path = root / "package.json"
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
            pkg.pop("type", None)
            pkg_path.write_text(json.dumps(pkg, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root, targets=["opencode"])
            self.assertFalse(res["ok"])
            codes = {e["code"] for e in res["errors"]}
            self.assertIn("MISSING_OPENCODE_INDEX", codes)
            self.assertIn("OPENCODE_PACKAGE_NOT_ESM", codes)

    def test_antigravity_missing_root_hooks_and_legacy_sse_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)
            (root / "hooks.json").unlink()

            mcp_cfg_path = root / "mcp_config.json"
            mcp_cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
            mcp_cfg["mcpServers"]["remote-api"]["url"] = "https://api.example.com/sse"
            mcp_cfg_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root, targets=["antigravity"], strict=False)
            self.assertFalse(res["ok"])
            self.assertTrue(
                any(e["code"] == "ANTIGRAVITY_MISSING_ROOT_HOOKS" for e in res["errors"]),
                res["errors"],
            )
            self.assertTrue(
                any(w["code"] == "ANTIGRAVITY_LEGACY_SSE_URL" for w in res["warnings"]),
                res["warnings"],
            )

            # With root hooks.json restored and canonical MCP set to /sse and synced,
            # strict=False passes with warning while strict=True fails.
            servers_path = root / "mcp" / "servers.json"
            servers_data = json.loads(servers_path.read_text(encoding="utf-8"))
            servers_data["remote-api"]["url"] = "https://api.example.com/sse"
            servers_path.write_text(json.dumps(servers_data, indent=2) + "\n", encoding="utf-8")
            sync_plugin.sync_plugin(root)

            res_warn = validate_plugin.validate_plugin(root, targets=["antigravity"], strict=False)
            self.assertTrue(res_warn["ok"], res_warn)
            self.assertTrue(
                any(w["code"] == "ANTIGRAVITY_LEGACY_SSE_URL" for w in res_warn["warnings"])
            )

            res_strict = validate_plugin.validate_plugin(root, targets=["antigravity"], strict=True)
            self.assertFalse(res_strict["ok"])
            self.assertTrue(
                any(e["code"] == "ANTIGRAVITY_LEGACY_SSE_URL" for e in res_strict["errors"])
            )

    def test_cross_harness_mcp_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)

            codex_mcp_path = root / "mcp.json"
            codex_mcp = json.loads(codex_mcp_path.read_text(encoding="utf-8"))
            codex_mcp["mcpServers"].pop("remote-api", None)
            codex_mcp_path.write_text(json.dumps(codex_mcp, indent=2) + "\n", encoding="utf-8")

            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            self.assertTrue(
                any(e["code"] == "MCP_SERVER_MISMATCH" and "mcp.json" in e["path"] for e in res["errors"]),
                res["errors"],
            )

    def test_cross_harness_transport_and_missing_hook_handler_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)

            # Change local-fs in .mcp.json from stdio to http
            claude_mcp_path = root / ".mcp.json"
            claude_mcp = json.loads(claude_mcp_path.read_text(encoding="utf-8"))
            claude_mcp["mcpServers"]["local-fs"] = {"type": "http", "url": "https://example.com/fs"}
            claude_mcp_path.write_text(json.dumps(claude_mcp, indent=2) + "\n", encoding="utf-8")

            # Remove enabled hook handler
            (root / "hooks" / "handlers" / "pre_tool.py").unlink()

            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            codes = {e["code"] for e in res["errors"]}
            self.assertIn("MCP_TRANSPORT_MISMATCH", codes)
            self.assertIn("MISSING_HOOK_HANDLER", codes)

    def test_portability_home_path_secret_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "plugin"
            outside = base / "outside.txt"
            outside.write_text("secret outside\n", encoding="utf-8")
            root.mkdir()
            _create_synced_plugin(root)

            # Hardcoded home path in skill
            (root / "rules" / "AGENTS.md").write_text(
                "# Rules\nUse /home/bob/workspace/tool.\n", encoding="utf-8"
            )
            # Secret literal in hook handler and MCP env
            (root / "hooks" / "handlers" / "session_start.py").write_text(
                'TOKEN = "ghp_1234567890abcdef12345678"\n', encoding="utf-8"
            )
            mcp_path = root / ".mcp.json"
            mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
            mcp_data["mcpServers"]["local-fs"]["env"]["API_KEY"] = "ghp_abcdef1234567890abcdef"
            mcp_path.write_text(json.dumps(mcp_data, indent=2) + "\n", encoding="utf-8")

            # Symlink escaping plugin root
            escape_link = root / "skills" / "demo-skill" / "references" / "escape.md"
            os.symlink(outside, escape_link)

            # Fixture inside tests/ must be skipped by portability scan
            (root / "tests").mkdir(exist_ok=True)
            (root / "tests" / "fixture.py").write_text(
                'DUMMY = "/home/bob/should-be-ignored"\nTOK = "ghp_ignorethisfixturetoken123"\n',
                encoding="utf-8",
            )

            res = validate_plugin.validate_plugin(root)
            self.assertFalse(res["ok"])
            error_codes = {e["code"] for e in res["errors"]}
            self.assertIn("HARDCODED_HOME_PATH", error_codes)
            self.assertIn("HARDCODED_SECRET", error_codes)
            self.assertIn("SYMLINK_ESCAPE", error_codes)
            self.assertFalse(
                any(e["path"].startswith("tests/") for e in res["errors"]),
                res["errors"],
            )

    def test_cli_json_targets_and_strict_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synced_plugin(root)

            ok_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "validate_plugin.py"), "--root", str(root), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            payload = json.loads(ok_proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["errors"], [])

            # Introduce warning only, verify --strict exits 1
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: Missing prefix.\n---\n# Demo\n",
                encoding="utf-8",
            )
            warn_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "validate_plugin.py"),
                    "--root",
                    str(root),
                    "--targets",
                    "claude-code,codex",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(warn_proc.returncode, 0, warn_proc.stdout)
            warn_payload = json.loads(warn_proc.stdout)
            self.assertTrue(warn_payload["ok"])
            self.assertEqual(warn_payload["checked_targets"], ["claude-code", "codex"])
            self.assertTrue(len(warn_payload["warnings"]) >= 1)

            strict_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "validate_plugin.py"),
                    "--root",
                    str(root),
                    "--strict",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(strict_proc.returncode, 1)
            strict_payload = json.loads(strict_proc.stdout)
            self.assertFalse(strict_payload["ok"])


if __name__ == "__main__":
    unittest.main()
