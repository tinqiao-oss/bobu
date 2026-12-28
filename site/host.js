// Stands in for the program around the island: invented tasks, and the cursor opens it.
(() => {
  const start = Date.now() / 1000, day = 86400;
  const TITLES = { zh: ['登录页改版', '修复支付测试', '整理接口文档'], en: ['New sign-in page', 'Fix a flaky test', 'Write API docs'] };
  const haiku = { source: 'claude', model: 'Haiku 5.5' };
  const TASKS = {
    waiting: { source: 'antigravity', state: 'waiting', minutes: 2, model: 'Gemini 4 Neon', context: { used: 298000, line: 512000 } },
    claude: { source: 'claude', state: 'running', minutes: 21, model: 'Opus 5.6', context: { used: 216000, line: 367000 },
      subs: [haiku, haiku, { source: 'codex', model: 'GPT 6.3 Astra' }] },
    codex: { source: 'codex', state: 'running', minutes: 4, model: 'GPT 6.3 Astra', context: { used: 121000, line: 450000 } },
  };
  const ORDER = Object.keys(TASKS), $ = (id) => document.getElementById(id);
  const quota = (left, days) => ({ left, resets: start + days * day, at: Date.now() / 1000 });
  const asked = Object.fromEntries(new URLSearchParams(location.search));
  const scene = { edge: 'free', look: 'plain', theme: 'light', lang: 'zh', view: 'open', names: ORDER, ...asked };
  let send, pill = [200, 44], timers = [];

  function payload() {
    const top = scene.edge === 'top' ? 0 : 14, middle = top + (scene.look === 'notch' ? 18 : 22);
    $('island').style.top = `${middle}px`;
    return {
      view: scene.view, edge: scene.edge, look: scene.look, theme: scene.theme, lang: scene.lang, pill, panel: [0, top + 98 - middle],
      dragging: false, bounds: null, hidden: [], taken: null,
      data: {
        agents: ['claude', 'codex', 'antigravity', 'grok'], unreadable: { state: [], quota: [] },
        rows: ORDER.filter((n) => scene.names.includes(n))
          .map((n) => ({ ...TASKS[n], id: n, title: TITLES[scene.lang][ORDER.indexOf(n)], since: start - TASKS[n].minutes * 60 })),
        quota: { claude: quota(74, 3.6), codex: quota(38, 4.2), antigravity: quota(66, 3.9), antigravity_claude: quota(82, 3.1), grok: quota(91, 5.1) },
      },
    };
  }
  const change = (next) => { Object.assign(scene, next); send?.({ payload: payload() }); };
  // Somebody who uses it does not want the rest of the film.
  const take = (view) => { timers.forEach(clearTimeout); timers = []; change({ view, names: ORDER }); };

  window.__TAURI__ = {
    core: { invoke: async (name, a) => {
      if (name === 'state') return payload();
      if (name === 'fit') { pill = [a.length, a.thick]; setTimeout(change); }
      return null;
    } },
    event: { listen: async (_, f) => { send = f; } },
  };
  addEventListener('message', (e) => {
    if (e.origin === location.origin && e.source === parent) change(e.data);
  });
  if (asked.play && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    Object.assign(scene, { view: 'pill', names: ['codex'] });
    timers = [[1200, { names: ['claude', 'codex'] }], [2600, { names: ORDER }], [3800, { view: 'open' }]]
      .map(([at, next]) => setTimeout(change, at, next));
  }
  addEventListener('DOMContentLoaded', () => {
    // There is nowhere to drag it to.
    document.documentElement.style.cursor = document.body.style.cursor = 'default';
    $('island').addEventListener('pointerenter', (e) => { if (e.pointerType === 'mouse') take('open'); });
    $('island').addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') take('pill'); });
    $('island').addEventListener('click', (e) => { if (e.pointerType !== 'mouse') take(scene.view === 'open' ? 'pill' : 'open'); });
  });
})();
