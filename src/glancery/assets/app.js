"use strict";
const $ = selector => document.querySelector(selector);
const names = {claude: "Claude", codex: "Codex", antigravity: "Antigravity", worker: "Worker"};
const symbols = {claude: "✳", codex: "⬡", antigravity: "△", worker: "◇"};
const labels = {running: "Running", waiting_approval: "Waiting for approval", idle: "Idle",
  disconnected: "Disconnected", failed: "Failed", unknown: "Unknown · stale",
  ended: "Ended", cancelled: "Cancelled"};
const expanded = new Set();
const system = matchMedia("(prefers-color-scheme: dark)");
let data, tab = "All", loading = false, refreshing = false, received = 0;
let theme = localStorage.getItem("theme");
function applyTheme() {
  document.documentElement.dataset.theme = theme || (system.matches ? "dark" : "light");
  $("#theme").textContent = document.documentElement.dataset.theme === "dark" ? "☀" : "☾";
}
system.addEventListener("change", applyTheme);
$("#theme").onclick = () => {
  theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("theme", theme);
  applyTheme();
};
applyTheme();

function el(tag, cls = "", text = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  return node;
}
function badge(source) {
  const key = Object.hasOwn(symbols, source) ? source : "worker";
  const mark = el("span", "badge " + key, symbols[key]);
  mark.setAttribute("aria-hidden", "true");
  return mark;
}
function duration(s) {
  s = Math.floor(Math.max(0, s));
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s / 60) + "m " + s % 60 + "s";
  return Math.floor(s / 3600) + "h " + Math.floor(s / 60) % 60 + "m";
}
function clock(ts, date = false) {
  return new Date(ts).toLocaleString(undefined, date ?
    {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"} :
    {hour: "2-digit", minute: "2-digit", second: "2-digit"});
}
function quotaPanel(provider) {
  const quota = data.quotas[provider];
  const panel = el("div", "meter " + provider);
  const header = el("div", "bar");
  const windows = provider === "claude" ?
    [["5h", quota.five_hour], ["7d", quota.seven_day]] :
    quota?.windows.map(w => {
      const label = w.group ?
        [w.group, w.window || w.name || w.id].filter(Boolean).join(" · ") :
        [w.name || w.id, w.window].filter(Boolean).join(" · ") || "Quota";
      return [label, w];
    }) || [["Quota", null]];
  const source = quota?.source || windows.find(([, w]) => w)?.[1].source;
  header.append(badge(provider), el("h3", "", names[provider]),
    el("span", "chip right", !source ? "Unknown" : source === "manual" ? "Manual" : "Passive"));
  panel.append(header);
  for (const [name, item] of windows) {
    const row = el("div", "bar window", name);
    const value = item?.remaining_percent;
    row.append(el("strong", "right", value == null ? "Unknown" : +value.toFixed(1) + "%"));
    const track = el("div", "track");
    const fill = el("div", "fill");
    fill.style.width = (value ?? 0) + "%";
    track.append(fill);
    const captured = item?.captured_at || quota?.captured_at;
    const age = captured ? " · " + duration((Date.parse(data.server_time) - Date.parse(captured)) / 1000) + " ago" : "";
    const reset = item?.resets_at ? "Resets " + clock(item.resets_at, true) : "Reset unknown";
    panel.append(row, track, el("small", "", item ? reset + age : "No snapshot yet"));
  }
  if (quota?.available_count != null) panel.append(el("p", "minor", quota.available_count + " reset credits"));
  return panel;
}

const identity = card => JSON.stringify([card.source, card.session_id, card.run_id]);
const parts = card => (card.cwd || "").split(/[\\/]/).filter(Boolean);
const title = card => card.label || parts(card).at(-1) || card.role || card.run_id || card.session_id;
function metadata(card) {
  const box = el("div");
  const list = el("dl");
  for (const [key, value] of [["Source", card.source], ["Session / Run", card.session_id || card.run_id],
    ["Model", card.model], ["Directory", card.cwd], ["Outcome", card.outcome], ["Role", card.role],
    ["Retry of", card.retry_of], ["Exit code", card.exit_code]]) {
    if (value == null && ["Role", "Retry of", "Exit code"].includes(key)) continue;
    list.append(el("dt", "", key), el("dd", "", value ?? "—"));
  }
  box.append(list);
  if (card.caller_ambiguous) box.append(el("p", "minor", "Multiple possible callers"));
  if (card.log_path) {
    const copy = el("button", "copy", "Copy log path");
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(card.log_path);
        copy.textContent = "Copied";
      } catch {
        copy.textContent = "Clipboard unavailable";
      }
    };
    box.append(copy);
  }
  return box;
}
function timeline(card) {
  const list = el("div", "timeline");
  const events = [...card.timeline, ...card.children.map(child => ({ts: child.started_at, child}))];
  for (const {ts, kind, child} of events.sort((a,b) => a.ts.localeCompare(b.ts))) {
    const item = el("div", "event" + (child?.retry_count ? " fork" : ""));
    const when = el("time", "", clock(ts));
    when.title = clock(ts, true);
    if (!child) {
      item.append(when, el("span", "", kind.replaceAll("_", " ")));
    } else {
      const detail = el("details");
      const summary = el("summary");
      summary.append(when, el("strong", "", title(child)), el("span", " " + child.status, " · " + labels[child.status] + " · " + duration(child.elapsed_s)));
      if (child.retry_count) summary.append(el("span", "retry", " ↻ " + child.retry_count));
      if (child.warning) summary.append(el("span", "warning", " · Empty answer"));
      const key = identity(child);
      detail.open = expanded.has(key);
      detail.ontoggle = () => detail.open ? expanded.add(key) : expanded.delete(key);
      detail.append(summary, metadata(child), timeline(child));
      item.append(detail);
    }
    list.append(item);
  }
  return list;
}
function makeCard(card) {
  const key = identity(card);
  const box = el("article", "card");
  const button = el("button", "summary");
  const lines = el("span", "lines");
  const top = el("span", "bar");
  top.append(el("span", "title", title(card)));
  if (card.retry_count) top.append(el("span", "retry", "↻ " + card.retry_count));
  const status = card.waiting_unconfirmed ? "Waiting · unconfirmed" : labels[card.status];
  top.append(el("span", "pill " + card.status, status));
  const bottom = el("span", "bar minor");
  const runtime = el("span", "duration", duration(card.elapsed_s));
  if (["running", "waiting_approval"].includes(card.status)) runtime.dataset.start = card.started_at;
  bottom.append(runtime, el("span", "path", parts(card).slice(-2).join("/") || "—"));
  if (card.warning) bottom.append(el("span", "warning", "Empty answer"));
  if (card.children.length) {
    const childSources = [...new Set(card.children.map(c => c.source).filter(s => s && s !== card.source))];
    bottom.append(el("span", "chip", "+" + card.children.length + (card.children.length === 1 ? " run" : " runs")));
    for (const src of childSources.slice(0, 2)) {
      bottom.append(el("span", "chip", Object.hasOwn(names, src) ? names[src] : src));
    }
  }
  if (card.model) bottom.append(el("span", "chip", card.model));
  bottom.append(el("span", "chip", Object.hasOwn(names,card.source) ? names[card.source] : card.source));
  lines.append(top, bottom);
  button.append(badge(card.source), lines, el("span", "chevron", "›"));
  const drawer = el("div", "drawer");
  const clip = el("div", "clip");
  const detail = el("div", "detail");
  if (card.retry_count) detail.classList.add("fork");
  detail.append(timeline(card), metadata(card));
  clip.append(detail);
  drawer.append(clip);
  box.append(button, drawer);
  function toggle(open) {
    button.setAttribute("aria-expanded", String(open));
    box.classList.toggle("open", open);
    drawer.inert = !open;
    if (open) expanded.add(key); else expanded.delete(key);
  }
  toggle(expanded.has(key));
  button.onclick = () => toggle(!expanded.has(key));
  return box;
}
function renderCards() {
  if (!data) return;
  const query = $("#filter").value.toLowerCase().trim();
  const match = c => [title(c), c.cwd, c.model, c.source].join(" ").toLowerCase().includes(query) || c.children.some(match);
  const cards = data.cards.filter(c => match(c) && (tab === "All" ||
    (tab === "Waiting" && c.status === "waiting_approval") ||
    (tab === "Running" && c.status === "running") ||
    (tab === "Recent" && !["running","waiting_approval"].includes(c.status))));
  $("#count").textContent = cards.length;
  const old = new Map([...$("#cards").children].map(node => [node.key, node]));
  const nodes = cards.map(card => {
    const key = identity(card);
    const version = JSON.stringify({...card, elapsed_s: undefined});
    if (old.get(key)?.version === version) return old.get(key);
    return Object.assign(makeCard(card), {key, version});
  });
  if (!nodes.length) {
    const empty = el("div", "empty");
    empty.append(el("span", "mark", "◎"), el("h3", "", data.cards.length ? "No matching agents" : "Waiting for activity"),
      el("p", "", data.cards.length ? "Try another filter." : "Start an agent with hooks installed or report a run with glancery emit."));
    nodes.push(empty);
  }
  const parent = $("#cards");
  nodes.forEach((node,i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
  });
  while (parent.children.length > nodes.length) parent.lastChild.remove();
}
for (const button of document.querySelectorAll("nav button")) {
  button.onclick = () => {
    $("nav [aria-pressed=true]").setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    tab = button.textContent;
    renderCards();
  };
}
$("#filter").oninput = renderCards;

