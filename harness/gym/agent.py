"""A Harbor adapter for the project's existing ClaudeRuntime."""

import json
import math
import os
import tempfile
import tomllib
from pathlib import Path
from shutil import copy2, copytree
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from typing import Literal

from harbor.agents.base import BaseAgent
from pydantic import Field

try:
    from harbor.agents.capabilities import AgentCapabilities
    from harbor.agents.options import AgentOptions
except ModuleNotFoundError:
    # RSIHub pins Harbor 0.18, which passes kwargs to the agent directly.
    from pydantic import BaseModel as AgentOptions

    AgentCapabilities = None


ROOT = Path(__file__).resolve().parents[2]
REMOTE = "/opt/harness-gym"
RUNTIME_FILES = (
    "harness/input_event.py", "harness/event.schema.json",
    "harness/__init__.py", "harness/config.py", "harness/runtime.py", "harness/tooling.py",
    "harness/gym/__init__.py", "harness/gym/handoff.py", "harness/gym/services.py", "harness/gym/turn.py",
)
DEFAULT_PROMPT = Path(__file__).with_name("prompt.md")
MODEL_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN")
SKILL_BODY = "workflow-skill.md"


class GymOptions(AgentOptions):
    workflow: Literal["vibelife", "main"] = "vibelife"
    memory_mode: Literal["workspace", "native", "native-preview", "none"] = "workspace"
    reviewer: bool = False
    workspace_files: bool = True
    max_turns: int = Field(default=8, ge=1)
    step_timeout: float = Field(default=60, gt=0, allow_inf_nan=False)


