import { DatabaseSync } from "node:sqlite";
import { randomUUID } from "node:crypto";
import { readFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import Ajv from "ajv";
import addFormats from "ajv-formats";

const ajv = new Ajv();
addFormats(ajv);
const validate = ajv.compile(
  JSON.parse(readFileSync(new URL("../event.schema.json", import.meta.url))),
);
export const internal = new Set(["chat", "timer", "job", "harbor"]);
export class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}
function matches(rule, data) {
  if (!rule.field) return true;
  if (!Object.hasOwn(data, rule.field)) return false;
  const actual = data[rule.field];
  if (rule.op === "eq") return actual === rule.value;
  if (typeof actual !== "number" || typeof rule.value !== "number")
    return false;
  return rule.op === "gt" ? actual > rule.value : actual < rule.value;
}
export function event(source, type, subject, data, id = randomUUID()) {
  return { version: 1, source, type, subject, data, id };
}

export class Store {
  constructor(dir, clock = Date.now) {
    this.clock = clock;
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    // A separate SQLite writer lock lives exactly as long as this gateway process.
    this.lock = new DatabaseSync(join(dir, "gateway.lock.sqlite"));
    this.lock.exec("BEGIN EXCLUSIVE");
    this.db = new DatabaseSync(join(dir, "harness.sqlite3"));
    this.db.exec(`
      PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
      CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,workflow TEXT NOT NULL,owner_id TEXT DEFAULT 'local',sdk_session_id TEXT,state TEXT DEFAULT '{}',created_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,session_id TEXT REFERENCES sessions(id),prompt TEXT NOT NULL,idempotency_key TEXT,status TEXT NOT NULL,output TEXT,structured_output TEXT,error TEXT,usage TEXT,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,UNIQUE(session_id,idempotency_key));
      CREATE TABLE IF NOT EXISTS events(run_id TEXT REFERENCES runs(id),type TEXT,detail TEXT,created_at TEXT);
      CREATE TABLE IF NOT EXISTS inbox(owner TEXT,source TEXT,id TEXT,body TEXT,decision TEXT,PRIMARY KEY(owner,source,id));
      CREATE TABLE IF NOT EXISTS latest(owner TEXT,source TEXT,type TEXT,subject TEXT,stamp REAL,body TEXT,PRIMARY KEY(owner,source,type,subject));
      CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,session TEXT REFERENCES sessions(id),kind TEXT,body TEXT,status TEXT,due REAL,step INTEGER DEFAULT 0,outputs TEXT DEFAULT '[]');
      CREATE INDEX IF NOT EXISTS due_actions ON actions(status,due);
      CREATE TABLE IF NOT EXISTS procedures(id TEXT PRIMARY KEY,owner TEXT,body TEXT,status TEXT,evidence TEXT);
    `);
    for (const [table, column, definition] of [
      ["sessions", "owner_id", "TEXT DEFAULT 'local'"],
      ["runs", "structured_output", "TEXT"],
      ["runs", "envelope", "TEXT"],
      ["runs", "watch_instruction", "TEXT"],
      ["runs", "action_id", "TEXT"],
    ]) {
      if (
        !this.all("PRAGMA table_info(" + table + ")").some(
          (c) => c.name === column,
        )
      )
        this.db.exec(
          "ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition,
        );
    }
    this.run(
      "UPDATE runs SET status='queued',started_at=NULL WHERE status='running' AND action_id IN (SELECT id FROM actions WHERE status='running')",
    );
    this.run(
      "UPDATE runs SET status='interrupted',error='Gateway restarted during this turn.' WHERE status='running'",
    );
  }
  close() {
    this.db.close();
    this.lock.close();
  }
  all(sql, ...args) {
    return this.db.prepare(sql).all(...args);
  }
  one(sql, ...args) {
    return this.db.prepare(sql).get(...args);
  }
  run(sql, ...args) {
    return this.db.prepare(sql).run(...args);
  }
  atomic(fn) {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const result = fn();
      this.db.exec("COMMIT");
      return result;
    } catch (e) {
      this.db.exec("ROLLBACK");
      throw e;
    }
  }
  now() {
    return new Date(this.clock()).toISOString();
  }
  newChat(owner) {
    const id = randomUUID();
    this.run(
      "INSERT INTO sessions(id,workflow,owner_id,created_at) VALUES(?,'main',?,?)",
      id,
      owner,
      this.now(),
    );
    return { id };
  }
  chat(owner, id) {
    const row = this.one(
      "SELECT * FROM sessions WHERE id=? AND owner_id=?",
      id,
      owner,
    );
    if (!row) throw new RequestError(404, "Conversation not found");
    return row;
  }
  chats(owner) {
    return this.all(
      `SELECT s.id,s.created_at,(SELECT prompt FROM runs WHERE session_id=s.id ORDER BY rowid LIMIT 1) AS title
      FROM sessions s WHERE owner_id=? ORDER BY s.rowid DESC`,
      owner,
    );
  }
  history(owner, id) {
    this.chat(owner, id);
    return this.all(
      "SELECT * FROM runs WHERE session_id=? ORDER BY rowid",
      id,
    ).map((r) => ({
      id: r.id,
      source: r.envelope ? JSON.parse(r.envelope).source : "chat",
      prompt: r.prompt,
      output: r.output,
      error: r.error,
      status: r.status,
      action_id: r.action_id,
      usage: JSON.parse(r.usage),
      events: this.all(
        "SELECT type,detail FROM events WHERE run_id=? ORDER BY rowid",
        r.id,
      ),
    }));
  }
  jobs(owner, session) {
    this.chat(owner, session);
    return this.all(
      "SELECT * FROM actions WHERE session=? ORDER BY rowid DESC",
      session,
    ).map((r) => ({
      ...r,
      body: JSON.parse(r.body),
      outputs: JSON.parse(r.outputs),
    }));
  }
  procedures(owner) {
    return this.all(
      "SELECT * FROM procedures WHERE owner=? ORDER BY rowid",
      owner,
    ).map((p) => ({ ...p, body: JSON.parse(p.body) }));
  }
  review(owner, id, approved, evidence) {
    if (
      typeof approved !== "boolean" ||
      typeof evidence !== "string" ||
      !evidence.trim()
    )
      throw new RequestError(400, "Supply a verdict and test evidence");
    this.atomic(() => {
      const candidate = this.one(
        "SELECT body FROM procedures WHERE owner=? AND id=? AND status='candidate'",
        owner,
        id,
      );
      if (!candidate)
        throw new RequestError(404, "Pending procedure not found");
      if (approved)
        this.run(
          "UPDATE procedures SET status='superseded' WHERE owner=? AND status='approved' AND lower(trim(json_extract(body,'$.name')))=lower(trim(?))",
          owner,
          JSON.parse(candidate.body).name,
        );
      this.run(
        "UPDATE procedures SET status=?,evidence=? WHERE owner=? AND id=?",
        approved ? "approved" : "rejected",
        evidence,
        owner,
        id,
      );
    });
  }
  retire(owner, id) {
    const changed = this.run(
      "UPDATE procedures SET status='retired' WHERE owner=? AND id=? AND status='approved'",
      owner,
      id,
    );
    if (!changed.changes)
      throw new RequestError(404, "Active procedure not found");
  }
  enqueue(session, e, instruction = null, action = null) {
    if (!validate(e))
      throw new RequestError(400, ajv.errorsText(validate.errors));
    const key = JSON.stringify([e.source, e.id, action]);
    const existing = this.one(
      "SELECT id,envelope FROM runs WHERE session_id=? AND idempotency_key=?",
      session,
      key,
    );
    if (existing) {
      if (!isDeepStrictEqual(JSON.parse(existing.envelope), e))
        throw new RequestError(
          409,
          "Event ID already used with different content",
        );
      return existing.id;
    }
    const id = randomUUID();
    this.run(
      `INSERT INTO runs(id,session_id,prompt,idempotency_key,status,created_at,envelope,watch_instruction,action_id)
      VALUES(?,?,?,?,'queued',?,?,?,?)`,
      id,
      session,
      instruction ?? e.data.text ?? e.type,
      key,
      this.now(),
      JSON.stringify(e),
      instruction,
      action,
    );
    return id;
  }
  ingest(owner, source, e) {
    if (!validate(e) || e.source !== source || internal.has(source) || !e.time)
      throw new RequestError(
        400,
        "Invalid observation: use the assigned source and an ISO timestamp",
      );
    return this.atomic(() => {
      const seen = this.one(
        "SELECT body FROM inbox WHERE owner=? AND source=? AND id=?",
        owner,
        source,
        e.id,
      );
      if (seen) {
        if (!isDeepStrictEqual(JSON.parse(seen.body), e))
          throw new RequestError(409, "Conflicting event ID");
        return { decision: "duplicate", runs: [] };
      }
      const args = [owner, source, e.type, e.subject];
      const stamp = Date.parse(e.time),
        body = JSON.stringify(e);
      const last = this.one(
        "SELECT stamp FROM latest WHERE owner=? AND source=? AND type=? AND subject=?",
        ...args,
      );
      const runs = [];
      const stale = last && stamp < last.stamp;
      if (!stale) {
        this.run(
          "INSERT OR REPLACE INTO latest VALUES(?,?,?,?,?,?)",
          ...args,
          stamp,
          body,
        );
        const watches = this.all(
          `SELECT a.* FROM actions a JOIN sessions s ON s.id=a.session
          WHERE s.owner_id=? AND a.kind='watch' AND a.status='waiting'`,
          owner,
        );
        for (const row of watches) {
          const w = JSON.parse(row.body);
          if (
            w.source !== source ||
            w.event_type !== e.type ||
            w.subject !== e.subject ||
            !matches(w, e.data)
          )
            continue;
          runs.push(this.enqueue(row.session, e, w.instruction, row.id));
          this.run("UPDATE actions SET status='queued' WHERE id=?", row.id);
        }
      }
      const decision = stale ? "stale" : runs.length ? "wake" : "observed";
      this.run(
        "INSERT INTO inbox VALUES(?,?,?,?,?)",
        owner,
        source,
        e.id,
        body,
        decision,
      );
      return { decision, runs };
    });
  }
  addAction(owner, session, a) {
    if (a.kind === "procedure") {
      this.run(
        "INSERT INTO procedures VALUES(?,?,?,'candidate',NULL)",
        a.id,
        owner,
        JSON.stringify(a),
      );
      return;
    }
    if (a.kind === "cancel") {
      this.cancel(owner, session, a.target);
      return;
    }
    let due = null;
    if (a.kind === "timer") due = Date.parse(a.due_at);
    if (a.kind === "job")
      due = this.clock() + 1000 * a.subgoals[0].wait_seconds;
    this.run(
      "INSERT INTO actions(id,session,kind,body,status,due) VALUES(?,?,?,?,'waiting',?)",
      a.id,
      session,
      a.kind,
      JSON.stringify(a),
      due,
    );
  }
  cancel(owner, session, id) {
    this.chat(owner, session);
    const changed = this.run(
      "UPDATE actions SET status='cancelled' WHERE id=? AND session=? AND status IN ('waiting','queued','running')",
      id,
      session,
    );
    if (!changed.changes)
      throw new RequestError(409, "Job is missing or already finished");
    this.run(
      "UPDATE runs SET status='interrupted',error='Cancelled' WHERE action_id=? AND status='queued'",
      id,
    );
  }
  tick() {
    return this.atomic(() => {
      const due = this.all(
        "SELECT * FROM actions WHERE status='waiting' AND due<=? ORDER BY due,rowid",
        this.clock(),
      );
      for (const a of due) {
        const spec = JSON.parse(a.body),
          job = a.kind === "job";
        const text = job ? spec.subgoals[a.step].instruction : spec.instruction;
        const e = event(
          job ? "job" : "timer",
          job ? "job.step" : "timer.due",
          a.id,
          { text },
          a.id + "/" + a.step,
        );
        this.enqueue(a.session, e, null, a.id);
        this.run("UPDATE actions SET status='queued' WHERE id=?", a.id);
      }
      return due.length;
    });
  }
  nextDue() {
    return this.one("SELECT min(due) AS t FROM actions WHERE status='waiting'")
      .t;
  }
  claim() {
    return this.atomic(() => {
      const r = this.one(
        "UPDATE runs SET status='running',started_at=? WHERE rowid=(SELECT rowid FROM runs WHERE status='queued' ORDER BY rowid LIMIT 1) RETURNING *",
        this.now(),
      );
      if (!r) return null;
      if (r.action_id)
        this.run("UPDATE actions SET status='running' WHERE id=?", r.action_id);
      const s = this.one("SELECT * FROM sessions WHERE id=?", r.session_id);
      const jobs = this.jobs(s.owner_id, s.id);
      const job = jobs.find((a) => a.id === r.action_id && a.kind === "job");
      return {
        run: r,
        input: {
          owner: s.owner_id,
          workflow: s.workflow,
          resume: job ? null : s.sdk_session_id,
          state: JSON.parse(s.state),
          event: r.envelope
            ? JSON.parse(r.envelope)
            : event("chat", "chat.message", s.id, { text: r.prompt }, r.id),
          instruction: r.watch_instruction,
          jobs,
          job,
          procedures: this.procedures(s.owner_id).filter(
            (p) => p.status === "approved",
          ),
        },
      };
    });
  }
  complete(task, result) {
    const { run: r, input } = task;
    return this.atomic(() => {
      const action =
        r.action_id &&
        this.one("SELECT * FROM actions WHERE id=?", r.action_id);
      if (action?.status === "cancelled") {
        this.run(
          "UPDATE runs SET status='interrupted',error='Cancelled',finished_at=? WHERE id=?",
          this.now(),
          r.id,
        );
        return;
      }
      for (const a of result.actions ?? [])
        this.addAction(input.owner, r.session_id, a);
      this.run(
        "UPDATE sessions SET state=?,sdk_session_id=COALESCE(?,sdk_session_id) WHERE id=?",
        JSON.stringify(result.state),
        input.job ? null : result.sdk_session_id,
        r.session_id,
      );
      this.run(
        "UPDATE runs SET status='succeeded',output=?,usage=?,structured_output=?,finished_at=? WHERE id=?",
        result.output,
        JSON.stringify(result.usage),
        JSON.stringify(result.structured_output ?? null),
        this.now(),
        r.id,
      );
      for (const [kind, detail] of result.events ?? [])
        this.run(
          "INSERT INTO events VALUES(?,?,?,?)",
          r.id,
          kind,
          detail ?? null,
          this.now(),
        );
      if (action) {
        const outputs = JSON.parse(action.outputs);
        outputs.push({
          step: action.step,
          run_id: r.id,
          output: result.output,
        });
        const step = action.step + 1,
          next = JSON.parse(action.body).subgoals?.[step];
        this.run(
          "UPDATE actions SET status=?,step=?,outputs=?,due=? WHERE id=?",
          next ? "waiting" : "succeeded",
          step,
          JSON.stringify(outputs),
          next ? this.clock() + next.wait_seconds * 1000 : null,
          action.id,
        );
      }
    });
  }
  fail(task, error) {
    this.atomic(() => {
      this.run(
        "UPDATE runs SET status='failed',error=?,finished_at=? WHERE id=?",
        error,
        this.now(),
        task.run.id,
      );
      if (task.run.action_id)
        this.run(
          "UPDATE actions SET status='failed' WHERE id=? AND status!='cancelled'",
          task.run.action_id,
        );
    });
  }
}
