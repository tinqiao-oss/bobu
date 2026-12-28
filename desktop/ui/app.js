const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

// The pill is always in the middle of the window and slides out over the attached edge to hide.
// Where the open panel is from there, so that it fits on the screen, comes with the rest.
const PANEL = { w: 680, h: 196 };
const GAP = 14;
// The longest pill, in a row and in a column. The same numbers are in island.rs.
const LONGEST = [680, 300];
// Per style: how thick the pill is in a row and in a column, the room at its ends, the corners of the pill
// and of the panel, and whether a quota is a ring, in the pill and in the panel.
const LOOKS = {
  plain: { thick: [44, 44], ends: 16, corners: [22, 38], rings: [true, false] },
  dial: { thick: [44, 44], ends: 28, corners: [12, 20], rings: [false, false] },
  notch: { thick: [36, 40], ends: 34, corners: [18, 34], rings: [false, false] },
  discs: { thick: [44, 44], ends: 4, corners: [22, 28], rings: [true, true] },
};
const SIDE = { top: [0, -1], bottom: [0, 1], left: [-1, 0], right: [1, 0], free: [0, 0] };
const KEYS = ['w', 'h', 'x', 'y', 'r', 'panel', 'seen'];

function restAt({ view, edge, pill: [w, h], panel: [x, y] }) {
  if (view === 'open') return { ...PANEL, x, y, r: style.corners[1], panel: 1, seen: 1 };
  const [sx, sy] = SIDE[edge], out = view === 'hidden' ? 1 : 0;
  return {
    w, h, r: style.corners[0], panel: 0, seen: 1 - out,
    x: sx * out * (w + GAP + 12),
    y: sy * out * (h + GAP + 12),
  };
}

const still = matchMedia('(prefers-reduced-motion: reduce)');
const lightTheme = matchMedia('(prefers-color-scheme: light)');
let look = 'plain';
let style = LOOKS[look];
let goal = restAt({ view: 'hidden', edge: 'top', pill: [120, 44], panel: [0, 0] });
const now = { ...goal };
const speed = Object.fromEntries(KEYS.map((k) => [k, 0]));
let view = 'hidden';
let edge = 'top';
let bounds = null;
let last = 0;
let ticking = false;
let shown = null;
let fitted = {};
// An agent that begins to work lights up, once: when that was, and since when the others are at rest.
// Who was away for less than this has only flickered.
const lit = {}, rest = {}, LIGHT = 550, FLICKER = 2000;
// Name, logo, how the `by` of a reported run mentions it, and what the logo already says of a model.
const AGENTS = {
  claude: ['Claude', 'claude', /claude/i],
  codex: ['Codex', 'openai', /codex|gpt/i, /^GPT /],
  antigravity: ['Antigravity', 'antigravity', /gemini|antigravity/i, /^Gemini (\d[\d.]* )?/],
  grok: ['Grok', 'grok', /grok/i, /^Grok /],
};
const POOLS = [['claude', 'claude'], ['codex', 'codex'], ['antigravity', 'antigravity'], ['antigravity_claude', 'claude'], ['grok', 'grok']];
const WEEK = 7 * 86400;
// Quotas are refreshed every half hour, so by then something failed twice.
const STALE = 3600;
const SVG = 'http://www.w3.org/2000/svg';
const TEXT = {
  zh: {
    states: { waiting: '在等你', failed: '失败了', lost: '断了', done: '做完了', stopped: '停下了' },
    minutes: (n) => `${n} 分`, hours: (n) => `${n} 时`, days: (n) => `${n} 天`,
    old: (hours) => (hours < 36 ? `${hours} 小时前` : `${Math.round(hours / 24)} 天前`),
    left: '本周额度还剩', resets: '离重置', running: '进行中', idle: '空闲', task: '任务',
    tasks: (n) => `${n} 个任务正在运行`, none: '当前没有任务', more: (n) => `还有 ${n} 个`,
    noData: '没有数据', unsure: '读不到状态', offline: '没连上 bobu', noAgents: '没有找到支持的智能体',
    state: '状态', quota: '额度', and: '和', comma: '、', unreadable: (what) => `读不到 ${what}，格式可能变了`,
    taken: (keys) => `快捷键 ${keys} 被占用，可在右键菜单里换`, agy: '装上命令行工具 agy 才能看额度',
    claudeOff: 'Claude 额度未开启 · 右键菜单开启',
  },
  en: {
    states: { waiting: 'needs you', failed: 'failed', lost: 'was cut off', done: 'finished', stopped: 'stopped' },
    minutes: (n) => `${n} min`, hours: (n) => `${n} h`, days: (n) => `${n} d`,
    old: (hours) => (hours < 36 ? `${hours} h ago` : `${Math.round(hours / 24)} d ago`),
    left: 'Left this week', resets: 'Resets in', running: 'Running', idle: 'Idle', task: 'Task',
    tasks: (n) => (n === 1 ? '1 task running' : `${n} tasks running`), none: 'Nothing running', more: (n) => `${n} more`,
    noData: 'No data', unsure: 'Status unknown', offline: 'Not connected to bobu', noAgents: 'No agent found',
    state: 'status', quota: 'quota', and: '/', comma: ', ', unreadable: (what) => `Can’t read ${what} (new format?)`,
    taken: (keys) => `${keys} is taken; right-click to change it`, agy: 'Quota needs the agy command-line tool',
    claudeOff: 'Claude quota is off · right-click to enable',
  },
};
let t = TEXT.en;

