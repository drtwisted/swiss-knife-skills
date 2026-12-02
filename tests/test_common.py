import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import _common


class TestCommon(unittest.TestCase):
    def test_constants_exist(self):
        self.assertEqual(
            _common.PRIORITY_TARGETS,
            ("claude-code", "opencode", "codex", "antigravity"),
        )
        self.assertEqual(
            _common.ALL_CAPABILITIES,
            ("skills", "commands", "agents", "hooks", "mcp", "rules"),
        )

    def test_slug_and_semver_validation(self):
        self.assertTrue(_common.is_valid_slug("my-plugin-1"))
        self.assertTrue(_common.is_valid_slug("a"))
        self.assertFalse(_common.is_valid_slug(""))
        self.assertFalse(_common.is_valid_slug("My_Plugin"))
        self.assertFalse(_common.is_valid_slug("-leading-dash"))
        self.assertFalse(_common.is_valid_slug("trailing-dash-"))
        self.assertFalse(_common.is_valid_slug("double--dash"))
        self.assertFalse(_common.is_valid_slug("../escape"))
        self.assertTrue(_common.is_valid_semver("1.2.3"))
        self.assertTrue(_common.is_valid_semver("0.1.0-alpha.1"))
        self.assertTrue(_common.is_valid_semver("1.0.0+build.42"))
        self.assertFalse(_common.is_valid_semver("v1.0"))
        self.assertFalse(_common.is_valid_semver("1.2"))
        self.assertFalse(_common.is_valid_semver("01.2.3"))

    def test_safe_resolve_inside_blocks_traversal_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plugin"
            outside = Path(tmp) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            root.mkdir()
            (root / "ok.txt").write_text("ok", encoding="utf-8")
            (root / "nested").mkdir()
            (root / "link.txt").symlink_to(outside)
            (root / "dangling.txt").symlink_to(Path(tmp) / "missing.txt")

            self.assertEqual(_common.safe_resolve_inside(root, "ok.txt"), (root / "ok.txt").resolve())
            self.assertEqual(
                _common.safe_resolve_inside(root, "nested/future.json"),
                (root / "nested/future.json").resolve(),
            )
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "../outside.txt")
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "link.txt")
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "dangling.txt")
            with self.assertRaises(ValueError):
                _common.safe_resolve_inside(root, "/etc/passwd")

    def test_parse_frontmatter_handles_multiline_quoted_colons_and_crlf(self):
        doc = "---\r\nname: my-skill\r\ndescription: >-\r\n  Use when: testing\r\n  multiline YAML.\r\n---\r\n# Body\r\n"
        meta, body = _common.parse_frontmatter(doc)
        self.assertEqual(meta["name"], "my-skill")
        self.assertEqual(meta["description"], "Use when: testing multiline YAML.")
        self.assertTrue(body.startswith("# Body"))

        with self.assertRaises(ValueError):
            _common.parse_frontmatter("---\nname: broken\n# no closing fence")
        with self.assertRaises(ValueError):
            _common.parse_frontmatter("# No frontmatter here\n")

    def test_parse_frontmatter_handles_lists_literal_blocks_and_nested_dicts(self):
        doc = (
            "---\n"
            'title: "Quoted: colon value"\n'
            "summary: |\n"
            "  Line one\n"
            "\n"
            "  Line two\n"
            "tags: [alpha, beta, \"gamma, delta\"]\n"
            "tools:\n"
            "  - Read\n"
            "  - Write\n"
            "enabled: true\n"
            "servers:\n"
            "  - name: local\n"
            "    port: 8080\n"
            "---\n"
            "Body text\n"
        )
        meta, body = _common.parse_frontmatter(doc)
        self.assertEqual(meta["title"], "Quoted: colon value")
        self.assertEqual(meta["summary"], "Line one\n\nLine two\n")
        self.assertEqual(meta["tags"], ["alpha", "beta", "gamma, delta"])
        self.assertEqual(meta["tools"], ["Read", "Write"])
        self.assertIs(meta["enabled"], True)
        self.assertEqual(meta["servers"], [{"name": "local", "port": 8080}])
        self.assertEqual(body, "Body text\n")

        zero_indent_list = "---\ntools:\n- Bash\n- Read\nmode: fast\n---\n"
        meta2, body2 = _common.parse_frontmatter(zero_indent_list)
        self.assertEqual(meta2, {"tools": ["Bash", "Read"], "mode": "fast"})
        self.assertEqual(body2, "")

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

    def test_scan_sensitive_text_all_patterns_and_env_placeholders(self):
        sample = "\n".join([
            "mac=/Users/bob/proj",
            r"win=C:\Users\carol\repo",
            "gh=ghp_1234567890abcdefghij1234567890",
            "pat=github_pat_1234567890abcdef_1234567890abcdef",
            "slack=xoxb-1234567890-123456789012-abcdefghijklmnop",
            "google=AIzaSyDummyKey12345678901234567890123",
            "aws=AKIAIOSFODNN7EXAMPLE",
            'auth_raw="Bearer my-raw-secret-token-98765"',
            'auth_env="Bearer ${API_TOKEN}"',
        ])
        findings = _common.scan_sensitive_text(sample, "config.json")
        lines_found = {f["line"] for f in findings}
        self.assertEqual(lines_found, {1, 2, 3, 4, 5, 6, 7, 8})
        self.assertNotIn(9, lines_found)

        cleaned, env_map = _common.sanitize_text(sample)
        self.assertIn("Bearer ${API_TOKEN}", cleaned)
        self.assertNotIn("my-raw-secret-token-98765", cleaned)
        self.assertNotIn("/Users/bob", cleaned)
        self.assertNotIn(r"C:\Users\carol", cleaned)
        self.assertGreaterEqual(len(env_map), 6)

    def test_scan_sensitive_text_ignores_bearer_prose_and_template_placeholders(self):
        sample = "\n".join([
            "# Prefer specific token patterns over Bearer wrapper.",
            'headers["Authorization"] = f"Bearer ${{{bearer.strip()}}}"',
            'oc_header = "Bearer {env:API_TOKEN}"',
            'mustache = "Bearer {{{API_TOKEN}}}"',
            'real_token = "Bearer my-raw-secret-token-98765."',
        ])
        findings = _common.scan_sensitive_text(sample, "sync_plugin.py")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["line"], 5)
        self.assertEqual(findings[0]["match"], "Bearer my-raw-secret-token-98765")

        cleaned, env_map = _common.sanitize_text(sample)
        self.assertIn("Bearer wrapper.", cleaned)
        self.assertIn("Bearer ${{{bearer.strip()}}}", cleaned)
        self.assertIn('real_token = "Bearer ${HARVEST_SECRET_1}."', cleaned)
        self.assertEqual(len(env_map), 1)

    def test_load_and_write_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "config.json"
            payload = {"name": "demo", "version": "0.1.0", "items": [1, 2]}
            _common.write_json(path, payload)
            self.assertTrue(path.exists())
            self.assertEqual(_common.load_json(path), payload)
            raw = path.read_text(encoding="utf-8")
            self.assertTrue(raw.endswith("\n"))
            self.assertEqual(json.loads(raw), payload)

            bad_path = Path(tmp) / "list.json"
            bad_path.write_text("[1, 2, 3]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                _common.load_json(bad_path)
