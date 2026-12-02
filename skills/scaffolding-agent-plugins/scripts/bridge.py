"""Zero-dependency runtime hook bridge for multi-harness plugins."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SUPPORTED_HARNESSES: tuple[str, ...] = ("claude-code", "antigravity", "codex", "opencode")

_EVENT_ALIASES: dict[str, str] = {
    "sessionstart": "SessionStart",
    "session_start": "SessionStart",
    "session.created": "SessionStart",
    "pretooluse": "PreToolUse",
    "pre_tool_use": "PreToolUse",
    "tool.execute.before": "PreToolUse",
    "posttooluse": "PostToolUse",
    "post_tool_use": "PostToolUse",
    "tool.execute.after": "PostToolUse",
    "stop": "Stop",
    "session.idle": "Stop",
    "preinvocation": "PreInvocation",
    "pre_invocation": "PreInvocation",
    "postinvocation": "PostInvocation",
    "post_invocation": "PostInvocation",
    "userpromptsubmit": "UserPromptSubmit",
    "user_prompt_submit": "UserPromptSubmit",
}


def _validate_harness(harness: str) -> None:
    if harness not in SUPPORTED_HARNESSES:
        raise ValueError(f"Unsupported harness: {harness!r}")


def _canonical_event(event: str) -> str:
    cleaned = event.strip()
    if not cleaned:
        return ""
    return _EVENT_ALIASES.get(cleaned.lower(), cleaned)


def _first_non_empty_str(mapping: dict[str, object], *keys: str) -> str:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val != "":
            return val
    return ""


def _extract_tool_payload(raw: dict[str, object]) -> dict[str, object]:
    tool_call = raw.get("toolCall")
    if isinstance(tool_call, dict):
        name = tool_call.get("name")
        args = tool_call.get("args") if "args" in tool_call else tool_call.get("input", tool_call.get("arguments", {}))
        result = raw["result"] if "result" in raw else tool_call.get("result", raw.get("toolResult", raw.get("output")))
        error = raw["error"] if "error" in raw else tool_call.get("error")
        return {
            "name": name if isinstance(name, str) else "",
            "args": args if isinstance(args, dict) else ({} if args is None else {"value": args}),
            "result": result,
            "error": error,
        }

    tool_obj = raw.get("tool")
    if isinstance(tool_obj, dict):
        name = tool_obj.get("name")
        args = tool_obj.get("args") if "args" in tool_obj else tool_obj.get("input", {})
        result = tool_obj["result"] if "result" in tool_obj else raw.get("result", raw.get("output"))
        error = tool_obj["error"] if "error" in tool_obj else raw.get("error")
        return {
            "name": name if isinstance(name, str) else "",
            "args": args if isinstance(args, dict) else ({} if args is None else {"value": args}),
            "result": result,
            "error": error,
        }

    name = _first_non_empty_str(raw, "tool_name", "toolName")
    if not name and isinstance(tool_obj, str):
        name = tool_obj
    args = (
        raw.get("tool_input")
        if "tool_input" in raw
        else raw.get("toolInput", raw.get("args", raw.get("input", {})))
    )
    if "tool_response" in raw:
        result = raw.get("tool_response")
    elif "toolResponse" in raw:
        result = raw.get("toolResponse")
    elif "tool_result" in raw:
        result = raw.get("tool_result")
    elif "toolResult" in raw:
        result = raw.get("toolResult")
    elif "result" in raw:
        result = raw.get("result")
    else:
        result = raw.get("output")
    error = raw.get("error", raw.get("tool_error", raw.get("toolError")))
    return {
        "name": name,
        "args": args if isinstance(args, dict) else ({} if args is None else {"value": args}),
        "result": result,
        "error": error,
    }


def normalize_input(harness: str, event: str, raw: dict[str, object]) -> dict[str, object]:
    """Normalize a harness-specific hook payload into the canonical handler contract."""
    _validate_harness(harness)
    raw_dict: dict[str, object] = raw if isinstance(raw, dict) else {}

    raw_event = _first_non_empty_str(raw_dict, "hookEventName", "hook_event_name", "event")
    canonical_event = _canonical_event(event or raw_event)
    cwd = _first_non_empty_str(raw_dict, "cwd", "workingDirectory", "worktree")
    session_id = _first_non_empty_str(raw_dict, "sessionId", "session_id", "conversationId", "conversation_id")

    return {
        "harness": harness,
        "event": canonical_event,
        "cwd": cwd,
        "sessionId": session_id,
        "tool": _extract_tool_payload(raw_dict),
        "raw": raw_dict,
    }


def _ag_inject_steps(text: str) -> list[dict[str, object]]:
    return [{"systemMessage": {"systemMessage": text}}]


def _translate_antigravity(event: str, canonical: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}

    if event == "PreToolUse":
        if canonical.get("decision") is not None:
            out["decision"] = canonical["decision"]
        if canonical.get("reason") is not None:
            out["reason"] = canonical["reason"]
        updated_args = canonical.get("updatedArgs", canonical.get("overwrite", canonical.get("updatedInput")))
        if updated_args is not None:
            out["overwrite"] = updated_args
        inject_text = _first_non_empty_str(canonical, "injectText", "additionalContext")
        if inject_text:
            out["injectSteps"] = _ag_inject_steps(inject_text)
        return out

    if event in ("PostToolUse", "PostInvocation"):
        replace_result = canonical["replaceResult"] if "replaceResult" in canonical else canonical.get("overwriteResult")
        if replace_result is not None:
            out["overwriteResult"] = replace_result
        append_text = _first_non_empty_str(canonical, "appendText", "injectText", "additionalContext")
        if append_text:
            out["injectSteps"] = _ag_inject_steps(append_text)
        if canonical.get("decision") is not None:
            out["decision"] = canonical["decision"]
        if canonical.get("reason") is not None:
            out["reason"] = canonical["reason"]
        return out

    if event == "Stop":
        decision = canonical.get("decision")
        if decision in ("continue", "block"):
            out["decision"] = "continue"
        elif decision == "allow":
            out["decision"] = "allow"
        if canonical.get("reason") is not None:
            out["reason"] = canonical["reason"]
        inject_text = _first_non_empty_str(canonical, "injectText", "additionalContext")
        if inject_text:
            out["injectSteps"] = _ag_inject_steps(inject_text)
        return out

    inject_text = _first_non_empty_str(canonical, "injectText", "additionalContext", "systemMessage")
    if inject_text:
        out["injectSteps"] = _ag_inject_steps(inject_text)
    if canonical.get("decision") is not None:
        out["decision"] = canonical["decision"]
    if canonical.get("reason") is not None:
        out["reason"] = canonical["reason"]
    return out


def _translate_claude_or_codex(event: str, canonical: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}

    if event == "PreToolUse":
        specific: dict[str, object] = {"hookEventName": "PreToolUse"}
        if canonical.get("decision") is not None:
            specific["permissionDecision"] = canonical["decision"]
        if canonical.get("reason") is not None:
            specific["permissionDecisionReason"] = canonical["reason"]
        if canonical.get("updatedArgs") is not None:
            specific["updatedInput"] = canonical["updatedArgs"]
        inject_text = _first_non_empty_str(canonical, "injectText", "additionalContext")
        if inject_text:
            specific["additionalContext"] = inject_text
        if len(specific) > 1:
            out["hookSpecificOutput"] = specific
        return out

    if event == "PostToolUse":
        specific = {"hookEventName": "PostToolUse"}
        append_text = _first_non_empty_str(canonical, "appendText", "injectText", "additionalContext")
        if append_text:
            specific["additionalContext"] = append_text
        replace_result = canonical["replaceResult"] if "replaceResult" in canonical else canonical.get("overwriteResult")
        if replace_result is not None:
            specific["updatedMCPToolOutput"] = replace_result
        if len(specific) > 1:
            out["hookSpecificOutput"] = specific
        if canonical.get("decision") in ("block", "deny"):
            out["decision"] = "block"
            if canonical.get("reason") is not None:
                out["reason"] = canonical["reason"]
        return out

    if event == "Stop":
        if canonical.get("decision") in ("continue", "block"):
            out["decision"] = "block"
            if canonical.get("reason") is not None:
                out["reason"] = canonical["reason"]
        return out

    inject_text = _first_non_empty_str(canonical, "injectText", "additionalContext", "systemMessage")
    if inject_text:
        out["hookSpecificOutput"] = {
            "hookEventName": event or "SessionStart",
            "additionalContext": inject_text,
        }
    if canonical.get("decision") in ("block", "deny"):
        out["decision"] = "block"
        if canonical.get("reason") is not None:
            out["reason"] = canonical["reason"]
    return out


def translate_output(harness: str, event: str, canonical: dict[str, object]) -> dict[str, object]:
    """Translate canonical handler JSON output into a harness-specific response."""
    _validate_harness(harness)
    if not isinstance(canonical, dict) or not canonical:
        return {}

    canonical_event = _canonical_event(event)
    if harness == "opencode":
        return {k: v for k, v in canonical.items() if v is not None}
    if harness == "antigravity":
        return _translate_antigravity(canonical_event, canonical)
    return _translate_claude_or_codex(canonical_event, canonical)


def _single_line(text: str) -> str:
    return " ".join(text.strip().splitlines()).strip()


def _summarize_failure_stderr(stderr_text: str) -> str:
    lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
    if not lines:
        return "unexpected handler error"
    last = lines[-1]
    if "Traceback" in last and len(lines) > 1:
        last = lines[0]
    return last.replace("Traceback (most recent call last):", "").strip() or "unexpected handler error"


def _resolve_handler_cmd(handler_cmd: list[str]) -> list[str]:
    if not handler_cmd or not handler_cmd[0].strip():
        raise ValueError("empty handler command")

    first = handler_cmd[0]
    first_path = Path(first)

    if first.endswith(".py"):
        if not first_path.is_file():
            raise FileNotFoundError(first)
        return [sys.executable, *handler_cmd]

    if first.endswith((".sh", ".bash")):
        if not first_path.is_file():
            raise FileNotFoundError(first)
        return ["bash", *handler_cmd]

    if first_path.exists():
        if first_path.is_dir():
            raise ValueError(f"handler path is a directory: {first}")
        if not os.access(first_path, os.X_OK):
            try:
                head = first_path.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
            except OSError as exc:
                raise OSError(f"cannot read handler {first}: {exc}") from exc
            shebang = head[0] if head else ""
            if "python" in shebang:
                return [sys.executable, *handler_cmd]
            return ["bash", *handler_cmd]
    elif os.sep in first or (os.altsep and os.altsep in first):
        raise FileNotFoundError(first)

    if len(handler_cmd) >= 2 and Path(first).name.startswith("python") and handler_cmd[1].endswith(".py"):
        if not Path(handler_cmd[1]).is_file():
            raise FileNotFoundError(handler_cmd[1])

    return list(handler_cmd)


def run_bridge(
    harness: str,
    handler_cmd: list[str],
    stdin_text: str,
    event: str | None = None,
) -> tuple[int, str, str]:
    """Execute a canonical hook handler and translate stdin/stdout for *harness*."""
    try:
        _validate_harness(harness)
    except ValueError as exc:
        return (0, "{}\n", f"bridge: {_single_line(str(exc))}\n")

    if stdin_text.strip():
        try:
            parsed_in = json.loads(stdin_text)
        except json.JSONDecodeError as exc:
            return (0, "{}\n", f"bridge: invalid input JSON: {_single_line(str(exc))}\n")
        if not isinstance(parsed_in, dict):
            return (0, "{}\n", "bridge: invalid input JSON: expected JSON object\n")
        raw = parsed_in
    else:
        raw = {}

    effective_event = event or _first_non_empty_str(raw, "hookEventName", "hook_event_name", "event")
    canonical_in = normalize_input(harness, effective_event, raw)

    try:
        cmd = _resolve_handler_cmd(handler_cmd)
    except FileNotFoundError as exc:
        return (0, "{}\n", f"bridge: handler not found: {_single_line(str(exc))}\n")
    except (ValueError, OSError) as exc:
        return (0, "{}\n", f"bridge: invalid handler: {_single_line(str(exc))}\n")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(canonical_in),
            text=True,
            capture_output=True,
            encoding="utf-8",
            env=env,
            timeout=30,
            check=False,
        )
    except FileNotFoundError:
        return (0, "{}\n", f"bridge: handler not found: {_single_line(cmd[0])}\n")
    except subprocess.TimeoutExpired:
        return (0, "{}\n", f"bridge: handler timed out: {_single_line(cmd[-1])}\n")
    except OSError as exc:
        return (0, "{}\n", f"bridge: failed to run handler: {_single_line(str(exc))}\n")

    stdout_stripped = proc.stdout.strip()
    canonical_out: dict[str, object] = {}
    if stdout_stripped:
        try:
            parsed_out = json.loads(stdout_stripped)
        except json.JSONDecodeError as exc:
            if proc.returncode == 2:
                return (2, "{}\n", proc.stderr)
            return (0, "{}\n", f"bridge: handler returned invalid JSON: {_single_line(str(exc))}\n")
        if not isinstance(parsed_out, dict):
            if proc.returncode == 2:
                return (2, "{}\n", proc.stderr)
            return (0, "{}\n", "bridge: handler returned invalid JSON: expected JSON object\n")
        canonical_out = parsed_out

    if proc.returncode == 2:
        translated = translate_output(harness, str(canonical_in["event"]), canonical_out)
        return (2, json.dumps(translated) + "\n", proc.stderr)

    if proc.returncode != 0:
        if canonical_out.get("decision") in ("deny", "block", "continue", "ask"):
            translated = translate_output(harness, str(canonical_in["event"]), canonical_out)
            return (proc.returncode, json.dumps(translated) + "\n", proc.stderr)
        summary = _summarize_failure_stderr(proc.stderr)
        return (0, "{}\n", f"bridge: handler failed (exit {proc.returncode}): {_single_line(summary)}\n")

    translated = translate_output(harness, str(canonical_in["event"]), canonical_out)
    return (0, json.dumps(translated) + "\n", proc.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Translate hook payloads between harnesses and canonical handlers.")
    parser.add_argument("--harness", required=True, choices=SUPPORTED_HARNESSES, help="Target harness name.")
    parser.add_argument("--handler", required=True, help="Path to canonical hook handler script or executable.")
    parser.add_argument("--event", default=None, help="Optional canonical or harness hook event name.")
    args = parser.parse_args(argv)

    stdin_text = sys.stdin.read()
    rc, stdout_text, stderr_text = run_bridge(args.harness, [args.handler], stdin_text, event=args.event)
    if stderr_text:
        sys.stderr.write(stderr_text)
    sys.stdout.write(stdout_text)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
