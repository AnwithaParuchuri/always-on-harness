"""Single Claude SDK turn over stdin/stdout, invoked by the local gateway."""
import asyncio
import json
import sys
from dataclasses import asdict, replace
from datetime import datetime
from zoneinfo import ZoneInfo

from .actions import TOOLS as ACTIONS
from .config import Settings, load_workflows
from .example_tools import TOOLS
from .grocery_research import research_tools
from .input_event import turn_prompt
from .runtime import ClaudeRuntime, RunError


async def run_turn(payload, trace=None):
    events = []
    def record(kind, detail):
        events.append((kind, detail))
        if trace:
            trace(kind, detail)

    settings = Settings.from_env()
    tools = {**TOOLS, **ACTIONS, **research_tools(record)}
    profiles = load_workflows(settings, set(tools))
    profile = profiles[payload.get("workflow", "main")]
    event = payload["event"]
    prompt = turn_prompt(event, payload.get("instruction"))
    state = payload["state"]
    state["_sources"] = payload.get("sources", [])
    state["_jobs"] = payload.get("jobs", [])
    local_now = datetime.now(ZoneInfo(payload["timezone"])) if payload.get("timezone") else datetime.now().astimezone()
    instructions = (f"{profile.instructions}\nCurrent time: {local_now.isoformat()}. "
                    f"Configured environment sources: {', '.join(state['_sources']) or 'none'}.")
    if payload.get("source_catalog"):
        instructions += "\nEvent source contracts: " + json.dumps(payload["source_catalog"])
    if payload.get("procedures"):
        instructions += "\nUser-approved procedures: " + json.dumps([p["body"] for p in payload["procedures"]])
    if job := payload.get("job"):
        instructions += ("\nExecute only the current subgoal. Return its concrete output. Job plan and prior outputs: "
                         + json.dumps({"plan": job["body"], "step": job["step"], "outputs": job["outputs"]}))
        profile = replace(profile, tools=tuple(t for t in profile.tools if t not in ACTIONS or t == "get_job"))
    profile = replace(profile, instructions=instructions)
    if event["source"] not in {"chat", "timer", "job"}:
        # External observations can produce a reply. They cannot authorize tool actions.
        profile = replace(profile, tools=(), skills=(), memory_scope=None, subagents=None, tool_preset="scoped")
    async with asyncio.timeout(settings.timeout_seconds):
        result = await ClaudeRuntime(settings, tools).run(
            profile, prompt, payload["resume"], state, record,
            owner_id=payload["owner"], stream_text=trace is not None,
        )
    state.pop("_sources", None)
    state.pop("_jobs", None)
    return {**asdict(result), "actions": state.pop("_actions", []), "state": state, "events": events}


if __name__ == "__main__":
    try:
        def trace(kind, detail):
            print(json.dumps({"trace": [kind, detail]}), flush=True)
        result = asyncio.run(run_turn(json.load(sys.stdin), trace))
        print(json.dumps({"result": result}, allow_nan=False))
    except TimeoutError:
        sys.exit("The Claude turn exceeded HARNESS_TIMEOUT_SECONDS.")
    except RunError as error:
        sys.exit(str(error))
