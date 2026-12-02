"""Zero-dependency shared core helpers for scaffolding-agent-plugins."""

from __future__ import annotations

import json
import ntpath
import re
from pathlib import Path

PRIORITY_TARGETS: tuple[str, ...] = ("claude-code", "opencode", "codex", "antigravity")
ALL_CAPABILITIES: tuple[str, ...] = ("skills", "commands", "agents", "hooks", "mcp", "rules")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)

_HOME_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"(?:/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+|"
    r"[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)[A-Za-z0-9._-]+)"
)

_TOKEN_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"github_pat_[A-Za-z0-9_]{16,}"
    r"|ghp_[A-Za-z0-9]{16,}"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r")(?![A-Za-z0-9_-])"
)

_BEARER_RE = re.compile(r"\bBearer[ \t]+([^\s\"'<>`]+?)(?=[.,;:!?)]*(?:[\s\"'<>`]|$))")
_ENV_PLACEHOLDER_RE = re.compile(
    r"^(?:"
    r"\$\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})+\}"
    r"|\$[A-Za-z_][A-Za-z0-9_]*"
    r"|<[A-Za-z0-9_.-]+>"
    r"|\{\{(?:[^{}]|\{[^{}]*\})+\}\}"
    r"|\{env:[A-Za-z_][A-Za-z0-9_]*\}"
    r")$"
)

_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_FLOAT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+$")


def is_valid_slug(name: str) -> bool:
    """Return True if *name* is a lowercase kebab-case slug."""
    return isinstance(name, str) and bool(_SLUG_RE.fullmatch(name))


def is_valid_semver(version: str) -> bool:
    """Return True if *version* is a valid SemVer 2.0.0 string."""
    return isinstance(version, str) and bool(_SEMVER_RE.fullmatch(version))


