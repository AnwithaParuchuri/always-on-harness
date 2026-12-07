# Always-on Claude agent harness

Open one chat with **main**. Main can answer, invoke scoped tools, save a watch, schedule a future turn, or design and launch a background job with its own subgoals. The Node gateway owns event delivery, deadlines and durable work. Each turn runs through the Claude Agent SDK in a short-lived Python subprocess. The Harbor adapter calls the same SDK runtime. [Architecture diagram](architecture.html) · [SDK capability checklist](SDK-CHECKLIST.md) · [Harbor and RSIHub](harness/gym/README.md)

## Start practicing

Install Node 22.13+ and uv. Copy [`.env.example`](.env.example) to `.env` to set up a model provider. From this directory run:

```sh
./practice
```

Open **http://127.0.0.1:8080**. For model calls, set `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` in your shell or private `.env`. Each profile uses its own SDK configuration directory. The chat UI, replay and gateway tests run without a provider key. For local Qwen use the model-server command in the [gym guide](harness/gym/README.md#local-qwen-on-apple-silicon) and put these settings in `.env`:

```dotenv
ANTHROPIC_BASE_URL=http://127.0.0.1:8765
ANTHROPIC_AUTH_TOKEN=local
HARNESS_MODEL=qwen-local
HARNESS_TIMEOUT_SECONDS=180
CLAUDE_CODE_MAX_OUTPUT_TOKENS=768
```

### Three interview exercises

1. **Delegation and durable work.** Tell main “Launch a background job. Pick a small grocery basket, calculate its subtotal, then audit the result using the previous output.” Open **Jobs and outputs**. Ask main to retrieve the job by ID. Try a different domain or specify a delay between two subgoals. Each committed step stores its output, run ID and position in the plan. The final step’s reply appears in the original chat.
2. **A proactive watch.** Tell main “Notify me the first time order DD-1001 will arrive after 7 pm.” Wait until the watch appears in the job list. Run `npm run ingest -- orders harness/gym/scenarios/order-feed.ndjson`. The feed includes an on-time update, a late update, its duplicate, and an older update. The four routing decisions are `observed`, `wake`, `duplicate`, `stale`. The feed IDs are stable. For another independent live trial use new event IDs and newer timestamps, or use the isolated replay below.
3. **Cross-session and procedural memory.** Tell main to save a distinctive pickup preference. Start a new chat and ask it to recall the preference. Ask main to propose a procedure learned during a job. Test it on another example, open **Procedural memory**, and record your verdict and evidence. Approved procedures load into subsequent turns for that profile. A procedure approval is a human evaluation. RSIHub measures candidate skills separately on benchmark tasks.

For an opt-in **real-model regression**, run `npm run test:live` with your local or credentialed provider configured. It starts an isolated gateway, asks the model to create a job, restarts between subgoals, checks that main retrieves the output, tests fresh-chat memory, calls the reviewer, and evaluates a proposed procedure before approving it for a new chat. Use `npm run test:live -- --procedure-only` for the procedural-memory exercise alone. It prints the temporary evidence directory. Running against a hosted model uses that provider’s quota.

