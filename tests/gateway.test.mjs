import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { gateway } from "../harness/gateway/server.mjs";
import { Store, event } from "../harness/gateway/store.mjs";
import { replay } from "../harness/gym/replay.mjs";

const example = JSON.parse(
  readFileSync(
    new URL("../harness/gym/scenarios/late-order.json", import.meta.url),
  ),
);
const later = (ms) => new Promise((r) => setTimeout(r, ms));
const result = (output = "ok", actions = []) => ({
  state: {},
  output,
  actions,
  events: [],
  sdk_session_id: crypto.randomUUID(),
  usage: {},
});
function directory(t) {
  const dir = mkdtempSync(join(tmpdir(), "event-test-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}
test("30 virtual days, out-of-order stream, two restarts, one notification, durable subgoal outputs", () => {
  const r = replay(example);
  assert.deepEqual(
    r.checks.filter((c) => !c.pass),
    [],
  );
  assert.equal(r.days, 30);
});
test("profile ownership, atomic rollback, review gate, source identity and conflicting redeliveries", (t) => {
  const s = new Store(directory(t));
  t.after(() => s.close());
  const { id } = s.newChat("alice");
  assert.throws(() => s.chat("bob", id), /not found/);
  s.enqueue(
    id,
    event("chat", "chat.message", id, { text: "learn a procedure" }),
  );
  const task = s.claim();
  const candidate = {
    id: "p",
    kind: "procedure",
    name: "Reconcile",
    instructions: "Read the ledger",
    learned_from: "previous trial",
  };
  assert.throws(
    () => s.complete(task, result("ok", [candidate, candidate])),
    /UNIQUE/,
  );
  assert.deepEqual(s.procedures("alice"), []);
  s.complete(task, result("ok", [candidate]));
  assert.throws(() => s.review("bob", "p", true, "tested"));
  s.review("alice", "p", true, "held-out fixture passed");
  const fresh = s.newChat("alice");
  s.enqueue(
    fresh.id,
    event("chat", "chat.message", fresh.id, { text: "continue" }),
  );
  const next = s.claim();
  assert.equal(next.input.procedures[0].body.name, "Reconcile");
  s.complete(next, result("ok", [{ ...candidate, id: "p2", instructions: "Check the receipt" }]));
  s.review("alice", "p2", true, "checked on a separate receipt");
  assert.deepEqual(s.procedures("alice").map((p) => p.status), ["superseded", "approved"]);
  assert.throws(() => s.retire("bob", "p2"));
  s.retire("alice", "p2");
  assert.equal(s.procedures("alice")[1].status, "retired");
  const observation = example.steps.find((x) => x.event).event;
  assert.equal(s.ingest("alice", "orders", observation).decision, "observed");
  assert.throws(
    () =>
      s.ingest("alice", "orders", { ...observation, data: { changed: true } }),
    /Conflicting/,
  );
  assert.throws(() =>
    s.ingest("alice", "orders", { ...observation, source: "timer" }),
  );
});
test("cancel pending or in-flight work and retain committed checkpoints", (t) => {
  const s = new Store(directory(t));
  t.after(() => s.close());
  const { id } = s.newChat("local");
  s.addAction("local", id, {
    id: "j",
    kind: "job",
    subgoals: [{ instruction: "anything", wait_seconds: 0 }],
  });
  s.tick();
  const task = s.claim();
  s.cancel("local", id, "j");
  s.complete(task, result());
  assert.equal(s.jobs("local", id)[0].status, "cancelled");
  assert.equal(s.history("local", id)[0].status, "interrupted");
});
test("browser protocol, source credential, wake on deadline, zero idle turns and results in original chat", async (t) => {
  const dir = directory(t);
  let turns = 0;
  const runTurn = async (input, trace) => {
    turns++;
    trace("test_trace", "accepted");
    const actions =
      input.event.source === "chat"
        ? [
            {
              kind: "timer",
              id: "alarm",
              due_at: new Date(Date.now() + 150).toISOString(),
              instruction: "summarize",
            },
            example.steps[0].turn.actions[0],
          ]
        : [];
    return result(input.event.source, actions);
  };
  const opts = {
    dir,
    heartbeat: 10000,
    runTurn,
    users: { local: "chat-key" },
    sources: {
      orders: { owner: "local", description: "Orders", token: "source-key" },
    },
  };
  let app = gateway(opts),
    port = await app.start(0);
  t.after(() => app.close());
  async function call(path, body, key = "chat-key") {
    return fetch("http://127.0.0.1:" + port + path, {
      method: body ? "POST" : "GET",
      headers: {
        Authorization: "Bearer " + key,
        "Content-Type": "application/json",
      },
      body: body && JSON.stringify(body),
    });
  }
  assert.equal((await call("/")).status, 200);
  assert.equal((await call("/api/chats", null, "bad")).status, 401);
  const { id } = await (await call("/api/chats", {})).json();
  const send = () =>
    call("/api/chats/" + id + "/messages", {
      text: "monitor",
      id: "request-1",
    });
  const first = await (await send()).json();
  assert.deepEqual(await (await send()).json(), first);
  for (let i = 0; i < 100 && turns < 2; i++) await later(10);
  assert.equal(turns, 2);
  const late = example.steps.find((x) => x.decision === "wake").event;
  assert.equal((await call("/hooks/orders", late, "chat-key")).status, 401);
  const hook = () => call("/hooks/orders", late, "source-key");
  assert.equal((await (await hook()).json()).decision, "wake");
  await app.close();
  app = gateway(opts);
  port = await app.start(0);
  assert.equal((await (await hook()).json()).decision, "duplicate");
  const history = (await (await call("/api/chats/" + id)).json()).history;
  assert.deepEqual(
    history.map((r) => r.output),
    ["chat", "timer", "orders"],
  );
  assert(history.every((r) => r.events.some((e) => e.type === "test_trace")));
  assert.equal(turns, 3);
});

test("poll cursor advances only after all events commit and retries are deduplicated", async (t) => {
  const { pollOnce } = await import("../harness/gateway/poll.mjs");
  const { createServer } = await import("node:http");
  const { existsSync } = await import("node:fs");
  const dir = directory(t),
    source = "shipments";
  const app = gateway({
    dir,
    users: {},
    sources: {
      shipments: {
        owner: "local",
        token: "source-token",
        description: "Package updates",
      },
    },
  });
  const port = await app.start(0);
  t.after(() => app.close());
  const good = { ...example.steps.find((s) => s.event).event, source };
  let bad = true;
  const cursors = [];
  const feed = createServer((req, res) => {
    cursors.push(
      new URL(req.url, "http://localhost").searchParams.get("cursor"),
    );
    res.setHeader("Content-Type", "application/json");
    res.end(
      JSON.stringify({
        events: [
          good,
          { ...good, id: "second", source: bad ? "wrong" : source },
        ],
        next_cursor: "two",
      }),
    );
  });
  await new Promise((ok) => feed.listen(0, "127.0.0.1", ok));
  t.after(() => new Promise((ok) => feed.close(ok)));
  const opts = {
    feed: "http://127.0.0.1:" + feed.address().port,
    source,
    base: "http://127.0.0.1:" + port,
    token: "source-token",
    checkpoint: join(dir, "cursor"),
  };
  await assert.rejects(() => pollOnce(opts));
  assert.equal(existsSync(opts.checkpoint), false);
  bad = false;
  await pollOnce(opts);
  await pollOnce(opts);
  assert.deepEqual(cursors, [null, null, "two"]);
  assert.equal(app.store.one("SELECT count(*) AS n FROM inbox").n, 2);
});
