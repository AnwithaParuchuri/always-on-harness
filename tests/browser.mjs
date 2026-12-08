import assert from "node:assert/strict";
import { rm } from "node:fs/promises";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gateway } from "../harness/gateway/server.mjs";

const dir = mkdtempSync(join(tmpdir(), "harness-browser-"));
const app = gateway({
  dir,
  users: {},
  sources: {},
  runTurn: async (input, trace) => {
    for (const round of [1, 2]) {
      const branch = {
        research_id: "budget-check",
        round_number: round,
        branch: 1,
        objective:
          round === 1 ? "Check the initial price" : "Find a cheaper option",
        status: "matched",
      };
      trace("research_branch_finished", JSON.stringify(branch));
    }
    trace("tool_succeeded", "browser-fixture");
    return {
      state: {},
      output:
        "Received " +
        input.event.data.text +
        "\n\n| Basket | Total |\n|---|---:|\n| Beans | **$8.97** |",
      usage: {},
      actions: [],
      sdk_session_id: crypto.randomUUID(),
    };
  },
});
const port = await app.start(0);
const chrome = spawn(
  process.env.CHROME_BIN ||
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--disable-background-networking",
    "--remote-debugging-port=0",
    "--user-data-dir=" + join(dir, "chrome"),
    "about:blank",
  ],
  { stdio: "ignore" },
);
const stopped = new Promise((resolve) => {
  chrome.once("exit", resolve);
  chrome.once("error", resolve);
});
const delay = () => new Promise((ok) => setTimeout(ok, 100));
async function until(fn) {
  for (let i = 0; i < 150; i++) {
    try {
      const value = await fn();
      if (value) return value;
    } catch {}
    await delay();
  }
  throw Error("Browser check timed out");
}
let ws;
try {
  const cdpPort = await until(
    () =>
      readFileSync(join(dir, "chrome/DevToolsActivePort"), "utf8").split(
        "\n",
      )[0],
  );
  const tab = (
    await (await fetch("http://127.0.0.1:" + cdpPort + "/json/list")).json()
  ).find((x) => x.type === "page");
  ws = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((ok) => (ws.onopen = ok));
  let n = 0;
  const pending = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id) pending.get(m.id)?.(m);
  };
  function send(method, params = {}) {
    const id = ++n;
    return new Promise((ok) => {
      pending.set(id, ok);
      ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async function js(expression) {
    return (await send("Runtime.evaluate", { expression, returnByValue: true }))
      .result?.result?.value;
  }
  await send("Page.navigate", { url: "http://127.0.0.1:" + port });
  await until(() =>
    js(
      "document.querySelector('#connection')?.textContent==='Gateway connected'",
    ),
  );
  await js("document.querySelector('[data-draft]').click()");
  assert(
    (await js("document.querySelector('#message').value")).includes(
      "@grocery-research",
    ),
  );
  assert.equal(
    await js("document.querySelectorAll('#history article').length"),
    0,
  );
  await js("document.querySelector('#new').click()");
  await until(() =>
    js(
      "document.querySelector('#chats button')?.getAttribute('aria-current')==='true'",
    ),
  );
  await js(
    "document.querySelector('#message').value='browser check';document.querySelector('#compose').requestSubmit()",
  );
  await until(() =>
    js(
      "document.querySelector('#history')?.textContent.includes('Received browser check')",
    ),
  );
  assert.equal(
    await js("document.querySelector('#history td b').textContent"),
    "$8.97",
  );
  await js("document.querySelector('[data-detail=research] summary').click()");
  assert(
    await js(
      "document.querySelector('[data-detail=research][open]').innerText.includes('Round 2')",
    ),
  );
  await js("document.querySelector('[data-panel=activity]').click()");
  assert(
    await js(
      "document.querySelector('#activity').innerText.includes('No jobs in this conversation')",
    ),
  );
  await send("Emulation.setDeviceMetricsOverride", {
    width: 390,
    height: 844,
    deviceScaleFactor: 1,
    mobile: true,
  });
  await js("document.querySelector('#menu').click()");
  assert(
    await js(
      "document.querySelector('#sidebar').classList.contains('visible')",
    ),
  );
  assert(await js("document.documentElement.scrollWidth <= window.innerWidth"));
  await send("Page.reload");
  await until(() =>
    js(
      "document.querySelector('#history')?.textContent.includes('Received browser check')",
    ),
  );
  assert(
    await js(
      "document.querySelector('#history').textContent.includes('succeeded')",
    ),
  );
  console.log(
    "Chrome verified starter drafts, chat submission, price tables, research rounds, activity, mobile navigation and chat restore.",
  );
} finally {
  ws?.close();
  chrome.kill();
  await stopped;
  await app.close();
  await rm(dir, {
    recursive: true,
    force: true,
    maxRetries: 12,
    retryDelay: 180,
  });
}
