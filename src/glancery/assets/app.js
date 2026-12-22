"use strict";

const $ = selector => document.querySelector(selector);
const root = document.documentElement;
const names = {claude: "Claude", codex: "Codex", antigravity: "Antigravity", gemini: "Gemini", worker: "Worker"};
const labels = {running: "Running", waiting_approval: "Waiting for approval", idle: "Idle",
  disconnected: "Disconnected", failed: "Failed", unknown: "Unknown · stale",
  ended: "Ended", cancelled: "Cancelled"};
const paths = {
  mark: "M20 7a9 9 0 1 0 1 8h-6l-2-6-3 7-1.5-4H4",
  claude: "M12 2v6m0 8v6M2 12h6m8 0h6M5 5l4.2 4.2m5.6 5.6L19 19M5 19l4.2-4.2m5.6-5.6L19 5",
  codex: "M12 2 21 7v10l-9 5-9-5V7zM3 12l9-5 4.5 2.5v5L12 17l-4.5-2.5v-5M12 17l9-5M12 7l4.5-2.5",
  antigravity: "M12 1.8C13.2 8 16 10.8 22.2 12 16 13.2 13.2 16 12 22.2 10.8 16 8 13.2 1.8 12 8 10.8 10.8 8 12 1.8Z",
  worker: "M5 4h14q3 0 3 3v10q0 3-3 3H5q-3 0-3-3V7q0-3 3-3ZM6.5 9l3 3-3 3m6 0h5",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  folder: "M2 7V6q0-2 2-2h5l2.5 3H20q2 0 2 2v9q0 2-2 2H4q-2 0-2-2ZM2 10h20",
  refresh: "M20 9a8.5 8.5 0 0 0-14.5-3L3 9m0-5v5h5m-4 6a8.5 8.5 0 0 0 14.5 3l2.5-3m0 5v-5h-5",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  moon: "M21 14A9.3 9.3 0 0 1 10 3a9.3 9.3 0 1 0 11 11Z",
  chevron: "m9 5 7 7-7 7",
  copy: "M9 5H6q-2 0-2 2v13q0 2 2 2h12q2 0 2-2V7q0-2-2-2h-3M9 3h6v4H9z",
  check: "m4 12 5 5L20 6",
  alert: "M10.3 4a2 2 0 0 1 3.4 0L22 18a2 2 0 0 1-1.7 3H3.7A2 2 0 0 1 2 18ZM12 9v5m0 3v.1",
  retry: "M4 10a8.5 8.5 0 1 1 1 7M4 4v6h6",
  compact: "M3 4h18v16H3zM7 9h10M7 15h10",
  full: "M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5",
  magnifier: "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6",
  fork: "M1 0C1 16 23 8 23 24"
};

function el(tag, cls = "", text = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  return node;
}

function icon(name, size = 14) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add(name);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

function brand(source) {
  const key = Object.hasOwn(names, source) ? source : "worker";
  return key === "gemini" ? "antigravity" : key;
}

const providerName = source => Object.hasOwn(names, source) ? names[source] : source;

function badge(source) {
  const key = brand(source);
  const node = el("span", "badge " + key);
  node.title = providerName(source);
  node.setAttribute("aria-label", node.title);
  node.setAttribute("role", "img");
  node.append(icon(key, 21));
  return node;
}

const expanded = new Set();
let data, tab = "All", loading = false, refreshing = false, received = 0;
const system = matchMedia("(prefers-color-scheme: dark)");
let theme = localStorage.getItem("theme");
function applyTheme() {
  root.dataset.theme = theme || (system.matches ? "dark" : "light");
  const dark = root.dataset.theme === "dark";
  const button = $("#theme");
  button.title = dark ? "Use light theme" : "Use dark theme";
  button.setAttribute("aria-label", button.title);
  button.replaceChildren(icon(dark ? "sun" : "moon", 16));
}
system.addEventListener("change", applyTheme);
$("#theme").addEventListener("click", () => {
  theme = root.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("theme", theme);
  applyTheme();
});
applyTheme();

function applyMode(compact) {
  root.classList.toggle("compact", compact);
  $("#mode").replaceChildren(icon(compact ? "full" : "compact"), compact ? "Full" : "Compact");
  $("#usage").textContent = compact ? "Lowest remaining" : "Quota remaining";
}
$("#mode").addEventListener("click", () => {
  const compact = !root.classList.contains("compact");
  history.replaceState(null, "", compact ? "/?mode=compact" : "/");
  applyMode(compact);
});
applyMode(new URLSearchParams(location.search).get("mode") === "compact");
$("#mark").append(icon("mark", 23));
$(".search").prepend(icon("magnifier", 15));
$("#refresh").prepend(icon("refresh"));

