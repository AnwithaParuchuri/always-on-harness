"""Add per-session harness evidence to RSIHub's training rollout."""

import json
from collections import Counter
from pathlib import Path

from evolve.frozen import sdk
from library._shared.harbor import CONFIG, HarborRollout


class GymRollout(HarborRollout):
    def rollout(self, checkout, ctx):
        result = super().rollout(checkout, ctx)
        if result.summary.get("split") != "train":
            return result
        cases_path = ctx.run_dir / "rollout/cases.json"
        cases = json.loads(cases_path.read_text(encoding="utf-8"))
        for case in cases:
            if not case.get("result_path"):
                continue
            path = Path(case["result_path"])
            if not path.is_file():
                continue
            trial = json.loads(path.read_text(encoding="utf-8"))
            evidence = []
            for stage in trial.get("step_results") or []:
                name = stage["step_name"]
                if Path(name).name != name:
                    continue
                stage_dir = path.parent / "steps" / name
                trace = stage_dir / "agent/harness-turn.json"
                turn = json.loads(trace.read_text(encoding="utf-8")) if trace.is_file() else {}
                checks_path = stage_dir / "verifier/checks.json"
                checks = json.loads(checks_path.read_text(encoding="utf-8")) if checks_path.is_file() else {}
                failed_checks = [check["check_id"] for check in checks.get("checks", [])
                                 if check.get("applicable") and not check.get("passed")]
                trajectory_path = stage_dir / "agent/trajectory.json"
                trajectory = json.loads(trajectory_path.read_text(encoding="utf-8")) if trajectory_path.is_file() else {}
                calls = [call["function_name"] for step in trajectory.get("steps", [])
                         for call in step.get("tool_calls", [])]
                evidence.append({"step": name, "instruction": turn.get("instruction", ""),
                                 "output": turn.get("output", ""), "events": turn.get("events", []),
                                 "tool_counts": dict(Counter(calls)), "last_tools": calls[-12:],
                                 "failed_checks": failed_checks,
                                 "rewards": (stage.get("verifier_result") or {}).get("rewards") or {}})
            case["trajectory_events"] = evidence
            feedback = case["feedback"] = dict(case.get("feedback") or {})
            feedback["step_rewards"] = [
                {"step": step["step"], "failed_checks": step["failed_checks"],
                 "tool_counts": step["tool_counts"], **step["rewards"]} for step in evidence
            ]
        cases_path.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
        return result


if __name__ == "__main__":
    sdk.main(GymRollout, config_schema=CONFIG)
