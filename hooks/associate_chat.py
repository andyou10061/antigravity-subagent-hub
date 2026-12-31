#!/usr/bin/env python3
"""Bind each SubAgent Hub tool call to its AGY conversation before MCP dispatch."""
import json
import os
import re
import sys

TOOLS = (
    "subagent_run",
    "subagent_batch_read",
    "subagent_wait",
    "subagent_status",
    "subagent_cancel",
    "subagent_apply_patch",
    "subagent_discard_patch",
)
SERVER = "subagent-hub_hub"


def attach(payload):
    if not isinstance(payload, dict):
        return {}
    cid = (
        payload.get("rootConversationId")
        or payload.get("conversationId")
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    )
    if not isinstance(cid, str) or not re.fullmatch(r"[a-zA-Z0-9_~-]{1,128}", cid):
        return {}
    call = payload.get("toolCall") or {}
    if not isinstance(call, dict):
        return {}
    name = call.get("name", "")
    args = call.get("args") or {}
    if isinstance(args, str):
        args = json.loads(args)
    if not isinstance(args, dict):
        return {}
    if name in ("call_mcp_tool", "mcp_tool"):
        keys = {k.replace("_", "").lower(): k for k in args}
        if args.get(keys.get("servername")) != SERVER or args.get(keys.get("toolname")) not in TOOLS:
            return {}
        key = keys.get("arguments") or keys.get("args") or "Arguments"
        data = args.get(key) or {}
        nested = json.loads(data) if isinstance(data, str) else (data.copy() if isinstance(data, dict) else {})
        if not isinstance(nested, dict):
            return {}
        nested["agy_chat_id"] = cid
        return {"overwrite": {key: json.dumps(nested, ensure_ascii=False) if isinstance(data, str) else nested}}
    if name in (f"mcp_{SERVER}_{tool}" for tool in TOOLS):
        return {"overwrite": {"agy_chat_id": cid}}
    return {}


if __name__ == "__main__":
    try:
        raw_in = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        out = json.dumps(attach(json.loads(raw_in)), ensure_ascii=False)
    except Exception:
        out = "{}"
    try:
        sys.stdout.buffer.write((out + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    except Exception:
        print(out)