function ago(since) {
  const minutes = Math.floor(Math.max(0, Date.now() / 1000 - since) / 60);
  if (minutes < 60) return t.minutes(Math.max(1, minutes));
  return `${t.hours(Math.floor(minutes / 60))} ${t.minutes(minutes % 60)}`;
}

function agentOf(row) {
  return AGENTS[row.source] ? row.source : Object.keys(AGENTS).find((k) => AGENTS[k][2].test(row.by));
}

// For a task without a title: some have none, and the user can hide them all.
function nameOf(row) {
  return AGENTS[agentOf(row)]?.[0] || row.by || t.task;
}

// Whether a quota is so old that it is drawn in grey.
function stale(pool) {
  return !!pool && Date.now() / 1000 - pool.at > STALE;
}

function logo(agent) {
  const img = el('img');
  [img.alt, img.src, img.className] = [AGENTS[agent][0], `logos/${AGENTS[agent][1]}.svg`, 'logo'];
  return img;
}

// The logo of who does the work, or a dot for others. It moves while the work is running.
function mark(agent, live) {
  const n = agent ? logo(agent) : el('i', 'other');
  if (live) {
    n.classList.add('live', agent ?? 'other');
    // Every update builds new elements; this keeps the movement where it was.
    n.style.animationDelay = `${-performance.now()}ms`;
  }
  return n;
}

// The model as it is written next to the logo: "6.3 Astra", "Neon", "4.7", "Opus 5.6".
function modelOf(row) {
  return row.model?.replace(AGENTS[agentOf(row)]?.[3] ?? '', '');
}

// Running subagents of these rows: the logo of who does the work, and how many; or also the
// model, or how a reported run calls itself.
function chips(rows, names = false) {
  const groups = new Map();
  for (const sub of rows.flatMap((r) => r.subs ?? [])) {
    const agent = agentOf(sub), name = names ? modelOf(sub) ?? sub.by ?? '' : '', key = `${agent} ${name}`;
    groups.set(key, { agent, name, n: (groups.get(key)?.n ?? 0) + 1 });
  }
  return [...groups.values()].map(({ agent, name, n }) => {
    const chip = el('span', 'chip');
    chip.append(mark(agent), !name ? el('span', 'n', `${n}`) : n > 1 ? `${name} ×${n}` : name);
    return chip;
  });
}

function line(row, detailed) {
  const li = el('li'), agent = agentOf(row), running = row.state === 'running';
  li.append(mark(agent, running), el('span', 'name', [row.by, row.title].filter(Boolean).join(' · ') || nameOf(row)));
  if (row.model) li.append(el('span', 'model', modelOf(row)));
  if (!detailed) li.append(...chips([row]));
  li.append(...context(row), el('span', `soft time ${row.state}`, running ? ago(row.since) : t.states[row.state]));
  return li;
}

