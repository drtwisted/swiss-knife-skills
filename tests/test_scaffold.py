import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import _common  # noqa: E402
import scaffold  # noqa: E402
import validate_plugin  # noqa: E402


class TestScaffold(unittest.TestCase):
    def test_scaffold_empty_dir_all_targets_and_capabilities_passes_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo-plugin"
            result = scaffold.scaffold_project(
                target_dir=root,
                name="demo-plugin",
                description="Multi-harness demo plugin",
                targets=list(_common.PRIORITY_TARGETS),
                capabilities=list(_common.ALL_CAPABILITIES),
                version="0.2.0",
                author_name="Test Author",
            )

            self.assertTrue(result["ok"], result)
            self.assertEqual(result["name"], "demo-plugin")
            self.assertEqual(result["version"], "0.2.0")
            self.assertTrue(result["validation"]["ok"], result["validation"])
            self.assertEqual(result["validation"]["errors"], [])
            self.assertEqual(result["validation"]["warnings"], [])

            expected_files = [
                "agent-plugin.json",
                "README.md",
                "skills/demo-plugin/SKILL.md",
                "commands/demo-plugin.md",
                "agents/helper.md",
                "rules/AGENTS.md",
                "hooks/handlers/session_start.py",
                "hooks/handlers/pre_tool.py",
                "hooks/bridge.py",
                "mcp/servers.json",
                "scripts/_common.py",
                "scripts/sync_plugin.py",
                "scripts/validate_plugin.py",
                "scripts/package_codex.py",
                "scripts/bridge.py",
                ".claude-plugin/plugin.json",
                "hooks/hooks.json",
                ".mcp.json",
                ".codex-plugin/plugin.json",
                "mcp.json",
                ".antigravity-plugin/plugin.json",
                "plugin.json",
                "hooks.json",
                "mcp_config.json",
                "package.json",
                "index.js",
                ".opencode/plugins/_generated.js",
                ".opencode/plugins/demo-plugin.js",
                "opencode.json",
                ".opencode/commands/demo-plugin.md",
                ".opencode/agents/helper.md",
            ]
            for rel in expected_files:
                self.assertTrue((root / rel).is_file(), f"Missing scaffolded file: {rel}")

            self.assertFalse((root / "skills/demo-plugin/agents/openai.yaml").exists())

            strict_res = validate_plugin.validate_plugin(root, strict=True)
            self.assertTrue(strict_res["ok"], strict_res)

            # Verify the scaffolded repo's own copied scripts work standalone.
            sync_proc = subprocess.run(
                [sys.executable, "scripts/sync_plugin.py"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(sync_proc.returncode, 0, sync_proc.stderr)

            val_proc = subprocess.run(
                [sys.executable, "scripts/validate_plugin.py", "--strict", "--json"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(val_proc.returncode, 0, val_proc.stdout + val_proc.stderr)
            val_payload = json.loads(val_proc.stdout)
            self.assertTrue(val_payload["ok"], val_payload)

            # Verify starter hook handlers work through the copied hooks/bridge.py.
            bridge_start = subprocess.run(
                [
                    sys.executable,
                    "hooks/bridge.py",
                    "--harness",
                    "claude-code",
                    "--handler",
                    "hooks/handlers/session_start.py",
                    "--event",
                    "SessionStart",
                ],
                cwd=root,
                input=json.dumps({"cwd": str(root), "session_id": "sess-1"}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bridge_start.returncode, 0, bridge_start.stderr)
            start_out = json.loads(bridge_start.stdout)
            self.assertIn("hookSpecificOutput", start_out)

            bridge_pre = subprocess.run(
                [
                    sys.executable,
                    "hooks/bridge.py",
                    "--harness",
                    "antigravity",
                    "--handler",
                    "hooks/handlers/pre_tool.py",
                    "--event",
                    "PreToolUse",
                ],
                cwd=root,
                input=json.dumps({"toolCall": {"name": "run_command", "args": {"command": "ls"}}}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bridge_pre.returncode, 0, bridge_pre.stderr)
            pre_out = json.loads(bridge_pre.stdout)
            self.assertEqual(pre_out.get("decision"), "allow")

    def test_scaffold_existing_project_preserves_files_unless_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom_readme = "# Existing Repo\n\nCustom documentation.\n"
            (root / "README.md").write_text(custom_readme, encoding="utf-8")

            custom_pkg = {
                "name": "legacy-app",
                "version": "0.0.1",
                "scripts": {"test": "node --test", "lint": "eslint ."},
                "dependencies": {"zod": "^3.22.0"},
            }
            (root / "package.json").write_text(json.dumps(custom_pkg, indent=2) + "\n", encoding="utf-8")

            custom_oc = {"theme": "nord", "autoupdate": False}
            (root / "opencode.json").write_text(json.dumps(custom_oc, indent=2) + "\n", encoding="utf-8")

            skill_dir = root / "skills" / "demo-plugin"
            skill_dir.mkdir(parents=True)
            custom_skill = (
                "---\n"
                "name: demo-plugin\n"
                "description: Use when running existing custom skill logic.\n"
                "---\n\n"
                "# Custom Existing Skill\n"
            )
            (skill_dir / "SKILL.md").write_text(custom_skill, encoding="utf-8")

            (root / "rules").mkdir(parents=True)
            custom_rules = "# Custom Rules\nNever overwrite without force.\n"
            (root / "rules" / "AGENTS.md").write_text(custom_rules, encoding="utf-8")

            res = scaffold.scaffold_project(
                target_dir=root,
                name="demo-plugin",
                description="Updated plugin",
                targets=list(_common.PRIORITY_TARGETS),
                capabilities=list(_common.ALL_CAPABILITIES),
                force=False,
            )
            self.assertTrue(res["ok"], res)
            self.assertIn("README.md", res["preserved"])
            self.assertIn("skills/demo-plugin/SKILL.md", res["preserved"])
            self.assertIn("rules/AGENTS.md", res["preserved"])

            self.assertEqual((root / "README.md").read_text(encoding="utf-8"), custom_readme)
            self.assertEqual((skill_dir / "SKILL.md").read_text(encoding="utf-8"), custom_skill)
            self.assertEqual((root / "rules" / "AGENTS.md").read_text(encoding="utf-8"), custom_rules)

            merged_pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(merged_pkg["name"], "demo-plugin")
            self.assertEqual(merged_pkg["version"], "0.1.0")
            self.assertEqual(merged_pkg["type"], "module")
            self.assertEqual(merged_pkg["scripts"], custom_pkg["scripts"])
            self.assertEqual(merged_pkg["dependencies"], custom_pkg["dependencies"])

            merged_oc = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(merged_oc["theme"], "nord")
            self.assertEqual(merged_oc["autoupdate"], False)
            self.assertIn("mcp", merged_oc)

            # With force=True, starter files overwrite pre-existing ones.
            forced = scaffold.scaffold_project(
                target_dir=root,
                name="demo-plugin",
                description="Forced plugin",
                targets=list(_common.PRIORITY_TARGETS),
                capabilities=list(_common.ALL_CAPABILITIES),
                force=True,
            )
            self.assertTrue(forced["ok"], forced)
            self.assertIn("README.md", forced["created"])
            self.assertIn("skills/demo-plugin/SKILL.md", forced["created"])
            self.assertIn("rules/AGENTS.md", forced["created"])
            self.assertNotEqual((root / "README.md").read_text(encoding="utf-8"), custom_readme)
            self.assertNotEqual((skill_dir / "SKILL.md").read_text(encoding="utf-8"), custom_skill)
            self.assertNotEqual((root / "rules" / "AGENTS.md").read_text(encoding="utf-8"), custom_rules)

            # Custom package.json keys are still preserved via non-destructive sync merge.
            forced_pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(forced_pkg["scripts"], custom_pkg["scripts"])

    def test_scaffold_with_openai_yaml_and_selective_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "codex-only"
            result = scaffold.scaffold_project(
                target_dir=root,
                name="codex-only",
                description="Codex and Claude skill-only plugin",
                targets=["codex", "claude-code"],
                capabilities=["skills"],
                with_openai_yaml=True,
            )

            self.assertTrue(result["ok"], result)
            openai_yaml = root / "skills" / "codex-only" / "agents" / "openai.yaml"
            self.assertTrue(openai_yaml.is_file())
            yaml_text = openai_yaml.read_text(encoding="utf-8")
            self.assertIn("interface:", yaml_text)
            self.assertIn("display_name:", yaml_text)

            self.assertFalse((root / "hooks").exists())
            self.assertFalse((root / "mcp").exists())
            self.assertFalse((root / "commands").exists())
            self.assertFalse((root / "agents").exists())
            self.assertFalse((root / "rules").exists())
            self.assertFalse((root / "package.json").exists())
            self.assertFalse((root / "plugin.json").exists())

            strict_res = validate_plugin.validate_plugin(root, strict=True)
            self.assertTrue(strict_res["ok"], strict_res)

    def test_invalid_inputs_raise_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                scaffold.scaffold_project(root, "Bad_Slug", "desc", ["codex"], ["skills"])
            with self.assertRaises(ValueError):
                scaffold.scaffold_project(root, "good-slug", "desc", ["codex"], ["skills"], version="v1.0")
            with self.assertRaises(ValueError):
                scaffold.scaffold_project(root, "good-slug", "desc", [], ["skills"])
            with self.assertRaises(ValueError):
                scaffold.scaffold_project(root, "good-slug", "desc", ["unknown-target"], ["skills"])
            with self.assertRaises(ValueError):
                scaffold.scaffold_project(root, "good-slug", "desc", ["codex"], ["unknown-cap"])

    def test_cli_entrypoint_flags_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cli-plugin"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "scaffold.py"),
                    "--dir",
                    str(target),
                    "--name",
                    "cli-plugin",
                    "--description",
                    "CLI scaffold test plugin",
                    "--targets",
                    "claude-code,codex",
                    "--capabilities",
                    "skills,mcp",
                    "--with-openai-yaml",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"], payload)
            self.assertTrue((target / "skills/cli-plugin/agents/openai.yaml").is_file())
            self.assertTrue((target / ".mcp.json").is_file())
            self.assertTrue((target / "mcp.json").is_file())
            self.assertFalse((target / "opencode.json").exists())

            bad_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "scaffold.py"),
                    "--dir",
                    str(target),
                    "--name",
                    "Invalid_Name",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(bad_proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