function duration(seconds) {
  const s = Math.floor(Math.max(0, seconds));
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s / 60) + "m " + s % 60 + "s";
  return Math.floor(s / 3600) + "h " + Math.floor(s / 60) % 60 + "m";
}

function ago(seconds) {
  const s = Math.floor(Math.max(0, seconds));
  if (s < 60) return s + "s ago";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return Math.floor(s / 86400) + "d ago";
}

function clock(ts, date = false) {
  return new Date(ts).toLocaleString(undefined, date ?
    {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"} :
    {hour: "2-digit", minute: "2-digit", second: "2-digit"});
}

function ageText(ts, seconds, prefix = "") {
  const node = el("span", "", prefix + ago(seconds));
  node.dataset.seen = ts;
  node.dataset.prefix = prefix;
  node.title = clock(ts, true);
  return node;
}

const percent = value => value == null ? "Unknown" : +value.toFixed(1) + "%";
const health = value => value == null ? "" : value >= 50 ? "healthy" : value >= 20 ? "low" : "critical";

function quotaPanel(provider) {
  const quota = data.quotas[provider];
  const windows = provider === "claude" ?
    [["5h", quota.five_hour], ["7d", quota.seven_day]] :
    quota?.windows.map(w => {
      const label = w.group ? [w.group, w.window || w.name || w.id] : [w.name || w.id, w.window];
      return [label.filter(Boolean).join(" · ") || "Quota", w];
    }) || [];
  const available = windows.filter(([, item]) => item != null);
  const source = quota?.source || available[0]?.[1].source;
  const panel = el("div", "meter");
  const header = el("div", "bar");
  header.append(badge(provider), el("h3", "", names[provider]),
    el("span", "source push", !source ? "No data" : source === "manual" ? "Manual" : "Passive"));
  panel.append(header);
  if (!available.length) panel.append(el("p", "missing", "No snapshot yet"));
  for (const [name, item] of available.length ? windows : []) {
    const row = el("div", "bar window", name);
    const value = item?.remaining_percent;
    row.append(el("strong", "push", percent(value)));
    const track = el("div", "track");
    const fill = el("div", "fill " + health(value));
    fill.style.width = (value ?? 0) + "%";
    track.append(fill);
    const info = el("small", "", item?.resets_at ? "Resets " + clock(item.resets_at, true) : "Reset unknown");
    const captured = item?.captured_at || quota?.captured_at;
    if (captured && item) info.append(" · ", ageText(captured, 0));
    panel.append(row, track, info);
  }
  if (quota?.available_count != null) panel.append(el("p", "credits", quota.available_count + " reset credits"));

  const lowest = available.length ? Math.min(...available.map(([, w]) => w.remaining_percent)) : null;
  const summary = el("span", "mini-quota " + health(lowest));
  summary.title = names[provider] + " · " + (available.map(([name, w]) =>
    name + " " + percent(w.remaining_percent)).join(" · ") || "No data");
  summary.append(badge(provider), lowest == null ? "No data" : percent(lowest));
  const box = el("div", "provider");
  box.append(summary, panel);
  return box;
}

const identity = card => JSON.stringify([card.source, card.session_id, card.run_id]);
const parts = card => (card.cwd || "").split(/[\\/]/).filter(Boolean);
const title = card => card.label || card.title || parts(card).at(-1) || card.role || card.run_id || card.session_id;
const active = card => ["running", "waiting_approval"].includes(card.status);
const statusText = card => card.waiting_unconfirmed ? "Waiting · unconfirmed" : labels[card.status];

function participants(card) {
  return [card, ...card.children.flatMap(participants)];
}

function runtime(card) {
  const node = el("span", "bar runtime");
  const value = card.status === "unknown" ?
    ageText(card.last_activity_at, card.last_seen_s, "Last seen ") :
    el("span", "", duration(card.elapsed_s));
  if (active(card)) value.dataset.start = card.started_at;
  node.append(icon("clock", 13), value);
  return node;
}

function retry(count) {
  const node = el("span", "bar retry-count", count);
  node.title = "Retry " + count;
  node.prepend(icon("retry", 12));
  return node;
}

function warning() {
  const node = el("span", "bar warning");
  node.title = "Empty answer";
  node.append(icon("alert", 13), el("span", "", node.title));
  return node;
}

function metadata(card) {
  const box = el("div", "metadata");
  const list = el("dl");
  for (const [key, value] of [["Model", card.model], ["Directory", card.cwd],
    ["Session / Run", card.session_id || card.run_id], ["Source", providerName(card.source)],
    ["Role", card.role], ["Retry of", card.retry_of], ["Exit code", card.exit_code], ["Outcome", card.outcome]]) {
    if (value == null && ["Role", "Retry of", "Exit code"].includes(key)) continue;
    list.append(el("dt", "", key), el("dd", "", value ?? "—"));
  }
  const last = el("dd");
  last.append(ageText(card.last_activity_at, card.last_seen_s));
  list.append(el("dt", "", "Last seen"), last);
  box.append(list);
  if (card.caller_ambiguous) box.append(el("p", "ambiguous", "Multiple possible callers"));
  if (card.log_path) {
    const copy = el("button", "control copy-log");
    copy.title = card.log_path;
    const reset = () => copy.replaceChildren(icon("copy"), "Copy log path");
    reset();
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(card.log_path);
        copy.replaceChildren(icon("check"), "Copied");
        setTimeout(reset, 1800);
      } catch {
        copy.replaceChildren(icon("alert"), "Clipboard unavailable");
        if (!box.querySelector("code")) box.append(el("code", "", card.log_path));
      }
    });
    box.append(copy);
  }
  return box;
}

