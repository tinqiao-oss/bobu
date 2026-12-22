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
const PANEL = { w: 580, h: 196 };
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

function render(data) {
  const { waiting, running, quota } = data;
  const narrow = data.edge === 'left' || data.edge === 'right';
  $('pill').className = waiting ? '' : 'calm';
  $('pill-title').textContent = narrow ? '' : waiting ? waiting.title : `${running.length} 个在跑`;
  $('pill-time').textContent = waiting ? `${waiting.minutes} 分` : '';
  const label = $('label');
  label.className = waiting ? '' : 'calm';
  label.replaceChildren(...(waiting ? [el('i', 'dot')] : []), waiting ? `等你批准 ${waiting.minutes} 分钟` : `${running.length} 个任务在跑`);
  $('title').textContent = waiting ? waiting.title : '现在没人等你';
  $('running').replaceChildren(...running.map((t) => {
    const li = el('li');
    li.append(el('span', '', t.title), el('span', 'soft', `${t.minutes} 分`));
    return li;
  }));
  $('quota').replaceChildren(...quota.map(([name, left]) => {
    const li = el('li'), bar = el('div', left < 30 ? 'bar low' : 'bar'), fill = el('i');
    fill.style.width = `${left}%`;
    bar.append(fill);
    li.append(el('span', 'soft', name), bar, el('span', '', `${left}%`));
    return li;
  }));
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

addEventListener('resize', () => { frameDirty = true; wake(); });
addEventListener('contextmenu', (e) => e.preventDefault());
await listen('view', (e) => show(e.payload));
show(await invoke('state'));