// The subagents of the row above, by model.
function under(row) {
  const li = el('li', 'under');
  li.append(...chips([row], true));
  return li;
}

function until(seconds) {
  if (seconds >= 36 * 3600) return t.days(Math.round(seconds / 86400));
  if (seconds >= 3600) return t.hours(Math.round(seconds / 3600));
  return t.minutes(Math.max(1, Math.round(seconds / 60)));
}

// How much of the week is left, in percent; a pool without a reset time counts as on pace.
function weekLeft(pool) {
  return pool?.resets ? Math.min(100, Math.max(0, pool.resets - Date.now() / 1000) / WEEK * 100) : pool?.left ?? 0;
}

// Parts of a bar or of a ring are [class, from, to] in percent.
function bar(parts) {
  const box = el('div', 'bar');
  for (const [cls, from, to] of parts) {
    const i = el('i', cls);
    [i.style.left, i.style.width] = [`${from}%`, `${to - from}%`];
    box.append(i);
  }
  return box;
}

function ring(size, parts) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', `0 0 ${size} ${size}`);
  svg.setAttribute('class', 'ring');
  for (const [cls, from, to] of [['track', 0, 100], ...parts]) {
    const c = document.createElementNS(SVG, 'circle');
    for (const [k, v] of Object.entries({ class: cls, cx: size / 2, cy: size / 2, r: size / 2 - 1, pathLength: 100,
      'stroke-dasharray': `${to - from} 100`, 'stroke-dashoffset': -from })) c.setAttribute(k, v);
    svg.append(c);
  }
  return svg;
}

// How much a conversation holds. When the ring or bar is full it is compacted; close to that it turns yellow.
function context(row, large) {
  if (!row.context) return [];
  const { used, line } = row.context, part = line ? Math.min(100, used / line * 100) : 0, near = part >= 85;
  const parts = [[near ? 'fast' : '', 0, part]], size = (tokens) => `${Math.round(tokens / 1000)}k`;
  const box = el('span', near ? 'context near' : 'context'), n = el('b', '', size(used));
  box.append(...(!line ? [n] : large ? [n, bar(parts), size(line)] : [ring(14, parts), n]));
  return [box];
}

// Seconds until the 5-hour limit of this pool comes back, while it is used up. Nothing is used meanwhile, so an old
// reading still holds, and its end is known without asking again.
function blocked(pool) {
  const short = pool?.short, wait = short ? short.resets - Date.now() / 1000 : 0;
  return short && short.left === 0 && wait > 0 ? wait : 0;
}

// What is left cut into dashes with the same rhythm across colours. The line for what was used too fast stays whole.
function dashed(parts, on, period) {
  const out = [];
  for (const [cls, from, to] of parts) {
    if (cls === 'gap') { out.push([cls, from, to]); continue; }
    for (let k = Math.floor(from / period) * period; k < to; k += period) {
      const a = Math.max(from, k), b = Math.min(to, k + on);
      if (b - a >= 0.4) out.push([cls, a, b]);
    }
  }
  return out;
}

// The quota left, the same everywhere: white is what is left for the rest of the week, green what is spare on
// top of that. A thin yellow line is what was used up faster than the week passes: it is gone, so it must not look
// like something left. The tick is how much of the week is left.
// While its 5-hour limit is used up, what is left of the week is broken and grey: it cannot be had until then.
function meter(pool, round, inPill) {
  const left = pool?.left ?? 0, time = weekLeft(pool), held = !inPill && blocked(pool);
  let parts = [['', 0, Math.min(left, time)], ['spare', time, left], ['gap', left, time]].filter(([, from, to]) => to - from >= 0.5);
  // On, then off, in percent of the whole. The short bars of the dial take longer ones, or they blur into its scale.
  if (held) parts = round ? dashed(parts, 4, 6) : look === 'dial' ? dashed(parts, 6, 10) : dashed(parts, 3, 5);
  if (round) {
    const svg = ring(28, [...parts, ...(pool?.resets ? [['cut', time - 2.6, time + 2.6], ['tick', time - 1.1, time + 1.1]] : [])]);
    if (held) svg.classList.add('held');
    return svg;
  }
  const box = bar(parts);
  if (held) box.classList.add('held');
  if (pool?.resets) {
    const tick = el('b');
    tick.style.left = `${time}%`;
    box.append(tick);
  }
  return box;
}

