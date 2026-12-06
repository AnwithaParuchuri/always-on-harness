"""Evidence for a named reviewer's actual brief, final answer and SDK return."""

import json
from pathlib import Path


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def handoffs(projects, session_id, reviewer="reviewer"):
    sessions = list(projects.glob(f"*/{session_id}.jsonl"))
    if not sessions:
        return []
    parent_path, = sessions
    parent = records(parent_path)
    calls = {}
    for row in parent:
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
        ids = {tool_id for tool_id, prompt in calls.items() if prompt == brief}
        if not ids:
            continue
        agent_id = child_path.stem.removeprefix("agent-")
        assistants = [r["message"]["content"] for r in rows if r.get("type") == "assistant"]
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
                        if reply and reply in value:
                            returns.append(value)
        results.append({"id": agent_id, "brief": brief, "reply": reply, "returned": "\n".join(returns),
                        "tools": [b["name"] for blocks in assistants for b in blocks if b.get("type") == "tool_use"]})
    return results


if __name__ == "__main__":
    import sys
    print(json.dumps(handoffs(Path(sys.argv[1]), sys.argv[2])))
