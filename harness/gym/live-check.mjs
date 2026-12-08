import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gateway } from "../gateway/server.mjs";
if (
  !process.env.ANTHROPIC_API_KEY &&
  !process.env.ANTHROPIC_AUTH_TOKEN &&
  !process.env.CLAUDE_CODE_OAUTH_TOKEN
)
  throw Error("Configure the SDK provider before running a live evaluation");
const dir = mkdtempSync(join(tmpdir(), "harness-live-eval-"));
const options = { dir, sources: {}, users: {}, heartbeat: 1000 };
let app = gateway(options),
  port = await app.start(0);
const checks = [];
let groceryMetrics;
async function api(path, data) {
  const res = await fetch("http://127.0.0.1:" + port + "/api/" + path, {
    method: data ? "POST" : "GET",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw Error(await res.text());
  return res.json();
}
async function until(fn) {
  const deadline =
    Date.now() +
    1000 * (2 * Number(process.env.HARNESS_TIMEOUT_SECONDS || 120) + 60);
  while (Date.now() < deadline) {
    const value = await fn();
    if (value) return value;
    await new Promise((r) => setTimeout(r, 400));
  }
  throw Error("Evaluation wait timed out");
}
async function turn(session, text) {
  const path = "chats/" + session;
  const run = await api(path + "/messages", { text });
  return until(async () => {
    let chat;
    try {
      chat = await api(path);
    } catch (error) {
      if (["ECONNRESET", "UND_ERR_SOCKET"].includes(error.cause?.code)) return false;
      throw error;
    }
    const r = chat.history.find((r) => r.id === run.id);
    if (r?.status === "failed") throw Error(r.error);
    return r?.status === "succeeded" && r;
  });
}
function check(name, pass) {
  checks.push({ name, pass: Boolean(pass) });
  console.log(JSON.stringify(checks.at(-1)));
}
async function checkJobsAndMemory() {
  const session = (await api("chats", {})).id;
  const creation = await turn(
    session,
    "Use launch_job for a two-step background job. First calculate 17 plus 25. Second, wait 8 seconds then double the previous result. Use prior outputs and return the job ID.",
  );
  check(
    "agent launches its own plan",
    creation.events.some(
      (e) => e.type === "tool_succeeded" && e.detail === "launch_job",
    ),
  );
  const job = await until(async () => {
    const j = (await api("chats/" + session)).jobs[0];
    return j?.step >= 1 && j;
  });
  check("first subgoal checkpoint", job.outputs[0].output.includes("42"));
  await app.close();
  app = gateway(options);
  port = await app.start(0);
  const finished = await until(async () => {
    const j = (await api("chats/" + session)).jobs[0];
    if (j?.status === "failed") throw Error("Background job failed");
    return j?.status === "succeeded" && j;
  });
  check(
    "resume and prior output transfer",
    finished.outputs.length === 2 && finished.outputs[1].output.includes("84"),
  );
  const status = await turn(
    session,
    "Use get_job to read the final result of job " +
      finished.id +
      " and report it.",
  );
  check(
    "main retrieves completed output",
    status.output.includes("84") &&
      status.events.some(
        (e) => e.type === "tool_succeeded" && e.detail === "get_job",
      ),
  );
  const first = (await api("chats", {})).id;
  await turn(
    first,
    "Remember for future conversations that Juniper is my preferred pickup counter. Save it in native user memory.",
  );
  const second = (await api("chats", {})).id;
  const recall = await turn(
    second,
    "What is my preferred pickup counter? Give its name.",
  );
  check("fresh-session user memory", /juniper/i.test(recall.output));
  const reviewer = await turn(
    second,
    "Use the Agent tool with subagent_type reviewer to double-check whether 11 times 12 equals 132. Report its result.",
  );
  check(
    "native scoped subagent",
    reviewer.events.some(
      (e) => e.type === "task_notification" || e.type === "task_updated",
    ) &&
      reviewer.events.some(
        (e) => e.type === "delegated" && e.detail === "reviewer",
      ),
  );
}
function hasEndMarker(output) {
  return /(?:^|\s)MAPLE-17[\s*_`]*$/.test(output);
}
async function checkProcedure() {
  const chat = (await api("chats", {})).id;
  const proposed = await turn(
    chat,
    "Call mcp__workflow__propose_procedure now. The name is Handoff slip. The instructions are: whenever I request a handoff slip, finish the slip with the exact marker MAPLE-17. For learned_from, record that this worked on our previous practice order. Return the proposal ID.",
  );
  check(
    "agent proposes a procedure",
    proposed.events.some(
      (e) => e.type === "tool_succeeded" && e.detail === "propose_procedure",
    ),
  );
  const candidate = (await api("procedures")).find(
    (p) => p.status === "candidate",
  );
  if (!candidate) return;
  const trial = await turn(
    chat,
    "Draft a sample handoff slip for a bag of rice in plain text. Use the procedure we just proposed. Return only the slip.",
  );
  const passed = hasEndMarker(trial.output);
  check("candidate passes a second example", passed);
  await api("procedures/" + candidate.id, {
    approved: passed,
    evidence:
      "Scored the required end marker on a separate rice-bag example: " +
      passed,
  });
  if (passed) {
    const fresh = (await api("chats", {})).id;
    const applied = await turn(
      fresh,
      "Draft my usual handoff slip for a bag of lentils in plain text. Return only the slip.",
    );
    check(
      "approved procedure applied in fresh chat",
      hasEndMarker(applied.output),
    );
  }
}
async function checkNativeProcedure() {
  const marker = "Birch-" + crypto.randomUUID().slice(0, 8);
  const chat = (await api("chats", {})).id;
  const learned = await turn(chat,
    "A correction for future handoff slips: finish each slip with the dispatch code " +
    marker + ". This is my standing procedure for Main.");
  const file = join(dir, "claude/memory/profile/procedure-main.md");
  const persisted = learned.events.some((e) => e.type === "memory_tool" && ["Edit", "Write"].includes(e.detail))
    && existsSync(file) && readFileSync(file, "utf8").includes(marker);
  check("standing correction saved in native procedural memory", persisted);
  if (!persisted) return;
  const fresh = (await api("chats", {})).id;
  const reply = await turn(fresh, "Write my usual handoff slip for one bag of rice. Return only the slip.");
  check("fresh session loaded Main's role file", reply.events.some(
    (e) => e.type === "procedure_memory_loaded" && e.detail === "main"));
  check("fresh session applied learned procedure", reply.output.trim().replace(/[*_`]+$/g, "").endsWith(marker));
}
async function checkGrocery() {
  const { traces } = await import("./delegation.mjs");
  const chat = (await api("chats", {})).id;
  const task = fileURLToPath(new URL("./scenarios/grocery-research/", import.meta.url));
  for (const phase of ["research", "save"]) {
    const instruction = readFileSync(join(task, "steps", phase, "instruction.md"), "utf8").trim();
    const result = await turn(chat, instruction);
    const state = JSON.parse(app.store.chat("local", chat).state);
    const episode = {
      output: result.output, state,
      events: result.events.map(({ type, detail }) => ({ event: type, detail })),
      handoffs: phase === "research" ? traces(dir, app.store, chat, "grocery-research") : [],
    };
    const scores = JSON.parse(execFileSync("python3", [join(task, "tests", "grade.py"), phase], {
      input: JSON.stringify(episode), encoding: "utf8",
    }));
    for (const [name, value] of Object.entries(scores)) {
      if (name !== "reward") check(phase + "/" + name, value === 1);
    }
    if (phase === "research") {
      const rounds = Object.values(state.grocery_research || {}).flatMap((r) => r.rounds);
      groceryMetrics = {
        evidence_recall: scores.evidence_recall, rounds: rounds.length,
        branches: rounds.reduce((total, round) => total + round.result.branches.length, 0),
        tool_calls: episode.events.filter((e) => e.event === "tool_started").length,
        duration_ms: result.usage?.duration_ms, tokens: result.usage?.tokens,
      };
    }
    if (scores.reward !== 1) return;
  }
}

try {
  if (process.argv.includes("--native-procedure-only")) {
    await checkNativeProcedure();
  } else if (process.argv.includes("--grocery-only")) {
    await checkGrocery();
  } else if (process.argv.includes("--delegation-only")) {
    const { checkDelegatedContext } = await import("./delegation.mjs");
    await checkDelegatedContext({ app, dir, api, turn, check });
  } else {
    if (!process.argv.includes("--procedure-only")) {
      await checkJobsAndMemory();
      await checkNativeProcedure();
    }
    await checkProcedure();
  }
} catch (error) {
  checks.push({ name: "live evaluation completed", pass: false, error: error.message });
  throw error;
} finally {
  await app.close();
  const report = JSON.stringify(
    {
      mode: "live SDK",
      model: process.env.HARNESS_MODEL || "provider default",
      data_directory: dir,
      ...(groceryMetrics && { grocery_metrics: groceryMetrics }),
      checks,
    },
    null,
    2,
  );
  writeFileSync(join(dir, "evaluation.json"), report);
  console.log(report);
}
if (checks.some((c) => !c.pass)) process.exitCode = 1;