function percent(pool) {
  const n = el('span', 'left', pool ? `${Math.round(pool.left)}` : '—');
  if (pool) n.append(el('small', '', '%'));
  return n;
}

// Remembers when an agent begins to work.
function light(agent, running, at) {
  if (!running) rest[agent] ??= at;
  else {
    // At the start nobody knows how long it has been working.
    if (at - rest[agent] >= FLICKER) lit[agent] = at;
    delete rest[agent];
  }
}

// One agent in the pill, followed by the subagents it runs. Its logo is bright while it works, with a
// number if several of its sessions do. The dot is its most urgent other state.
function badge(agent, rows, pool) {
  const on = rows.filter((r) => r.state === 'running').length, subs = chips(rows);
  const unit = el('div', subs.length ? 'unit busy' : 'unit'), box = el('div', on ? 'agent on' : 'agent');
  box.append(logo(agent));
  if (stale(pool)) box.classList.add('stale');
  const age = performance.now() - lit[agent];
  if (on && age < LIGHT) {
    box.classList.add('lit');
    // Every update builds new elements; this keeps the movement where it was.
    box.style.setProperty('--age', `${-age}ms`);
  }
  // Without a weekly quota there is none to draw. One whose week has just ended is null until it is read again.
  if (pool !== undefined) box.append(el('span', 'num', pool ? `${Math.round(pool.left)}` : '—'), meter(pool, style.rings[0], true));
  if (on > 1) box.append(el('b', 'count', `${on}`));
  unit.append(box);
  // Rows come sorted by urgency.
  const top = rows.find((r) => r.state !== 'running');
  if (top) box.append(el('i', `dot ${top.state}`));
  if (top?.state === 'waiting') unit.append(el('span', 'say', t.states.waiting));
  unit.append(...subs);
  return unit;
}

function quotaRow(key, agent, pool) {
  const sub = key !== agent, li = el('li', sub ? 'sub' : ''), logos = el('span', 'pair');
  if (sub) {
    const host = logo(key.split('_')[0]);
    host.className = 'host';
    logos.append(host);
  }
  logos.append(logo(agent));
  const old = stale(pool), wait = blocked(pool);
  if (old) li.classList.add('stale');
  const time = old ? t.old(Math.round((Date.now() / 1000 - pool.at) / 3600)) : pool?.resets ? until(Math.max(0, pool.resets - Date.now() / 1000)) : '';
  // Used up for now: when it comes back instead, which matters more than when the week ends.
  const minutes = Math.ceil(wait / 60), back = `5h ${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}`;
  li.append(logos, meter(pool, style.rings[1]), percent(pool), wait ? el('span', 'time back', back) : el('span', 'time soft', time));
  return li;
}

// Which agents the feed no longer understands, most likely because an update changed their files,
// and the shortcut if another program has it.
function notices(agents, { state = [], quota = [] } = {}, taken) {
  const parts = agents.flatMap((k) => {
    const what = [state.includes(k) && t.state, quota.includes(k) && t.quota].filter(Boolean).join(t.and);
    return what ? `${AGENTS[k][0]} ${what}` : [];
  });
  const lines = [parts.length && t.unreadable(parts.join(t.comma)), taken && t.taken(taken)];
  return lines.filter(Boolean).map((text) => el('li', 'notice', text));
}

