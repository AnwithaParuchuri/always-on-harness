"""Present each trusted Harbor instruction to the same main entry point as a shopper chat."""
import asyncio
import hashlib
import json
from pathlib import Path

from harness.__main__ import run_turn
from harness.config import Settings
from harness.gym.handoff import handoffs
from harness.input_event import turn_prompt


async def main():
    root = Path.cwd()
    event = json.loads((root / "event.json").read_text())
    text = turn_prompt(event)
    checkpoint = root / "shopper-checkpoint.json"
    previous = json.loads(checkpoint.read_text()) if checkpoint.is_file() else {"resume": None, "state": {}}
    result = await run_turn({
        **previous, "owner": "local", "workflow": "main",
        "event": {**event, "source": "chat", "type": "chat.message", "data": {"text": text}},
    })
    session = result["sdk_session_id"]
    pending = checkpoint.with_suffix(".tmp")
    pending.write_text(json.dumps({"state": result["state"], "resume": session}))
    pending.replace(checkpoint)
    settings = Settings.from_env()
    projects = settings.data_dir / "claude/projects"
    delegated = {name for kind, name in result["events"] if kind == "delegated" and name}
    artifact = {
        "input_event": event, "output": result["output"], "usage": result["usage"], "state": result["state"],
        "events": [{"event": kind, "detail": detail} for kind, detail in result["events"]],
        "handoffs": [h for name in sorted(delegated) for h in handoffs(projects, session, name)],
        "prompt_digest": hashlib.sha256(text.encode()).hexdigest(),
    }
    logs = Path("/logs/agent")
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "harness-turn.json").write_text(json.dumps(artifact))


if __name__ == "__main__":
    asyncio.run(main())
