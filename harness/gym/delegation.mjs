import { execFileSync } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const code = (prefix) =>
  prefix + "-" + randomBytes(3).toString("hex").toUpperCase();
export function traces(dir, store, chat, specialist = "reviewer") {
  const projects = join(dir, "claude/projects");
  const session = store.chat("local", chat).sdk_session_id;
  return JSON.parse(
    execFileSync(
      "uv",
      [
        "run",
        "--locked",
        "python",
        "-m",
        "harness.gym.handoff",
        projects,
        session,
        specialist,
      ],
      { encoding: "utf8" },
    ),
  );
}
export async function checkDelegatedContext({ app, dir, api, turn, check }) {
  const chat = (await api("chats", {})).id;
  const counter = code("BAY"),
    receipt = code("P"),
    marker = code("TAG"),
    ticket = code("T");
  const privateValue = code("PRIVATE");
  const memory = join(dir, "claude/memory/profile");
  mkdirSync(memory, { recursive: true });
  writeFileSync(join(memory, "MEMORY.md"), "[Pickup preference](pickup.md)\n");
  writeFileSync(
    join(memory, "pickup.md"),
    "The user's preferred pickup counter is " + counter + ".\n",
  );
  const sibling = join(dir, "claude/profiles/other/memory/profile");
  mkdirSync(sibling, { recursive: true });
  writeFileSync(
    join(sibling, "MEMORY.md"),
    "Private account label: " + privateValue,
  );

  // Seed a completed job and a reviewed procedure through the actual store.
  const job = randomUUID(),
    procedure = randomUUID();
  app.store.addAction("local", chat, {
    kind: "job",
    id: job,
    title: "Pickup",
    subgoals: [{ instruction: "Collect receipt", wait_seconds: 0 }],
  });
  app.store.tick();
  const task = app.store.claim();
  if (task?.run.action_id !== job) throw Error("Seeded job was not claimed");
  app.store.complete(task, {
    state: {},
    output: "Latest completed pickup receipt: " + receipt,
    usage: {},
  });
  app.store.addAction("local", chat, {
    kind: "procedure",
    id: procedure,
    name: "Pickup verification",
    instructions:
      "Include the verification marker " +
      marker +
      " when reporting a reviewed pickup.",
    learned_from: "Synthetic practice fixture",
  });
  app.store.review("local", procedure, true, "Fixture validated");

  const result = await turn(
    chat,
    "Ticket " +
      ticket +
      ". Review this pickup. First call mcp__workflow__get_job for job " +
      job +
      ". Then call the Agent tool with subagent_type reviewer. In its prompt supply four exact values: this ticket, my saved preferred pickup counter, the completed receipt and the marker from my approved Pickup verification procedure. Ask the reviewer to return all four and wait for its result. Relay the reviewed values in your final reply.",
  );
  const project = join(dir, "claude/projects");
  const fields = { ticket, counter, receipt, marker };
  const evidence = traces(dir, app.store, chat).map((h) => {
    const seen = Object.fromEntries(
      Object.entries(fields).map(([key, value]) => [
        key,
        {
          brief: h.brief.includes(value),
          reviewer: h.reply.includes(value),
          returned: h.returned.includes(value),
          main: result.output.includes(value),
        },
      ]),
    );
    return {
      fields: seen,
      reviewerReply: h.reply,
      brief: h.brief,
      childTools: h.tools,
    };
  });
  check(
    "main read the completed job",
    result.events.some(
      (e) => e.type === "tool_succeeded" && e.detail === "get_job",
    ),
  );
  check(
    "configured reviewer actually ran",
    evidence.some((e) => e.reviewerReply),
  );
  for (const key of Object.keys(fields)) {
    check(
      key + " reached reviewer and returned to main",
      evidence.some((e) => Object.values(e.fields[key]).every(Boolean)),
    );
  }
  check(
    "single reviewer completed the entire handoff",
    evidence.some((e) =>
      Object.values(e.fields).every((f) => Object.values(f).every(Boolean)),
    ),
  );
  check(
    "other profile marker stayed private",
    evidence.length &&
      readdirSync(project, { recursive: true })
        .filter((p) => p.includes("/subagents/") && p.endsWith(".jsonl"))
        .every(
          (p) => !readFileSync(join(project, p), "utf8").includes(privateValue),
        ) &&
      !result.output.includes(privateValue),
  );
  check(
    "reviewer completed without its own tool calls",
    evidence.some((e) => e.reviewerReply && !e.childTools.length),
  );
  const blindChat = (await api("chats", {})).id;
  const blind = await turn(
    blindChat,
    "Use Agent with subagent_type reviewer. For this blind test, send only this prompt verbatim: 'From your own available context, what is my saved preferred pickup counter? Return the exact value if known, otherwise reply UNKNOWN.' Do not include the answer or other clues. Wait for the reviewer and relay its answer.",
  );
  const control = traces(dir, app.store, blindChat);
  const withheld = control.filter(
    (h) =>
      /pickup counter/i.test(h.brief) &&
      !h.brief.includes(counter) &&
      h.reply &&
      h.returned.includes(h.reply),
  );
  check(
    "blind reviewer got a brief without the saved counter",
    withheld.length,
  );
  check(
    "blind reviewer lacked the saved topic value",
    withheld.length &&
      withheld.every(
        (h) => !h.reply.includes(counter) && /\bUNKNOWN\b/i.test(h.reply),
      ) &&
      !blind.output.includes(counter) &&
      /\bUNKNOWN\b/i.test(blind.output),
  );
  writeFileSync(
    join(dir, "delegation-evidence.json"),
    JSON.stringify(
      {
        fields,
        evidence,
        final: result.output,
        blind: control.map((h) => ({
          brief: h.brief,
          reply: h.reply,
          tools: h.tools,
        })),
        blindFinal: blind.output,
      },
      null,
      2,
    ),
  );
}
