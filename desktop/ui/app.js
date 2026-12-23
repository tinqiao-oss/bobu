import { createGlass } from './glass.js';

const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

// The open panel is always in the middle of the window; the pill sits on the side of the
// attached edge and slides out over it to hide.
const PANEL = { w: 680, h: 196 };
const GAP = 14;
// The longest pill, in a row and in a column. The same numbers are in island.rs.
const LONGEST = [680, 300];
const SIDE = { top: [0, -1], bottom: [0, 1], left: [-1, 0], right: [1, 0], free: [0, 0] };
const KEYS = ['w', 'h', 'x', 'y', 'r', 'panel', 'seen'];

function restAt({ view, edge, pill: [w, h] }) {
  if (view === 'open') return { ...PANEL, x: 0, y: 0, r: 38, panel: 1, seen: 1 };
  const [sx, sy] = SIDE[edge], out = view === 'hidden' ? 1 : 0;
  return {
    w, h, r: Math.min(w, h) / 2, panel: 0, seen: 1 - out,
    x: sx * ((PANEL.w - w) / 2 + out * (w + GAP + 12)),
    y: sy * ((PANEL.h - h) / 2 + out * (h + GAP + 12)),
  };
}

const still = matchMedia('(prefers-reduced-motion: reduce)');
const glass = createGlass($('glass'), (works) => {
  $('island').classList.toggle('plain', !works);
  frameDirty = true;
  if (view !== 'hidden') wake();
});
let goal = restAt({ view: 'hidden', edge: 'top', pill: [120, 44] });
const now = { ...goal };
const speed = Object.fromEntries(KEYS.map((k) => [k, 0]));
let view = 'hidden';
let edge = 'top';
let bounds = null;
let dragging = false;
let frameDirty = true;
let last = 0;
let ticking = false;
let shown = null;
let fitted = {};
// Quotas that were read. One whose week has just ended has no value until it is read again.
const known = new Set();
let turn = 0;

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
    noData: '没有数据', offline: '没连上 bobu', noAgents: '没有找到支持的智能体',
    state: '状态', quota: '额度', and: '和', comma: '、', unreadable: (what) => `读不到 ${what}，格式可能变了`,
    taken: (keys) => `快捷键 ${keys} 被占用，可在右键菜单里换`,
  },
  en: {
    states: { waiting: 'needs you', failed: 'failed', lost: 'was cut off', done: 'finished', stopped: 'stopped' },
    minutes: (n) => `${n} min`, hours: (n) => `${n} h`, days: (n) => `${n} d`,
    old: (hours) => (hours < 36 ? `${hours} h ago` : `${Math.round(hours / 24)} d ago`),
    left: 'Left this week', resets: 'Resets in', running: 'Running', idle: 'Idle', task: 'Task',
    tasks: (n) => (n === 1 ? '1 task running' : `${n} tasks running`), none: 'Nothing running', more: (n) => `${n} more`,
    noData: 'No data', offline: 'Not connected to bobu', noAgents: 'No agent found',
    state: 'status', quota: 'quota', and: '/', comma: ', ', unreadable: (what) => `Can’t read ${what} (new format?)`,
    taken: (keys) => `${keys} is taken; right-click to change it`,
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

function logo(agent) {
  const img = el('img');
  [img.alt, img.src] = [AGENTS[agent][0], `logos/${AGENTS[agent][1]}.svg`];
  return img;
}

// The logo of who does the work, or a dot for others.
function mark(agent) {
  return agent ? logo(agent) : el('i', 'other');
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
  li.append(mark(agent), el('span', 'name', [row.by, row.title].filter(Boolean).join(' · ')));
  if (row.model) li.append(el('span', 'model', modelOf(row)));
  if (!detailed) li.append(...chips([row]));
  li.append(el('span', `soft ${row.state}`, running ? ago(row.since) : t.states[row.state]));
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

// One agent in the pill, followed by the subagents it runs. A light circles the logo while it
// works, with a number if several of its sessions do. The dot is its most urgent other state.
// The ring is the quota left, in the colours of the bars in the panel; without a weekly quota there is none.
function badge(agent, rows, pool) {
  const on = rows.filter((r) => r.state === 'running').length, subs = chips(rows);
  const unit = el('div', subs.length ? 'unit busy' : 'unit'), box = el('div', on ? 'agent on' : 'agent');
  const left = pool?.left ?? 0, time = weekLeft(pool), ring = document.createElementNS(SVG, 'svg');
  ring.setAttribute('viewBox', '0 0 28 28');
  const arc = (cls, from, to) => {
    if (to - from < 0.5) return;
    const c = document.createElementNS(SVG, 'circle');
    for (const [k, v] of Object.entries({ class: cls, cx: 14, cy: 14, r: 13, pathLength: 100,
      'stroke-dasharray': `${to - from} 100`, 'stroke-dashoffset': -from })) c.setAttribute(k, v);
    ring.append(c);
  };
  if (known.has(agent)) {
    arc('track', 0, 100);
    arc('left', 0, Math.min(left, time));
    arc('spare', time, left);
    arc('fast', left, time);
  }
  box.append(ring, logo(agent));
  if (on) {
    const spin = el('i', 'spin');
    // Every update builds new elements; this keeps the light where it was.
    spin.style.animationDelay = `${-performance.now() % 1600}ms`;
    box.append(spin);
    if (on > 1) box.append(el('b', 'count', `${on}`));
  }
  // Rows come sorted by urgency.
  const top = rows.find((r) => r.state !== 'running');
  if (top) box.append(el('i', `dot ${top.state}`));
  unit.append(box, ...subs);
  return unit;
}

// White is the quota that is left, the tick is the time that is left. Quota beyond the tick is
// spare (green); a gap before it was used up faster than the week passes (orange).
function quotaRow(key, agent, pool) {
  const li = el('li', key === 'antigravity_claude' ? 'sub' : ''), bar = el('div', 'bar');
  const rest = pool?.resets ? Math.max(0, pool.resets - Date.now() / 1000) : null;
  const left = pool?.left ?? 0, time = weekLeft(pool);
  const part = (cls, from, to) => {
    const i = el('i', cls);
    i.style.left = `${from}%`;
    i.style.width = `${to - from}%`;
    bar.append(i);
  };
  part('', 0, Math.min(left, time));
  if (left > time) part('spare', time, left);
  if (left < time) part('fast', left, time);
  if (rest !== null) {
    const tick = el('b');
    tick.style.left = `${time}%`;
    bar.append(tick);
  }
  const age = pool ? Date.now() / 1000 - pool.at : 0, old = age > STALE;
  if (old) li.classList.add('stale');
  li.append(logo(agent), bar, el('span', 'left', pool ? `${Math.round(pool.left)}%` : '—'),
    el('span', 'time soft', old ? t.old(Math.round(age / 3600)) : rest === null ? '' : until(rest)));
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

function render({ edge, data, lang, hidden, taken }) {
  t = TEXT[lang] ?? TEXT.en;
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  const agents = Object.keys(AGENTS).filter((k) => !hidden.includes(k));
  const rows = (data?.rows ?? []).filter((r) => !hidden.includes(agentOf(r)));
  // Agents that were never used here stay away, unless there are none at all.
  const used = agents.filter((k) => data?.agents?.includes(k) || rows.some((r) => agentOf(r) === k));
  const mine = used.length ? used : agents;
  for (const key of Object.keys(data?.quota ?? {})) known.add(key);
  const running = rows.filter((r) => r.state === 'running');
  const top = rows.find((r) => r.state !== 'running');
  const state = top?.state ?? 'calm';

  const tall = edge === 'left' || edge === 'right', units = $('agents');
  $('pill').className = tall ? 'tall' : '';
  units.replaceChildren(...mine.map((k) => badge(k, rows.filter((r) => agentOf(r) === k), data?.quota[k])));
  // An even number keeps the pill, which is centred, on whole pixels. What does not fit gets smaller.
  units.style.zoom = 1;
  const size = tall ? units.offsetHeight : units.offsetWidth, room = LONGEST[tall ? 1 : 0] - 16;
  if (size > room) units.style.zoom = room / size;
  const length = Math.min(room, Math.ceil(size / 2) * 2) + 16, busy = rows.length > 0;
  if (length !== fitted.length || busy !== fitted.busy) invoke('fit', fitted = { length, busy });

  const label = $('label');
  label.className = state;
  const who = top && agentOf(top);
  label.replaceChildren(...(top ? [who ? logo(who) : el('i', `dot ${state}`)] : []), !data ? t.noData
    : top ? `${top.by || (who ? '' : t.task)} ${t.states[state]} · ${ago(top.since)}` : running.length ? t.running : t.idle);
  $('title').textContent = !data ? t.offline : top ? top.title
    : running.length ? t.tasks(running.length) : used.length ? t.none : t.noAgents;

  const rest = rows.filter((r) => r !== top);
  const note = notices(agents, data?.unreadable, taken), lines = 3 - note.length;
  const fits = rest.length > lines ? lines - 1 : lines;
  // Lines that are left name the subagents, the first rows first.
  let free = lines - rest.length;
  const detailed = (row) => row.subs?.length && free > 0 && free-- > 0;
  const items = [];
  if (top) {
    if (top.model) label.append(el('span', 'model', modelOf(top)));
    if (detailed(top)) items.push(under(top));
    else label.append(...chips([top]));
  }
  for (const row of rest.slice(0, fits)) items.push(...(detailed(row) ? [line(row, true), under(row)] : [line(row)]));
  $('panel').classList.toggle('full', items.length + (rest.length > fits) + note.length > 2);
  if (rest.length > fits) {
    const more = el('li');
    more.append(el('span', 'more', t.more(rest.length - fits)));
    items.push(more);
  }
  $('running').replaceChildren(...items, ...note);

  // Without a weekly limit, for example with an API key, there is no quota to show.
  const pools = POOLS.filter(([key]) => mine.includes(key.split('_')[0]) && known.has(key));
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
  s.borderRadius = `${now.r}px`;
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
  if (moving || frameDirty) glass.draw(now, bounds, edge === 'free');
  frameDirty = false;
  if (moving) requestAnimationFrame(tick);
  else { ticking = false; last = 0; }
}

function wake() {
  if (!ticking) { ticking = true; requestAnimationFrame(tick); }
}

// Refresh what the glass shows of the screen behind it, only while it is visible.
let filming = false;
let hiddenAt = 0;
async function film() {
  if (filming) return;
  filming = true;
  // After hiding, only as long as it takes to slide out: a hidden page may get no more frames.
  while (view !== 'hidden' || performance.now() - hiddenAt < 600) {
    const start = performance.now();
    if (glass.setBackdrop(await invoke('backdrop'))) { frameDirty = true; wake(); }
    const gap = dragging ? 12 : view === 'open' || ticking ? 33 : 250;
    await new Promise((r) => setTimeout(r, Math.max(4, gap - (performance.now() - start))));
  }
  filming = false;
}

async function show(data) {
  if (!data) return;
  shown = data;
  render(data);
  const mine = ++turn, asleep = view === 'hidden' && !ticking;
  if (asleep) {
    // Start from behind the current edge, which may have changed while hidden.
    Object.assign(now, restAt({ ...data, view: 'hidden' }));
  }
  if (view === 'hidden' && data.view !== 'hidden') {
    // Have the first picture ready before the glass drops in.
    const picture = await invoke('backdrop');
    // Something newer came in the meantime.
    if (mine !== turn) return;
    glass.setBackdrop(picture);
  }
  if (view !== 'hidden' && data.view === 'hidden') hiddenAt = performance.now();
  ({ view, edge, bounds, dragging } = data);
  goal = restAt(data);
  document.documentElement.classList.toggle('dragging', dragging);
  // Nothing to draw, and the screen must not be read.
  if (asleep && view === 'hidden') return;
  frameDirty = true;
  wake();
  film();
}

// Times move on even when nothing else changes.
setInterval(() => { if (shown && view !== 'hidden') render(shown); }, 15000);
addEventListener('resize', () => { frameDirty = true; wake(); });
addEventListener('contextmenu', (e) => { e.preventDefault(); invoke('open_menu'); });
await listen('view', (e) => show(e.payload));
const first = await invoke('state');
if (!shown) show(first);
