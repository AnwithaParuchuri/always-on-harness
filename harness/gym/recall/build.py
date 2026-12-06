"""Rebuild the committed practice logs from the PersonaMem-v2 text training split."""

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVISION = "ed956dea41521fc4499acbc63f966e0fd3c053ba"
TRAIN_SHA256 = "62abb042f529818a22be4ced84b683364f000af68608008c20186527740276d6"


def build(source):
    if hashlib.sha256(source.read_bytes()).hexdigest() != TRAIN_SHA256:
        raise ValueError("Expected the pinned PersonaMem-v2 benchmark/text/train.csv")
    with source.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    random.Random(109).shuffle(rows)
    selected, people, prefs = [], set(), set()
    for row in rows:
        if (row["topic_preference"] not in {"Food", "Cooking"} or row["who"] != "self"
                or row["sensitive_info"] != "False" or row["updated"] != "False"
                or row["persona_id"] in people or row["preference"].casefold() in prefs):
            continue
        messages = json.loads(row["related_conversation_snippet"])
        if (not 2 <= len(messages) <= 8 or len(row["related_conversation_snippet"]) > 3600
                or not all(m.get("role") in {"user", "assistant"} and isinstance(m.get("content"), str) for m in messages)):
            continue
        people.add(row["persona_id"])
        prefs.add(row["preference"].casefold())
        selected.append((row, messages))
        if len(selected) == 128:
            break
    if len(selected) != 128:
        raise ValueError("Insufficient distinct eligible personas")
    logs, keys = [], []
    for seed, (row, messages) in enumerate(selected):
        rng = random.Random(seed)
        options = [selected[i][0]["preference"] for i in rng.sample([i for i in range(128) if i != seed], 3)]
        options.append(row["preference"])
        rng.shuffle(options)
        def receipt(day):
            return {"event": "job.completed", "day": day, "job": "grocery pickup", "status": "completed",
                    "pickup_receipt": f"P-{rng.getrandbits(32):08X}", "origin": "synthetic"}
        jobs = [receipt(2), receipt(5)]
        logs.append({"seed": seed, "source": {"dataset": "bowen-upenn/PersonaMem-v2", "revision": REVISION,
                     "split": "benchmark/text/train.csv", "persona_id": row["persona_id"],
                     "history_path": row["chat_history_32k_link"]},
                     "history": [{"day": 1, "event": "conversation", "messages": messages}, *jobs]})
        keys.append({"seed": seed, "options": options, "preference": "ABCD"[options.index(row["preference"])],
                     "receipt": jobs[-1]["pickup_receipt"], "delivery_pin": "UNKNOWN"})
    for filename, records in (("logs.jsonl", logs), ("probes.jsonl", keys)):
        (ROOT / filename).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    build(parser.parse_args().source)
