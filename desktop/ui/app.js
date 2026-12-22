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
const SIDE = { top: [0, -1], bottom: [0, 1], left: [-1, 0], right: [1, 0], free: [0, 0] };
const KEYS = ['w', 'h', 'x', 'y', 'r', 'panel', 'seen'];

function restAt({ view, edge, pill: [w, h] }) {
  if (view === 'open') return { ...PANEL, x: 0, y: 0, r: 38, panel: 1, seen: 1 };
  const [sx, sy] = SIDE[edge], out = view === 'hidden' ? 1 : 0;
  return {
    w, h, r: h / 2, panel: 0, seen: 1 - out,
    x: sx * ((PANEL.w - w) / 2 + out * (w + GAP + 12)),
    y: sy * ((PANEL.h - h) / 2 + out * (h + GAP + 12)),
  };
}

const still = matchMedia('(prefers-reduced-motion: reduce)');
const glass = createGlass($('glass'));
let goal = restAt({ view: 'hidden', edge: 'top', pill: [238, 44] });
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

const NAMES = { claude: 'Claude', codex: 'Codex', antigravity: 'Gemini' };
const POOLS = [['claude', 'Claude'], ['codex', 'Codex'], ['antigravity', 'Gemini'], ['antigravity_claude', 'Claude']];
const WEEK = 7 * 86400;
// What each state is called in the panel heading, before the time.
const STATE = { waiting: '在等你', failed: '失败了', lost: '断了', done: '做完了', stopped: '停下了' };

function ago(since) {
  const minutes = Math.floor(Math.max(0, Date.now() / 1000 - since) / 60);
  if (minutes < 60) return `${Math.max(1, minutes)} 分`;
  return `${Math.floor(minutes / 60)} 时 ${minutes % 60} 分`;
}

function line(title, note, state) {
  const li = el('li');
  li.append(el('span', '', title), el('span', `soft ${state}`, note));
  return li;
}

function until(seconds) {
  if (seconds >= 36 * 3600) return `${Math.round(seconds / 86400)} 天`;
  if (seconds >= 3600) return `${Math.round(seconds / 3600)} 时`;
  return `${Math.max(1, Math.round(seconds / 60))} 分`;
}

// White is the quota that is left, the tick is the time that is left. Quota beyond the tick is
// spare (green); a gap before it was used up faster than the week passes (orange).
function quotaRow(key, name, pool) {
  const li = el('li', key === 'antigravity_claude' ? 'sub' : ''), bar = el('div', 'bar');
  const rest = pool?.resets ? Math.max(0, pool.resets - Date.now() / 1000) : null;
  const left = pool?.left ?? 0, time = rest === null ? left : Math.min(100, rest / WEEK * 100);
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
  li.append(el('span', 'soft', name), bar, el('span', 'left', pool ? `${Math.round(pool.left)}%` : '—'),
    el('span', 'time soft', rest === null ? '' : until(rest)));
  return li;
}

function render({ edge, data }) {
  const rows = data?.rows ?? [];
  const running = rows.filter((r) => r.state === 'running');
  const top = rows.find((r) => r.state !== 'running');
  const state = top?.state ?? 'calm';
  const count = `${running.length} 个在跑`;

  const narrow = edge === 'left' || edge === 'right';
  $('pill').className = state;
  $('pill-title').textContent = narrow ? '' : top ? top.title : count;
  $('pill-time').textContent = top ? ago(top.since) : '';

  const label = $('label');
  label.className = state;
  label.replaceChildren(...(top ? [el('i', 'dot')] : []), !data ? '没有数据'
    : top ? `${top.by || NAMES[top.source] || '任务'} ${STATE[state]} · ${ago(top.since)}` : running.length ? count : '没有任务在跑');
  $('title').textContent = !data ? '没连上 glancery' : top ? top.title : '现在没人等你';

  const rest = rows.filter((r) => r !== top);
  const fits = rest.length > 2 ? 1 : 2;
  const items = rest.slice(0, fits).map((r) => line([r.by, r.title].filter(Boolean).join(' · '), r.state === 'running' ? ago(r.since) : STATE[r.state], r.state));
  if (rest.length > fits) {
    const more = el('li');
    more.append(el('span', 'more', `还有 ${rest.length - fits} 个`));
    items.push(more);
  }
  $('running').replaceChildren(...items);

  $('quota').replaceChildren(...POOLS.map(([key, name]) => quotaRow(key, name, data?.quota[key])));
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

function tick(t) {
  // Fixed small steps keep the spring stable when a frame is late.
  let rest = Math.min(0.05, last ? (t - last) / 1000 : 1 / 60), moving = false;
  last = t;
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
async function film() {
  if (filming) return;
  filming = true;
  while (view !== 'hidden' || ticking) {
    const start = performance.now();
    if (glass.setBackdrop(await invoke('backdrop'))) { frameDirty = true; wake(); }
    const gap = dragging ? 12 : view === 'open' || ticking ? 33 : 100;
    await new Promise((r) => setTimeout(r, Math.max(4, gap - (performance.now() - start))));
  }
  filming = false;
}

async function show(data) {
  if (!data) return;
  shown = data;
  render(data);
  if (view === 'hidden' && !ticking) {
    // Start from behind the current edge, which may have changed while hidden.
    Object.assign(now, restAt({ ...data, view: 'hidden' }));
  }
  if (view === 'hidden' && data.view !== 'hidden') {
    // Have the first picture ready before the glass drops in.
    glass.setBackdrop(await invoke('backdrop'));
  }
  ({ view, edge, bounds, dragging } = data);
  goal = restAt(data);
  document.documentElement.classList.toggle('dragging', dragging);
  frameDirty = true;
  wake();
  film();
}

// Times move on even when nothing else changes.
setInterval(() => { if (shown && view !== 'hidden') render(shown); }, 15000);
addEventListener('resize', () => { frameDirty = true; wake(); });
addEventListener('contextmenu', (e) => e.preventDefault());
await listen('view', (e) => show(e.payload));
show(await invoke('state'));
