import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import sync_plugin  # noqa: E402


def _create_sample_plugin(
    root: Path,
    *,
    targets: list[str] | None = None,
    capabilities: list[str] | None = None,
    mcp_servers: dict[str, object] | None = None,
) -> None:
    if targets is None:
        targets = ["claude-code", "opencode", "codex", "antigravity"]
    if capabilities is None:
        capabilities = ["skills", "commands", "agents", "hooks", "mcp", "rules"]
    if mcp_servers is None:
        mcp_servers = {"$ref": "mcp/servers.json"}

    manifest = {
        "name": "demo-plugin",
        "displayName": "Demo Plugin",
        "version": "1.2.3",
        "description": "A multi-harness demo plugin",
        "author": {
            "name": "Demo Author",
            "email": "demo@example.com",
            "url": "https://example.com",
        },
        "license": "MIT",
        "homepage": "https://github.com/example/demo-plugin",
        "repository": "https://github.com/example/demo-plugin",
        "targets": targets,
        "capabilities": capabilities,
        "mcpServers": mcp_servers,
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
            {
                "id": "disabled-hook",
                "event": "Stop",
                "handler": "hooks/handlers/stop.py",
                "timeout": 5,
                "enabled": False,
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

    (root / "skills" / "demo-skill").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Use when testing demo plugin.\n---\n# Demo Skill\n",
        encoding="utf-8",
    )

    (root / "commands").mkdir(parents=True, exist_ok=True)
    (root / "commands" / "review.md").write_text(
        "---\ndescription: Review recent changes\nagent: reviewer\nmodel: sonnet\n---\nReview the diff carefully.\n",
        encoding="utf-8",
    )

    (root / "agents").mkdir(parents=True, exist_ok=True)
    (root / "agents" / "reviewer.md").write_text(
        "---\ndescription: Code reviewer subagent\ntools:\n  - Read\n  - Grep\n---\nInspect code for defects.\n",
        encoding="utf-8",
    )

    (root / "rules").mkdir(parents=True, exist_ok=True)
    (root / "rules" / "AGENTS.md").write_text("# Shared Rules\nAlways test changes.\n", encoding="utf-8")

    (root / "hooks" / "handlers").mkdir(parents=True, exist_ok=True)
    (root / "hooks" / "handlers" / "session_start.py").write_text(
        'import json\nprint(json.dumps({"injectText": "session ready"}))\n',
        encoding="utf-8",
    )
    (root / "hooks" / "handlers" / "pre_tool.py").write_text(
        'import json\nprint(json.dumps({"decision": "allow"}))\n',
        encoding="utf-8",
    )


class TestSyncPlugin(unittest.TestCase):
    def test_full_four_target_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)

            result = sync_plugin.sync_plugin(root)
            self.assertEqual(result["warnings"], [])
            self.assertEqual(result["pruned"], [])

            # Shared runtime bridge copied when hooks enabled
            self.assertTrue((root / "hooks" / "bridge.py").is_file())

            # Claude Code artifacts
            self.assertEqual(
                sorted(p.name for p in (root / ".claude-plugin").iterdir()),
                ["plugin.json"],
            )
            claude_manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(claude_manifest["name"], "demo-plugin")
            self.assertEqual(claude_manifest["version"], "1.2.3")

            claude_hooks = json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))
            self.assertIn("SessionStart", claude_hooks["hooks"])
            self.assertIn("PreToolUse", claude_hooks["hooks"])
            self.assertNotIn("Stop", claude_hooks["hooks"])
            ss_cmd = claude_hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/bridge.py", ss_cmd)
            self.assertIn("--harness claude-code", ss_cmd)
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/handlers/session_start.py", ss_cmd)
            self.assertEqual(claude_hooks["hooks"]["PreToolUse"][0]["matcher"], "Bash|run_command|bash")

            claude_mcp = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
            self.assertIn("local-fs", claude_mcp["mcpServers"])
            self.assertEqual(claude_mcp["mcpServers"]["remote-api"]["type"], "http")
            self.assertEqual(
                claude_mcp["mcpServers"]["remote-api"]["headers"]["Authorization"],
                "Bearer ${DEMO_API_TOKEN}",
            )

            # OpenCode artifacts
            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["name"], "demo-plugin")
            self.assertEqual(pkg["version"], "1.2.3")
            self.assertEqual(pkg["type"], "module")
            self.assertEqual(pkg["main"], ".opencode/plugins/demo-plugin.js")

            index_js = (root / "index.js").read_text(encoding="utf-8")
            self.assertIn('export { default } from "./.opencode/plugins/demo-plugin.js";', index_js)

            gen_js = (root / ".opencode" / "plugins" / "_generated.js").read_text(encoding="utf-8")
            self.assertIn("hooks/bridge.py", gen_js)
            self.assertIn("--harness", gen_js)
            self.assertIn("opencode", gen_js)
            self.assertIn("rules", gen_js)
            self.assertIn("experimental.chat.messages.transform", gen_js)
            self.assertIn("tool.execute.before", gen_js)
            self.assertIn("setup(", gen_js)

            user_js = (root / ".opencode" / "plugins" / "demo-plugin.js").read_text(encoding="utf-8")
            self.assertIn("_generated.js", user_js)

            oc_json = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(oc_json["mcp"]["local-fs"]["type"], "local")
            self.assertEqual(
                oc_json["mcp"]["local-fs"]["command"],
                ["npx", "-y", "@modelcontextprotocol/server-filesystem", "."],
            )
            self.assertEqual(oc_json["mcp"]["local-fs"]["environment"], {"LOG_LEVEL": "info"})
            self.assertEqual(oc_json["mcp"]["remote-api"]["type"], "remote")
            self.assertEqual(oc_json["mcp"]["remote-api"]["url"], "https://api.example.com/mcp")
            self.assertEqual(
                oc_json["mcp"]["remote-api"]["headers"]["Authorization"],
                "Bearer ${DEMO_API_TOKEN}",
            )

            oc_cmd = (root / ".opencode" / "commands" / "review.md").read_text(encoding="utf-8")
            self.assertIn("description: Review recent changes", oc_cmd)
            self.assertIn("Review the diff carefully.", oc_cmd)

            oc_agent = (root / ".opencode" / "agents" / "reviewer.md").read_text(encoding="utf-8")
            self.assertIn("mode: subagent", oc_agent)
            self.assertIn("read: true", oc_agent)
            self.assertIn("grep: true", oc_agent)

            # Codex artifacts
            codex_manifest = json.loads((root / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(codex_manifest["name"], "demo-plugin")
            self.assertEqual(codex_manifest["version"], "1.2.3")
            codex_mcp = json.loads((root / "mcp.json").read_text(encoding="utf-8"))
            self.assertIn("local-fs", codex_mcp["mcpServers"])
            self.assertIn("remote-api", codex_mcp["mcpServers"])

            # Antigravity artifacts
            ag_sub = json.loads((root / ".antigravity-plugin" / "plugin.json").read_text(encoding="utf-8"))
            ag_root = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(ag_sub["version"], "1.2.3")
            self.assertEqual(ag_root["version"], "1.2.3")

            ag_hooks = json.loads((root / "hooks.json").read_text(encoding="utf-8"))
            self.assertIn("session-start", ag_hooks)
            self.assertIn("pre-shell-guard", ag_hooks)
            self.assertNotIn("disabled-hook", ag_hooks)
            # Flat list for SessionStart
            self.assertIsInstance(ag_hooks["session-start"]["SessionStart"], list)
            self.assertEqual(ag_hooks["session-start"]["SessionStart"][0]["type"], "command")
            self.assertIn(
                "python3 ./hooks/bridge.py --harness antigravity --handler ./hooks/handlers/session_start.py --event SessionStart",
                ag_hooks["session-start"]["SessionStart"][0]["command"],
            )
            # Grouped {matcher, hooks} for PreToolUse
            pre_group = ag_hooks["pre-shell-guard"]["PreToolUse"][0]
            self.assertEqual(pre_group["matcher"], "Bash|run_command|bash")
            self.assertIn("--harness antigravity", pre_group["hooks"][0]["command"])

            ag_mcp = json.loads((root / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("local-fs", ag_mcp["mcpServers"])
            self.assertIn("remote-api", ag_mcp["mcpServers"])

            if shutil.which("node"):
                for js_rel in ("index.js", ".opencode/plugins/_generated.js", ".opencode/plugins/demo-plugin.js"):
                    proc = subprocess.run(
                        ["node", "--check", str(root / js_rel)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, f"node --check failed for {js_rel}: {proc.stderr}")

    def test_non_destructive_preservation_across_resyncs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)

            # Pre-existing package.json and opencode.json with custom keys
            (root / "package.json").write_text(
                json.dumps(
                    {
                        "name": "old-name",
                        "version": "0.0.1",
                        "scripts": {"test": "node --test"},
                        "dependencies": {"zod": "^3.23.0"},
                        "private": True,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "opencode.json").write_text(
                json.dumps({"model": "anthropic/claude-sonnet-4", "theme": "tokyonight"}, indent=2) + "\n",
                encoding="utf-8",
            )

            # First sync creates .opencode/plugins/demo-plugin.js
            sync_plugin.sync_plugin(root)

            # User customizes .opencode/plugins/demo-plugin.js and shared content
            custom_plugin_js = (
                'import { generatedPlugin } from "./_generated.js";\n'
                "// USER CUSTOM HOOK\n"
                "export default (ctx) => ({ ...generatedPlugin(ctx), customFlag: true });\n"
            )
            (root / ".opencode" / "plugins" / "demo-plugin.js").write_text(custom_plugin_js, encoding="utf-8")
            skill_text = "---\nname: demo-skill\ndescription: Use when testing custom skill.\n---\n# Custom Body\n"
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(skill_text, encoding="utf-8")
            rules_text = "# Custom Rules\nKeep user edits.\n"
            (root / "rules" / "AGENTS.md").write_text(rules_text, encoding="utf-8")
            handler_text = 'import json\nprint(json.dumps({"injectText": "custom"}))\n'
            (root / "hooks" / "handlers" / "session_start.py").write_text(handler_text, encoding="utf-8")

            # Second sync must preserve all user customizations
            second = sync_plugin.sync_plugin(root)
            self.assertIn(".opencode/plugins/demo-plugin.js", second["preserved"])

            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["name"], "demo-plugin")
            self.assertEqual(pkg["version"], "1.2.3")
            self.assertEqual(pkg["scripts"], {"test": "node --test"})
            self.assertEqual(pkg["dependencies"], {"zod": "^3.23.0"})
            self.assertIs(pkg["private"], True)

            oc_json = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(oc_json["model"], "anthropic/claude-sonnet-4")
            self.assertEqual(oc_json["theme"], "tokyonight")
            self.assertIn("local-fs", oc_json["mcp"])

            self.assertEqual((root / ".opencode" / "plugins" / "demo-plugin.js").read_text(encoding="utf-8"), custom_plugin_js)
            self.assertEqual((root / "skills" / "demo-skill" / "SKILL.md").read_text(encoding="utf-8"), skill_text)
            self.assertEqual((root / "rules" / "AGENTS.md").read_text(encoding="utf-8"), rules_text)
            self.assertEqual((root / "hooks" / "handlers" / "session_start.py").read_text(encoding="utf-8"), handler_text)

            # force=True overwrites .opencode/plugins/demo-plugin.js
            forced = sync_plugin.sync_plugin(root, force=True)
            self.assertIn(".opencode/plugins/demo-plugin.js", forced["written"])
            self.assertNotIn(
                "// USER CUSTOM HOOK",
                (root / ".opencode" / "plugins" / "demo-plugin.js").read_text(encoding="utf-8"),
            )

    def test_removed_target_warns_by_default_and_prunes_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            sync_plugin.sync_plugin(root)
            self.assertTrue((root / ".codex-plugin" / "plugin.json").is_file())
            self.assertTrue((root / "mcp.json").is_file())

            # Remove "codex" from targets
            manifest = json.loads((root / "agent-plugin.json").read_text(encoding="utf-8"))
            manifest["targets"] = ["claude-code", "opencode", "antigravity"]
            (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

            res_warn = sync_plugin.sync_plugin(root, prune=False)
            self.assertEqual(res_warn["pruned"], [])
            self.assertTrue(any(".codex-plugin/plugin.json" in w for w in res_warn["warnings"]))
            self.assertTrue(any("mcp.json" in w for w in res_warn["warnings"]))
            self.assertTrue((root / ".codex-plugin" / "plugin.json").is_file())
            self.assertTrue((root / "mcp.json").is_file())

            res_prune = sync_plugin.sync_plugin(root, prune=True)
            self.assertIn(".codex-plugin/plugin.json", res_prune["pruned"])
            self.assertIn("mcp.json", res_prune["pruned"])
            self.assertFalse((root / ".codex-plugin" / "plugin.json").exists())
            self.assertFalse((root / "mcp.json").exists())

    def test_traversal_protection_in_mcp_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root, mcp_servers={"$ref": "../../etc/passwd"})

            with self.assertRaises(ValueError):
                sync_plugin.load_canonical_config(root)
            with self.assertRaises(ValueError):
                sync_plugin.sync_plugin(root)

    def test_cli_entrypoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "sync_plugin.py"), "--root", str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((root / ".claude-plugin" / "plugin.json").is_file())
            self.assertTrue((root / "hooks.json").is_file())
            self.assertTrue((root / "index.js").is_file())
            self.assertTrue((root / ".codex-plugin" / "plugin.json").is_file())

            bad_root = Path(tmp) / "missing"
            bad_root.mkdir()
            bad_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "sync_plugin.py"), "--root", str(bad_root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_proc.returncode, 1)
            self.assertIn("sync_plugin error:", bad_proc.stderr)

    def test_removed_capability_and_deleted_command_prune(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            sync_plugin.sync_plugin(root)
            self.assertTrue((root / ".mcp.json").is_file())
            self.assertTrue((root / ".opencode" / "commands" / "review.md").is_file())

            # Remove "mcp" capability and delete source commands/review.md
            manifest = json.loads((root / "agent-plugin.json").read_text(encoding="utf-8"))
            manifest["capabilities"] = ["skills", "commands", "agents", "hooks", "rules"]
            (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            (root / "commands" / "review.md").unlink()

            warn_res = sync_plugin.sync_plugin(root, prune=False)
            self.assertTrue(any(".mcp.json" in w for w in warn_res["warnings"]))
            self.assertTrue(any("opencode.json" in w for w in warn_res["warnings"]))
            self.assertTrue(any(".opencode/commands/review.md" in w for w in warn_res["warnings"]))
            self.assertTrue((root / ".mcp.json").is_file())

            prune_res = sync_plugin.sync_plugin(root, prune=True)
            self.assertIn(".mcp.json", prune_res["pruned"])
            self.assertIn("mcp.json", prune_res["pruned"])
            self.assertIn("mcp_config.json", prune_res["pruned"])
            self.assertIn("opencode.json#mcp", prune_res["pruned"])
            self.assertIn(".opencode/commands/review.md", prune_res["pruned"])
            self.assertFalse((root / ".mcp.json").exists())
            self.assertFalse((root / ".opencode" / "commands" / "review.md").exists())
            oc_json = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
            self.assertNotIn("mcp", oc_json)

    def test_wrapped_and_inline_mcp_and_opencode_runtime_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            # Wrapped mcpServers in mcp/servers.json
            (root / "mcp" / "servers.json").write_text(
                json.dumps({"mcpServers": {"echo": {"command": "echo", "args": ["hi"]}}}, indent=2) + "\n",
                encoding="utf-8",
            )
            cfg = sync_plugin.load_canonical_config(root)
            self.assertEqual(list(cfg["mcpServers"].keys()), ["echo"])

            # Inline mcpServers
            manifest = json.loads((root / "agent-plugin.json").read_text(encoding="utf-8"))
            manifest["mcpServers"] = {"inline-srv": {"url": "https://inline.example.com/mcp"}}
            (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            sync_plugin.sync_plugin(root)
            claude_mcp = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
            self.assertIn("inline-srv", claude_mcp["mcpServers"])

            if shutil.which("node"):
                # Verify OpenCode generated runtime actually executes bridge.py and rules injection
                (root / "hooks" / "handlers" / "pre_tool.py").write_text(
                    'import json, sys\nprint(json.dumps({"decision": "deny", "reason": "blocked by test"}))\nsys.exit(2)\n',
                    encoding="utf-8",
                )
                script = (
                    f'import plugin from {json.dumps((root / "index.js").as_uri())};\n'
                    "const hooks = plugin({});\n"
                    'const msgOut = { messages: [{ parts: [{ type: "text", text: "hi" }] }] };\n'
                    'await hooks["experimental.chat.messages.transform"]({}, msgOut);\n'
                    'if (!msgOut.messages[0].parts[0].text.includes("session ready")) throw new Error("missing injectText");\n'
                    'if (!msgOut.messages[0].parts[0].text.includes("Shared Rules")) throw new Error("missing rules");\n'
                    "let blocked = false;\n"
                    "try {\n"
                    '  await hooks["tool.execute.before"]({ tool: "bash" }, { args: { cmd: "ls" } });\n'
                    "} catch (e) {\n"
                    '  blocked = String(e.message).includes("blocked by test");\n'
                    "}\n"
                    'if (!blocked) throw new Error("PreToolUse deny did not throw");\n'
                )
                proc = subprocess.run(
                    ["node", "--input-type=module", "-e", script],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_opencode_multi_hook_composition(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)

            marker_path = root / "second_pre_ran.txt"
            (root / "hooks" / "handlers" / "session_start_2.py").write_text(
                'import json\nprint(json.dumps({"injectText": "second session note"}))\n',
                encoding="utf-8",
            )
            (root / "hooks" / "handlers" / "pre_tool.py").write_text(
                'import json, sys\nprint(json.dumps({"decision": "deny", "reason": "blocked by first hook"}))\nsys.exit(2)\n',
                encoding="utf-8",
            )
            (root / "hooks" / "handlers" / "pre_tool_allow.py").write_text(
                f'import json\nfrom pathlib import Path\nPath({json.dumps(str(marker_path))}).write_text("ran", encoding="utf-8")\nprint(json.dumps({{"decision": "allow"}}))\n',
                encoding="utf-8",
            )
            (root / "hooks" / "handlers" / "post_tool_1.py").write_text(
                'import json\nprint(json.dumps({"appendText": "post-hook-1"}))\n',
                encoding="utf-8",
            )
            (root / "hooks" / "handlers" / "post_tool_2.py").write_text(
                'import json\nprint(json.dumps({"appendText": "post-hook-2"}))\n',
                encoding="utf-8",
            )

            manifest = json.loads((root / "agent-plugin.json").read_text(encoding="utf-8"))
            manifest["hooks"] = [
                {
                    "id": "session-start-1",
                    "event": "SessionStart",
                    "handler": "hooks/handlers/session_start.py",
                    "timeout": 10,
                    "enabled": True,
                },
                {
                    "id": "session-start-2",
                    "event": "SessionStart",
                    "handler": "hooks/handlers/session_start_2.py",
                    "timeout": 10,
                    "enabled": True,
                },
                {
                    "id": "pre-deny",
                    "event": "PreToolUse",
                    "matcher": "bash",
                    "handler": "hooks/handlers/pre_tool.py",
                    "timeout": 10,
                    "enabled": True,
                },
                {
                    "id": "pre-allow",
                    "event": "PreToolUse",
                    "matcher": "bash",
                    "handler": "hooks/handlers/pre_tool_allow.py",
                    "timeout": 10,
                    "enabled": True,
                },
                {
                    "id": "post-1",
                    "event": "PostToolUse",
                    "matcher": "bash",
                    "handler": "hooks/handlers/post_tool_1.py",
                    "timeout": 10,
                    "enabled": True,
                },
                {
                    "id": "post-2",
                    "event": "PostToolUse",
                    "matcher": "bash",
                    "handler": "hooks/handlers/post_tool_2.py",
                    "timeout": 10,
                    "enabled": True,
                },
            ]
            (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

            sync_plugin.sync_plugin(root)

            if shutil.which("node"):
                script = (
                    f'import plugin from {json.dumps((root / "index.js").as_uri())};\n'
                    "const hooks = plugin({});\n"
                    'const msgOut = { messages: [{ parts: [{ type: "text", text: "hi" }] }] };\n'
                    'await hooks["experimental.chat.messages.transform"]({}, msgOut);\n'
                    'const injected = msgOut.messages[0].parts[0].text;\n'
                    'if (!injected.includes("session ready") || !injected.includes("second session note")) {\n'
                    '  throw new Error("SessionStart injectText overwritten: " + injected);\n'
                    "}\n"
                    "let blockedMsg = null;\n"
                    "try {\n"
                    '  await hooks["tool.execute.before"]({ tool: "bash" }, { args: { cmd: "ls" } });\n'
                    "} catch (e) {\n"
                    "  blockedMsg = String(e.message);\n"
                    "}\n"
                    'if (!blockedMsg || !blockedMsg.includes("blocked by first hook")) {\n'
                    '  throw new Error("PreToolUse deny was clobbered: " + blockedMsg);\n'
                    "}\n"
                    'const postOut = { output: "base-output" };\n'
                    'await hooks["tool.execute.after"]({ tool: "bash", args: {} }, postOut);\n'
                    'if (postOut.output !== "base-output\\npost-hook-1\\npost-hook-2") {\n'
                    '  throw new Error("PostToolUse appendText overwritten: " + JSON.stringify(postOut.output));\n'
                    "}\n"
                )
                proc = subprocess.run(
                    ["node", "--input-type=module", "-e", script],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertFalse(marker_path.exists(), "Second PreToolUse hook should short-circuit after deny")

    def test_removed_opencode_target_preserves_user_plugin_unless_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            sync_plugin.sync_plugin(root)

            user_plugin_path = root / ".opencode" / "plugins" / "demo-plugin.js"
            custom_js = 'import { generatedPlugin } from "./_generated.js";\nexport default (ctx) => generatedPlugin(ctx);\n// keep me\n'
            user_plugin_path.write_text(custom_js, encoding="utf-8")

            # Remove "opencode" from targets
            manifest = json.loads((root / "agent-plugin.json").read_text(encoding="utf-8"))
            manifest["targets"] = ["claude-code", "codex", "antigravity"]
            (root / "agent-plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

            # prune=True without force=True removes generated files but preserves user-editable plugin
            res_prune = sync_plugin.sync_plugin(root, prune=True, force=False)
            self.assertIn("index.js", res_prune["pruned"])
            self.assertIn(".opencode/plugins/_generated.js", res_prune["pruned"])
            self.assertIn(".opencode/commands/review.md", res_prune["pruned"])
            self.assertIn(".opencode/agents/reviewer.md", res_prune["pruned"])
            self.assertNotIn(".opencode/plugins/demo-plugin.js", res_prune["pruned"])
            self.assertIn(".opencode/plugins/demo-plugin.js", res_prune["preserved"])
            self.assertTrue(any(".opencode/plugins/demo-plugin.js" in w for w in res_prune["warnings"]))

            self.assertFalse((root / "index.js").exists())
            self.assertFalse((root / ".opencode" / "plugins" / "_generated.js").exists())
            self.assertTrue(user_plugin_path.is_file())
            self.assertEqual(user_plugin_path.read_text(encoding="utf-8"), custom_js)

            # prune=True with force=True removes the user-editable plugin too
            res_force = sync_plugin.sync_plugin(root, prune=True, force=True)
            self.assertIn(".opencode/plugins/demo-plugin.js", res_force["pruned"])
            self.assertFalse(user_plugin_path.exists())
            self.assertFalse((root / ".opencode").exists())

    def test_opencode_messages_transform_deduplicates_session_start_and_bootstrap(self):
        if not shutil.which("node"):
            self.skipTest("node runtime unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_plugin(root)
            counter_path = root / "session_start_count.txt"
            (root / "hooks" / "handlers" / "session_start.py").write_text(
                "import json\n"
                "from pathlib import Path\n"
                f"p = Path({json.dumps(str(counter_path))})\n"
                'count = int(p.read_text(encoding="utf-8")) + 1 if p.exists() else 1\n'
                'p.write_text(str(count), encoding="utf-8")\n'
                'print(json.dumps({"injectText": "session ready"}))\n',
                encoding="utf-8",
            )
            sync_plugin.sync_plugin(root)

            script = (
                f'import plugin from {json.dumps((root / "index.js").as_uri())};\n'
                "const hooks = plugin({});\n"
                'const msgOut = { messages: [{ parts: [{ type: "text", text: "hi" }] }] };\n'
                'await hooks["experimental.chat.messages.transform"]({}, msgOut);\n'
                'msgOut.messages.push({ parts: [{ type: "text", text: "turn 2" }] });\n'
                'await hooks["experimental.chat.messages.transform"]({}, msgOut);\n'
                "if (msgOut.messages[0].parts.length !== 2) {\n"
                '  throw new Error("Expected 2 parts after duplicate transform, got " + msgOut.messages[0].parts.length);\n'
                "}\n"
                'const injected = msgOut.messages[0].parts[0].text;\n'
                'if (injected.split("Shared Rules").length - 1 !== 1) {\n'
                '  throw new Error("Rules injected more than once: " + injected);\n'
                "}\n"
                'if (injected.split("session ready").length - 1 !== 1) {\n'
                '  throw new Error("SessionStart injectText injected more than once: " + injected);\n'
                "}\n"
                'const secondOut = { messages: [{ parts: [{ type: "text", text: "other" }] }] };\n'
                'await hooks["experimental.chat.messages.transform"]({}, secondOut);\n'
                "if (secondOut.messages[0].parts.length !== 2) {\n"
                '  throw new Error("Expected cached bootstrap on second messages array");\n'
                "}\n"
            )
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(counter_path.read_text(encoding="utf-8").strip(), "1")


if __name__ == "__main__":
    unittest.main()