function tick() {
  if (!data || document.visibilityState !== "visible") return;
  const passed = $("#connection").className === "live" ? (Date.now() - received) / 1000 : 0;
  const now = Date.parse(data.server_time) / 1000 + passed;
  document.querySelectorAll("[data-start]").forEach(node => {
    node.textContent = duration(now - Date.parse(node.dataset.start) / 1000);
  });
  const cdValues = Object.values(data.cooldowns || {});
  const wait = cdValues.length ? Math.ceil(Math.min(...cdValues) - passed) : 0;
  $("#refresh").disabled = refreshing || wait > 0 || $("#connection").className !== "live";
  $("#refresh").textContent = refreshing ? "Refreshing…" : wait > 0 ? "Refresh in " + duration(wait) : "↻  Refresh Quota";
}
async function poll() {
  if (loading || document.visibilityState !== "visible") return;
  loading = true;
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw Error();
    data = await response.json();
    received = Date.now();
    $("#connection").textContent = "Local · Live";
    $("#connection").className = "live";
    $("#quota").replaceChildren(...["claude","codex","antigravity"].map(quotaPanel));
    $("#notes").replaceChildren(...data.coverage_notes.map(note => el("p","",note)));
    renderCards();
    tick();
  } catch {
    $("#connection").textContent = "Offline · Last known state";
    $("#connection").className = "";
    tick();
  } finally {
    loading = false;
  }
}
$("#refresh").onclick = async () => {
  refreshing = true;
  tick();
  const notice = $("#notice");
  notice.textContent = "";
  try {
    const response = await fetch("/api/refresh-quota", {
      method: "POST", body: JSON.stringify({provider: "all"}),
      headers: {"Content-Type": "application/json", "X-Glancery-Token": $("meta[name=glancery-token]").content}
    });
    if (!response.ok) throw Error();
    const body = await response.json();
    const errors = Object.values(body).map(item => item.error).filter(Boolean);
    const notes = [...new Set(Object.values(body).map(item => item.note).filter(Boolean))];
    notice.className = errors.length ? "error" : "";
    notice.textContent = errors.join(" ") || (notes.length ? notes.join(" · ") : "Cached quotas updated. Claude updates on the next turn.");
  } catch {
    notice.className = "error";
    notice.textContent = "Refresh unavailable. Reload the board to reconnect.";
  } finally {
    refreshing = false;
    await poll();
    tick();
  }
};
document.addEventListener("visibilitychange", poll);
setInterval(poll, 2500);
setInterval(tick, 1000);
poll();
