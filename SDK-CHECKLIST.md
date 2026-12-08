# Harness component checklist

The template uses the Python Claude Agent SDK pinned in `uv.lock` (0.2.179). The SDK invokes its bundled Claude Code executable. Changing `HARNESS_MODEL` changes inference and can change tool-use quality. The gateway, event contract, and gym stay the same. [Anthropic SDK overview](https://code.claude.com/docs/en/agent-sdk/overview) · [Python reference](https://code.claude.com/docs/en/agent-sdk/python)

| Component | Implementation and how to check it |
| --- | --- |
| One assistant, one execution loop | `workflows.main` selects skills, MCP tools, subagents and memory. `ClaudeRuntime.run` uses SDK `query` for both chat and Harbor. |
| Chat, reconnect and progress | Browser submissions are idempotent. Reopening the same chat restores messages, turn statuses, streamed text and SDK events from SQLite. `npm run test:browser` drives Chrome. |
| Event sources | Authenticated webhook, NDJSON stream, cursor-based HTTP poller, chat, timers, job steps and Harbor instructions. `event.schema.json` is shared by Node and Python. |
| Routing and admission | Owner and source identity, event deduplication, latest event time per subject, one-shot predicates, serialized commits, and one originating conversation per delivery. `npm run replay` exercises the decisions. |
| Always-on execution | Node gateway, persistent FIFO, due-time timer, idle heartbeat, readiness endpoint and macOS launchd supervision. Compose supplies an alternative deployment. |
| Durable subgoals | `launch_job` accepts an agent-authored list and optional waits. Every subgoal gets its plan and committed prior outputs. `get_job` retrieves results, and `cancel_job` stops remaining work. Outputs, timing, status and run IDs are stored in SQLite. The UI displays them in the original conversation. |
| Native session storage | SDK transcripts per profile. A successful interactive turn atomically advances the checkpoint and application state. A resumed turn forks the committed checkpoint. Job steps use fresh SDK contexts and explicit persisted outputs. [Sessions](https://code.claude.com/docs/en/agent-sdk/sessions) |
| Cross-session memory | Claude owns the native memory directory, index and topic files. The runtime can expand linked notes under a bounded character budget to assist recall on small models. Files are limited to the user’s memory scope. |
| Procedural memory | The agent learns profile routines from standing corrections or repeated observed outcomes with native memory tools. Main and each specialist load their role-specific Markdown note within the memory budget. Explicitly proposed procedures also support human review and retirement in SQLite. |
| Context compaction | Claude Code compacts when context pressure warrants it. The runtime records `compact_boundary` as `context_compacted`. A short smoke test generally will not cross a real compaction boundary. [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) |
| Native planning and delegation | SDK `TaskCreate/Get/Update/List` support in-session planning. Named `AgentDefinition` entries use parent-approved tool subsets, scoped permission rules and a pre-tool guard. The reviewer ships with an empty tool list. Main supplies the relevant evidence in its delegation prompt and receives the child’s final result. The chat fixture `npm run test:live -- --delegation-only` checks the brief, child transcript, SDK return and final answer across profile, job, procedure and current-turn context. Native task start/progress/update/notification messages are traced when emitted. [Task tracking](https://code.claude.com/docs/en/agent-sdk/todo-tracking) · [Subagents](https://code.claude.com/docs/en/agent-sdk/subagents) |
| Tool catalog | SDK `create_sdk_mcp_server` exposes typed Pydantic tools. Harbor additionally bridges the benchmark’s upstream MCP services through discovery and invocation. Source-specific tools and instructions are configurable. |
| Execution controls | Explicit built-ins and MCP allowlists, strict MCP configuration, scoped hooks, `dontAsk` permissions, configurable turn/time/cost limits, model, fallback and effort. External observations have no application tools. |
| Output and telemetry | SDK result, optional JSON Schema output, text deltas, usage, reported cost, elapsed time, tool events, memory events and task activity are available in history. [Streaming](https://code.claude.com/docs/en/agent-sdk/streaming-output) |
| Evaluation and RSI | Harbor controls the simulated world, step order and reward. A separate event replay uses the live router and virtual time. RSIHub proposes changes to a candidate prompt or skill and evaluates with Harbor. Inspect per-step rewards, tools, timeouts and turn limits in the gym report. |

## Full preset versus the interview profile

The installed SDK’s startup inventory on this Mac for the full Claude Code preset and model ID `qwen-local` returned 22 tool names. The bundled Claude Code version was 2.1.319. Tool inventories vary with model, platform, version and mode. For example, Anthropic lists `Grep` and `Glob` for supported configurations and documents that macOS normally uses shell search. [Claude Code tool reference](https://code.claude.com/docs/en/tools-reference#glob-tool-behavior)

| Group | Full preset observed here |
| --- | --- |
| Files, shell, worktrees | `Read`, `Write`, `Edit`, `NotebookEdit`, `Bash`, `EnterWorktree`, `ExitWorktree` |
| Agents and coordination | `Task`, `ListAgents`, `SendMessage`, `ReportFindings`, `TaskStop`, `Workflow` |
| Scheduling and monitoring | `CronCreate`, `CronDelete`, `CronList`, `ScheduleWakeup`, `Monitor` |
| Skills, discovery and web | `Skill`, `ToolSearch`, `WebFetch`, `WebSearch` |

Set `tool_preset = "claude_code"` in `workflows.main` to request the native preset on a trusted practice machine. The default is `scoped`. This selects tool availability while retaining permission rules and the memory file guard. Incoming external observations always use the scoped profile with application tools disabled. Find the actual inventory of each new turn under **Turn details → sdk_tools**.

The practice profile passes an explicit built-in tool list to `ClaudeAgentOptions.tools`. The SDK’s `allowed_tools` option controls automatic permission grants. Main explicitly opts in to the four task-tracking tools on Qwen. Skills are selected in TOML. Local Claude Code sessions support native auto memory by default. Self-hosted session defaults can differ. Main explicitly enables scoped auto memory, and external observation turns disable it. The native index is `MEMORY.md`. The model decides which standing preferences to write and which topic files to read. Our additional preview of linked notes defaults to 6,000 characters. Set `HARNESS_MEMORY_PREVIEW_CHARS=0` to evaluate native recall alone. [Tool catalog](https://code.claude.com/docs/en/tools-reference) · [Memory behavior](https://code.claude.com/docs/en/memory#enable-or-disable-auto-memory)

## Other SDK surfaces considered

| SDK surface | When to select it |
| --- | --- |
| `ClaudeSDKClient`, live interrupt, permission callbacks and MCP server controls | Useful for a continuously connected interactive SDK subprocess. This template uses a bounded SDK subprocess per turn, polls durable history, and cancels future job work at the gateway. |
| External `session_store` and file checkpoint rewind | Multi-host transcript storage and restoring edited files are separate deployment choices. The template stores local SDK transcripts and checkpoints application state on successful turns. |
| Project instructions, skills, plugins, hooks and dynamic workflows | Project settings and the allowlisted skills are enabled. A plugin, additional runtime, arbitrary script workflow or unrestricted built-in tool changes the execution surface and should be explicitly selected for the assignment. [Claude Code features](https://code.claude.com/docs/en/agent-sdk/claude-code-features) |
| Permission prompts, execution sandbox, shell, browser, web search and filesystem tools | The chat defaults to fixture tools and guarded memory files. Harbor runs sandboxed task containers with a guarded workspace. Human review in chat is available for explicitly submitted procedures. Interactive approval for arbitrary new real-world actions requires an application integration. |
| Background native subagents, agent teams and SDK cron | Scoped SDK subagents can contribute to a turn. Cross-restart job orchestration lives in the gateway. Claude Code teams and CLI session-local automation have different lifetime and availability constraints. |
| Manual branching, rewind, structured outputs and model controls | Resume/fork and optional workflow JSON Schema are wired. Per-message rewind, custom reasoning budgets, distributed telemetry exporters, and runtime model switching are available extension points. |
| Post-training | RSI changes prompts or skills. The gym exports input events, ATIF trajectories, model outputs and original verifier rewards with <code>export-rollouts</code>. A managed GPU trainer and paid optimization runs are separate from the always-on runtime. |
