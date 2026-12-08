import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}")


def project_skill(project_dir: Path, skill: str) -> Path:
    if not isinstance(skill, str) or not SLUG.fullmatch(skill):
        raise ValueError(f"Invalid skill name: {skill}")
    root = project_dir / ".claude" / "skills"
    path = (root / skill / "SKILL.md").resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"Missing or invalid project skill: {skill}")
    return path


@dataclass(frozen=True)
class Workflow:
    name: str
    description: str
    instructions: str
    skills: tuple[str, ...]
    tools: tuple[str, ...]
    memory_scope: str | None = None
    output_schema: dict | None = None
    subagents: dict | None = None
    tool_preset: str = "scoped"


@dataclass(frozen=True)
class Settings:
    project_dir: Path = ROOT
    data_dir: Path = ROOT / ".state"
    workflow_file: Path = ROOT / "workflows.toml"
    token: str = ""
    model: str | None = None
    timeout_seconds: float = 120
    max_turns: int = 12
    max_budget_usd: float = 0.50
    user_tokens: tuple[tuple[str, str], ...] = ()
    fallback_model: str | None = None
    effort: str | None = None
    memory_preview_chars: int = 6000

    @classmethod
    def from_env(cls):
        user_tokens = json.loads(os.getenv("HARNESS_USER_TOKENS") or "{}")
        if not isinstance(user_tokens, dict):
            raise ValueError("HARNESS_USER_TOKENS must be a JSON object of user IDs to bearer tokens")
        return cls(
            project_dir=Path(os.getenv("HARNESS_PROJECT_DIR", ROOT)).resolve(),
            data_dir=Path(os.getenv("HARNESS_DATA_DIR", ROOT / ".state")).resolve(),
            workflow_file=Path(
                os.getenv("HARNESS_WORKFLOWS", ROOT / "workflows.toml")
            ).resolve(),
            token=os.getenv("HARNESS_TOKEN", ""),
            model=os.getenv("HARNESS_MODEL") or None,
            timeout_seconds=float(os.getenv("HARNESS_TIMEOUT_SECONDS", "120")),
            max_turns=int(os.getenv("HARNESS_MAX_TURNS", "12")),
            max_budget_usd=float(os.getenv("HARNESS_MAX_BUDGET_USD", "0.50")),
            user_tokens=tuple(user_tokens.items()),
            fallback_model=os.getenv("HARNESS_FALLBACK_MODEL") or None,
            effort=os.getenv("HARNESS_EFFORT") or None,
            memory_preview_chars=int(os.getenv("HARNESS_MEMORY_PREVIEW_CHARS", "6000")),
        )

    def __post_init__(self):
        if not (0 < self.timeout_seconds < float("inf")):
            raise ValueError("HARNESS_TIMEOUT_SECONDS must be positive and finite")
        if not (0 < self.max_budget_usd < float("inf")) or self.max_turns < 1:
            raise ValueError("Agent budget and turn limit must be positive and finite")
        if not 0 <= self.memory_preview_chars <= 32000:
            raise ValueError("Memory preview must be between 0 and 32000 characters")
        if self.effort not in (None, "low", "medium", "high", "xhigh", "max"):
            raise ValueError("Invalid HARNESS_EFFORT")
        owners = set()
        tokens = {self.token}
        for owner, token in self.user_tokens:
            if not isinstance(owner, str) or not SLUG.fullmatch(owner) or owner == "local" or owner in owners:
                raise ValueError("User IDs must be unique lowercase slugs. The ID 'local' is reserved.")
            if not isinstance(token, str) or not token or token in tokens or any(c.isspace() for c in token):
                raise ValueError("Each profile must have a distinct, non-empty bearer token")
            owners.add(owner)
            tokens.add(token)


def load_workflows(settings: Settings, tool_names: set[str]) -> dict[str, Workflow]:
    with settings.workflow_file.open("rb") as file:
        entries = tomllib.load(file)["workflows"]
    workflows = {}
    for name, entry in entries.items():
        if not SLUG.fullmatch(name):
            raise ValueError(f"Invalid workflow name: {name}")
        for field in ("skills", "tools"):
            values = entry[field]
            if (
                not isinstance(values, list)
                or any(not isinstance(value, str) for value in values)
                or len(values) != len(set(values))
            ):
                raise ValueError(f"{name}.{field} must be a list of unique strings")
        for field in ("description", "instructions"):
            if not isinstance(entry[field], str) or not entry[field].strip():
                raise ValueError(f"{name}.{field} must be a non-empty string")
        memory_scope = entry.get("memory_scope")
        if memory_scope is not None and (not isinstance(memory_scope, str) or not SLUG.fullmatch(memory_scope)):
            raise ValueError(f"{name}.memory_scope must be a lowercase slug")
        output_schema = entry.get("output_schema")
        if output_schema is not None and (
            not isinstance(output_schema, dict) or output_schema.get("type") != "object"
        ):
            raise ValueError(f"{name}.output_schema must be an object JSON Schema")
        workflow = Workflow(
            name, entry["description"], entry["instructions"],
            tuple(entry["skills"]), tuple(entry["tools"]),
            memory_scope, output_schema, entry.get("subagents"), entry.get("tool_preset", "scoped"),
        )
        if workflow.tool_preset not in ("scoped", "claude_code"):
            raise ValueError(f"{name}: tool_preset must be scoped or claude_code")
        skills_to_check = set(workflow.skills)
        exclusive_tools = set()
        for agent, spec in (workflow.subagents or {}).items():
            if not SLUG.fullmatch(agent) or not spec.get("description") or not spec.get("prompt"):
                raise ValueError(f"{name}: invalid subagent {agent}")
            for flag in ("wait_for_result", "include_turn_request"):
                if not isinstance(spec.get(flag, False), bool):
                    raise ValueError(f"{agent}.{flag} must be a boolean")
            if set(spec.get("tools", [])) - set(workflow.tools):
                raise ValueError(f"{agent}: delegated tools must be a subset of the parent tools")
            reserved = spec.get("exclusive_tools", [])
            if not isinstance(reserved, list) or any(not isinstance(t, str) or t not in spec.get("tools", []) for t in reserved):
                raise ValueError(f"{agent}: exclusive tools must be delegated to this subagent")
            if exclusive_tools.intersection(reserved):
                raise ValueError(f"{agent}: exclusive tools must have one owner")
            exclusive_tools.update(reserved)
            completion = spec.get("completion_tools", [])
            if not isinstance(completion, list) or any(t not in spec.get("tools", []) for t in completion):
                raise ValueError(f"{agent}: completion tools must be delegated to this subagent")
            skills = spec.get("skills", [])
            if not isinstance(skills, list) or any(not isinstance(s, str) for s in skills) or len(skills) != len(set(skills)):
                raise ValueError(f"{agent}.skills must be a list of unique strings")
            skills_to_check.update(skills)
        for skill in skills_to_check:
            project_skill(settings.project_dir, skill)
        unknown = set(workflow.tools) - tool_names
        if unknown:
            raise ValueError(f"{name}: unknown tools {', '.join(sorted(unknown))}")
        workflows[name] = workflow
    if not workflows:
        raise ValueError("At least one workflow is required")
    return workflows