Practice fresh-chat recall with [128 seeded PersonaMem histories and simulated job logs](harness/gym/README.md#seeded-conversation-and-job-recall). Run the same Harbor seeds with different memory settings and compare field-level scores.

## Verify and evaluate

```sh
npm test
uv run --locked python -m unittest discover -s tests -v
npm run test:browser
npm run replay
uv run --locked python -m harness.gym setup --with-rsi
uv run --locked python -m harness.gym run --task community_household_groupbuy_30d --reference
```

The Chrome UI check uses the default macOS Chrome installation, or `CHROME_BIN`. Replay advances **30 virtual days**, restarts the event store twice, and interrupts an in-flight subgoal. It uses the production scheduler, router and database with scripted SDK results. Harbor runs the source task and verifier in Docker. Omit `--reference` and choose a model to evaluate actual agent actions. Use `--steps 2` for a shorter live episode. Full tasks have 25, 25, or 30 steps. Stop conditions and partial-score behavior are described in the [gym guide](harness/gym/README.md).

The [interview prep audit](specs/interview-prep-audit.md) maps research topics to the work-trial format. The [advanced evaluation guide](docs/agent-evaluation-and-failure-diagnosis.md) walks through a cart fixture, failure diagnosis, and a matched experiment. The [grocery basket specialist design](docs/grocery-basket-specialist.md) describes a configured subagent, a planning skill, and a verified cart write.

## Adapt it to an assignment

| Change | Entry point |
| --- | --- |
| Assistant instructions, selected skills, tools, restricted subagents | [workflows.toml](workflows.toml), under `workflows.main` |
| Reusable procedures authored for an application | [.claude/skills](.claude/skills) |
| Typed application tools and fixtures | [example_tools.py](harness/example_tools.py) |
| Schedule, watch, launch, list, cancel and propose tools | [actions.py](harness/actions.py) |
| Native Claude loop, permissions, compaction, checkpointing and scoped memory | [runtime.py](harness/runtime.py) |
| Event format and prompt construction | [event.schema.json](harness/event.schema.json), [input_event.py](harness/input_event.py) |
| Event routing, matching, durable jobs and recovery | [store.mjs](harness/gateway/store.mjs) |
| Local web gateway, SDK turn process, heartbeat and browsers | [server.mjs](harness/gateway/server.mjs), [chat.html](harness/gateway/chat.html) |
| Live input source contracts | [sources.json](harness/gateway/sources.json) |
| Replay fixture, expected outcomes and grader | [scenarios](harness/gym/scenarios), [replay.mjs](harness/gym/replay.mjs) |
| VibeLife task adapter and RSI candidate bundle | [agent.py](harness/gym/agent.py), [rsi.py](harness/gym/rsi.py) |

### Connect an environment

Set `HARNESS_SOURCES` to the path of a JSON object keyed by source name. Give each source a known `owner` and a `description` telling main the event types, subject identifiers, field names and units. The gateway generates a private per-source token under `HARNESS_DATA_DIR/<source>.token`. Restart after changing the source catalog. Connectors normalize provider payloads to the versioned event schema.

- **Push** JSON to `POST /hooks/<source>` with a source bearer token. Each observation needs a timezone-aware `time`. The gateway binds identity to the credential and routes by watches owned by that profile.
- **Stream** newline-delimited events to `npm run ingest -- <source>` over stdin. Supplying a filename replays a recorded stream through the live endpoint.
- **Poll** a cursor-based HTTP feed with `npm run poll -- <source> <feed-url>`. The feed returns `{"events":[...],"next_cursor":"..."}`. The adapter commits the cursor after the entire page is acknowledged. Configure `HARNESS_FEED_TOKEN` if the upstream requires a bearer token.
- **Simulate** native Harbor instructions, or replay environment events offline with `npm run replay -- scenario.json`. Provider-specific OAuth and mailbox transformations belong in the source adapter.

Delivery identity is `(owner, source, id)`. Older event times for a given owner, source, type and subject are recorded as stale. Equal timestamps follow arrival order. One-shot watches queue a matching turn transactionally. External observations run with tools and memory writes disabled. Chat and authorized scheduled turns use the configured application tools.

### Storage and availability

`.state/harness.sqlite3` holds conversation ownership, SDK checkpoint pointers, runs, traces, latest observations, watches, due times, subgoal results and reviewed procedures. Claude keeps native transcripts and Markdown memory under `.state/claude`. The bounded memory preview follows links from the native index. Set `HARNESS_MEMORY_PREVIEW_CHARS=0` to evaluate SDK index-only recall. Previously created SQLite conversations retain their workflow.

The gateway uses a single SDK worker and yields between subgoals. HTTP submissions, progress reads and deadline admission stay available while a turn is running. The heartbeat defaults to 30 seconds. A closer deadline sets an earlier timer. Neither idle polling nor a heartbeat calls the model. Restart resumes queued work and retries an interrupted background step from its last committed predecessor. An interrupted interactive turn is marked in history. If you add a tool with an external side effect, use a service-side idempotency key before retrying it.

On macOS, stop a foreground gateway before installing the user LaunchAgent. It reads the repo’s private `.env` at startup. Keep the repo at the same path. The local model endpoint has its own lifetime. With rapid-mlx installed in `.gym/model-venv` or at `RAPID_MLX_BIN`, `npm run supervise -- install --qwen` also supervises the local model. Use `status --qwen` or `stop --qwen` to manage it.

```sh
npm run supervise -- install
npm run supervise -- status
npm run supervise -- stop
```

The chat listener binds to loopback. Configure `HARNESS_TOKEN` for the local user or `HARNESS_USER_TOKENS` as a JSON object mapping additional lowercase profile IDs to separate tokens. Enter a token in the browser’s **Profile token** control. Source tokens are independent. Use `HARNESS_DATA_DIR` for a separate practice database. Session transcripts and memory are private local data.

### Model controls

`HARNESS_MODEL`, `HARNESS_FALLBACK_MODEL`, `HARNESS_EFFORT`, `HARNESS_MAX_TURNS`, `HARNESS_TIMEOUT_SECONDS` and `HARNESS_MAX_BUDGET_USD` configure the SDK turn. Budget enforcement and reported costs depend on model/provider support. A local model’s SDK cost estimate is not a charge. Readiness is available at `GET /healthz`. Model access is exercised by sending a turn.
