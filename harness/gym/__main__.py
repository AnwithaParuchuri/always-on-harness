import argparse
import os
import subprocess
import sys
import tomllib
from contextlib import ExitStack
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from time import time_ns

from .dataset import GYM_DIR, HARBOR_ENV, ROOT, RSIHUB, TASKS, copy_task
from .report import save


JOBS = GYM_DIR / "jobs"
GROCERY = Path(__file__).with_name("scenarios") / "grocery-research"


def main():
    parser = argparse.ArgumentParser(description="Run the Claude workflow harness on VibeLifeBench tasks")
    commands = parser.add_subparsers(dest="command", required=True)
    bootstrap = commands.add_parser("setup", help="Install Harbor and fetch the pinned tasks")
    bootstrap.add_argument("--with-rsi", action="store_true", help="Also install the pinned RSIHub checkout")
    commands.add_parser("list")
    run = commands.add_parser("run")
    recall = commands.add_parser("recall", help="Evaluate fresh-session recall on seeded PersonaMem histories and jobs")
    selection = recall.add_mutually_exclusive_group(required=True)
    selection.add_argument("--all-seeds", action="store_true", help="Evaluate all 128 histories serially")
    selection.add_argument("--seed", type=int, action="append", help="Select a log (0–127), repeat for multiple trials")
    recall.add_argument("--reviewer", action="store_true", help="Require a native reviewer handoff on the recall step")
    recall.add_argument("--world-seed", type=int, help="Vary job receipts and option order while retaining the selected conversation(s)")
    recall.add_argument("--job-name")
    task_configs = sorted(TASKS.glob("*/task.toml"))
    run.add_argument("--task", choices=(*[path.parent.name for path in task_configs], GROCERY.name))
    run.add_argument("--job-name")
    run.add_argument("--reference", action="store_true", help="Run the original scripted Oracle")
    horizon = run.add_mutually_exclusive_group()
    horizon.add_argument("--steps", type=int, help="Run the first N original simulated events")
    horizon.add_argument("--opening-step", action="store_true", help="Run only the first event of each selected task")
    for command in (run, recall, commands.add_parser("rsi-prepare")):
        modes = ("workspace", "native", "native-preview")
        command.add_argument("--memory-mode", choices=(*modes, "none") if command is recall else modes,
                             default="native-preview" if command is recall else "workspace")
        command.add_argument("--model", default=os.getenv("HARNESS_MODEL"))
        command.add_argument("--max-turns", type=int, default=8)
        command.add_argument("--step-timeout", type=float, default=180 if command is recall else 60)
    rsi = commands.choices["rsi-prepare"]
    rsi.add_argument("--out", type=Path, required=True)
    rsi.add_argument("--opening-steps", action="store_true", help="Use only the first event from each episode")
    rsi.add_argument("--skill-proposer", help="Loopback OpenAI-compatible base URL with Responses support")
    commands.add_parser("report").add_argument("job", type=Path)
    compare = commands.add_parser("compare", help="Compare matched task steps in two Harbor jobs")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    export = commands.add_parser("export-rollouts", help="Export verified step trajectories and rewards to JSONL")
    export.add_argument("job", type=Path)
    export.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command in {"compare", "export-rollouts"}:
        from .report import compare_jobs, export_rollouts
        import json
        if args.command == "compare":
            print(json.dumps(compare_jobs(args.baseline, args.candidate), indent=2))
        else:
            print(export_rollouts(args.job, args.output))
        return

    if args.command == "setup":
        from .setup import setup

        try:
            setup(with_rsi=args.with_rsi)
        except (ValueError, subprocess.CalledProcessError) as error:
            parser.exit(1, f"Gym setup failed: {error}\n")
        return
    if args.command == "report":
        print(save(args.job)[0])
        return
    grocery = args.command == "run" and args.task == GROCERY.name
    if grocery and args.reference:
        parser.error("The grocery research task evaluates the main workflow and its specialist")
    if not grocery and not task_configs and args.command not in {"recall", "list"}:
        parser.error("no gym tasks found. Run python -m harness.gym setup first")
    if args.command == "list":
        for entry in task_configs:
            config = tomllib.loads(entry.read_text(encoding="utf-8"))
            print(f"{entry.parent.name}\t{len(config.get('steps', []))} steps")
        print("personamem-recall\t2 steps per seed, 128 seeds (use the recall command)")
        print("grocery-research\t2 steps, main delegates research and saves the selected draft")
        return
    if args.command == "rsi-prepare":
        if not args.model:
            parser.error("pin the evaluator model with --model or HARNESS_MODEL")
        if not (RSIHUB / "recipes/gepa/evolve.yaml").is_file():
            parser.error("RSIHub is missing. Run python -m harness.gym setup --with-rsi first")
        harbor_python = HARBOR_ENV / "bin/python"
        if harbor_python.is_file() and Path(sys.prefix).resolve() != HARBOR_ENV.resolve():
            raise SystemExit(subprocess.call([str(harbor_python), "-m", "harness.gym", *sys.argv[1:]]))
        try:
            from .rsi import prepare
        except ModuleNotFoundError as error:
            if error.name not in {"harbor", "yaml"}:
                raise
            parser.error("Harbor dependencies are missing. Run python -m harness.gym setup --with-rsi first")
        print(prepare(args.out.resolve(), TASKS, args.model, args.max_turns, args.step_timeout,
                      opening_steps=args.opening_steps, skill_proposer=args.skill_proposer, memory_mode=args.memory_mode))
        return

    is_recall = args.command == "recall"
    if is_recall and args.world_seed is not None and args.world_seed not in range(2**32):
        parser.error("--world-seed must be an unsigned 32-bit integer")
    if is_recall and args.all_seeds:
        args.seed = list(range(128))
    if is_recall and (len(set(args.seed)) != len(args.seed) or any(s not in range(128) for s in args.seed)):
        parser.error("select distinct recall seeds from 0 through 127")
    if not is_recall and args.steps is not None and args.steps < 1:
        parser.error("--steps must be positive")
    name = args.job_name or f"gym-{time_ns()}"
    if Path(name).name != name or name in (".", "..") or (JOBS / name).exists():
        parser.error("provide a new single directory name for this job")
    harbor = HARBOR_ENV / "bin/harbor"
    if not harbor.is_file():
        harbor = Path(sys.executable).with_name("harbor")
    executable = os.getenv("HARNESS_HARBOR", str(harbor))
    if not which(executable):
        parser.error("Harbor executable is missing. Run python -m harness.gym setup first")
    reference = not is_recall and args.reference
    agent = "oracle" if reference else "harness.gym.agent:GymAgent"
    command = [executable, "run", "--env", "docker", "--agent", agent,
               "--jobs-dir", str(JOBS), "--job-name", name, "--n-concurrent", "1", "--n-attempts", "1"]
    if not reference:
        if args.model:
            command.extend(["--model", args.model])
        command.extend(["--agent-kwarg", f"max_turns={args.max_turns}",
                        "--agent-kwarg", f"step_timeout={args.step_timeout}", "--agent-kwarg", f"memory_mode={args.memory_mode}"])
    if grocery:
        command.extend(["--agent-kwarg", "workflow=main"])
    if is_recall:
        if args.reviewer:
            command.extend(["--agent-kwarg", "reviewer=true"])
        command.extend(["--agent-kwarg", f"workspace_files={str(args.memory_mode == 'workspace').lower()}"])
    if not which("docker"):
        parser.error("Docker is required for Harbor runs. Install Docker and start it before running the gym")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(filter(None, (str(ROOT), os.getenv("PYTHONPATH"))))}
    with ExitStack() as stack:
        dataset = GROCERY.parent if grocery else TASKS
        if is_recall:
            from .recall import materialize
            GYM_DIR.mkdir(parents=True, exist_ok=True)
            dataset = Path(stack.enter_context(TemporaryDirectory(prefix="recall-", dir=GYM_DIR)))
            materialize(dataset, args.seed, args.step_timeout, world_seed=args.world_seed, reviewer=args.reviewer)
        elif args.opening_step or args.steps:
            GYM_DIR.mkdir(parents=True, exist_ok=True)
            dataset = Path(stack.enter_context(TemporaryDirectory(prefix="opening-", dir=GYM_DIR)))
            for entry in ([GROCERY / "task.toml"] if grocery else task_configs):
                if args.task is None or args.task == entry.parent.name:
                    copy_task(entry.parent, dataset / entry.parent.name, opening_step=args.opening_step, step_limit=args.steps)
        task_path = dataset / args.task if not is_recall and args.task else dataset
        result = subprocess.run([*command, "--path", str(task_path)], cwd=ROOT, env=env)
        if result.returncode:
            raise SystemExit(result.returncode)
    path, summary = save(JOBS / name)
    print(f"Mean episode reward: {summary['mean_episode_reward']}", file=sys.stderr)
    print(path)
    if summary["scored_episodes"] != len(summary["episodes"]):
        raise SystemExit("Harbor reported an unscored episode")
    if grocery:
        expected_steps = ["research"] if args.opening_step or args.steps == 1 else ["research", "save"]
        for trial in summary["episodes"]:
            passed = [s["name"] for s in trial["steps"] if not s["exception"] and s["rewards"].get("reward") == 1]
            if passed != expected_steps or trial["rewards"].get("reward") != 1:
                raise SystemExit("The grocery research evaluation did not pass every requested step")


if __name__ == "__main__":
    main()
