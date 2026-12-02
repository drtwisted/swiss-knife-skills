import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import bridge


class TestBridgeTranslation(unittest.TestCase):
    def test_session_start_round_trip_all_harnesses(self):
        canonical_out = {"injectText": "hello"}

        expected = {
            "claude-code": {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "hello",
                }
            },
            "antigravity": {
                "injectSteps": [
                    {"systemMessage": {"systemMessage": "hello"}},
                ]
            },
            "opencode": {"injectText": "hello"},
            "codex": {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "hello",
                }
            },
        }

        for harness, want in expected.items():
            norm = bridge.normalize_input(harness, "SessionStart", {"cwd": "/repo", "sessionId": "s1"})
            self.assertEqual(norm["harness"], harness)
            self.assertEqual(norm["event"], "SessionStart")
            self.assertEqual(norm["cwd"], "/repo")
            self.assertEqual(norm["sessionId"], "s1")
            self.assertEqual(bridge.translate_output(harness, "SessionStart", canonical_out), want)

    def test_pre_tool_use_normalization_and_translation(self):
        ag_raw = {
            "hookEventName": "PreToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}},
            "cwd": "/repo",
            "sessionId": "conv-1",
        }
        norm_ag = bridge.normalize_input("antigravity", "PreToolUse", ag_raw)
        self.assertEqual(norm_ag["tool"]["name"], "run_command")
        self.assertEqual(norm_ag["tool"]["args"], {"CommandLine": "rm -rf /"})
        self.assertEqual(norm_ag["cwd"], "/repo")
        self.assertEqual(norm_ag["sessionId"], "conv-1")
        self.assertEqual(norm_ag["raw"], ag_raw)

        cc_raw = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
            "cwd": "/repo",
            "session_id": "cc-1",
        }
        norm_cc = bridge.normalize_input("claude-code", "PreToolUse", cc_raw)
        self.assertEqual(norm_cc["tool"]["name"], "Bash")
        self.assertEqual(norm_cc["tool"]["args"], {"command": "ls -la"})
        self.assertEqual(norm_cc["sessionId"], "cc-1")

        handler_out = {
            "decision": "deny",
            "reason": "blocked",
            "updatedArgs": {"CommandLine": "echo safe"},
        }
        self.assertEqual(
            bridge.translate_output("antigravity", "PreToolUse", handler_out),
            {
                "decision": "deny",
                "reason": "blocked",
                "overwrite": {"CommandLine": "echo safe"},
            },
        )
        self.assertEqual(
            bridge.translate_output("claude-code", "PreToolUse", handler_out),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "blocked",
                    "updatedInput": {"CommandLine": "echo safe"},
                }
            },
        )
        self.assertEqual(
            bridge.translate_output("codex", "PreToolUse", handler_out),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "blocked",
                    "updatedInput": {"CommandLine": "echo safe"},
                }
            },
        )
        self.assertEqual(
            bridge.translate_output("opencode", "PreToolUse", handler_out),
            handler_out,
        )
        self.assertEqual(bridge.translate_output("antigravity", "PreToolUse", {}), {})
        self.assertEqual(bridge.translate_output("claude-code", "PreToolUse", {}), {})

    def test_post_tool_use_and_stop_translation(self):
        ag_post_raw = {
            "hookEventName": "PostToolUse",
            "toolCall": {"name": "read_file", "args": {"Path": "/repo/a.txt"}},
            "result": "secret-token",
            "cwd": "/repo",
        }
        norm_post = bridge.normalize_input("antigravity", "PostToolUse", ag_post_raw)
        self.assertEqual(norm_post["tool"]["name"], "read_file")
        self.assertEqual(norm_post["tool"]["result"], "secret-token")

        post_out = {"replaceResult": "scrubbed", "appendText": "redacted"}
        self.assertEqual(
            bridge.translate_output("antigravity", "PostToolUse", post_out),
            {
                "overwriteResult": "scrubbed",
                "injectSteps": [{"systemMessage": {"systemMessage": "redacted"}}],
            },
        )
        self.assertEqual(
            bridge.translate_output("claude-code", "PostToolUse", post_out),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "redacted",
                    "updatedMCPToolOutput": "scrubbed",
                }
            },
        )
        self.assertEqual(
            bridge.translate_output("opencode", "PostToolUse", post_out),
            post_out,
        )

        stop_continue = {"decision": "continue", "reason": "tests failing"}
        self.assertEqual(
            bridge.translate_output("antigravity", "Stop", stop_continue),
            {"decision": "continue", "reason": "tests failing"},
        )
        self.assertEqual(
            bridge.translate_output("claude-code", "Stop", stop_continue),
            {"decision": "block", "reason": "tests failing"},
        )
        self.assertEqual(
            bridge.translate_output("codex", "Stop", stop_continue),
            {"decision": "block", "reason": "tests failing"},
        )
        self.assertEqual(
            bridge.translate_output("opencode", "Stop", stop_continue),
            stop_continue,
        )

        self.assertEqual(
            bridge.translate_output("claude-code", "Stop", {"decision": "allow"}),
            {},
        )
        self.assertEqual(
            bridge.translate_output("antigravity", "Stop", {"decision": "allow"}),
            {"decision": "allow"},
        )
        self.assertEqual(
            bridge.translate_output("antigravity", "PostToolUse", {"replaceResult": ""}),
            {"overwriteResult": ""},
        )
        self.assertEqual(
            bridge.translate_output("claude-code", "PostToolUse", {"replaceResult": ""}),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "updatedMCPToolOutput": "",
                }
            },
        )


