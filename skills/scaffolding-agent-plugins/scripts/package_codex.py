"""Deterministic, rootless archive packager for Codex plugin distribution."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402

CODEX_EXCLUDED_TOP_LEVEL: frozenset[str] = frozenset(
    {
        ".claude-plugin",
        ".antigravity-plugin",
        ".opencode",
        ".git",
        ".superpowers",
        ".worktrees",
        "dist",
        "tests",
        "docs",
        "index.js",
        "package.json",
        "opencode.json",
        "plugin.json",
        "hooks.json",
        ".mcp.json",
        "mcp_config.json",
        "agent-plugin.json",
        "__pycache__",
        ".DS_Store",
    }
)

_EXCLUDED_ANY_DEPTH: frozenset[str] = frozenset({"__pycache__", ".DS_Store", ".git"})
_CODEX_EXCLUDED_REL_PATHS: frozenset[str] = frozenset({"hooks/hooks.json"})
_EXCLUDED_SUFFIXES: frozenset[str] = frozenset({".pyc", ".pyo"})
_SUPPORTED_FORMATS: frozenset[str] = frozenset({"zip", "tar.gz"})
_FIXED_ZIP_DATE_TIME: tuple[int, int, int, int, int, int] = (1980, 1, 1, 0, 0, 0)
_FIXED_TAR_MTIME: int = 315532800


def _normalized_mode(path: Path) -> int:
    return 0o755 if (path.stat().st_mode & 0o111) else 0o644


def _validate_codex_manifest(root_resolved: Path) -> dict[str, object]:
    manifest_rel = ".codex-plugin/plugin.json"
    manifest_path = _common.safe_resolve_inside(root_resolved, manifest_rel)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing Codex manifest: {manifest_rel}")

    manifest = _common.load_json(manifest_path)
    for key in ("skills", "mcpServers"):
        val = manifest.get(key)
        if isinstance(val, str) and val.strip():
            _common.safe_resolve_inside(root_resolved, val)
    return manifest


def collect_codex_files(plugin_root: Path) -> list[tuple[Path, str]]:
    """Collect deterministic (source_path, archive_rel_path) entries for Codex."""
    root_resolved = Path(plugin_root).resolve()
    if not root_resolved.is_dir():
        raise FileNotFoundError(f"Plugin root directory does not exist: {plugin_root}")

    entries: list[tuple[Path, str]] = []
    root_stat = root_resolved.stat()
    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}

    def _walk(current_dir: Path, rel_parts: tuple[str, ...]) -> None:
        for entry in sorted(current_dir.iterdir(), key=lambda p: p.name):
            name = entry.name
            if not rel_parts and name in CODEX_EXCLUDED_TOP_LEVEL:
                continue
            if name in _EXCLUDED_ANY_DEPTH or entry.suffix in _EXCLUDED_SUFFIXES:
                continue

            child_parts = (*rel_parts, name)
            rel_posix = "/".join(child_parts)
            if rel_posix in _CODEX_EXCLUDED_REL_PATHS:
                continue
            resolved = _common.safe_resolve_inside(root_resolved, rel_posix)

            if entry.is_symlink() and not resolved.exists():
                raise FileNotFoundError(f"Broken symlink in Codex package tree: {rel_posix}")

            if resolved.is_dir():
                st = resolved.stat()
                dir_id = (st.st_dev, st.st_ino)
                if dir_id in visited_dirs:
                    raise ValueError(f"Symlink cycle detected in Codex package tree: {rel_posix}")
                visited_dirs.add(dir_id)
                try:
                    _walk(resolved, child_parts)
                finally:
                    visited_dirs.remove(dir_id)
            elif resolved.is_file():
                entries.append((resolved, rel_posix))

    _walk(root_resolved, ())
    entries.sort(key=lambda item: item[1])
    return entries


def _write_zip(output_path: Path, entries: list[tuple[Path, str]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src_path, rel_path in entries:
            data = src_path.read_bytes()
            info = zipfile.ZipInfo(filename=rel_path, date_time=_FIXED_ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | _normalized_mode(src_path)) << 16
            zf.writestr(info, data)


def _write_tar_gz(output_path: Path, entries: list[tuple[Path, str]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz_fh:
            with tarfile.open(fileobj=gz_fh, mode="w", format=tarfile.PAX_FORMAT) as tf:
                for src_path, rel_path in entries:
                    data = src_path.read_bytes()
                    info = tarfile.TarInfo(name=rel_path)
                    info.size = len(data)
                    info.mtime = _FIXED_TAR_MTIME
                    info.mode = _normalized_mode(src_path)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.type = tarfile.REGTYPE
                    tf.addfile(info, io.BytesIO(data))


def package_codex(
    plugin_root: Path,
    output: Path | None = None,
    fmt: str = "zip",
    check_only: bool = False,
) -> dict[str, object]:
    """Validate and package a rootless Codex plugin archive (.zip or .tar.gz)."""
    if fmt not in _SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported archive format {fmt!r}; expected 'zip' or 'tar.gz'")

    root_resolved = Path(plugin_root).resolve()
    manifest = _validate_codex_manifest(root_resolved)
    collected = collect_codex_files(root_resolved)

    output_path: Path | None = None
    if not check_only:
        if output is None:
            raw_name = str(manifest.get("name") or root_resolved.name).strip() or "codex-plugin"
            dist_dir = root_resolved / "dist"
            dist_dir.mkdir(parents=True, exist_ok=True)
            output_path = _common.safe_resolve_inside(dist_dir, f"{raw_name}-codex.{fmt}")
        else:
            output_path = Path(output).resolve()

        collected = [
            (src_path, rel_path)
            for src_path, rel_path in collected
            if src_path.resolve() != output_path
        ]

        if fmt == "zip":
            _write_zip(output_path, collected)
        else:
            _write_tar_gz(output_path, collected)

    return {
        "ok": True,
        "format": fmt,
        "output": None if output_path is None else str(output_path),
        "files": [rel_path for _, rel_path in collected],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a clean, deterministic, rootless Codex plugin archive (.zip or .tar.gz)."
    )
    parser.add_argument("--root", default=".", help="Path to plugin root directory (default: .)")
    parser.add_argument("--output", default=None, help="Output archive path (default: <root>/dist/<name>-codex.<fmt>)")
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=("zip", "tar.gz"),
        default="zip",
        help="Archive format (default: zip)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run validation and file listing without writing an archive.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)

    try:
        output_arg = None if args.output is None else Path(args.output)
        result = package_codex(Path(args.root), output=output_arg, fmt=args.fmt, check_only=args.check)
    except (ValueError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            sys.stderr.write(f"package_codex error: {exc}\n")
        return 1

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.check:
        files = result["files"]
        print(f"Codex package check OK ({len(files)} files):")  # type: ignore[arg-type]
        for rel in files:  # type: ignore[attr-defined]
            print(f"  {rel}")
    else:
        files = result["files"]
        print(f"Packaged Codex {result['format']} archive: {result['output']} ({len(files)} files)")  # type: ignore[arg-type]

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
