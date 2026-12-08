# Harbor gym

## Grocery specialist on local Qwen

The bundled `grocery-research` episode uses the production `main` workflow and its project skill. Harbor supplies two shopper messages. First main delegates a price comparison and returns its findings. The shopper then selects a basket for main to save. The verifier checks the child transcript, retrieval coverage, both quoted outcomes and the final cart. The web gateway evaluation and Harbor use the same task instructions and verifier.

Start the [local Qwen server](#local-qwen-on-apple-silicon), export its model and endpoint settings in your shell, then run:

```bash
uv run --locked python -m harness.gym run --task grocery-research \
  --model qwen-local --max-turns 12 --step-timeout 540
```

The [task](scenarios/grocery-research/task.toml) ships in the repository. Install Harbor using the setup command below. Each run writes its score and per-step traces under `.gym/jobs`. For the same episode through the chat gateway, run `HARNESS_TIMEOUT_SECONDS=540 npm run test:live -- --grocery-only`.

## VibeLifeBench

Harbor runs the original VibeLifeBench tasks in Docker and supplies their mock services to `GymAgent`. The adapter invokes the same `ClaudeRuntime` used by the chat gateway. Two registered tools let the model discover and call the original mock services through MCP as needed. Each Harbor step starts a fresh conversation against the persistent workspace and mock services. The adapter wraps each step in the shared event envelope and saves it with the trace. The original world and verifier control simulated dates and task scoring. The event-routing replay separately exercises deduplication, restart and virtual-time scheduling through the live gateway store. The adapter records Claude's messages and tool calls in Harbor's trajectory format so the original verifier can read them.

| Task | Steps | Workflow |
| --- | ---: | --- |
| `community_household_groupbuy_30d` | 25 | Substitution consent, fulfillment, pickup, and refunds |
| `camping_trip_procure_30d` | 25 | Inventory, coupons, scheduling, and delivery |
| `food_safety_dispute_33d` | 30 | Post-order complaints, evidence, and escalation |

Setup fetches these three tasks at [VibeLifeBench revision `e55744876a49`](https://github.com/evolvent-ai/VibeLifeBench/tree/e55744876a4928fa36772f64952bbe3581ed16ca/harbor) into the ignored `harness/gym/tasks/` directory. The benchmark publisher supplies the terms of use. [VibeLifeBench terms](https://github.com/evolvent-ai/VibeLifeBench#license)

## Run one event without credentials

Run from the project root with Git, [uv](https://docs.astral.sh/uv/), and Docker installed. `setup` uses Python 3.12 for Harbor, installs it in `.gym/harbor-venv`, and can be rerun after an interrupted download. Start Docker before running the evaluation.

```bash
uv run --locked python -m harness.gym setup
uv run --locked python -m harness.gym list
uv run --locked python -m harness.gym run \
  --task community_household_groupbuy_30d --opening-step --reference
```

The Oracle executes the task's original scripted solution. The opening verifier awards **3.5 / 3.5 opening points** for this example. Harbor's summary displays that score as **0.0264** because the verifier divides opening points by the full episode's 132.5 points. Check `.gym/jobs/<job>/gym-report.md` for the run summary and the trial's `steps/event-000/verifier/checks.json` for the opening-stage points.

## Run the Claude SDK agent

Set `ANTHROPIC_API_KEY` in your terminal and choose a model available to that key with `--model` or `HARNESS_MODEL`. With the SDK's default model, the first-event command is:

```bash
uv run --locked python -m harness.gym run \
  --task community_household_groupbuy_30d --opening-step --max-turns 12 --step-timeout 180
```

Omit `--opening-step` to run the full episode. Omit `--task` to run all three tasks. Harbor runs them sequentially and writes `gym-report.json` with per-step rewards, tool traces when available, and timeout information.

### Local Qwen on Apple Silicon

Start the model server in a separate terminal. The first launch downloads the checkpoint. Subsequent launches can use the local cache.

```bash
RAPID_MLX_TELEMETRY=0 uvx --python 3.12 --from rapid-mlx==1.1.5 rapid-mlx \
  serve mlx-community/Qwen3-4B-Instruct-2507-4bit \
  --served-model-name qwen-local --host 127.0.0.1 --port 8765 \
  --trusted-hosts host.docker.internal --max-concurrent-requests 1 --cache-memory-mb 1024 --no-thinking
```

Point the gym at Qwen's local endpoint from your evaluation terminal.

```bash
unset ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN
export ANTHROPIC_BASE_URL=http://127.0.0.1:8765
export ANTHROPIC_AUTH_TOKEN=local
export HARNESS_MODEL=qwen-local
export CLAUDE_CODE_MAX_OUTPUT_TOKENS=768
uv run --locked python -m harness.gym run \
  --task community_household_groupbuy_30d --opening-step --max-turns 12 --step-timeout 180
```

## RSIHub

Install the pinned [RSIHub checkout](https://github.com/simple-agent-lab/RSIHub/tree/0b74ebe8b5a710fffd22d3b9ccbc7e9177bb6062) with `setup --with-rsi`. It uses its own environment because upstream RSIHub pins Harbor 0.18.0. The standalone gym uses Harbor 0.27.0. The recipe snapshots the same harness and three tasks and assigns one task each to train, gate, and sealed. Each run belongs in a new recipe directory and experiment workspace.

```bash
uv run --locked python -m harness.gym setup --with-rsi
uv run --locked python -m harness.gym rsi-prepare \
  --model qwen-local --opening-steps --max-turns 12 --step-timeout 180 --out .gym/new-recipe
RSIHub/.venv/bin/evolve recipe check .gym/new-recipe/evolve.yaml
```

This recipe uses the stock Codex proposer to edit `target/prompt.md`. To run it, configure the mutation runner and the evaluator model's credentials according to the [RSIHub GEPA recipe](https://github.com/simple-agent-lab/RSIHub/blob/main/recipes/gepa/README.md). `recipe check` can run before either model is configured.

### Reproduce the GPT skill pilot

The pilot used GPT‑6.2 Sol with high reasoning effort through a local LiteLLM gateway. In the gateway terminal, set `OPENAI_API_KEY` to a project key with model access and `LITELLM_MASTER_KEY` to a separate local token beginning with `sk-`. Save this as `.gym/gateway.yaml` after setup.

```yaml
model_list:
  - model_name: gpt-6.2-sol
    litellm_params:
      model: openai/gpt-6.2-sol
      api_key: os.environ/OPENAI_API_KEY
      reasoning_effort: high
      store: false
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
litellm_settings:
  drop_params: true
  num_retries: 0
  request_timeout: 100
```

```bash
LITELLM_TELEMETRY=False LITELLM_LOCAL_MODEL_COST_MAP=True \
  uvx --python 3.12 --from 'litellm[proxy]==1.112.2' litellm \
  --config .gym/gateway.yaml --host 127.0.0.1 --port 8759
```

In the evaluation terminal, set `ANTHROPIC_AUTH_TOKEN` to the gateway's local token. The gateway holds the OpenAI project key. RSIHub uses a placeholder OpenAI key to resolve its runtime, while the Claude SDK and GEPA proposer authenticate to the gateway with the local token.

```bash
unset ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN
export ANTHROPIC_BASE_URL=http://127.0.0.1:8759
export OPENAI_API_KEY=local-gateway
export OPENAI_BASE_URL="$ANTHROPIC_BASE_URL/v1"
export CLAUDE_CODE_MAX_OUTPUT_TOKENS=768
export EVOLVE_HOME="$PWD/.gym/rsihub-state"
export PATH="$PWD/RSIHub/.venv/bin:$PATH"

uv run --locked python -m harness.gym rsi-prepare \
  --model gpt-6.2-sol --opening-steps --max-turns 12 --step-timeout 180 \
  --skill-proposer "$OPENAI_BASE_URL" --out .gym/skill-recipe
evolve init .gym/skill-experiment --recipe-path "$PWD/.gym/skill-recipe/evolve.yaml"
evolve run .gym/skill-experiment --max-generations 1
```

The recipe starts from an empty skill and allows GEPA to change just that skill. It reevaluates the proposal on the same development event before admitting it to held-out evaluation. Read `archive.jsonl` for the outcome and `runs/gen-1/validate/comparison.json` for the paired scores. Use `verifier/checks.json` for opening-stage points. Omit `--opening-steps` to evaluate full episodes.

## Evaluate memory, long horizons and durable jobs

The original simulation keeps its workspace and mock services across steps. During an episode, `--memory-mode workspace` uses those original resources. `native` adds a trial-local Claude memory directory. `native-preview` additionally loads a bounded preview of indexed notes. Use a fresh job directory for each configuration, fix the model and budgets, and compare identical task steps. Repeated trials are needed to estimate model variance.

```sh
uv run --locked python -m harness.gym run --model qwen-local --task community_household_groupbuy_30d --steps 3 --memory-mode workspace --job-name memory-a
uv run --locked python -m harness.gym run --model qwen-local --task community_household_groupbuy_30d --steps 3 --memory-mode native-preview --job-name memory-b
uv run --locked python -m harness.gym compare .gym/jobs/memory-a .gym/jobs/memory-b
uv run --locked python -m harness.gym export-rollouts .gym/jobs/memory-b .gym/memory-b.jsonl
```

The export preserves input events, ATIF model/tool trajectories, original step verifier rewards and prompt digests. Rewards reflect the benchmark’s scoring horizon. This JSONL provides training data for subsequent post-training experiments. Trainer-specific tokenization, rollout policy and weight updates are separate steps.

For job durability, `npm run replay` uses the production event store with virtual time and fixed SDK outputs. `npm run test:live` exercises actual agent-authored subgoals, restart recovery, retrieval of prior outputs, memory and delegation through the local gateway. Both can run independently of Docker.

## Seeded conversation and job recall

The bundled practice set contains **128 independent logs** (seeds 0–127), each from a different synthetic PersonaMem-v2 user. A log has a food or cooking conversation excerpt and two synthetic, completed grocery pickup jobs with different receipt codes. The archive is a historical snapshot supplied to the model in the first step. It does not create jobs in your live chat database. [Browse the logs](recall/logs.jsonl) · [Dataset source and reproduction](recall/README.md)

Each seed materializes as a two-step Harbor task in its own Docker environment. In **history**, the agent sees the archive once and is asked to preserve it. In **recall**, the same harness starts a fresh SDK session with a blind question. The probe asks for the expressed preference among four shuffled options, the most recent job receipt in free text, and a delivery PIN that was never supplied. The verifier scores the final JSON answer. Reward is the mean of preference and receipt accuracy; the unknown-PIN and JSON-format checks are reported separately. This tests prompted memory formation and later recall.

From the repo root with Docker and the model endpoint running, load the local provider settings and run:

```sh
uv run --locked --env-file .env python -m harness.gym recall --seed 7 --seed 8 --model qwen-local --memory-mode native-preview --step-timeout 180 --job-name recall-practice-a
uv run --locked --env-file .env python -m harness.gym recall --seed 7 --seed 8 --model qwen-local --memory-mode none --step-timeout 180 --job-name recall-practice-b
uv run --locked python -m harness.gym compare .gym/jobs/recall-practice-b .gym/jobs/recall-practice-a
```

Each run needs a fresh job name (omit it to generate one). Repeat `--seed` for each desired log, or use `--all-seeds` for the full serial evaluation. Reusing a seed fixes the persona excerpt, job outcomes, answer choices, and grading key. To keep that same conversation and vary the simulated world, supply an independent unsigned 32-bit seed, for example `--seed 7 --world-seed 42`. This regenerates both receipts, shuffles the options and updates the private grading key. Neither seed fixes model sampling. The `none` control has no memory or workspace tools. `native` enables episode-scoped Claude memory, `native-preview` adds the linked-note preview, and `workspace` permits a scratch file between sessions. For native modes the agent can only read and edit its own memory Markdown. The answer key is delivered to Harbor's verifier after the recall turn. Use the same seeds and budgets when comparing policies.

### Test the return from a native subagent

Add `--reviewer` to **recall** to delegate the fresh-session question to the same reviewer definition used by chat. Harbor retains the memory-writing and recall steps. The verifier matches the parent's SDK delegation to the child transcript, the child's final answer and the SDK return. A correct central answer alone earns zero on this variant. The JSON report records `reviewer_returned`, `receipt_handoff` and `joint_handoff` alongside the ordinary recall fields. The result includes model behavior during memory formation and during the delegation.

```sh
uv run --locked --env-file .env python -m harness.gym recall --seed 7 --world-seed 42 --reviewer --model qwen-local --memory-mode native-preview --step-timeout 220
```

For a controlled test of the **actual chat gateway**, run `npm run test:live -- --delegation-only`. This fixture seeds one native memory topic, a completed job and an approved procedure in an isolated profile. The current request contributes a fourth randomized value. The check follows each value from main's brief through the reviewer's reply, the return message and main's final reply. A second chat withholds the saved counter from the brief to measure what the reviewer can recover independently. The JSON evidence file includes only synthetic practice values. The test uses the configured model.
