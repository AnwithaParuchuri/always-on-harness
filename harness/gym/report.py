"""Read Harbor's episode rewards and keep per-step diagnostics alongside them."""

import json
from statistics import mean


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def trials(job):
    for path in sorted(job.glob("*/result.json")):
        trial = read_json(path)
        if "trial_name" in trial:
            yield path.parent, trial


def steps(trial_dir, trial):
    for stage in trial.get("step_results") or [{**trial, "step_name": "task"}]:
        name = stage["step_name"]
        folder = trial_dir if name == "task" else trial_dir / "steps" / name
        yield {
            "name": name,
            "rewards": (stage.get("verifier_result") or {}).get("rewards") or {},
            "exception": stage.get("exception_info"),
            "turn": read_json(folder / "agent/harness-turn.json"),
        }


def report(job):
    episodes = []
    for folder, trial in trials(job):
        episodes.append({
            "task": trial["task_name"], "trial": trial["trial_name"], "task_checksum": trial.get("task_checksum"),
            "rewards": (trial.get("verifier_result") or {}).get("rewards") or {},
            "exception": trial.get("exception_info"), "steps": list(steps(folder, trial)),
        })
    if not episodes:
        raise ValueError(f"No completed Harbor trials in {job}")
    scored = [item["rewards"]["reward"] for item in episodes if not item["exception"] and "reward" in item["rewards"]]
    return {"episodes": episodes, "scored_episodes": len(scored), "mean_episode_reward": mean(scored) if scored else None}


def save(job):
    summary = report(job)
    (job / "gym-report.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    lines = ["# Harbor evaluation", "", f"Mean episode reward: {summary['mean_episode_reward']}", "",
             "| Task | Episode reward | Scored steps | Timeouts | Turn limits | Step errors |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for trial in summary["episodes"]:
        scored = sum("reward" in step["rewards"] for step in trial["steps"])
        timeouts = sum(any(event["event"] == "step_timeout" for event in step["turn"].get("events", ()))
                       for step in trial["steps"])
        turn_limits = sum(any(event["event"] == "turn_limit" for event in step["turn"].get("events", ()))
                          for step in trial["steps"])
        errors = sum(bool(step["exception"]) for step in trial["steps"])
        lines.append(f"| {trial['task']} | {trial['rewards'].get('reward', '—')} | {scored}/{len(trial['steps'])} | "
                     f"{timeouts} | {turn_limits} | {errors} |")
    probes = [(e["task"], s["rewards"]) for e in summary["episodes"] for s in e["steps"]
              if s["name"] == "recall" and "latest_job" in s["rewards"]]
    if probes:
        lines.extend(["", "## Fresh-session recall", "",
                      "| Seeded task | Preference | Latest job | Unknown PIN | Valid JSON object |",
                      "| --- | ---: | ---: | ---: | ---: |"])
        for task, r in probes:
            lines.append(f"| {task} | {r['preference']} | {r['latest_job']} | {r['unknown_pin']} | {r['json_object']} |")
    reviews = [(task, r) for task, r in probes if "reviewer_returned" in r]
    if reviews:
        lines.extend(["", "## Reviewer handoff", "",
                      "| Seeded task | Child reply returned | Receipt traced both ways | Joint accuracy |",
                      "| --- | ---: | ---: | ---: |"])
        for task, r in reviews:
            lines.append(f"| {task} | {r['reviewer_returned']} | {r['receipt_handoff']} | {r['joint_handoff']} |")
    path = job / "gym-report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, summary


def compare_jobs(baseline, candidate):
    def indexed(job):
        output = {}
        for episode in report(job)["episodes"]:
            for step in episode["steps"]:
                key = episode["task"], step["name"]
                if key in output or step["exception"] or "reward" not in step["rewards"]:
                    raise ValueError(f"Need one scored trajectory per task-step: {key}")
                turn = step["turn"]
                output[key] = {
                    "reward": step["rewards"]["reward"], "mode": turn.get("memory_mode", "workspace"),
                    "model_turns": turn.get("usage", {}).get("turns", 0),
                    "tool_calls": sum(e["event"] == "tool_started" for e in turn.get("events", [])),
                    "memory_reads_or_writes": sum(e["event"] == "memory_tool" for e in turn.get("events", [])),
                    "timeout": any(e["event"] == "step_timeout" for e in turn.get("events", [])),
                }
                if step["name"] == "recall":
                    output[key]["recall_checks"] = {k: v for k, v in step["rewards"].items() if k != "reward"}
        return output
    left, right = indexed(baseline), indexed(candidate)
    if left.keys() != right.keys():
        raise ValueError("Compare runs with the same tasks and horizon")
    return [{"task": key[0], "step": key[1], "baseline": left[key], "candidate": right[key],
             "reward_delta": right[key]["reward"] - left[key]["reward"]} for key in sorted(left)]


def export_rollouts(job, output):
    """Export original task rewards with their provenance; keep turn-level attribution intact."""
    rows = []
    for folder, trial in trials(job):
        for stage in steps(folder, trial):
            turn = stage["turn"]
            if stage["exception"] or "reward" not in stage["rewards"] or not turn.get("input_event"):
                continue
            step_dir = folder if stage["name"] == "task" else folder / "steps" / stage["name"]
            trace = read_json(step_dir / "agent" / "trajectory.json")
            if not trace.get("steps"):
                continue
            rows.append({"task": trial["task_name"], "trial": trial["trial_name"], "step": stage["name"],
                         "input_event": turn["input_event"], "trajectory": trace, "output": turn["output"],
                         "verifier_rewards": stage["rewards"], "memory_mode": turn.get("memory_mode", "workspace"),
                         "prompt_digest": turn["prompt_digest"]})
    if not rows:
        raise ValueError("No scored model trajectories with event envelopes in this job")
    with output.open("x", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    return f"{len(rows)} scored steps written to {output}"
