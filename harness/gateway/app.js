const el = (id) => document.getElementById(id);
function panel(name) {
  for (const tab of document.querySelectorAll("[data-panel]")) {
    const active = tab.dataset.panel === name;
    tab.setAttribute("aria-pressed", String(active));
    el(tab.dataset.panel).hidden = !active;
  }
}
for (const tab of document.querySelectorAll("[data-panel]"))
  tab.onclick = () => panel(tab.dataset.panel);
function menu(open) {
  el("sidebar").classList.toggle("visible", open);
  el("menu").setAttribute("aria-expanded", String(open));
}
el("menu").onclick = () =>
  menu(el("menu").getAttribute("aria-expanded") !== "true");
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") menu(false);
});
for (const starter of document.querySelectorAll("[data-draft]"))
  starter.onclick = () => {
    el("message").value = starter.dataset.draft;
    el("message").focus();
  };

// Use recorded branch events so retries, empty searches and in-flight work remain visible.
function researchActivity(events) {
  const groups = new Map();
  for (const event of events) {
    if (
      !["research_branch_started", "research_branch_finished"].includes(
        event.type,
      )
    )
      continue;
    let branch;
    try {
      branch = JSON.parse(event.detail);
    } catch {
      continue;
    }
    if (
      !branch ||
      !branch.research_id ||
      !Number.isInteger(branch.round_number)
    )
      continue;
    const key = JSON.stringify([branch.research_id, branch.round_number]);
    if (!groups.has(key)) groups.set(key, { branch, branches: new Map() });
    groups.get(key).branches.set(branch.branch, branch);
  }
  if (!groups.size) return null;
  const activity = node("details", "");
  activity.dataset.detail = "research";
  activity.append(node("summary", "Research activity"));
  for (const { branch, branches } of groups.values()) {
    activity.append(
      node("h3", branch.research_id + " · Round " + branch.round_number),
    );
    const list = node("ul", "");
    for (const entry of branches.values())
      list.append(
        node("li", entry.objective + " · " + (entry.status || "Searching")),
      );
    activity.append(list);
  }
  return activity;
}
let current = localStorage.getItem("conversation"),
  pending = false,
  refreshing = false,
  last = "";