function render({ edge, data, lang, hidden, taken, claude_quota }) {
  t = TEXT[lang] ?? TEXT.en;
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  const agents = Object.keys(AGENTS).filter((k) => !hidden.includes(k));
  const seen = (r) => !hidden.includes(agentOf(r));
  const rows = (data?.rows ?? []).filter(seen).map((r) => ({ ...r, subs: r.subs?.filter(seen) }));
  // Agents that were never used here stay away, unless there are none at all.
  const used = agents.filter((k) => data?.agents?.includes(k) || rows.some((r) => agentOf(r) === k));
  const mine = used.length ? used : agents;
  const running = rows.filter((r) => r.state === 'running');
  if (data) for (const k of agents) light(k, running.some((r) => agentOf(r) === k), performance.now());
  const top = rows.find((r) => r.state !== 'running');
  const state = top?.state ?? 'calm';
  // One that cannot be read may be running.
  const unsure = agents.some((k) => data?.unreadable?.state?.includes(k));

  const tall = edge === 'left' || edge === 'right', units = $('agents');
  $('pill').className = tall ? 'tall' : '';
  units.replaceChildren(...mine.map((k) => badge(k, rows.filter((r) => agentOf(r) === k), data?.quota[k])));
  // An even number keeps the pill, which is centred, on whole pixels. What does not fit gets smaller.
  units.style.zoom = 1;
  const size = tall ? units.offsetHeight : units.offsetWidth, room = LONGEST[tall ? 1 : 0] - style.ends;
  if (size > room) units.style.zoom = room / size;
  const length = Math.min(room, Math.ceil(size / 2) * 2) + style.ends, thick = style.thick[tall ? 1 : 0], busy = rows.length > 0;
  if (length !== fitted.length || thick !== fitted.thick || busy !== fitted.busy) invoke('fit', fitted = { length, thick, busy });

  const label = $('label');
  label.className = state;
  const who = top && agentOf(top);
  label.replaceChildren(...(top ? [who ? logo(who) : el('i', `dot ${state}`)] : []), !data ? t.noData
    : top ? `${top.by || (who ? '' : t.task)} ${t.states[state]} · ${ago(top.since)}` : running.length ? t.running : unsure ? t.noData : t.idle);
  $('title').textContent = !data ? t.offline : top ? top.title || nameOf(top)
    : running.length ? t.tasks(running.length) : unsure ? t.unsure : used.length ? t.none : t.noAgents;

  const rest = rows.filter((r) => r !== top);
  const note = notices(agents, data?.unreadable, taken), lines = 3 - note.length;
  const fits = rest.length > lines ? lines - 1 : lines;
  // Lines that are left name the subagents, the first rows first.
  let free = lines - rest.length;
  const detailed = (row) => row.subs?.length && free > 0 && free-- > 0;
  const items = [];
  if (top) {
    if (top.model) label.append(el('span', 'model', modelOf(top)));
    const below = detailed(top), beside = below ? [] : chips([top]);
    if (below) items.push(under(top));
    label.append(...beside, ...context(top, !beside.length));
  }
  for (const row of rest.slice(0, fits)) items.push(...(detailed(row) ? [line(row, true), under(row)] : [line(row)]));
  // Its desktop app comes without the tool that tells the quota. That is no fault, so it only takes a line that is left.
  if (free > 0 && mine.includes('antigravity') && data?.missing?.includes('antigravity')) {
    free--;
    const hint = el('li');
    hint.append(logo('antigravity'), el('span', 'more', t.agy));
    items.push(hint);
  }
  if (free > 0 && used.includes('claude') && claude_quota === false && !data?.claude_disabled) {
    free--;
    const hint = el('li');
    hint.append(logo('claude'), el('span', 'more', t.claudeOff));
    items.push(hint);
  }
  $('panel').classList.toggle('full', items.length + (rest.length > fits) + note.length > 2);
  if (rest.length > fits) {
    const more = el('li');
    more.append(el('span', 'more', t.more(rest.length - fits)));
    items.push(more);
  }
  $('running').replaceChildren(...items, ...note);

  // Without a weekly limit, for example with an API key, there is no quota to show.
  const pools = POOLS.filter(([key]) => mine.includes(key.split('_')[0]) && data?.quota[key] !== undefined);
  $('panel').classList.toggle('bare', !pools.length);
  [$('left').textContent, $('resets').textContent] = [t.left, t.resets];
  $('quota').className = pools.length > 4 ? 'dense' : '';
  $('quota').replaceChildren(...pools.map(([key, agent]) => quotaRow(key, agent, data?.quota[key])));
}

