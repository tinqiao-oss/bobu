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

// Where the glass rests in each state. y is its top edge.
const REST = {
  hidden: { w: 150, h: 40, y: -64, r: 20, panel: 0 },
  pill: { w: 238, h: 44, y: 14, r: 22, panel: 0 },
  open: { w: 580, h: 196, y: 14, r: 38, panel: 1 },
};
const KEYS = Object.keys(REST.pill);
const still = matchMedia('(prefers-reduced-motion: reduce)');
const glass = createGlass($('glass'));
const now = { ...REST.hidden };
const speed = Object.fromEntries(KEYS.map((k) => [k, 0]));
let view = 'hidden';
let frameDirty = true;
let last = 0;
let ticking = false;

function render(data) {
  const { waiting, running, quota } = data;
  $('pill-title').textContent = waiting ? waiting.title : 'Glancery';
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
  const goal = REST[view];
  let moving = false;
  // Slightly underdamped when opening, no bounce when leaving.
  const k = 300, c = view === 'open' ? 27 : 34;
  for (const key of KEYS) {
    if (still.matches) { now[key] = goal[key]; speed[key] = 0; continue; }
    speed[key] += (k * (goal[key] - now[key]) - c * speed[key]) * dt;
    now[key] += speed[key] * dt;
    const eps = key === 'panel' ? 0.002 : 0.05;
    if (Math.abs(goal[key] - now[key]) > eps || Math.abs(speed[key]) > eps * 20) moving = true;
    else { now[key] = goal[key]; speed[key] = 0; }
  }
  return moving;
}

function layout() {
  const s = $('island').style;
  s.visibility = now.y <= -now.h ? 'hidden' : 'visible';
  s.width = `${now.w}px`;
  s.height = `${now.h}px`;
  s.marginLeft = `${-now.w / 2}px`;
  s.transform = `translateY(${now.y}px)`;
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
  if (moving || frameDirty) glass.draw(now);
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
    const gap = view === 'open' || ticking ? 33 : 100;
    await new Promise((r) => setTimeout(r, Math.max(4, gap - (performance.now() - start))));
  }
  filming = false;
}

async function show(data) {
  render(data);
  if (view === 'hidden' && data.view !== 'hidden') {
    // Have the first picture ready before the glass drops in.
    glass.setBackdrop(await invoke('backdrop'));
  }
  view = data.view;
  frameDirty = true;
  wake();
  film();
}

addEventListener('resize', () => { frameDirty = true; wake(); });
addEventListener('contextmenu', (e) => e.preventDefault());
await listen('view', (e) => show(e.payload));
show(await invoke('state'));
