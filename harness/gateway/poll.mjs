import { readFileSync, writeFileSync, renameSync, existsSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

// A poll source returns {events: [v1 envelopes], next_cursor: "..."}.
export async function pollOnce({
  feed,
  source,
  token,
  feedToken,
  base,
  checkpoint,
}) {
  const url = new URL(feed);
  if (existsSync(checkpoint))
    url.searchParams.set("cursor", readFileSync(checkpoint, "utf8"));
  const response = await fetch(url, {
    headers: feedToken ? { Authorization: "Bearer " + feedToken } : {},
    signal: AbortSignal.timeout(30000),
  });
  if (!response.ok) throw Error("Feed returned " + response.status);
  const page = await response.json();
  if (!Array.isArray(page.events) || typeof page.next_cursor !== "string")
    throw Error("Invalid feed page");
  for (const data of page.events) {
    const result = await fetch(base + "/hooks/" + source, {
      method: "POST",
      headers: {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(data),
      signal: AbortSignal.timeout(30000),
    });
    if (!result.ok)
      throw Error(
        "Gateway rejected event " + data.id + " (" + result.status + ")",
      );
  }
  writeFileSync(checkpoint + ".tmp", page.next_cursor, { mode: 0o600 });
  renameSync(checkpoint + ".tmp", checkpoint);
  return page.events.length;
}
if (
  process.argv[1] &&
  pathToFileURL(resolve(process.argv[1])).href === import.meta.url
) {
  const [source, feed] = process.argv.slice(2);
  if (!feed || !/^[a-z][a-z0-9_-]{0,63}$/.test(source))
    throw Error("Usage: npm run poll -- SOURCE FEED_URL");
  const dir = resolve(process.env.HARNESS_DATA_DIR || ".state"),
    interval = Number(process.env.HARNESS_POLL_MS || 15000);
  if (!Number.isFinite(interval) || interval < 100)
    throw Error("Invalid poll interval");
  const options = {
    source,
    feed,
    token:
      process.env.HARNESS_SOURCE_TOKEN ||
      readFileSync(resolve(dir, source + ".token"), "utf8").trim(),
    feedToken: process.env.HARNESS_FEED_TOKEN,
    base: process.env.HARNESS_URL || "http://127.0.0.1:8080",
    checkpoint: resolve(dir, source + ".cursor"),
  };
  for (;;) {
    try {
      await pollOnce(options);
    } catch (e) {
      console.error(e.message);
    }
    await new Promise((r) => setTimeout(r, interval));
  }
}