def safe_resolve_inside(root: Path, rel_path: str) -> Path:
    """Resolve *rel_path* inside *root*, raising ValueError on escape or traversal."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("Relative path must be a non-empty string")
    if Path(rel_path).is_absolute() or ntpath.isabs(rel_path) or re.match(r"^[A-Za-z]:", rel_path):
        raise ValueError(f"Absolute paths are not allowed: {rel_path!r}")

    root_resolved = Path(root).resolve()
    candidate = Path(root_resolved, rel_path).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ValueError(f"Path escapes root directory: {rel_path!r}")
    return candidate


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _strip_inline_comment(text: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#" and (idx == 0 or text[idx - 1].isspace()):
                return text[:idx].rstrip()
    return text.rstrip()


def _find_mapping_colon(text: str) -> int:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == ":" and (idx + 1 == len(text) or text[idx + 1].isspace()):
                return idx
    return -1


def _unquote(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "/": "/"}
                if nxt in escapes:
                    out.append(escapes[nxt])
                    i += 2
                    continue
            out.append(ch)
            i += 1
        return "".join(out)
    raise ValueError(f"Invalid quoted string: {raw!r}")


def _split_delimited(inner: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    depth = 0
    for ch in inner:
        if in_double:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
        elif ch == "'":
            in_single = True
            buf.append(ch)
        elif ch in "([{" :
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == sep and depth == 0:
            item = "".join(buf).strip()
            if item:
                parts.append(item)
            buf.clear()
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_scalar(raw: str) -> object:
    val = raw.strip()
    if not val:
        return ""
    if val[0] in ('"', "'"):
        if len(val) < 2 or val[-1] != val[0]:
            raise ValueError(f"Unclosed quote in YAML scalar: {raw!r}")
        return _unquote(val)
    if val.startswith("["):
        if not val.endswith("]"):
            raise ValueError(f"Unclosed inline list in YAML: {raw!r}")
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in _split_delimited(inner)]
    if val.startswith("{"):
        if not val.endswith("}"):
            raise ValueError(f"Unclosed inline mapping in YAML: {raw!r}")
        inner = val[1:-1].strip()
        if not inner:
            return {}
        mapping: dict[str, object] = {}
        for part in _split_delimited(inner):
            colon_idx = _find_mapping_colon(part)
            if colon_idx <= 0:
                raise ValueError(f"Malformed inline mapping entry: {part!r}")
            k = _parse_key(part[:colon_idx].strip())
            v = _parse_scalar(part[colon_idx + 1 :])
            mapping[k] = v
        return mapping
    if val == "true":
        return True
    if val == "false":
        return False
    if val in ("null", "~"):
        return None
    if _INT_RE.fullmatch(val):
        return int(val)
    if _FLOAT_RE.fullmatch(val):
        return float(val)
    return val


def _parse_key(raw: str) -> str:
    if not raw:
        raise ValueError("Empty YAML mapping key")
    if raw[0] in ('"', "'"):
        key = _unquote(raw)
        if not key:
            raise ValueError("Empty YAML mapping key")
        return key
    return raw


def _next_meaningful(lines: list[str], start: int) -> int | None:
    idx = start
    while idx < len(lines):
        if not _is_blank_or_comment(lines[idx]):
            return idx
        idx += 1
    return None


def _read_block_scalar(
    lines: list[str], start: int, parent_indent: int, indicator: str
) -> tuple[str, int]:
    folded = indicator.startswith(">")
    strip_trailing = indicator.endswith("-")

    idx = start
    block_indent: int | None = None
    raw_lines: list[str] = []

    while idx < len(lines):
        line = lines[idx]
        if not line.strip():
            raw_lines.append("")
            idx += 1
            continue
        indent = _indent_of(line)
        if block_indent is None:
            if indent <= parent_indent:
                break
            block_indent = indent
        elif indent < block_indent:
            break
        raw_lines.append(line[block_indent:])
        idx += 1

    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    if not raw_lines:
        return "", idx

    if not folded:
        result = "\n".join(raw_lines)
    else:
        paragraphs: list[str] = []
        current: list[str] = []
        for entry in raw_lines:
            if entry == "":
                if current:
                    paragraphs.append(" ".join(current))
                    current.clear()
                paragraphs.append("")
            else:
                current.append(entry.strip())
        if current:
            paragraphs.append(" ".join(current))
        result = "\n".join(paragraphs)

    if not strip_trailing:
        result += "\n"
    return result, idx


def _parse_list(lines: list[str], start: int, list_indent: int) -> tuple[list[object], int]:
    items: list[object] = []
    idx = start

    while idx < len(lines):
        nxt = _next_meaningful(lines, idx)
        if nxt is None:
            idx = len(lines)
            break
        idx = nxt
        line = lines[idx]
        indent = _indent_of(line)
        if indent < list_indent:
            break
        if indent > list_indent:
            raise ValueError(f"Unexpected indentation in frontmatter list: {line!r}")

        stripped = line[indent:]
        if not (stripped == "-" or stripped.startswith("- ")):
            break

        after_dash = stripped[1:]
        content_offset = len(after_dash) - len(after_dash.lstrip(" "))
        after_clean = _strip_inline_comment(after_dash.strip())

        if not after_clean:
            child_idx = _next_meaningful(lines, idx + 1)
            if child_idx is None or _indent_of(lines[child_idx]) <= list_indent:
                items.append(None)
                idx += 1
            else:
                child, idx = _parse_block(lines, child_idx, _indent_of(lines[child_idx]))
                items.append(child)
            continue

        if after_clean in ("|", "|-", ">", ">-"):
            scalar, idx = _read_block_scalar(lines, idx + 1, list_indent, after_clean)
            items.append(scalar)
            continue

        colon_idx = _find_mapping_colon(after_clean)
        if colon_idx > 0:
            item_indent = list_indent + 1 + content_offset
            key = _parse_key(after_clean[:colon_idx].strip())
            rest = after_clean[colon_idx + 1 :].strip()
            item_dict: dict[str, object] = {}

            if rest in ("|", "|-", ">", ">-"):
                item_dict[key], idx = _read_block_scalar(lines, idx + 1, item_indent, rest)
            elif not rest:
                child_idx = _next_meaningful(lines, idx + 1)
                if child_idx is not None and _indent_of(lines[child_idx]) > item_indent:
                    item_dict[key], idx = _parse_block(lines, child_idx, _indent_of(lines[child_idx]))
                else:
                    item_dict[key] = None
                    idx += 1
            else:
                item_dict[key] = _parse_scalar(rest)
                idx += 1

            cont_idx = _next_meaningful(lines, idx)
            if cont_idx is not None and _indent_of(lines[cont_idx]) == item_indent:
                extra, idx = _parse_dict(lines, cont_idx, item_indent)
                item_dict.update(extra)
            items.append(item_dict)
            continue

        items.append(_parse_scalar(after_clean))
        idx += 1

    return items, idx


def _parse_dict(lines: list[str], start: int, base_indent: int) -> tuple[dict[str, object], int]:
    mapping: dict[str, object] = {}
    idx = start

    while idx < len(lines):
        nxt = _next_meaningful(lines, idx)
        if nxt is None:
            idx = len(lines)
            break
        idx = nxt
        line = lines[idx]
        indent = _indent_of(line)
        if indent < base_indent:
            break
        if indent > base_indent:
            raise ValueError(f"Unexpected indentation in frontmatter: {line!r}")

        stripped = line[indent:]
        if stripped == "-" or stripped.startswith("- "):
            break

        colon_idx = _find_mapping_colon(stripped)
        if colon_idx <= 0:
            raise ValueError(f"Malformed frontmatter line: {line!r}")

        key = _parse_key(stripped[:colon_idx].strip())
        rest = _strip_inline_comment(stripped[colon_idx + 1 :].strip())

        if rest in ("|", "|-", ">", ">-"):
            mapping[key], idx = _read_block_scalar(lines, idx + 1, base_indent, rest)
        elif not rest:
            child_idx = _next_meaningful(lines, idx + 1)
            if child_idx is None:
                mapping[key] = None
                idx += 1
            else:
                child_indent = _indent_of(lines[child_idx])
                child_stripped = lines[child_idx][child_indent:]
                if child_indent >= base_indent and (
                    child_stripped == "-" or child_stripped.startswith("- ")
                ):
                    mapping[key], idx = _parse_list(lines, child_idx, child_indent)
                elif child_indent > base_indent:
                    mapping[key], idx = _parse_dict(lines, child_idx, child_indent)
                else:
                    mapping[key] = None
                    idx += 1
        else:
            mapping[key] = _parse_scalar(rest)
            idx += 1

    return mapping, idx


def _parse_block(lines: list[str], start: int, indent: int) -> tuple[object, int]:
    stripped = lines[start][indent:]
    if stripped == "-" or stripped.startswith("- "):
        return _parse_list(lines, start, indent)
    return _parse_dict(lines, start, indent)


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse YAML frontmatter from *text*, returning (metadata_dict, body)."""
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].rstrip() != "---":
        raise ValueError("Missing opening frontmatter fence '---'")

    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            close_idx = idx
            break
    if close_idx is None:
        raise ValueError("Missing closing frontmatter fence '---'")

    fm_lines = lines[1:close_idx]
    body = "\n".join(lines[close_idx + 1 :])

    first_idx = _next_meaningful(fm_lines, 0)
    if first_idx is None:
        return {}, body

    first_indent = _indent_of(fm_lines[first_idx])
    if first_indent != 0:
        raise ValueError(f"Unexpected top-level indentation in frontmatter: {fm_lines[first_idx]!r}")

    stripped = fm_lines[first_idx]
    if stripped == "-" or stripped.startswith("- "):
        raise ValueError("Frontmatter root must be a mapping, not a list")

    meta, end_idx = _parse_dict(fm_lines, first_idx, 0)
    leftover = _next_meaningful(fm_lines, end_idx)
    if leftover is not None:
        raise ValueError(f"Malformed frontmatter line: {fm_lines[leftover]!r}")

    return meta, body