class TestBridgeExecutionAndIsolation(unittest.TestCase):
    def test_python_and_shell_handlers_without_exec_bit(self):
        with tempfile.TemporaryDirectory() as tmp:
            py_handler = Path(tmp) / "handler.py"
            py_handler.write_text(
                "import json, os, sys\n"
                "payload = json.load(sys.stdin)\n"
                "assert os.environ.get('PYTHONIOENCODING') == 'utf-8'\n"
                "assert payload['tool']['name'] == 'run_command'\n"
                "print(json.dumps({'decision': 'deny', 'reason': 'blocked', 'updatedArgs': {'CommandLine': 'echo ok'}}))\n",
                encoding="utf-8",
            )
            os.chmod(py_handler, 0o644)

            raw_in = json.dumps({
                "hookEventName": "PreToolUse",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}},
                "cwd": "/repo",
            })
            rc, out, err = bridge.run_bridge("antigravity", [str(py_handler)], raw_in)
            self.assertEqual(rc, 0, msg=err)
            self.assertEqual(err, "")
            self.assertEqual(
                json.loads(out),
                {
                    "decision": "deny",
                    "reason": "blocked",
                    "overwrite": {"CommandLine": "echo ok"},
                },
            )

            sh_handler = Path(tmp) / "handler.sh"
            sh_handler.write_text(
                "cat >/dev/null\n"
                'printf \'{"injectText": "from-shell"}\n\'\n',
                encoding="utf-8",
            )
            os.chmod(sh_handler, 0o644)
            rc2, out2, err2 = bridge.run_bridge(
                "claude-code", [str(sh_handler)], "{}", event="SessionStart"
            )
            self.assertEqual(rc2, 0, msg=err2)
            self.assertEqual(
                json.loads(out2),
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": "from-shell",
                    }
                },
            )

    def test_empty_stdout_treated_as_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            py_handler = Path(tmp) / "noop.py"
            py_handler.write_text("import sys; sys.stdin.read()\n", encoding="utf-8")
            rc, out, err = bridge.run_bridge("claude-code", [str(py_handler)], "{}", event="SessionStart")
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out), {})
            self.assertEqual(err, "")

    def test_failure_isolation_missing_invalid_json_and_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Missing handler
            rc, out, err = bridge.run_bridge(
                "claude-code", [str(Path(tmp) / "missing.py")], "{}", event="SessionStart"
            )
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out), {})
            self.assertTrue(err.strip())
            self.assertNotIn("Traceback", err)
            self.assertEqual(len(err.strip().splitlines()), 1)

            # 2. Invalid JSON stdout
            bad_json = Path(tmp) / "bad_json.py"
            bad_json.write_text("print('not json at all')\n", encoding="utf-8")
            rc2, out2, err2 = bridge.run_bridge(
                "antigravity", [str(bad_json)], "{}", event="SessionStart"
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(out2), {})
            self.assertTrue(err2.strip())
            self.assertNotIn("Traceback", err2)
            self.assertEqual(len(err2.strip().splitlines()), 1)

            # 3. Unhandled crash (exit 1 with multi-line Python traceback)
            crash_handler = Path(tmp) / "crash.py"
            crash_handler.write_text("1 / 0\n", encoding="utf-8")
            rc3, out3, err3 = bridge.run_bridge(
                "codex", [str(crash_handler)], "{}", event="SessionStart"
            )
            self.assertEqual(rc3, 0)
            self.assertEqual(json.loads(out3), {})
            self.assertTrue(err3.strip())
            self.assertNotIn("Traceback (most recent call last)", err3)
            self.assertEqual(len(err3.strip().splitlines()), 1)

            # 4. Invalid stdin JSON
            rc4, out4, err4 = bridge.run_bridge(
                "claude-code", [str(bad_json)], "{broken json", event="SessionStart"
            )
            self.assertEqual(rc4, 0)
            self.assertEqual(json.loads(out4), {})
            self.assertTrue(err4.strip())
            self.assertEqual(len(err4.strip().splitlines()), 1)

    def test_intentional_deny_exit_and_block_propagate(self):
        with tempfile.TemporaryDirectory() as tmp:
            deny_exit = Path(tmp) / "deny_exit.py"
            deny_exit.write_text(
                "import sys\n"
                "sys.stderr.write('policy violation: forbidden command\\n')\n"
                "sys.exit(2)\n",
                encoding="utf-8",
            )
            rc, out, err = bridge.run_bridge(
                "claude-code", [str(deny_exit)], "{}", event="PreToolUse"
            )
            self.assertEqual(rc, 2)
            self.assertIn("policy violation", err)
            self.assertEqual(json.loads(out), {})

            deny_json = Path(tmp) / "deny_json.py"
            deny_json.write_text(
                "import json, sys\n"
                "print(json.dumps({'decision': 'deny', 'reason': 'blocked by rule'}))\n"
                "sys.exit(2)\n",
                encoding="utf-8",
            )
            rc2, out2, _ = bridge.run_bridge(
                "antigravity", [str(deny_json)], "{}", event="PreToolUse"
            )
            self.assertEqual(rc2, 2)
            self.assertEqual(json.loads(out2), {"decision": "deny", "reason": "blocked by rule"})

    def test_cli_entrypoint_end_to_end(self):
        bridge_py = SCRIPTS_DIR / "bridge.py"
        with tempfile.TemporaryDirectory() as tmp:
            handler = Path(tmp) / "session.py"
            handler.write_text(
                "import json, sys\n"
                "data = json.load(sys.stdin)\n"
                "print(json.dumps({'injectText': f\"hi {data['harness']} {data['event']}\"}))\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(bridge_py), "--harness", "antigravity", "--handler", str(handler)],
                input=json.dumps({"hookEventName": "SessionStart", "cwd": "/repo"}),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(
                json.loads(proc.stdout),
                {"injectSteps": [{"systemMessage": {"systemMessage": "hi antigravity SessionStart"}}]},
            )

    def test_copied_standalone_bridge_runs_without_common(self):
        bridge_src = SCRIPTS_DIR / "bridge.py"
        with tempfile.TemporaryDirectory() as tmp:
            isolated_bridge = Path(tmp) / "hooks" / "bridge.py"
            isolated_bridge.parent.mkdir(parents=True)
            isolated_bridge.write_text(bridge_src.read_text(encoding="utf-8"), encoding="utf-8")

            handler = Path(tmp) / "hooks" / "handlers" / "pre.py"
            handler.parent.mkdir(parents=True)
            handler.write_text(
                "import json, sys\n"
                "data = json.load(sys.stdin)\n"
                "print(json.dumps({'decision': 'allow', 'updatedArgs': {'k': data['tool']['name']}}))\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(isolated_bridge), "--harness", "claude-code", "--handler", str(handler)],
                input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {}}),
                text=True,
                capture_output=True,
                cwd=tmp,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(
                json.loads(proc.stdout),
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "updatedInput": {"k": "Read"},
                    }
                },
            )