function accordion(box, button, card, content) {
  const key = identity(card);
  const drawer = el("div", "drawer");
  const clip = el("div", "clip");
  drawer.append(clip);
  box.append(button, drawer);
  function toggle(open) {
    if (open && !clip.firstChild) clip.append(content());
    button.setAttribute("aria-expanded", String(open));
    box.classList.toggle("open", open);
    drawer.inert = !open;
    if (open) expanded.add(key); else expanded.delete(key);
  }
  toggle(expanded.has(key));
  button.addEventListener("click", () => {
    toggle(!expanded.has(key));
    tick();
  });
}

function timeline(card) {
  const list = el("div", "timeline");
  const events = [...card.timeline, ...card.children.map(child => ({ts: child.started_at, child}))];
  for (const event of events.sort((a, b) => a.ts.localeCompare(b.ts))) {
    const {ts, kind, child} = event;
    const item = el("div", "event");
    const when = el("time", "", clock(ts));
    when.dateTime = ts;
    when.title = clock(ts, true);
    let state = "done";
    if (child) state = child.status;
    else if (kind === "turn_failed") state = "failed";
    else if (kind === "turn_interrupted") state = "cancelled";
    else if (event === card.timeline.at(-1) && (!active(card) || !["run_end", "session_end", "idle", "turn_end"].includes(kind))) {
      state = card.status;
    }
    if (child?.retry_count) {
      item.classList.add("branch");
      item.append(icon("fork", 24));
    }
    item.append(el("span", "node " + state));
    if (!child) {
      item.append(when, el("span", "kind", kind.replaceAll("_", " ")));
    } else {
      const button = el("button", "child");
      const row = el("span", "bar");
      row.append(when, el("strong", "truncate", title(child)));
      if (child.retry_count) row.append(retry(child.retry_count));
      row.append(icon("chevron", 13));
      const meta = el("span", "bar child-meta");
      meta.append(el("span", "status " + child.status, statusText(child)), runtime(child));
      if (child.warning) meta.append(warning());
      button.append(row, meta);
      accordion(item, button, child, () => {
        const info = el("div", "child-detail");
        info.append(metadata(child), timeline(child));
        return info;
      });
    }
    list.append(item);
  }
  return list;
}

function details(card, agents) {
  const panel = el("div", "panel");
  const columns = el("div", "detail");
  columns.append(timeline(card), metadata(card));
  const chips = el("div", "bar agents");
  const seen = new Set();
  for (const agent of agents) {
    const label = agent.model || providerName(agent.source);
    const key = JSON.stringify([agent.source, label]);
    if (seen.has(key)) continue;
    seen.add(key);
    const chip = el("span", "bar agent");
    chip.append(badge(agent.source), el("span", "truncate", label));
    chip.title = label;
    chips.append(chip);
  }
  panel.append(columns, chips);
  return panel;
}

function makeCard(card) {
  const agents = participants(card);
  const box = el("article", "card");
  if (card.status === "waiting_approval") box.classList.add("attention");
  const button = el("button", "bar summary");
  const lines = el("span", "lines");
  const top = el("span", "bar");
  const heading = el("span", "title truncate", title(card));
  heading.title = heading.textContent;
  top.append(heading);
  if (card.retry_count) top.append(retry(card.retry_count));
  const pill = el("span", "bar pill push " + card.status, statusText(card));
  pill.prepend(el("span", "dot"));
  top.append(pill);

  const bottom = el("span", "bar minor");
  bottom.append(runtime(card));
  if (card.cwd) {
    const path = el("span", "bar path");
    path.title = card.cwd;
    path.append(icon("folder", 13), el("span", "truncate", parts(card).slice(-2).join("/") || card.cwd));
    bottom.append(path);
  }
  if (card.warning) bottom.append(warning());
  const stack = el("span", "bar stack push");
  const providers = [...new Set(agents.map(c => c.source))];
  for (const source of providers.slice(0, 3)) stack.append(badge(source));
  if (agents.length > 1) {
    const count = el("span", "runs", "+" + (agents.length - 1));
    count.title = agents.length === 2 ? "1 child run" : (agents.length - 1) + " child runs";
    stack.append(count);
  }
  bottom.append(stack, icon("chevron", 14));
  lines.append(top, bottom);
  button.append(badge(card.source), lines);
  accordion(box, button, card, () => details(card, agents));
  return box;
}

