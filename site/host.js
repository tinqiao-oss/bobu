// Stands in for the program around the island: invented tasks, the page as its screen, and the gestures of
// desktop/src/island.rs with the same numbers. Until somebody drags it, it goes where the page has a spot for it,
// large, and is at the top in between.
(() => {
  const PANEL = [680, 196], LONGEST = [680, 300], GAP = 14, SNAP = 48, DRAG_START = 6, DWELL = 260, LEAVE = 450, PEEK = 2500;
  const root = document.documentElement, $ = (id) => document.getElementById(id);
  const start = Date.now() / 1000, day = 86400;
  const TITLES = { zh: ['登录页改版', '修复支付测试', '整理接口文档'], en: ['New sign-in page', 'Fix a flaky test', 'Write API docs'] };
  const haiku = { source: 'claude', model: 'Haiku 5.5' };
  const TASKS = [
    { source: 'antigravity', state: 'waiting', minutes: 2, model: 'Gemini 4 Neon', context: { used: 298000, line: 512000 } },
    { source: 'claude', state: 'running', minutes: 21, model: 'Opus 5.6', context: { used: 216000, line: 367000 },
      subs: [haiku, haiku, { source: 'codex', model: 'GPT 6.3 Astra' }] },
    { source: 'codex', state: 'running', minutes: 4, model: 'GPT 6.3 Astra', context: { used: 121000, line: 450000 } },
  ];
  const quota = (left, days) => ({ left, resets: start + days * day, at: Date.now() / 1000 });
  const scene = { look: 'plain', theme: 'dark', lang: root.lang === 'en' ? 'en' : 'zh', tasks: [2], claude: [74, 3.6] };

  let send, sent, view = 'hidden', pill = [120, 44], place = { edge: 'free', x: 0.5, y: 0.5 }, home = true;
  let center = [0, 0], scale = 1, panel = [0, 0];
  // What it is doing: { drag } or { from, since }; where the button went down; the mouse.
  let motion = null, pressed = null, cursor = null, stay = false, entered = false, menu = null;
  let dwell = 0, leave = 0, frame = 0, film = [], spot = null;

  const clamp = (v, a, b) => Math.min(Math.max(v, a), Math.max(a, b));
  const glide = (ms, slow) => { const t = ms * (slow ? 0.0085 : 0.0173); return (1 + t) * Math.exp(-t); };
  const has = ([l, t, r, b], [x, y]) => x >= l && x <= r && y >= t && y <= b;
  const around = ([x, y], [w, h], k) => [x - w * k / 2, y - h * k / 2, x + w * k / 2, y + h * k / 2];
  const screen = () => ({ w: root.clientWidth, h: innerHeight, scale: clamp(root.clientWidth / (PANEL[0] + 2 * GAP), 0.5, 1) });
  const shape = (edge) => (edge === 'left' || edge === 'right' ? [pill[1], clamp(pill[0], 44, LONGEST[1])] : [clamp(pill[0], 44, LONGEST[0]), pill[1]]);

  // The point closest to c where the whole of something this big fits, at the attached edge.
  function fit(edge, c, size, k) {
    const s = screen(), w = (size[0] / 2 + GAP) * k, h = (size[1] / 2 + GAP) * k, near = scene.look === 'notch' ? GAP * k : 0;
    const x1 = Math.max(s.w - w, w), y1 = Math.max(s.h - h, h), x = clamp(c[0], w, x1), y = clamp(c[1], h, y1);
    return { top: [x, h - near], bottom: [x, y1 + near], left: [w - near, y], right: [x1 + near, y], free: [x, y] }[edge];
  }

  // Where it rests, and how large it is there.
  function rest() {
    const s = screen();
    if (!home) return [fit(place.edge, [place.x * s.w, place.y * s.h], shape(place.edge), s.scale), s.scale];
    // The last spot that has come far enough into view. It waits where its part of the page will stop.
    const all = [...document.querySelectorAll('.spot')].map((el) => [el, el.closest('section').getBoundingClientRect(), el.getBoundingClientRect()]);
    const [el, part, r] = all.findLast(([, part]) => part.top < s.h * 0.5) ?? all[0];
    if (spot && spot !== el) motion = { from: [...center, scale], since: performance.now(), slow: true };
    spot = el;
    const large = r.width / PANEL[0], stop = r.top + r.height / 2 - Math.max(0, part.top);
    const top = fit('top', [0, 0], shape('top'), s.scale)[1], y = stop, full = el.offsetTop + r.height / 2, way = clamp((y - top) / (full - top), 0, 1);
    place = { edge: y > top ? 'free' : 'top', x: 0.5, y: 0 };
    return [[s.w / 2, Math.max(y, top)], s.scale + (large - s.scale) * way];
  }

  function dropped(c) {
    const s = screen(), k = s.scale;
    const near = (edge) => { const [l, t, r, b] = around(c, shape(edge), k); return [t, s.h - b, l, s.w - r].map((gap) => gap <= SNAP * k); };
    const far = [c[1], s.h - c[1], c[0], s.w - c[0]], now = near(place.edge);
    const at = [0, 1, 2, 3].filter((i) => now[i]).sort((a, b) => far[a] - far[b])[0];
    const edge = ['top', 'bottom', 'left', 'right'][at] ?? 'free', [top, bottom, left, right] = near(edge);
    const corner = (a, b, v) => (a ? 0 : b ? 1 : clamp(v, 0, 1));
    return { edge, x: corner(left, right, c[0] / s.w), y: corner(top, bottom, c[1] / s.h) };
  }

  function payload() {
    return {
      view, edge: place.edge, look: scene.look, theme: scene.theme, lang: scene.lang, pill: shape(place.edge), panel,
      dragging: !!motion?.drag, bounds: null, hidden: [], taken: null,
      data: {
        agents: ['claude', 'codex', 'antigravity', 'grok'], unreadable: { state: [], quota: [] },
        rows: scene.tasks.map((n) => ({ ...TASKS[n], id: n, title: TITLES[scene.lang][n], since: start - TASKS[n].minutes * 60 })),
        quota: { claude: quota(...scene.claude), codex: quota(38, 4.2), antigravity: quota(66, 3.9), antigravity_claude: quota(82, 3.1), grok: quota(91, 5.1) },
      },
    };
  }

  function update() {
    const now = performance.now();
    if (motion?.drag) {
      const { hold, apart, since } = motion.drag, k = glide(now - since);
      scale = screen().scale;
      center = [0, 1].map((i) => cursor[i] - (hold[i] + apart[i] * k) * scale);
    } else {
      const [to, size] = rest(), k = motion ? glide(now - motion.since, motion.slow) : 0;
      if (motion && k < 0.002) motion = null;
      center = [0, 1].map((i) => to[i] + (motion ? (motion.from[i] - to[i]) * k : 0));
      scale = size + (motion ? (motion.from[2] - size) * k : 0);
      // The panel covers the pill and keeps to the screen.
      const open = fit(place.edge, to, PANEL, size);
      panel = [0, 1].map((i) => Math.round((open[i] - to[i]) / size));
    }
    const [x, y] = motion ? center : center.map(Math.round);
    $('host').style.transform = $('light').style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    root.classList.toggle('placed', !home);
    const state = JSON.stringify([view, place.edge, pill, panel, !!motion?.drag, scene]);
    if (send && state !== sent) { sent = state; send({ payload: payload() }); }
    if (motion) wake();
    else sense();
  }
  const wake = () => { frame ||= requestAnimationFrame(() => { frame = 0; update(); }); };
  const settle = () => { motion = { from: [...center, scale], since: performance.now() }; wake(); };

  function open() { clearTimeout(dwell); dwell = 0; view = 'open'; entered = stay = false; update(); }
  function close() { clearTimeout(leave); leave = 0; view = 'pill'; settle(); }
  const body = () => (view === 'open' ? around(center.map((v, i) => v + panel[i] * scale), PANEL, scale) : around(center, shape(place.edge), scale));

  // Resting on the pill opens it, leaving the panel closes it.
  function sense() {
    if (pressed || motion?.drag) return;
    if (view === 'open') {
      const r = body(), at = { left: 0, top: 1, right: 2, bottom: 3 }[place.edge];
      if (at !== undefined) r[at] = at < 2 ? 0 : 1e6;
      if (menu || (cursor && has(r, cursor))) { entered = true; clearTimeout(leave); leave = 0; if (cursor) finish(); }
      else if (entered) leave ||= setTimeout(close, LEAVE);
      return;
    }
    const on = view === 'pill' && cursor && has(body(), cursor);
    if (!on && !motion) stay = false;
    if (on && !stay && !menu) dwell ||= setTimeout(() => { finish(); open(); }, DWELL);
    else { clearTimeout(dwell); dwell = 0; }
  }

  // Somebody who uses it does not want the rest of the film.
  function finish() { film.forEach(clearTimeout); film = []; if (scene.tasks.length < 3) { scene.tasks = [0, 1, 2]; update(); } }

  addEventListener('pointermove', (e) => {
    if (e.pointerType !== 'touch' || pressed || motion?.drag) cursor = [e.clientX, e.clientY];
    if (pressed && Math.hypot(cursor[0] - pressed[0], cursor[1] - pressed[1]) >= DRAG_START * scale) {
      // Small, it is easy to find a place for. Taken beside the pill, its middle comes to the cursor.
      const grab = [0, 1].map((i) => (pressed[i] - center[i]) / scale), on = has(around(center, shape(place.edge), scale), pressed);
      motion = { drag: { hold: on ? grab : [0, 0], apart: on ? [0, 0] : grab, since: performance.now() } };
      [pressed, home, view] = [null, false, 'pill'];
      clearTimeout(leave); leave = 0;
      finish();
      wake();
    } else if (!motion) sense();
  });
  function drop(e) {
    if (motion?.drag) {
      const k = screen().scale;
      place = dropped([0, 1].map((i) => cursor[i] - motion.drag.hold[i] * k));
      motion = null;
      settle();
      stay = true;
    } else if (pressed && e.pointerType !== 'mouse' && e.type === 'pointerup') { finish(); view === 'open' ? close() : open(); }
    pressed = null;
    if (e.pointerType === 'touch') { cursor = null; stay = false; }
  }
  addEventListener('pointerup', drop);
  addEventListener('pointercancel', drop);
  root.addEventListener('pointerleave', () => { if (!motion?.drag) { cursor = null; sense(); } });
  addEventListener('scroll', () => { if (!motion) update(); hide(); }, { passive: true });
  addEventListener('resize', () => { if (!motion) update(); });

  // Its menu, with what makes sense on a page.
  const TEXT = {
    look: { plain: ['简洁', 'Plain'], dial: ['仪表', 'Dial'], notch: ['刘海', 'Notch'], discs: ['圆片', 'Discs'] },
    theme: { auto: ['跟随系统', 'System'], dark: ['深色', 'Dark'], light: ['浅色', 'Light'] },
  };
  function hide() { if (menu) { menu.remove(); menu = null; sense(); } }
  function show(x, y) {
    hide();
    menu = document.createElement('div');
    menu.id = 'menu';
    const add = (text, act, on, off) => {
      const b = document.createElement('button');
      [b.type, b.textContent, b.disabled] = ['button', text[scene.lang === 'en' ? 1 : 0], !!off];
      if (on) b.className = 'on';
      b.addEventListener('click', () => { hide(); act(); });
      menu.append(b);
    };
    for (const key of ['look', 'theme']) {
      for (const [value, text] of Object.entries(TEXT[key]))
        add(text, () => island.set({ [key]: value }), scene[key] === value, key === 'theme' && scene.look === 'notch');
      menu.append(document.createElement('hr'));
    }
    add(['回到顶部', 'Move to top'], () => { home = true; settle(); });
    document.body.append(menu);
    const r = menu.getBoundingClientRect();
    menu.style.left = `${Math.min(x, root.clientWidth - r.width - 8)}px`;
    menu.style.top = `${Math.min(y, innerHeight - r.height - 8)}px`;
  }
  addEventListener('pointerdown', (e) => { if (menu && !menu.contains(e.target)) hide(); }, true);
  addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
  // The island takes every right click for itself. Here only those on it are.
  addEventListener('contextmenu', (e) => {
    if ($('island').contains(e.target)) show(e.clientX, e.clientY);
    else e.stopImmediatePropagation();
  }, true);

  window.__TAURI__ = {
    core: { invoke: async (name, a) => {
      if (name === 'state') { setTimeout(update); return payload(); }
      if (name === 'fit') { pill = [a.length, a.thick]; setTimeout(() => { if (!motion) { if (view === 'pill') settle(); update(); } }); }
      return null;
    } },
    event: { listen: async (_, f) => { send = f; } },
  };

  window.island = {
    set(next) { Object.assign(scene, next); update(); dispatchEvent(new CustomEvent('island', { detail: scene })); },
    // The part of the page in front opens or closes it, unless somebody is using it or has found a place for it.
    show(next) {
      if (!home || film.length || pressed || menu || view === next || (cursor && has(body(), cursor))) return;
      if (next === 'open') open(); else close();
    },
    // What is left of the quota of Claude in percent, and how many days of the week.
    quota(left, days) { if (String(scene.claude) !== String([left, days])) { scene.claude = [left, days]; if (!motion) update(); } },
    // To see what was chosen. Away from its usual place it closes again.
    peek() {
      finish();
      if (view !== 'open') open();
      if (!home) { clearTimeout(leave); leave = setTimeout(close, PEEK); }
    },
  };
  addEventListener('DOMContentLoaded', () => {
    $('island').addEventListener('pointerdown', (e) => {
      if (e.button) return;
      e.preventDefault();
      $('island').setPointerCapture(e.pointerId);
      pressed = cursor = [e.clientX, e.clientY];
      clearTimeout(dwell); dwell = 0;
    });
    $('island').addEventListener('dragstart', (e) => e.preventDefault());
    update();
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { scene.tasks = [0, 1, 2]; view = 'open'; return update(); }
    view = 'pill';
    film = [[700, [1, 2]], [1400, [0, 1, 2]], [2100]].map(([at, tasks]) => setTimeout(() => {
      if (tasks) scene.tasks = tasks; else { film = []; dispatchEvent(new Event('scroll')); }
      update();
    }, at));
  });
})();
