import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Store } from "../gateway/store.mjs";

// Replay original envelopes through the same ingress, queue and checkpoint code as the browser.
export function replay(scenario) {
  const dir = mkdtempSync(join(tmpdir(), "harness-replay-"));
  const start = Date.parse(scenario.start);
  let time = start,
    store = new Store(dir, () => time);
  const session = store.newChat("local").id;
  const decisions = [],
    checks = [],
    executions = [];
  function check(name, actual, expected) {
    checks.push({
      name,
      actual,
      expected,
      pass: JSON.stringify(actual) === JSON.stringify(expected),
    });
  }
  try {
    for (const step of scenario.steps) {
      if (step.advance_days !== undefined) time += step.advance_days * 86400000;
      if (step.restart) {
        store.close();
        store = new Store(dir, () => time);
      }
      if (step.chat) store.enqueue(session, step.chat);
      if (step.event) {
        const outcome = store.ingest("local", step.event.source, step.event);
        decisions.push(outcome.decision);
        check(step.event.id, outcome.decision, step.decision);
      }
      store.tick();
      if (step.interrupt) {
        const task = store.claim();
        check(
          "interrupted subgoal",
          task?.input.job?.step,
          step.interrupt.step,
        );
        continue;
      }
      if (step.turn) {
        const task = store.claim();
        check("turn source", task?.input.event.source, step.turn.source);
        if (!task) continue;
        if (step.turn.prior)
          check(
            "subgoal receives prior outputs",
            task.input.job?.outputs.map((o) => o.output),
            step.turn.prior,
          );
        // Scripted boundary for infrastructure scoring. The normal SDK path is exercised in Harbor and live chat.
        store.complete(task, {
          output: step.turn.output,
          actions: step.turn.actions || [],
          state: task.input.state,
          events: [],
          usage: {},
          sdk_session_id: task.run.id,
        });
        executions.push(task.input.event.source);
      }
    }
    const jobs = store.jobs("local", session);
    check(
      "action terminal states",
      jobs.map((a) => [a.kind, a.status]).sort(),
      scenario.expect.actions.sort(),
    );
    check("delivered turns", executions, scenario.expect.turns);
    check("pending queue", store.claim(), null);
    return {
      mode: "scripted SDK boundary",
      days: (time - start) / 86400000,
      decisions,
      executions,
      checks,
      passed: checks.filter((c) => c.pass).length,
      total: checks.length,
    };
  } finally {
    store.close();
    rmSync(dir, { recursive: true, force: true });
  }
}
if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const path =
    process.argv[2] || new URL("scenarios/late-order.json", import.meta.url);
  const report = replay(JSON.parse(readFileSync(path)));
  console.log(JSON.stringify(report, null, 2));
  if (report.passed !== report.total) process.exitCode = 1;
}
