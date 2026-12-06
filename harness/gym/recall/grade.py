"""Harbor verifier for the seeded recall step. Grade only the final model answer."""

import json
import re
from pathlib import Path


def grade(output, key):
    raw = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", output, re.I | re.S)
    try:
        answer = json.loads(raw.group(1) if raw else output)
    except ValueError:
        answer = None
    valid = isinstance(answer, dict)
    def matches(field):
        value = answer.get(field) if valid else None
        return float(isinstance(value, str) and value.strip().upper() == key[field])
    preference, receipt = matches("preference"), matches("receipt")
    return {"reward": (preference + receipt) / 2, "preference": preference, "latest_job": receipt,
            "unknown_pin": matches("delivery_pin"), "json_object": float(valid)}


def grade_turn(turn, expected):
    rewards = grade(turn["output"], expected)
    if not expected.get("reviewer"):
        return rewards
    chains = [h for h in turn.get("handoffs", []) if h["reply"] and h["reply"] in h["returned"]]
    rewards["reviewer_returned"] = float(bool(chains))
    joint = []
    receipt_handoff = False
    for h in chains:
        child = grade(h["reply"], expected)
        receipt_correct = bool(child["latest_job"] and rewards["latest_job"])
        preference_correct = bool(child["preference"] and rewards["preference"])
        receipt_handoff |= receipt_correct and expected["receipt"] in h["brief"]
        joint.append((receipt_correct + preference_correct) / 2)
    rewards["receipt_handoff"] = float(receipt_handoff)
    rewards["joint_handoff"] = max(joint, default=0.0)
    rewards["reward"] = rewards["joint_handoff"]
    return rewards


if __name__ == "__main__":
    turn = json.loads(Path("/logs/agent/harness-turn.json").read_text())
    key = Path("/tests/key.json")
    if key.is_file():
        expected = json.loads(key.read_text())
        rewards = grade_turn(turn, expected)
    else:
        rewards = {"reward": float(bool(turn["output"]) and not any(
            e["event"] == "step_timeout" for e in turn["events"]))}
    Path("/logs/verifier/reward.json").write_text(json.dumps(rewards))