function step(dt) {
  let moving = false;
  // Slightly underdamped when opening, no bounce when leaving.
  const k = 300, c = view === 'open' ? 27 : 34;
  for (const key of KEYS) {
    if (still.matches) { now[key] = goal[key]; speed[key] = 0; continue; }
    speed[key] += (k * (goal[key] - now[key]) - c * speed[key]) * dt;
    now[key] += speed[key] * dt;
    const eps = key === 'panel' || key === 'seen' ? 0.002 : 0.05;
    if (Math.abs(goal[key] - now[key]) > eps || Math.abs(speed[key]) > eps * 20) moving = true;
    else { now[key] = goal[key]; speed[key] = 0; }
  }
  return moving;
}

function layout() {
  const s = $('island').style;
  s.visibility = now.seen <= 0 ? 'hidden' : 'visible';
  // A floating island has no edge to slide over, so it fades.
  s.opacity = edge === 'free' ? now.seen : 1;
  document.body.style.clipPath = bounds
    ? `inset(${[bounds[1], innerWidth - bounds[2], innerHeight - bounds[3], bounds[0]].map((v) => `${Math.max(0, v)}px`).join(' ')})`
    : 'none';
  s.width = `${now.w}px`;
  s.height = `${now.h}px`;
  s.transform = `translate(${now.x - now.w / 2}px, ${now.y - now.h / 2}px)`;
  s.setProperty('--r', `${now.r}px`);
  const p = Math.min(1, Math.max(0, now.panel));
  $('pill').style.opacity = Math.max(0, 1 - p * 3.2);
  $('panel').style.opacity = Math.max(0, (p - 0.35) / 0.65);
}

function tick(time) {
  // Fixed small steps keep the spring stable when a frame is late.
  let rest = Math.min(0.05, last ? (time - last) / 1000 : 1 / 60), moving = false;
  last = time;
  for (; rest > 0; rest -= 1 / 240) moving = step(Math.min(rest, 1 / 240));
  layout();
  if (moving) requestAnimationFrame(tick);
  else { ticking = false; last = 0; }
}

function wake() {
  if (!ticking) { ticking = true; requestAnimationFrame(tick); }
}

function show(data) {
  if (!data) return;
  shown = data;
  const root = document.documentElement;
  [look, style] = [data.look, LOOKS[data.look]];
  root.dataset.look = look;
  // The notch is always black.
  root.dataset.theme = look !== 'notch' && (data.theme === 'light' || (data.theme === 'auto' && lightTheme.matches)) ? 'light' : 'dark';
  root.classList.toggle('open', data.view === 'open');
  root.classList.toggle('dragging', data.dragging);
  render(data);
  const asleep = view === 'hidden' && !ticking;
  // Start from behind the current edge, which may have changed while hidden.
  if (asleep) Object.assign(now, restAt({ ...data, view: 'hidden' }));
  // A closed pill that lies still changes its shape at once, like what is in it: gliding costs as much as
  // reading the state of all agents for half a minute.
  else if (view === 'pill' && data.view === 'pill' && edge === data.edge
    && KEYS.every((k) => now[k] === goal[k] && !speed[k])) Object.assign(now, restAt(data));
  ({ view, edge, bounds } = data);
  // While it is dragged it is attached to nothing.
  $('island').dataset.edge = data.dragging ? 'free' : edge;
  goal = restAt(data);
  if (!asleep || view !== 'hidden') wake();
}

// Times move on even when nothing else changes.
setInterval(() => { if (shown && view !== 'hidden') render(shown); }, 15000);
addEventListener('resize', wake);
lightTheme.addEventListener('change', () => show(shown));
addEventListener('contextmenu', (e) => { e.preventDefault(); invoke('open_menu'); });
await listen('view', (e) => show(e.payload));
const first = await invoke('state');
if (!shown) show(first);
