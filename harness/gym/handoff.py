"""Evidence for a named reviewer's actual brief, final answer and SDK return."""

import json
from pathlib import Path


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


PRICE_TOOLS = {"mcp__workflow__quote_cart", "mcp__workflow__compare_baskets"}


def handoffs(projects, session_id, reviewer="reviewer"):
    sessions = list(projects.glob(f"*/{session_id}.jsonl"))
    if not sessions:
        return []
    parent_path, = sessions
    parent = records(parent_path)
    calls = {}
    launches = {}
    for row in parent:
        metadata = row.get("toolUseResult")
        if row.get("type") == "user" and isinstance(metadata, dict) and metadata.get("agentId"):
            content = row["message"]["content"]
            if isinstance(content, list):
                launches.setdefault(metadata["agentId"], set()).update(
                    b["tool_use_id"] for b in content if b.get("type") == "tool_result"
                )
        if row.get("type") != "assistant":
            continue
        for block in row["message"]["content"]:
            if (block.get("type") == "tool_use" and block.get("name") in {"Agent", "Task"}
                    and block["input"].get("subagent_type") == reviewer):
                calls[block["id"]] = block["input"].get("prompt")
    results = []
    for child_path in sorted((parent_path.with_suffix("") / "subagents").rglob("agent-*.jsonl")):
        rows = records(child_path)
        brief = next((r["message"]["content"] for r in rows if r.get("type") == "user"), None)
        agent_id = child_path.stem.removeprefix("agent-")
        ids = (launches[agent_id].intersection(calls) if agent_id in launches else
               {tool_id for tool_id, prompt in calls.items() if prompt == brief})
        if not ids:
            continue
        assistants = [r["message"]["content"] for r in rows if r.get("type") == "assistant"]
        calls_by_id = {b["id"]: b for blocks in assistants for b in blocks if b.get("type") == "tool_use"}
        succeeded = []
        prices = []
        for row in rows:
            content = row.get("message", {}).get("content")
            if row.get("type") == "user" and isinstance(content, list):
                for block in content:
                    if block.get("type") != "tool_result":
                        continue
                    call = calls_by_id.get(block.get("tool_use_id"))
                    tool_name = call["name"] if call else None
                    if tool_name and not block.get("is_error"):
                        succeeded.append(tool_name)
                    if tool_name in PRICE_TOOLS:
                        prices.append({"tool": tool_name, "arguments": call["input"], "content": block.get("content", []),
                                       "is_error": bool(block.get("is_error"))})
        reply = "\n".join(b["text"] for b in (assistants[-1] if assistants else []) if b.get("type") == "text")
        returns = []
        for row in parent:
            if row.get("type") != "user":
                continue
            content = row["message"]["content"]
            if isinstance(content, str):
                if (f"<task-id>{agent_id}</task-id>" in content and "<status>completed</status>" in content
                        and any(f"<tool-use-id>{tool_id}</tool-use-id>" in content for tool_id in ids)):
                    returns.append(content)
            elif isinstance(content, list):
                for b in content:
                    if b.get("type") == "tool_result" and b.get("tool_use_id") in ids and not b.get("is_error"):
                        # An asynchronous launch acknowledgement isn't the child's answer.
                        value = b.get("content", "")
                        value = value if isinstance(value, str) else "\n".join(
                            part.get("text", "") for part in value if isinstance(part, dict))
                        # Foreground hand-backs indent each line of the child's report.
                        unframed = "\n".join(line.removeprefix("  ") for line in value.splitlines())
                        if reply and (reply in value or reply in unframed):
                            returns.append(value)
        results.append({"id": agent_id, "subagent_type": reviewer, "brief": brief, "reply": reply, "returned": "\n".join(returns),
                        "tools": [b["name"] for b in calls_by_id.values()], "successful_tools": succeeded,
                        "price_results": prices})
    return results


if __name__ == "__main__":
    import sys
    print(json.dumps(handoffs(Path(sys.argv[1]), *sys.argv[2:])))
