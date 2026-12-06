import { mkdtempSync, writeFileSync } from "node:fs";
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
    const r = (await api(path)).history.find((r) => r.id === run.id);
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
try {
  if (process.argv.includes("--delegation-only")) {
    const { checkDelegatedContext } = await import("./delegation.mjs");
    await checkDelegatedContext({ app, dir, api, turn, check });
  } else {
    if (!process.argv.includes("--procedure-only")) await checkJobsAndMemory();
    await checkProcedure();
  }
} finally {
  await app.close();
  const report = JSON.stringify(
    {
      mode: "live SDK",
      model: process.env.HARNESS_MODEL || "provider default",
      data_directory: dir,
      checks,
    },
    null,
    2,
  );
  writeFileSync(join(dir, "evaluation.json"), report);
  console.log(report);
}
if (checks.some((c) => !c.pass)) process.exitCode = 1;