el("token").value = sessionStorage.getItem("profile") || "";
async function api(path, data) {
  const response = await fetch("/api/" + path, {
    method: data === undefined ? "GET" : "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + el("token").value,
    },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401) el("profile").open = true;
    throw Error(result.error || "Request failed");
  }
  return result;
}
function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
// Render the structured text used by basket comparisons, keeping all model text inert.
function inline(parent, text) {
  for (const token of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
    if (token.startsWith("**") && token.endsWith("**") && token.length > 4)
      parent.append(node("b", token.slice(2, -2)));
    else if (token.startsWith("`") && token.endsWith("`") && token.length > 2)
      parent.append(node("code", token.slice(1, -1)));
    else parent.append(document.createTextNode(token));
  }
}
function replyBody(text) {
  const body = node("div", "");
  body.className = "reply";
  const lines = text.split("\n");
  const cells = (line) =>
    line
      .trim()
      .replace(/^\||\|$/g, "")
      .split("|")
      .map((s) => s.trim());
  for (let i = 0; i < lines.length; i++) {
    if (
      lines[i].trim().startsWith("|") &&
      lines[i + 1]?.trim().startsWith("|") &&
      cells(lines[i + 1]).every((cell) => /^:?-{3,}:?$/.test(cell))
    ) {
      const table = node("table", "");
      function row(line, section, tag) {
        const tr = section.insertRow();
        for (const value of cells(line)) {
          const cell = node(tag, "");
          inline(cell, value);
          tr.append(cell);
        }
      }
      row(lines[i], table.createTHead(), "th");
      i++;
      const rows = table.createTBody();
      while (lines[i + 1]?.trim().startsWith("|")) row(lines[++i], rows, "td");
      const scroll = node("div", "");
      scroll.className = "comparison";
      scroll.append(table);
      body.append(scroll);
    } else {
      inline(body, lines[i]);
      if (i + 1 < lines.length) body.append(document.createTextNode("\n"));
    }
  }
  return body;
}
function button(label, fn) {
  const b = node("button", label);
  b.onclick = () => Promise.resolve(fn()).catch(error);
  return b;
}
function error(e) {
  el("error").textContent = e.message;
  el("connection").textContent = "Check connection";
  el("connection").dataset.ready = "false";
}
function select(id) {
  current = id;
  localStorage.setItem("conversation", id);
  last = "";
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const chats = await api("chats");
    if (!chats.some((c) => c.id === current)) select(chats[0]?.id || "");
    const id = current;
    const [data, procedures] = await Promise.all([
      id ? api("chats/" + id) : { history: [], jobs: [] },
      api("procedures"),
    ]);
    if (current !== id) return;
    el("connection").textContent = "Gateway connected";
    el("connection").dataset.ready = "true";
    el("error").textContent = "";
    const version = JSON.stringify([id, chats, data, procedures]);
    if (last === version) return;
    last = version;
    el("chats").replaceChildren(
      ...chats.map((c) => {
        const b = button(c.title || "New conversation", () => {
          menu(false);
          panel("conversation");
          select(c.id);
          return refresh();
        });
        b.setAttribute("aria-current", String(c.id === id));
        return b;
      }),
    );
    const thread = el("thread");
    const changedChat = thread.dataset.chat !== id;
    const follow =
      changedChat ||
      thread.scrollHeight - thread.scrollTop - thread.clientHeight < 60;
    thread.dataset.chat = id;
    const openDetails = new Set(
      changedChat
        ? []
        : Array.from(el("history").querySelectorAll("details[open]"), (d) =>
            JSON.stringify([d.parentElement.dataset.run, d.dataset.detail]),
          ),
    );
    el("welcome").hidden = data.history.length > 0;
    el("job-count").textContent = data.jobs.length;
    const history = [];
    for (const r of data.history) {
      const item = node("article", "");
      item.className = "user";
      item.append(
        node("strong", r.source === "chat" ? "You" : r.source),
        node("span", r.prompt),
      );
      history.push(item);
      const response = node("article", "");
      response.dataset.run = r.id;
      response.append(
        node("strong", "Main · " + r.status),
        replyBody(
          r.error ||
            r.output ||
            r.events
              .filter((e) => e.type === "text_delta")
              .map((e) => e.detail)
              .join(""),
        ),
      );
      const research = researchActivity(r.events);
      if (research) response.append(research);
      if (r.events.length || r.usage) {
        const details = node("details", "");
        details.dataset.detail = "trace";
        details.append(
          node("summary", "Turn details"),
          node(
            "pre",
            JSON.stringify(
              {
                events: r.events.filter((e) => e.type !== "text_delta"),
                usage: r.usage,
              },
              null,
              2,
            ),
          ),
        );
        response.append(details);
      }
      for (const detail of response.querySelectorAll("details"))
        detail.open = openDetails.has(
          JSON.stringify([r.id, detail.dataset.detail]),
        );
      history.push(response);
    }
    el("history").replaceChildren(...history);
    if (follow) thread.scrollTop = thread.scrollHeight;
    el("jobs").replaceChildren(
      ...data.jobs.map((j) => {
        const card = node("article", "");
        card.append(
          node(
            "strong",
            (j.body.title || j.body.instruction || j.kind) + " · " + j.status,
          ),
          node("small", j.id),
        );
        for (const [i, s] of (j.body.subgoals || []).entries()) {
          const out = j.outputs.find((o) => o.step === i);
          card.append(
            node("p", (out ? "✓ " : "○ ") + s.instruction),
            node("p", out?.output || ""),
          );
        }
        if (["waiting", "queued", "running"].includes(j.status))
          card.append(
            button("Cancel", async () => {
              await api("chats/" + id + "/cancel", { id: j.id });
              await refresh();
            }),
          );
        return card;
      }),
    );
    el("procedures").replaceChildren(
      ...procedures.map((p) => {
        const card = node("article", "");
        card.append(
          node("strong", p.body.name + " · " + p.status),
          node("p", p.body.instructions),
          node("p", p.body.learned_from),
          node("small", p.evidence || ""),
        );
        if (p.status === "approved")
          card.append(
            button("Retire", async () => {
              await api("procedures/" + p.id + "/retire", {});
              await refresh();
            }),
          );
        if (p.status === "candidate")
          for (const approved of [true, false])
            card.append(
              button(approved ? "Approve" : "Reject", async () => {
                const evidence = prompt(
                  "What happened when you tried this procedure?",
                );
                if (evidence?.trim()) {
                  await api("procedures/" + p.id, { approved, evidence });
                  await refresh();
                }
              }),
            );
        return card;
      }),
    );
    if (!data.jobs.length)
      el("jobs").append(node("p", "No jobs in this conversation yet."));
    if (!procedures.length)
      el("procedures").append(
        node("p", "No procedures to review for this profile."),
      );
  } catch (e) {
    error(e);
  } finally {
    refreshing = false;
  }
}
el("new").onclick = async () => {
  try {
    select((await api("chats", {})).id);
    panel("conversation");
    menu(false);
    await refresh();
    el("message").focus();
  } catch (e) {
    error(e);
  }
};
el("connect").onclick = () => {
  sessionStorage.setItem("profile", el("token").value);
  last = "";
  refresh();
};
let attempt;
el("compose").onsubmit = async (e) => {
  e.preventDefault();
  if (pending) return;
  pending = true;
  el("send").disabled = true;
  try {
    const text = el("message").value.trim();
    if (!text) return;
    if (!current) select((await api("chats", {})).id);
    if (!attempt || attempt.text !== text || attempt.session !== current)
      attempt = { id: crypto.randomUUID(), session: current, text };
    await api("chats/" + current + "/messages", attempt);
    attempt = null;
    el("message").value = "";
    await refresh();
  } catch (e) {
    error(e);
  } finally {
    pending = false;
    el("send").disabled = false;
  }
};
el("message").onkeydown = (e) => {
  if (!e.isComposing && e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    el("compose").requestSubmit();
  }
};
await refresh();
setInterval(refresh, 1200);
