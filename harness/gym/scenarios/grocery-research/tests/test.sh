#!/bin/sh
set -eu
mkdir -p /logs/verifier
python /tests/grade.py "$GROCERY_PHASE" < /logs/agent/harness-turn.json > /logs/verifier/reward.json
