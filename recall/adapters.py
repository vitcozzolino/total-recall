"""One transcript record yields zero or more (kind, body, call_id) tuples."""
import json


def plain(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(b.get("text", "") for b in value
                         if isinstance(b, dict) and b.get("type") in ("text", "input_text", "output_text"))
    return json.dumps(value, ensure_ascii=False)


def codex(row):
    kind, p = row.get("type"), row.get("payload", {})
    t = p.get("type")
    if kind == "session_meta":
        yield "lifecycle", "session_start", ""
    elif kind == "event_msg" and t in ("task_started", "task_complete", "turn_aborted",
                                       "turn_started", "turn_complete", "error", "context_compacted"):
        yield "lifecycle", t, ""
    elif kind == "response_item":
        if t == "message" and p.get("role") in ("user", "assistant"):
            body = plain(p["content"])
            if not body.startswith(("<environment_context>", "# AGENTS.md instructions")):
                yield p["role"], body, ""
        elif t in ("function_call", "custom_tool_call"):
            yield "tool", p["name"] + " " + plain(p.get("arguments", p.get("input"))), p.get("call_id")
        elif t in ("function_call_output", "custom_tool_call_output"):
            yield "result", plain(p["output"]), p.get("call_id")


def claude(row):
    kind = row.get("type")
    if kind == "system" and row.get("subtype") in ("compact_boundary", "turn_duration", "api_error"):
        yield "lifecycle", row["subtype"], ""
    if kind not in ("user", "assistant") or row.get("isMeta"):
        return
    content = row["message"]["content"]
    if isinstance(content, str):
        yield kind, content, ""
        return
    for b in content:
        if b["type"] == "text":
            yield kind, b["text"], ""
        elif b["type"] == "tool_use":
            yield "tool", b["name"] + " " + plain(b["input"]), b["id"]
        elif b["type"] == "tool_result":
            yield "result", plain(b["content"]), b["tool_use_id"]


def codex_identity(row, session, cwd):
    if row.get("type") == "session_meta":
        p = row["payload"]
        return p.get("id") or p.get("session_id"), p.get("cwd")
    if row.get("type") == "turn_context":
        cwd = row["payload"].get("cwd", cwd)
    return session, cwd


def claude_identity(row, session, cwd):
    sid = row.get("sessionId", session)
    return sid, row.get("cwd", cwd if sid == session else None)


ADAPTERS = {"codex": (codex_identity, codex), "claude": (claude_identity, claude)}
