import http from "node:http";
import { spawn } from "node:child_process";
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { event, internal, Store, RequestError } from "./store.mjs";

export const root = fileURLToPath(new URL("../../", import.meta.url));
const digest = (s) => createHash("sha256").update(s).digest();
const equal = (a, b) => timingSafeEqual(digest(a), digest(b));
const html = readFileSync(new URL("chat.html", import.meta.url));
const assets = new Map([
  ["/", ["text/html", html]],
  [
    "/chat.css",
    ["text/css", readFileSync(new URL("chat.css", import.meta.url))],
  ],
  [
    "/app.js",
    ["text/javascript", readFileSync(new URL("app.js", import.meta.url))],
  ],
  [
    "/architecture",
    ["text/html", readFileSync(join(root, "architecture.html"))],
  ],
]);

export function sdkTurn(input, trace, signal) {
  return new Promise((ok, fail) => {
    const env = {
      ...process.env,
      HARNESS_DATA_DIR:
        input.data_dir || process.env.HARNESS_DATA_DIR || join(root, ".state"),
    };
    for (const key of [
      "HARNESS_TOKEN",
      "HARNESS_USER_TOKENS",
      "HARNESS_SOURCE_TOKEN",
      "HARNESS_FEED_TOKEN",
    ])
      delete env[key];
    const child = spawn(
      process.env.HARNESS_PYTHON || join(root, ".venv/bin/python"),
      ["-m", "harness"],
      { cwd: root, env, detached: true, stdio: ["pipe", "pipe", "pipe"] },
    );
    const stop = () => {
      try {
        process.kill(-child.pid, "SIGKILL");
      } catch {}
    };
    const deadline = setTimeout(
      stop,
      (Number(process.env.HARNESS_TIMEOUT_SECONDS || 120) + 15) * 1000,
    );
    signal.addEventListener("abort", stop, { once: true });
    let result,
      errors = "",
      bad = false;
    child.on("error", fail);
    child.stdin.on("error", () => {});
    child.stderr.on("data", (chunk) => {
      errors = (errors + chunk).slice(-4000);
    });
    createInterface({ input: child.stdout }).on("line", (line) => {
      try {
        const msg = JSON.parse(line);
        if (msg.trace) trace(...msg.trace);
        if (msg.result) result = msg.result;
      } catch {
        bad = true;
      }
    });
    child.on("close", (code) => {
      clearTimeout(deadline);
      signal.removeEventListener("abort", stop);
      if (!code && result && !bad) return ok(result);
      // SDK/provider stderr can contain headers. Only expose selected diagnostics.
      const detail =
        errors.includes("time limit") || errors.includes("TIMEOUT_SECONDS")
          ? "Turn time limit exceeded"
          : errors.match(
              /Claude could not finish the run \([a-zA-Z0-9_, .-]+\)/,
            )?.[0] ||
            "SDK turn failed. Check the configured model endpoint and credentials.";
      fail(new Error(detail));
    });
    child.stdin.end(JSON.stringify(input));
  });
}
async function body(req) {
  if (!req.headers["content-type"]?.startsWith("application/json"))
    throw new RequestError(415, "Send application/json");
  let size = 0;
  const chunks = [];
  for await (const chunk of req) {
    size += chunk.length;
    if (size > 256 * 1024) throw new RequestError(413, "Input too large");
    chunks.push(chunk);
  }
  try {
    const data = JSON.parse(Buffer.concat(chunks));
    if (!data || Array.isArray(data) || typeof data !== "object") throw Error();
    return data;
  } catch {
    throw new RequestError(400, "Expected a JSON object");
  }
}
export function gateway({
  dir = resolve(process.env.HARNESS_DATA_DIR || join(root, ".state")),
  runTurn = sdkTurn,
  heartbeat = Number(process.env.HARNESS_HEARTBEAT_MS || 30000),
  sources,
  users,
  clock = Date.now,
} = {}) {
  if (!Number.isFinite(heartbeat) || heartbeat < 20)
    throw Error("Invalid heartbeat interval");
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  sources ??= JSON.parse(
    readFileSync(
      process.env.HARNESS_SOURCES || new URL("sources.json", import.meta.url),
    ),
  );
  users ??= JSON.parse(process.env.HARNESS_USER_TOKENS || "{}");
  if (process.env.HARNESS_TOKEN)
    users = { ...users, local: process.env.HARNESS_TOKEN };
  if (
    Object.entries(users).some(
      ([k, v]) =>
        !/^[a-z][a-z0-9-]{0,63}$/.test(k) || typeof v !== "string" || !v,
    ) ||
    new Set(Object.values(users)).size !== Object.keys(users).length
  )
    throw Error("Invalid user credentials");
  for (const [name, s] of Object.entries(sources)) {
    if (
      !/^[a-z][a-z0-9_-]{0,63}$/.test(name) ||
      internal.has(name) ||
      !s.owner ||
      !(s.owner === "local" || Object.hasOwn(users, s.owner))
    )
      throw Error("Invalid source configuration");
    if (!s.token) {
      const path = join(dir, name + ".token");
      if (!existsSync(path))
        writeFileSync(path, randomBytes(32).toString("hex"), {
          mode: 0o600,
          flag: "wx",
        });
      s.token = readFileSync(path, "utf8").trim();
    }
  }
  const store = new Store(dir, clock);
  let busy = false,
    closed = false,
    timer,
    active,
    lastBeat = null,
    workerError = false;
  const stop = new AbortController();
  async function pump() {
    if (busy || closed) return;
    busy = true;
    try {
      for (;;) {
        store.tick();
        lastBeat = clock();
        const task = store.claim();
        workerError = false;
        if (!task) break;
        const catalog = Object.fromEntries(
          Object.entries(sources)
            .filter(([, s]) => s.owner === task.input.owner)
            .map(([k, s]) => [k, s.description]),
        );
        Object.assign(task.input, {
          data_dir: dir,
          sources: Object.keys(catalog),
          source_catalog: catalog,
          timezone: process.env.TZ,
        });
        try {
          const result = await runTurn(
            task.input,
            (type, detail) =>
              store.run(
                "INSERT INTO events VALUES(?,?,?,?)",
                task.run.id,
                type,
                detail ?? null,
                store.now(),
              ),
            stop.signal,
          );
          if (closed) break;
          store.complete(task, { ...result, events: [] });
        } catch (e) {
          if (!closed) store.fail(task, e.message);
        }
        if (closed) break;
      }
    } finally {
      busy = false;
      if (!closed) arm();
    }
  }
  function wake() {
    if (closed) return;
    // Timers are reconciled even while an SDK turn is in flight.
    store.tick();
    lastBeat = clock();
    if (!busy)
      active = pump().catch((e) => {
        workerError = true;
        console.error("Worker stopped:", e.message);
      });
    arm();
  }
  function arm() {
    clearTimeout(timer);
    const next = store.nextDue();
    timer = setTimeout(
      wake,
      Math.max(
        1,
        Math.min(heartbeat, next === null ? heartbeat : next - clock()),
      ),
    );
  }
  const server = http.createServer(async (req, res) => {
    const reply = (code, data) => {
      res.writeHead(code, {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      });
      res.end(JSON.stringify(data));
    };
    try {
      const authority = req.headers.host || "";
      if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(authority))
        throw new RequestError(403, "Use the local gateway address");
      if (req.headers.origin && req.headers.origin !== "http://" + authority)
        throw new RequestError(403, "Origin rejected");
      const path = new URL(req.url, "http://localhost").pathname;
      if (req.method === "GET" && assets.has(path)) {
        const [type, contents] = assets.get(path);
        res.writeHead(200, {
          "Content-Type": type + "; charset=utf-8",
          "X-Content-Type-Options": "nosniff",
          "Content-Security-Policy":
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        });
        return res.end(contents);
      }
      if (path === "/healthz")
        return reply(workerError ? 503 : 200, {
          status: workerError ? "unavailable" : "ready",
          busy,
          last_heartbeat: lastBeat,
        });
      const token = (req.headers.authorization || "").replace(/^Bearer /, "");
      if (path.startsWith("/hooks/") && req.method === "POST") {
        const name = path.slice(7);
        const s = Object.hasOwn(sources, name) && sources[name];
        if (!s || !equal(token, s.token))
          throw new RequestError(401, "Invalid source credential");
        const outcome = store.ingest(s.owner, name, await body(req));
        wake();
        return reply(202, outcome);
      }
      let owner = "local";
      if (Object.keys(users).length) {
        owner = Object.keys(users).find((id) => equal(users[id], token));
        if (!owner) throw new RequestError(401, "Enter your profile token");
      }
      const parts = path.split("/").filter(Boolean);
      if (parts[0] !== "api") throw new RequestError(404, "Unknown route");
      if (parts[1] === "procedures") {
        if (req.method === "GET") return reply(200, store.procedures(owner));
        if (req.method === "POST") {
          const b = await body(req);
          if (parts[3] === "retire") store.retire(owner, parts[2]);
          else store.review(owner, parts[2], b.approved, b.evidence);
          return reply(200, { ok: true });
        }
      }
      if (parts[1] !== "chats") throw new RequestError(404, "Unknown route");
      if (parts.length === 2) {
        if (req.method === "GET") return reply(200, store.chats(owner));
        if (req.method === "POST") {
          await body(req);
          return reply(201, store.newChat(owner));
        }
      }
      const id = parts[2];
      store.chat(owner, id);
      if (req.method === "GET" && parts.length === 3)
        return reply(200, {
          history: store.history(owner, id),
          jobs: store.jobs(owner, id),
        });
      if (req.method === "POST" && parts[3] === "messages") {
        const b = await body(req);
        if (
          typeof b.text !== "string" ||
          !b.text.trim() ||
          b.text.length > 16000
        )
          throw new RequestError(400, "Enter 1–16000 characters");
        const rid = store.enqueue(
          id,
          event("chat", "chat.message", id, { text: b.text }, b.id),
        );
        wake();
        return reply(202, { id: rid });
      }
      if (req.method === "POST" && parts[3] === "cancel") {
        const b = await body(req);
        store.cancel(owner, id, b.id);
        wake();
        return reply(200, { ok: true });
      }
      throw new RequestError(404, "Unknown route");
    } catch (e) {
      if (!e.status) console.error("Gateway request failed:", e.message);
      reply(e.status || 500, {
        error: e.status ? e.message : "Gateway request failed",
      });
    }
  });
  return {
    server,
    store,
    wake,
    start: async (port = 8080, host = "127.0.0.1") => {
      if (host !== "127.0.0.1" && !Object.keys(users).length)
        throw Error("A non-loopback listener requires a profile token");
      await new Promise((ok, fail) => {
        server.once("error", fail);
        server.listen(port, host, ok);
      });
      wake();
      return server.address().port;
    },
    close: async () => {
      closed = true;
      clearTimeout(timer);
      stop.abort();
      server.closeAllConnections();
      await new Promise((ok) => server.close(ok));
      await active;
      store.close();
    },
  };
}
if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const app = gateway();
  const port = await app.start(
    Number(process.env.PORT || 8080),
    process.env.HARNESS_CONTAINER === "1" ? "0.0.0.0" : "127.0.0.1",
  );
  console.log("Chat ready at http://127.0.0.1:" + port);
  for (const sig of ["SIGINT", "SIGTERM"])
    process.once(sig, async () => {
      await app.close();
      process.exit(0);
    });
}