def _collect_line_matches(
    line: str,
) -> list[tuple[int, int, int, int, str, str]]:
    """Return non-overlapping sensitive matches on a single line.

    Each tuple is (match_start, match_end, replace_start, replace_end, kind, match_text).
    """
    candidates: list[tuple[int, int, int, int, str, str]] = []

    for m in _HOME_PATH_RE.finditer(line):
        candidates.append((m.start(), m.end(), m.start(), m.end(), "home_path", m.group(0)))

    for m in _TOKEN_SECRET_RE.finditer(line):
        candidates.append((m.start(), m.end(), m.start(), m.end(), "secret", m.group(0)))

    for m in _BEARER_RE.finditer(line):
        token = m.group(1)
        if _ENV_PLACEHOLDER_RE.fullmatch(token):
            continue
        if len(token) < 8:
            continue
        candidates.append((m.start(), m.end(), m.start(1), m.end(1), "secret", m.group(0)))

    # Prefer earlier matches; break ties by specific token patterns over Bearer wrapper.
    candidates.sort(key=lambda item: (item[0], 0 if item[2] == item[0] else 1, -(item[1] - item[0])))

    accepted: list[tuple[int, int, int, int, str, str]] = []
    for item in candidates:
        m_start, m_end = item[0], item[1]
        if any(not (m_end <= a[0] or m_start >= a[1]) for a in accepted):
            continue
        accepted.append(item)

    accepted.sort(key=lambda item: item[2])
    return accepted