function renderCards() {
  if (!data) return;
  const query = $("#filter").value.toLowerCase().trim();
  const match = c => [title(c), c.cwd, c.model, c.source].join(" ").toLowerCase().includes(query) || c.children.some(match);
  const matches = data.cards.filter(match);
  const groups = {
    All: matches, Waiting: matches.filter(c => c.status === "waiting_approval"),
    Running: matches.filter(c => c.status === "running"), Recent: matches.filter(c => !active(c))
  };
  for (const key of ["Waiting", "Running"]) {
    const badge = $("#" + key.toLowerCase());
    badge.textContent = groups[key].length;
    badge.classList.toggle("present", groups[key].length > 0);
  }
  const cards = groups[tab];
  $("#count").textContent = cards.length;
  const parent = $("#cards");
  const old = new Map([...parent.children].map(node => [node.key, node]));
  const nodes = cards.map(card => {
    const key = identity(card);
    // Keep focus, animations and open drawers when only the clocks change.
    const version = JSON.stringify(card, (k, v) => k === "elapsed_s" || k === "last_seen_s" ? undefined : v);
    if (old.get(key)?.version === version) return old.get(key);
    return Object.assign(makeCard(card), {key, version});
  });
  if (!nodes.length) {
    const empty = el("div", "empty");
    empty.append(icon(data.cards.length ? "magnifier" : "mark", 28),
      el("h3", "", data.cards.length ? "No matching agents" : "Waiting for activity"),
      el("p", "", data.cards.length ? "Try another filter." : "Start an agent with hooks installed or report a run with glancery emit."));
    nodes.push(empty);
  }
  nodes.forEach((node, i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
  });
  while (parent.children.length > nodes.length) parent.lastChild.remove();
}

for (const button of document.querySelectorAll("nav button")) {
  button.addEventListener("click", () => {
    $("nav [aria-pressed=true]").setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    tab = button.dataset.filter;
    renderCards();
    tick();
  });
}
$("#filter").addEventListener("input", () => {
  renderCards();
  tick();
});

function tick() {
  if (!data || document.visibilityState !== "visible") return;
  const live = $("#connection").classList.contains("live");
  const passed = live ? (Date.now() - received) / 1000 : 0;
  const now = Date.parse(data.server_time) / 1000 + passed;
  document.querySelectorAll("[data-start]").forEach(node => {
    node.textContent = duration(now - Date.parse(node.dataset.start) / 1000);
  });
  document.querySelectorAll("[data-seen]").forEach(node => {
    node.textContent = node.dataset.prefix + ago(now - Date.parse(node.dataset.seen) / 1000);
  });
  const cooldowns = Object.values(data.cooldowns);
  const wait = cooldowns.length ? Math.ceil(Math.min(...cooldowns) - passed) : 0;
  $("#refresh").disabled = refreshing || wait > 0 || !live;
  $("#refresh").classList.toggle("busy", refreshing);
  $("#refresh span").textContent = refreshing ? "Refreshing…" : wait > 0 ? "Refresh in " + duration(wait) : "Refresh Quota";
}

async function poll() {
  if (loading || document.visibilityState !== "visible") return;
  loading = true;
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw Error();
    const previous = data;
    data = await response.json();
    received = Date.now();
    $("#connection").textContent = "Local · Live";
    $("#connection").className = "live";
    if (JSON.stringify(previous?.quotas) !== JSON.stringify(data.quotas)) {
      $("#quota").replaceChildren(...["claude", "codex", "antigravity"].map(quotaPanel));
    }
    $("#notes").replaceChildren(...data.coverage_notes.map(note => el("p", "", note)));
    renderCards();
    tick();
  } catch {
    $("#connection").textContent = data ? "Offline · Cached" : "Offline";
    $("#connection").className = "offline";
    tick();
  } finally {
    loading = false;
  }
}

$("#refresh").addEventListener("click", async () => {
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
});
document.addEventListener("visibilitychange", poll);
setInterval(poll, 2500);
setInterval(tick, 1000);
poll();
