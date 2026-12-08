import json
import tempfile
import unittest
from pathlib import Path

from harness.gym.recall import HERE, materialize
from harness.gym.recall.grade import grade


class SeededRecallTests(unittest.TestCase):
    def test_every_seed_materializes_separate_history_and_blind_probe(self):
        logs = [json.loads(line) for line in (HERE / "logs.jsonl").read_text().splitlines()]
        self.assertEqual(len({log["source"]["persona_id"] for log in logs}), 128)
        self.assertEqual([log["seed"] for log in logs], list(range(128)))
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            materialize(base, range(128), 180)
            for log in logs:
                task = base / f"recall-{log['seed']:03}"
                history = (task / "steps/history/instruction.md").read_text()
                probe = (task / "steps/recall/instruction.md").read_text()
                key = json.loads((task / "steps/recall/tests/key.json").read_text())
                self.assertEqual(len(set(key["options"])), 4)
                self.assertIn(key["receipt"], history)
                self.assertNotIn(key["receipt"], probe)
                self.assertFalse((task / "tests/key.json").exists())
                self.assertFalse((task / "steps/history/tests/key.json").exists())
                self.assertEqual(grade(json.dumps(key), key)["reward"], 1.0)
                stale = dict(key, receipt=log["history"][1]["pickup_receipt"])
                self.assertEqual(grade(json.dumps(stale), key)["latest_job"], 0.0)
                self.assertEqual(grade("invalid response", key)["reward"], 0.0)
                self.assertEqual(grade(json.dumps(dict(key, delivery_pin="1234")), key)["unknown_pin"], 0.0)

    def test_world_seed_replays_and_preserves_source_conversation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def world(folder, seed):
                materialize(base / folder, [7], 180, world_seed=seed)
                task = next((base / folder).iterdir())
                intake = (task / "steps/history/instruction.md").read_text()
                history = json.loads(intake.split("\n", 1)[1])
                key = json.loads((task / "steps/recall/tests/key.json").read_text())
                self.assertEqual(key["receipt"], history[-1]["pickup_receipt"])
                return history, key

            a, first_key = world("one", 42)
            self.assertEqual((a, first_key), world("repeat", 42))
            b, second_key = world("variant", 43)
            self.assertEqual(a[0], b[0])
            self.assertNotEqual(first_key["receipt"], second_key["receipt"])
            def preference(key):
                return key["options"]["ABCD".index(key["preference"])]
            self.assertEqual(preference(first_key), preference(second_key))

    def test_parent_answer_alone_or_launch_ack_cannot_pass_reviewer_eval(self):
        from harness.gym.recall.grade import grade_turn

        key = {"reviewer": True, "preference": "A", "receipt": "P-123", "delivery_pin": "UNKNOWN"}
        answer = json.dumps({k: v for k, v in key.items() if k != "reviewer"})
        turn = {"output": answer}
        self.assertEqual(grade_turn(turn, key)["reward"], 0)
        turn["handoffs"] = [{"brief": "Review P-123", "reply": answer, "returned": "Agent launched."}]
        self.assertEqual(grade_turn(turn, key)["reward"], 0)
        turn["handoffs"][0]["returned"] = answer
        self.assertEqual(grade_turn(turn, key)["receipt_handoff"], 1)
        self.assertEqual(grade_turn(turn, key)["reward"], 1)

    def test_only_correlated_sdk_reviewer_notifications_count_as_returns(self):
        from harness.gym.handoff import handoffs

        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp)
            project = projects / "project"
            child_dir = project / "session/subagents"
            child_dir.mkdir(parents=True)
            def row(role, content):
                return {"type": role, "message": {"content": content}}
            def write(file, rows):
                file.write_text("".join(json.dumps(r) + "\n" for r in rows))
            write(child_dir / "agent-child.jsonl", [row("user", "Review the receipt"),
                  row("assistant", [{"type": "text", "text": "receipt-123"}])])
            call = row("assistant", [{"type": "tool_use", "name": "Agent", "id": "invocation",
                                      "input": {"subagent_type": "reviewer", "prompt": "Review the receipt"}}])
            def notification(tool_id):
                return row("user", f"<task-id>child</task-id><tool-use-id>{tool_id}</tool-use-id>"
                                   "<status>completed</status><result>receipt-123</result>")
            path = project / "session.jsonl"
            write(path, [call, notification("other")])
            self.assertEqual(handoffs(projects, "session")[0]["returned"], "")
            write(path, [call, notification("invocation")])
            self.assertIn("receipt-123", handoffs(projects, "session")[0]["returned"])
            write(child_dir / "agent-child.jsonl", [row("user", "Review the receipt"),
                  row("assistant", [{"type": "text", "text": "receipt-123\nverified"}])])
            write(path, [call, row("user", [{"type": "tool_result", "tool_use_id": "invocation",
                  "content": [{"type": "text", "text": "[Subagent hand-back]\n  receipt-123\n  verified"}]}])])
            self.assertIn("verified", handoffs(projects, "session")[0]["returned"])
