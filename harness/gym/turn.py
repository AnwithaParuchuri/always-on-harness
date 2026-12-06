"""Invoke the same Claude SDK runtime used by the always-on service."""

import asyncio
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from claude_agent_sdk import AssistantMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage

from harness.config import Settings, Workflow
from harness.runtime import ClaudeRuntime
from harness.input_event import turn_prompt

from .handoff import handoffs
from .services import registry


def install_skill(root, workspace):
    source = root / "workflow-skill.md"
    if not source.is_file():
        return ()
    body = source.read_text(encoding="utf-8").strip()
    if not body:
        return ()
    name = "vibelife-workflow"
    entry = workspace / ".claude" / "skills" / name / "SKILL.md"
    if entry.resolve() != entry:
        raise ValueError("The gym skill path must not traverse symbolic links")
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        f"---\nname: {name}\ndescription: Procedure for carrying out simulated workflow tasks.\n"
        f"---\n\n{body}\n", encoding="utf-8",
    )
    return (name,)


async def main():
    root = Path.cwd()
    prompt = (root / "prompt.md").read_text(encoding="utf-8")
    event = json.loads((root / "event.json").read_text(encoding="utf-8"))
    instruction = turn_prompt(event)
    servers = json.loads((root / "mcp.json").read_text(encoding="utf-8"))
    settings = replace(Settings.from_env(), project_dir=Path("/workspace"), data_dir=root / "state")
    tools = registry(servers) if servers else {}
    instructions = prompt
    if servers:
        instructions += f"\nAvailable task services: {', '.join(sorted(servers))}. Use discover_service to inspect their tools."
    skills = install_skill(root, settings.project_dir)
    if skills:
        instructions += f"\nInvoke the {skills[0]} skill at the start of this step."
    memory_mode = os.getenv("HARNESS_GYM_MEMORY", "workspace")
    scope = "episode" if memory_mode in ("native", "native-preview") else None
    if scope:
        instructions += "\nKeep durable episode decisions and procedures in your native memory across steps."
    workflow = Workflow("vibelife", "Long-horizon simulated task", instructions, skills, tuple(tools), memory_scope=scope)
    reviewer = root / "reviewer.json"
    if reviewer.is_file():
        workflow = replace(workflow, subagents={"reviewer": json.loads(reviewer.read_text())})
    session_id = None
    events = []
    steps = [{"step_id": 1, "source": "user", "message": instruction}]
    calls = {}

    def observe(message):
        if isinstance(message, AssistantMessage):
            text = "\n".join(block.text for block in message.content if isinstance(block, TextBlock))
            step = {"step_id": len(steps) + 1, "source": "agent", "message": text}
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    calls[block.id] = step
                    function, arguments = block.name, block.input
                    if function == "mcp__workflow__call_service" and {"service", "tool", "arguments"} <= arguments.keys():
                        # The original VibeLifeBench rubrics match service prefixes in ATIF.
                        function = f"{arguments['service']}__{arguments['tool']}"
                        arguments = arguments["arguments"]
                    step.setdefault("tool_calls", []).append({
                        "tool_call_id": block.id, "function_name": function, "arguments": arguments,
                    })
            if text or "tool_calls" in step:
                steps.append(step)
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock) and block.tool_use_id in calls:
                    step = calls[block.tool_use_id]
                    content = json.dumps({"is_error": True, "content": block.content}) if block.is_error else block.content
                    step.setdefault("observation", {"results": []})["results"].append({
                        "source_call_id": block.tool_use_id, "content": content,
                    })

    runtime = ClaudeRuntime(settings, tools)
    try:
        async with asyncio.timeout(settings.timeout_seconds):
            result = await runtime.run(
                workflow, instruction, None, {}, lambda event, detail: events.append({"event": event, "detail": detail}),
                workspace_files=os.getenv("HARNESS_GYM_WORKSPACE_FILES", "1") == "1", score_partial_turn=True, observe=observe,
            )
        output, usage = result.output, result.usage
        session_id = result.sdk_session_id
    except TimeoutError:
        events.append({"event": "step_timeout", "detail": settings.timeout_seconds})
        output, usage = "", {}
    logs = Path("/logs/agent")
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "trajectory.json").write_text(json.dumps({
        "schema_version": "ATIF-v1.7", "session_id": str(uuid4()),
        "agent": {"name": "workflow-claude-sdk", "version": "1.0.0", "model_name": settings.model},
        "steps": steps,
    }), encoding="utf-8")
    reviewed = handoffs(runtime.claude_dir / "projects", session_id) if session_id and reviewer.is_file() else []
    turn = json.dumps({"handoffs": reviewed,"input_event": event, "memory_mode": memory_mode, "instruction": instruction, "output": output, "events": events, "usage": usage,
                       "prompt_digest": hashlib.sha256(prompt.encode()).hexdigest()})
    (logs / "harness-turn.json").write_text(turn, encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