class GymAgent(BaseAgent):
    options_model = GymOptions
    if AgentCapabilities is not None:
        capabilities = AgentCapabilities(mcp_servers=True)

    def __init__(self, *, max_turns=8, step_timeout=60, memory_mode="workspace", workspace_files=True, reviewer=False, workflow="vibelife", **kwargs):
        super().__init__(**kwargs)
        if memory_mode not in ("workspace", "native", "native-preview", "none"):
            raise ValueError("Unknown gym memory mode")
        self.workspace_files = str(workspace_files).lower() == "true" and memory_mode != "none"
        self.reviewer = str(reviewer).lower() == "true"
        if workflow not in ("main", "vibelife"):
            raise ValueError("Unknown gym workflow")
        self.workflow = workflow
        self.memory_mode = memory_mode
        self.max_turns = int(max_turns)
        self.step_timeout = float(step_timeout)
        if self.max_turns < 1 or not math.isfinite(self.step_timeout) or self.step_timeout <= 0:
            raise ValueError("Use positive max_turns and step_timeout values")
        source = self.extra_env.get("EVOLVE_CANDIDATE_SOURCE")
        self.prompt = Path(source) / "prompt.md" if source else DEFAULT_PROMPT
        self.skill = Path(source) / SKILL_BODY if source else None

    @staticmethod
    def name():
        return "workflow-claude-sdk"

    def version(self):
        return "1.0.0"

    async def setup(self, environment):
        if not self.prompt.is_file():
            raise ValueError(f"Missing harness prompt: {self.prompt}")
        result = await environment.exec(f"mkdir -p {REMOTE}")
        if result.return_code:
            raise RuntimeError("Could not create the harness directory")
        with tempfile.TemporaryDirectory(prefix="harbor-harness-") as temporary:
            staging = Path(temporary)
            for name in RUNTIME_FILES:
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                copy2(ROOT / name, destination)
            if self.workflow == "main":
                for name in ("workflows.toml", "harness/__main__.py", "harness/actions.py", "harness/example_tools.py",
                             "harness/grocery_research.py", "harness/gym/main_turn.py"):
                    copy2(ROOT / name, staging / name)
                copytree(ROOT / ".claude/skills", staging / ".claude/skills")
            copy2(self.prompt, staging / "prompt.md")
            if self.reviewer:
                workflows = tomllib.loads((ROOT / "workflows.toml").read_text())["workflows"]
                spec = workflows["main"]["subagents"]["reviewer"]
                (staging / "reviewer.json").write_text(json.dumps(spec))
            if self.skill and self.skill.is_file() and self.skill.stat().st_size:
                copy2(self.skill, staging / SKILL_BODY)
            servers = {}
            for config in self.mcp_servers:
                if config.transport != "streamable-http":
                    raise ValueError(f"Unsupported task MCP transport: {config.transport}")
                servers[config.name] = config.url
            (staging / "mcp.json").write_text(json.dumps(servers), encoding="utf-8")
            await environment.upload_dir(staging, REMOTE)
        result = await environment.exec(
            "python -m pip install --disable-pip-version-check --no-input --quiet "
            "claude-agent-sdk==0.2.179 'pydantic>=2,<3' 'jsonschema[format]>=4,<5'", cwd=REMOTE, timeout_sec=300,
        )
        if result.return_code:
            raise RuntimeError(f"Could not install Claude Agent SDK: {result.stderr or ''}")

    async def run(self, instruction, environment, context):
        env = {key: value for key in MODEL_ENV if (value := self.extra_env.get(key) or os.getenv(key))}
        if endpoint := env.get("ANTHROPIC_BASE_URL"):
            url = urlsplit(endpoint)
            if url.hostname in ("localhost", "127.0.0.1", "::1"):
                host = "host.docker.internal" + (f":{url.port}" if url.port else "")
                env["ANTHROPIC_BASE_URL"] = urlunsplit(url._replace(netloc=host))
        if not any(key in env for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")):
            raise RuntimeError("Configure Claude credentials or the local Anthropic-compatible model endpoint")
        env.update({
            "HARNESS_GYM_MEMORY": self.memory_mode,
            "HARNESS_GYM_WORKSPACE_FILES": "1" if self.workspace_files else "0",
            "HARNESS_MEMORY_PREVIEW_CHARS": "6000" if self.memory_mode == "native-preview" else "0",
            "HARNESS_MODEL": (self.model_name or "").removeprefix("anthropic/"),
            "HARNESS_MAX_TURNS": str(self.max_turns),
            "HARNESS_TIMEOUT_SECONDS": str(self.step_timeout),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
        })
        for setting in ("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "HARNESS_MAX_BUDGET_USD"):
            if value := self.extra_env.get(setting) or os.getenv(setting):
                env[setting] = value
        with tempfile.TemporaryDirectory(prefix="harbor-instruction-") as temporary:
            prompt = Path(temporary) / "event.json"
            # Harbor supplies the step instruction and owns the simulation clock.
            event = {"version": 1, "source": "harbor", "type": "task.instruction", "id": str(uuid4()),
                     "subject": self.logs_dir.parent.name, "data": {"text": instruction}}
            prompt.write_text(json.dumps(event), encoding="utf-8")
            await environment.upload_file(prompt, f"{REMOTE}/event.json")
        module = "harness.gym.main_turn" if self.workflow == "main" else "harness.gym.turn"
        result = await environment.exec(f"python -m {module}", cwd=REMOTE, env=env,
                                        timeout_sec=math.ceil(self.step_timeout) + 15)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        if result.stderr:
            (self.logs_dir / "harness.stderr").write_text(result.stderr, encoding="utf-8")
        if result.return_code:
            raise RuntimeError("Claude SDK turn failed. See harness.stderr in the trial logs.")
        with tempfile.TemporaryDirectory(prefix="harbor-harness-result-") as temporary:
            turn_path = Path(temporary) / "harness-turn.json"
            await environment.download_file("/logs/agent/harness-turn.json", turn_path)
            turn = json.loads(turn_path.read_text(encoding="utf-8"))
        usage = turn["usage"]
        tokens = usage.get("tokens") or {}
        context.n_cache_tokens = tokens.get("cache_read_input_tokens", 0) or 0
        context.n_input_tokens = (tokens.get("input_tokens", 0) or 0) + context.n_cache_tokens + (tokens.get("cache_creation_input_tokens", 0) or 0)
        context.n_output_tokens = tokens.get("output_tokens")
        context.cost_usd = usage.get("cost_usd")
        context.metadata = {"events": turn["events"], "prompt_digest": turn["prompt_digest"]}
