const el = (id) => document.getElementById(id);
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
  if (!response.ok) throw Error(result.error);
  return result;
}
function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
function button(label, fn) {
  const b = node("button", label);
  b.onclick = () => Promise.resolve(fn()).catch(error);
  return b;
}
function error(e) {
  el("error").textContent = e.message;
  el("connection").textContent = "Check connection";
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
    el("error").textContent = "";
    const version = JSON.stringify([id, chats, data, procedures]);
    if (last === version) return;
    last = version;
    el("chats").replaceChildren(
      ...chats.map((c) => {
        const b = button(c.title || "New conversation", () => {
          select(c.id);
          return refresh();
        });
        b.setAttribute("aria-current", String(c.id === id));
        return b;
      }),
    );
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
      response.append(
        node("strong", "Main · " + r.status),
        node(
          "span",
          r.error ||
            r.output ||
            r.events
              .filter((e) => e.type === "text_delta")
              .map((e) => e.detail)
              .join(""),
        ),
      );
      if (r.events.length || r.usage) {
        const details = node("details", "");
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
      history.push(response);
    }
    el("history").replaceChildren(...history);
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
  } catch (e) {
    error(e);
  } finally {
    refreshing = false;
  }
}
el("new").onclick = async () => {
  try {
    select((await api("chats", {})).id);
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
  }
};
el("message").onkeydown = (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey))
    el("compose").requestSubmit();
};
await refresh();
setInterval(refresh, 1200);