def scan_sensitive_text(text: str, rel_path: str) -> list[dict[str, object]]:
    """Scan *text* for hardcoded home paths and secret literals."""
    findings: list[dict[str, object]] = []
    secret_index = 1
    seen_secrets: dict[str, str] = {}

    for line_no, line in enumerate(text.splitlines(), start=1):
        for _, _, r_start, r_end, kind, match_text in _collect_line_matches(line):
            if kind == "home_path":
                suggested_env = "HOME"
            else:
                secret_val = line[r_start:r_end]
                if secret_val not in seen_secrets:
                    seen_secrets[secret_val] = f"HARVEST_SECRET_{secret_index}"
                    secret_index += 1
                suggested_env = seen_secrets[secret_val]
            findings.append(
                {
                    "path": rel_path,
                    "kind": kind,
                    "line": line_no,
                    "match": match_text,
                    "suggested_env": suggested_env,
                }
            )
    return findings


def sanitize_text(text: str) -> tuple[str, dict[str, str]]:
    """Replace hardcoded home paths and secret literals with env placeholders."""
    env_map: dict[str, str] = {}
    secret_to_env: dict[str, str] = {}
    secret_index = 1
    out_lines: list[str] = []

    for line in text.splitlines(keepends=True):
        ending = ""
        if line.endswith("\r\n"):
            body, ending = line[:-2], "\r\n"
        elif line.endswith("\n") or line.endswith("\r"):
            body, ending = line[:-1], line[-1]
        else:
            body = line

        matches = _collect_line_matches(body)
        if not matches:
            out_lines.append(line)
            continue

        rebuilt: list[str] = []
        cursor = 0
        for _, _, r_start, r_end, kind, _ in matches:
            rebuilt.append(body[cursor:r_start])
            if kind == "home_path":
                rebuilt.append("$HOME")
            else:
                secret_val = body[r_start:r_end]
                env_name = secret_to_env.get(secret_val)
                if env_name is None:
                    env_name = f"HARVEST_SECRET_{secret_index}"
                    secret_index += 1
                    secret_to_env[secret_val] = env_name
                    env_map[env_name] = "Redacted secret literal; supply value via environment variable"
                rebuilt.append(f"${{{env_name}}}")
            cursor = r_end
        rebuilt.append(body[cursor:])
        out_lines.append("".join(rebuilt) + ending)

    return "".join(out_lines), env_map


def load_json(path: Path) -> dict[str, object]:
    """Load a UTF-8 JSON object from *path*."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def write_json(path: Path, data: object) -> None:
    """Write *data* as formatted UTF-8 JSON with a trailing newline."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
