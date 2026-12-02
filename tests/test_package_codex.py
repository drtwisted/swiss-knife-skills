import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills/scaffolding-agent-plugins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import package_codex  # noqa: E402
import sync_plugin  # noqa: E402
import validate_plugin  # noqa: E402


def _create_full_plugin(root: Path) -> None:
    manifest = {
        "name": "demo-plugin",
        "displayName": "Demo Plugin",
        "version": "1.2.3",
        "description": "A multi-harness demo plugin",
        "author": {"name": "Demo Author", "email": "demo@example.com"},
        "license": "MIT",
        "targets": ["claude-code", "opencode", "codex", "antigravity"],
        "capabilities": ["skills", "commands", "agents", "hooks", "mcp", "rules"],
        "mcpServers": {"$ref": "mcp/servers.json"},
        "hooks": [
            {
                "id": "session-start",
                "event": "SessionStart",
                "handler": "hooks/handlers/session_start.py",
                "timeout": 10,
                "enabled": True,
            }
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
    tool_py = skill_dir / "scripts" / "tool.py"
    tool_py.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
    os.chmod(tool_py, 0o755)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: demo-skill\n"
        "description: Use when testing Codex packaging.\n"
        "---\n"
        "# Demo Skill\n\n"
        "See [guide](references/guide.md) and run `python3 scripts/tool.py`.\n",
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

    sync_plugin.sync_plugin(root)

    # User/Codex assets and excluded artifacts that must be filtered properly
    (root / "README.md").write_text("# Demo Plugin\n", encoding="utf-8")
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "icon.txt").write_text("icon\n", encoding="utf-8")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "design.md").write_text("# Design\n", encoding="utf-8")
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "test_dummy.py").write_text("assert True\n", encoding="utf-8")
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".superpowers").mkdir(parents=True, exist_ok=True)
    (root / ".superpowers" / "state.json").write_text("{}\n", encoding="utf-8")
    (root / ".worktrees" / "wt1").mkdir(parents=True, exist_ok=True)
    (root / ".worktrees" / "wt1" / "tmp.txt").write_text("wt\n", encoding="utf-8")
    (root / "__pycache__").mkdir(parents=True, exist_ok=True)
    (root / "__pycache__" / "root.cpython-312.pyc").write_bytes(b"\x00\x01")
    (skill_dir / "scripts" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (skill_dir / "scripts" / "__pycache__" / "tool.cpython-312.pyc").write_bytes(b"\x00\x02")
    (root / ".DS_Store").write_bytes(b"ds")
    (skill_dir / ".DS_Store").write_bytes(b"ds")


class TestPackageCodex(unittest.TestCase):
    def test_check_mode_lists_codex_files_without_writing_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_full_plugin(root)

            before_entries = {p.relative_to(root).as_posix() for p in root.rglob("*")}
            result = package_codex.package_codex(root, check_only=True)
            after_entries = {p.relative_to(root).as_posix() for p in root.rglob("*")}

            self.assertEqual(before_entries, after_entries)
            self.assertTrue(result["ok"])
            self.assertIsNone(result["output"])
            self.assertEqual(result["format"], "zip")

            files = result["files"]
            self.assertEqual(files, sorted(files))
            self.assertIn(".codex-plugin/plugin.json", files)
            self.assertIn("mcp.json", files)
            self.assertIn("skills/demo-skill/SKILL.md", files)
            self.assertIn("skills/demo-skill/scripts/tool.py", files)
            self.assertIn("skills/demo-skill/references/guide.md", files)
            self.assertIn("README.md", files)
            self.assertIn("assets/icon.txt", files)
            self.assertIn("hooks/bridge.py", files)
            self.assertIn("hooks/handlers/session_start.py", files)

            excluded_prefixes = (
                ".claude-plugin/",
                ".antigravity-plugin/",
                ".opencode/",
                ".git/",
                ".superpowers/",
                ".worktrees/",
                "dist/",
                "tests/",
                "docs/",
                "__pycache__/",
            )
            excluded_exact = {
                "index.js",
                "package.json",
                "opencode.json",
                "plugin.json",
                "hooks.json",
                "hooks/hooks.json",
                ".mcp.json",
                "mcp_config.json",
                "agent-plugin.json",
                ".DS_Store",
            }
            for rel in files:
                self.assertFalse(rel.startswith(excluded_prefixes), f"Excluded prefix leaked: {rel}")
                self.assertNotIn(rel, excluded_exact, f"Excluded file leaked: {rel}")
                self.assertNotIn("__pycache__", rel.split("/"))
                self.assertNotIn(".DS_Store", rel.split("/"))
                self.assertFalse(rel.endswith(".pyc"))

            # Verify CLI --check
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "package_codex.py"), "--root", str(root), "--check"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(".codex-plugin/plugin.json", proc.stdout)

    def test_zip_and_targz_are_rootless_and_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "plugin"
            root.mkdir()
            _create_full_plugin(root)

            zip_one = base / "out1.zip"
            zip_two = base / "out2.zip"
            tgz_one = base / "out1.tar.gz"
            tgz_two = base / "out2.tar.gz"

            res_zip = package_codex.package_codex(root, output=zip_one, fmt="zip")
            self.assertTrue(res_zip["ok"])
            self.assertEqual(Path(str(res_zip["output"])).resolve(), zip_one.resolve())
            self.assertTrue(zip_one.is_file())

            res_tgz = package_codex.package_codex(root, output=tgz_one, fmt="tar.gz")
            self.assertTrue(res_tgz["ok"])
            self.assertEqual(Path(str(res_tgz["output"])).resolve(), tgz_one.resolve())
            self.assertTrue(tgz_one.is_file())

            # Mutate file mtimes and wait briefly to ensure timestamps do not leak into archives
            future = time.time() + 120.0
            os.utime(root / "README.md", (future, future))
            os.utime(root / "skills" / "demo-skill" / "SKILL.md", (future, future))

            # CLI build for zip and tar.gz
            p_zip = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "package_codex.py"),
                    "--root",
                    str(root),
                    "--output",
                    str(zip_two),
                    "--format",
                    "zip",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_zip.returncode, 0, p_zip.stderr)

            p_tgz = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "package_codex.py"),
                    "--root",
                    str(root),
                    "--output",
                    str(tgz_two),
                    "--format",
                    "tar.gz",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_tgz.returncode, 0, p_tgz.stderr)

            self.assertEqual(
                hashlib.sha256(zip_one.read_bytes()).hexdigest(),
                hashlib.sha256(zip_two.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                hashlib.sha256(tgz_one.read_bytes()).hexdigest(),
                hashlib.sha256(tgz_two.read_bytes()).hexdigest(),
            )

            with zipfile.ZipFile(zip_one, "r") as zf:
                names = zf.namelist()
                self.assertEqual(names, sorted(names))
                self.assertIn(".codex-plugin/plugin.json", names)
                self.assertIn("mcp.json", names)
                self.assertIn("skills/demo-skill/SKILL.md", names)
                self.assertIn("hooks/bridge.py", names)
                self.assertNotIn("hooks/hooks.json", names)
                for forbidden in package_codex.CODEX_EXCLUDED_TOP_LEVEL:
                    self.assertFalse(
                        any(n == forbidden or n.startswith(f"{forbidden}/") for n in names),
                        f"Forbidden entry {forbidden} in zip: {names}",
                    )
                tool_info = zf.getinfo("skills/demo-skill/scripts/tool.py")
                self.assertEqual(stat.S_IMODE(tool_info.external_attr >> 16), 0o755)
                readme_info = zf.getinfo("README.md")
                self.assertEqual(stat.S_IMODE(readme_info.external_attr >> 16), 0o644)
                self.assertEqual(readme_info.date_time, (1980, 1, 1, 0, 0, 0))

            with tarfile.open(tgz_one, "r:gz") as tf:
                members = tf.getmembers()
                member_names = [m.name for m in members]
                self.assertEqual(member_names, sorted(member_names))
                self.assertIn(".codex-plugin/plugin.json", member_names)
                self.assertIn("mcp.json", member_names)
                self.assertIn("skills/demo-skill/SKILL.md", member_names)
                self.assertIn("hooks/bridge.py", member_names)
                self.assertNotIn("hooks/hooks.json", member_names)
                for m in members:
                    self.assertFalse(m.name.startswith("./"))
                    self.assertFalse(m.name.startswith("/"))
                    self.assertEqual(m.uid, 0)
                    self.assertEqual(m.gid, 0)
                for forbidden in package_codex.CODEX_EXCLUDED_TOP_LEVEL:
                    self.assertFalse(
                        any(n == forbidden or n.startswith(f"{forbidden}/") for n in member_names),
                        f"Forbidden entry {forbidden} in tar.gz: {member_names}",
                    )

    def test_symlink_escape_rejected_with_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside_file = base / "secret.txt"
            outside_file.write_text("secret\n", encoding="utf-8")
            outside_dir = base / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "leak.txt").write_text("leak\n", encoding="utf-8")

            root = base / "plugin"
            root.mkdir()
            _create_full_plugin(root)

            # File symlink escaping root inside skills/
            escape_file = root / "skills" / "demo-skill" / "references" / "escape.md"
            os.symlink(outside_file, escape_file)

            with self.assertRaises(ValueError):
                package_codex.collect_codex_files(root)
            with self.assertRaises(ValueError):
                package_codex.package_codex(root, check_only=True)

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "package_codex.py"), "--root", str(root), "--check"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)

            escape_file.unlink()

            # Directory symlink escaping root inside skills/
            escape_dir_link = root / "skills" / "demo-skill" / "outside"
            os.symlink(outside_dir, escape_dir_link)
            with self.assertRaises(ValueError):
                package_codex.collect_codex_files(root)
            escape_dir_link.unlink()

            # Broken symlink pointing outside root
            broken_escape = root / "skills" / "demo-skill" / "broken.md"
            os.symlink(base / "does-not-exist.md", broken_escape)
            with self.assertRaises(ValueError):
                package_codex.collect_codex_files(root)
            broken_escape.unlink()

            # Valid internal relative symlink inside plugin root should be accepted
            internal_link = root / "skills" / "demo-skill" / "references" / "skill-copy.md"
            os.symlink("../SKILL.md", internal_link)
            collected = dict((rel, src) for src, rel in package_codex.collect_codex_files(root))
            self.assertIn("skills/demo-skill/references/skill-copy.md", collected)

    def test_default_output_path_and_manifest_path_traversal_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_full_plugin(root)

            res = package_codex.package_codex(root)
            expected = (root / "dist" / "demo-plugin-codex.zip").resolve()
            self.assertEqual(Path(str(res["output"])).resolve(), expected)
            self.assertTrue(expected.is_file())

            # Traversal in .codex-plugin/plugin.json skills field must raise ValueError
            manifest_path = root / ".codex-plugin" / "plugin.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["skills"] = "../outside"
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                package_codex.package_codex(root, check_only=True)

    def test_missing_manifest_and_invalid_format_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_full_plugin(root)

            with self.assertRaises(ValueError):
                package_codex.package_codex(root, fmt="tar", check_only=True)

            (root / ".codex-plugin" / "plugin.json").unlink()
            with self.assertRaises(FileNotFoundError):
                package_codex.package_codex(root, check_only=True)

    def test_validate_plugin_integrates_with_package_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside = base / "outside.txt"
            outside.write_text("outside\n", encoding="utf-8")

            root = base / "plugin"
            root.mkdir()
            _create_full_plugin(root)

            ok_res = validate_plugin.validate_plugin(root, targets=["codex"], strict=True)
            self.assertTrue(ok_res["ok"], ok_res)

            # Symlink escape in assets/ (outside validate_plugin's Check 9 scan dirs)
            # must be caught via package_codex integration in _check_codex.
            os.symlink(outside, root / "assets" / "escape.txt")
            bad_res = validate_plugin.validate_plugin(root, targets=["codex"], strict=True)
            self.assertFalse(bad_res["ok"])
            codes = {e["code"] for e in bad_res["errors"]}
            self.assertIn("CODEX_PACKAGE_CHECK_FAILED", codes)

    def test_dist_and_claude_hooks_excluded_across_repeated_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_full_plugin(root)

            # Build default <root>/dist/<name>-codex.zip first
            zip_res = package_codex.package_codex(root)
            default_zip = root / "dist" / "demo-plugin-codex.zip"
            self.assertTrue(zip_res["ok"])
            self.assertTrue(default_zip.is_file())

            # Then run --format tar.gz into default dist/ and --check
            proc_tgz = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "package_codex.py"),
                    "--root",
                    str(root),
                    "--format",
                    "tar.gz",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_tgz.returncode, 0, proc_tgz.stderr)
            default_tgz = root / "dist" / "demo-plugin-codex.tar.gz"
            self.assertTrue(default_tgz.is_file())

            check_res = package_codex.package_codex(root, check_only=True)
            check_files = check_res["files"]
            self.assertFalse(any(rel == "dist" or rel.startswith("dist/") for rel in check_files), check_files)
            self.assertNotIn("hooks/hooks.json", check_files)
            self.assertIn("hooks/bridge.py", check_files)
            self.assertIn("hooks/handlers/session_start.py", check_files)

            with tarfile.open(default_tgz, "r:gz") as tf:
                tgz_names = tf.getnames()
            self.assertFalse(any(name == "dist" or name.startswith("dist/") for name in tgz_names), tgz_names)
            self.assertNotIn("hooks/hooks.json", tgz_names)
            self.assertIn("hooks/bridge.py", tgz_names)
            self.assertIn("hooks/handlers/session_start.py", tgz_names)

            # validate_plugin --targets codex --strict still passes with dist/ present
            val_ok = validate_plugin.validate_plugin(root, targets=["codex"], strict=True)
            self.assertTrue(val_ok["ok"], val_ok)

            # Guardrail: _CODEX_FORBIDDEN_PREFIXES catches both dist/ and hooks/hooks.json
            self.assertIn("dist", validate_plugin._CODEX_FORBIDDEN_PREFIXES)
            self.assertIn("hooks/hooks.json", validate_plugin._CODEX_FORBIDDEN_PREFIXES)


if __name__ == "__main__":
    unittest.main()
