"""Prepare an upstream RSIHub recipe with this harness and the curated tasks."""

import os
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

import yaml

from .agent import DEFAULT_PROMPT, ROOT, RUNTIME_FILES, SKILL_BODY
from .dataset import RSIHUB, copy_task


def prepare(output, tasks, model, max_turns, step_timeout, *, opening_steps=False, skill_proposer=None, memory_mode="workspace"):
    if output.exists():
        raise FileExistsError(f"Use a new recipe directory: {output}")
    config = yaml.safe_load((RSIHUB / "recipes/gepa/evolve.yaml").read_text(encoding="utf-8"))
    config["experiment"].update(id="vibelife-workflow", max_generations=1, children_per_gen=1, budget_usd=5.0)
    config["target"]["seed"] = str(output / "seed")
    config["surface"]["include"] = ["target/prompt.md"]
    config["evaluator"].update(
        dataset=str(output / "tasks"), agent="target.agent:HarborAgent", model=model, n_concurrent=1,
        repetitions=1, max_retries=0, partial_floor=1.0, tasks_per_round=1,
        agent_kwargs={"max_turns": max_turns, "step_timeout": step_timeout, "memory_mode": memory_mode},
        split={"train": 1 / 3, "gate": 1 / 3, "sealed": 1 / 3, "seed": 0},
    )
    config["evaluator"]["agent_env"] = {
        key: os.environ[key] for key in ("CLAUDE_CODE_MAX_OUTPUT_TOKENS",) if key in os.environ
    }
    operators = config["operators"]
    operators["rollout"].pop("operator")
    operators["rollout"]["script"] = "rollout.py"
    operators["rollout"]["config"].update(budget_tasks=1, n_concurrent=1, max_retries=0)
    for stage in ("analyze", "mutate"):
        operators[stage]["config"]["components"] = {"system_prompt": "target/prompt.md"}
    if skill_proposer:
        target = f"target/{SKILL_BODY}"
        config["surface"]["include"] = [target]
        operators["analyze"]["config"]["components"] = {"workflow_skill": target}
        operators["mutate"] = {"script": "skill_mutate.py", "timeout_s": 180,
                               "config": {"endpoint": skill_proposer, "model": model}}
    operators["validate"]["config"].update(n_concurrent=1, max_retries=0)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix="gym-rsi-") as temporary:
        bundle = Path(temporary) / "recipe"
        seed = bundle / "seed"
        seed.mkdir(parents=True)
        (seed / "agent.py").write_text("from target.harness.gym.agent import GymAgent as HarborAgent\n", encoding="utf-8")
        copy2(DEFAULT_PROMPT, seed / "prompt.md")
        if skill_proposer:
            (seed / SKILL_BODY).touch()
            copy2(Path(__file__).with_name("rsi_skill_mutate.py"), bundle / "skill_mutate.py")
        for name in (*RUNTIME_FILES, "harness/gym/agent.py"):
            destination = seed / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            copy2(ROOT / name, destination)
        for config_file in sorted(tasks.glob("*/task.toml")):
            source = config_file.parent
            copy_task(source, bundle / "tasks" / source.name, opening_step=opening_steps, local_name=True)
        copy2(Path(__file__).with_name("rsi_rollout.py"), bundle / "rollout.py")
        (bundle / "evolve.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        bundle.rename(output)
    return output / "evolve.yaml"
