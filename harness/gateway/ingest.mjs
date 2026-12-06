import { createInterface } from "node:readline";
import { readFileSync, createReadStream } from "node:fs";
import { resolve } from "node:path";
const source = process.argv[2],
  file = process.argv[3];
if (!source || !/^[a-z][a-z0-9_-]{0,63}$/.test(source))
  throw Error("Usage: npm run ingest -- SOURCE [events.ndjson]");
const token =
  process.env.HARNESS_SOURCE_TOKEN ||
  readFileSync(
    resolve(process.env.HARNESS_DATA_DIR || ".state", source + ".token"),
    "utf8",
  ).trim();
const base = process.env.HARNESS_URL || "http://127.0.0.1:8080";
for await (const line of createInterface({
  input: file ? createReadStream(file) : process.stdin,
})) {
  if (!line.trim()) continue;
  const res = await fetch(base + "/hooks/" + source, {
    method: "POST",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    body: line,
  });
  if (!res.ok) throw Error(await res.text());
  console.log(await res.text());
}
