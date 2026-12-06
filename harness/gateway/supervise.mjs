import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
if (process.platform !== "darwin")
  throw Error("This supervisor uses macOS launchd.");
const root = fileURLToPath(new URL("../../", import.meta.url));
const state = resolve(process.env.HARNESS_DATA_DIR || join(root, ".state"));
const dir = join(homedir(), "Library", "LaunchAgents");
const model = process.argv.includes("--qwen");
const target = model ? "qwen" : "gateway";
const label = "local.claude-event-harness." + target,
  domain = "gui/" + process.getuid(),
  file = join(dir, label + ".plist");
const action = process.argv[2] || "status";
if (action === "status") {
  execFileSync("launchctl", ["print", domain + "/" + label], {
    stdio: "inherit",
  });
} else if (action === "stop") {
  execFileSync("launchctl", ["bootout", domain + "/" + label], {
    stdio: "inherit",
  });
  if (existsSync(file)) unlinkSync(file);
} else if (action === "install") {
  mkdirSync(dir, { recursive: true });
  mkdirSync(state, { recursive: true, mode: 0o700 });
  const existing = spawnSync("launchctl", ["print", domain + "/" + label], {
    stdio: "ignore",
  });
  if (existing.status === 0)
    throw Error(
      "Already supervised. Use stop before changing the installation.",
    );
  // load model settings from the private repo .env file on each start.
  const escape = (s) =>
    s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const str = (s) => "<string>" + escape(s) + "</string>";
  const program = model
    ? [
        process.env.RAPID_MLX_BIN ||
          join(root, ".gym/model-venv/bin/rapid-mlx"),
        "serve",
        process.env.QWEN_CHECKPOINT ||
          "mlx-community/Qwen3-4B-Instruct-2507-4bit",
        "--served-model-name",
        "qwen-local",
        "--host",
        "127.0.0.1",
        "--port",
        "8765",
        "--trusted-hosts",
        "host.docker.internal",
        "--max-concurrent-requests",
        "1",
        "--cache-memory-mb",
        "512",
        "--no-thinking",
      ]
    : [
        process.execPath,
        "--env-file-if-exists=" + join(root, ".env"),
        join(root, "harness/gateway/server.mjs"),
      ];
  if (!existsSync(program[0])) throw Error("Missing executable: " + program[0]);
  writeFileSync(
    file,
    '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>' +
      "<key>Label</key>" +
      str(label) +
      "<key>ProgramArguments</key><array>" +
      program.map(str).join("") +
      "</array>" +
      "<key>WorkingDirectory</key>" +
      str(root) +
      "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>" +
      "<key>ThrottleInterval</key><integer>5</integer><key>StandardOutPath</key>" +
      str(join(state, target + ".log")) +
      "<key>StandardErrorPath</key>" +
      str(join(state, target + "-error.log")) +
      "</dict></plist>",
    { mode: 0o600 },
  );
  execFileSync("launchctl", ["bootstrap", domain, file], { stdio: "inherit" });
  console.log("Installed " + label);
} else throw Error("Use install, stop or status.");
