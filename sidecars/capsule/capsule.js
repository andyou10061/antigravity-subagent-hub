function installSubAgentHubChat(origin) {
  if (location.origin !== origin || window !== window.top || globalThis.__agySubAgentHubChat) return;
  const VERSION = 4;
  const host = document.createElement('div');
  host.id = 'agy-subagent-hub-capsule';
  host.style.cssText = 'display:inline-flex;flex:none;margin-right:8px;-webkit-app-region:no-drag';
  const root = host.attachShadow({ mode: 'open' });
  const dom = (tag, cls, text = '') => {
    const e = document.createElement(tag);
    e.className = cls;
    e.textContent = text;
    return e;
  };

  const I18N = {
    'zh-CN': {
      caption: '子代理',
      running: (n) => `${n} 运行中`,
      doneMeta: (d, t) => `已完成 ${d}/${t}`,
      badSuffix: (n) => ` · ${n} 未成功`,
      loading: '正在读取任务…',
      foot: '点击任务展开进展与结果（本对话子代理记录已永久保存）',
      title: '查看 SubAgent Hub 子代理进度与 Token 消耗',
      panelLabel: 'SubAgent Hub 任务详情',
      closeLabel: '收起任务',
      read: '只读',
      write: '写入',
      states: { running: '运行中', done: '已完成', failed: '失败', canceled: '已取消' },
      acts: { Read: '读取文件', Grep: '查找匹配内容', Glob: '检索文件', Edit: '修改文件', Write: '写入文件', Shell: '执行检查' },
      sec: (s) => `${s} 秒`,
      minSec: (m, s) => `${m} 分 ${s} 秒`,
      estTip: '估算 Token（当前 Agent 未返回精确计数）',
      exactTip: (i, o, c) => `输入 ${i} · 输出 ${o}${c ? ` · 缓存命中 ${c}` : ''}`,
      crUnit: 'cr',
      cancelBtn: '取消',
      cancelingBtn: '取消中…',
      clearBtn: '清空记录',
      clearConfirm: '确认清空?',
    },
    'zh-TW': {
      caption: '子代理',
      running: (n) => `${n} 執行中`,
      doneMeta: (d, t) => `已完成 ${d}/${t}`,
      badSuffix: (n) => ` · ${n} 未成功`,
      loading: '正在讀取任務…',
      foot: '點擊任務展開進度、Token 消耗與結果',
      title: '檢視 SubAgent Hub 子代理進度與 Token 消耗',
      panelLabel: 'SubAgent Hub 任務詳情',
      closeLabel: '收合任務',
      read: '唯讀',
      write: '寫入',
      states: { running: '執行中', done: '已完成', failed: '失敗', canceled: '已取消' },
      acts: { Read: '讀取檔案', Grep: '搜尋內容', Glob: '檢索檔案', Edit: '修改檔案', Write: '寫入檔案', Shell: '執行檢查' },
      sec: (s) => `${s} 秒`,
      minSec: (m, s) => `${m} 分 ${s} 秒`,
      estTip: '估算 Token（目前 Agent 未回傳精確計數）',
      exactTip: (i, o, c) => `輸入 ${i} · 輸出 ${o}${c ? ` · 快取命中 ${c}` : ''}`,
      crUnit: 'cr',
      cancelBtn: '取消',
      cancelingBtn: '取消中…',
      clearBtn: '清空記錄',
      clearConfirm: '確認清空?',
    },
    en: {
      caption: 'SubAgent',
      running: (n) => `${n} running`,
      doneMeta: (d, t) => `${d}/${t} done`,
      badSuffix: (n) => ` · ${n} failed`,
      loading: 'Loading tasks…',
      foot: 'Click a task to expand progress & output (history saved for this chat)',
      title: 'Inspect SubAgent Hub progress & token usage',
      panelLabel: 'SubAgent Hub Task Details',
      closeLabel: 'Close',
      read: 'Read',
      write: 'Write',
      states: { running: 'Running', done: 'Done', failed: 'Failed', canceled: 'Canceled' },
      acts: { Read: 'Reading file', Grep: 'Searching matches', Glob: 'Listing files', Edit: 'Editing file', Write: 'Writing file', Shell: 'Running check' },
      sec: (s) => `${s}s`,
      minSec: (m, s) => `${m}m ${s}s`,
      estTip: 'Estimated tokens (CLI did not report exact token count)',
      exactTip: (i, o, c) => `In ${i} · Out ${o}${c ? ` · Cached ${c}` : ''}`,
      crUnit: 'cr',
      cancelBtn: 'Cancel',
      cancelingBtn: 'Stopping…',
      clearBtn: 'Clear',
      clearConfirm: 'Confirm?',
    },
    ja: {
      caption: 'サブエージェント',
      running: (n) => `${n} 実行中`,
      doneMeta: (d, t) => `完了 ${d}/${t}`,
      badSuffix: (n) => ` · ${n} 失敗`,
      loading: 'タスクを読み込み中…',
      foot: 'クリックして進捗・トークン消費・結果を表示',
      title: 'SubAgent Hub の進捗とトークン消費を表示',
      panelLabel: 'SubAgent Hub タスク詳細',
      closeLabel: '閉じる',
      read: '読取',
      write: '書込',
      states: { running: '実行中', done: '完了', failed: '失敗', canceled: '中止' },
      acts: { Read: 'ファイル読取', Grep: '内容検索', Glob: 'ファイル検索', Edit: 'ファイル編集', Write: 'ファイル書込', Shell: 'コマンド実行' },
      sec: (s) => `${s}秒`,
      minSec: (m, s) => `${m}分${s}秒`,
      estTip: '推定トークン（CLI が正確な数値を未返却）',
      exactTip: (i, o, c) => `入力 ${i} · 出力 ${o}${c ? ` · キャッシュ ${c}` : ''}`,
      crUnit: 'cr',
      cancelBtn: '中止',
      cancelingBtn: '停止中…',
      clearBtn: '履歴消去',
      clearConfirm: '消去する?',
    },
  };

  function resolveLang(pref) {
    if (pref && pref !== 'auto' && I18N[pref]) return pref;
    const raw = (document.documentElement.lang || navigator.language || 'en').toLowerCase();
    if (raw.includes('tw') || raw.includes('hk') || raw.includes('hant')) return 'zh-TW';
    if (raw.startsWith('zh')) return 'zh-CN';
    if (raw.startsWith('ja')) return 'ja';
    return 'en';
  }

  function fmtTok(n) {
    const v = Math.max(0, Math.round(Number(n) || 0));
    if (v >= 1_000_000) return (v / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
    if (v >= 100_000) return Math.round(v / 1000) + 'k';
    if (v >= 1000) return (v / 1000).toFixed(1).replace(/\.0$/, '') + 'k';
    return String(v);
  }

  function fmtUsageBadge(totalTok, estTok, credits, costUsd, t) {
    const parts = [];
    if (totalTok > 0) parts.push(`${fmtTok(totalTok)} tok`);
    else if (estTok > 0) parts.push(`~${fmtTok(estTok)} tok`);
    if (credits > 0) parts.push(`${credits < 10 ? credits.toFixed(2) : credits.toFixed(1)}${t.crUnit}`);
    else if (costUsd >= 0.0005) parts.push(`$${costUsd < 0.1 ? costUsd.toFixed(3) : costUsd.toFixed(2)}`);
    return parts.join(' · ');
  }

  const style = dom('style', '');
  style.textContent = `
    :host{
      --ink:var(--foreground,#242734);
      --paper:var(--card,#fff);
      --muted:color-mix(in srgb,var(--ink) 66%,var(--paper));
      --line:color-mix(in srgb,var(--ink) 13%,transparent);
      --accent:#10b981;
      --running:#38bdf8;
      --err:#f97316;
      --pill-color:var(--accent);
      --pill-tint:10%;
      --pill-radius:20px;
      --pill-h:27px;
      --pill-fs:11.5px;
      --pill-px:11px;
      font:12px/1.45 system-ui,sans-serif;
      color:var(--ink);
      font-variant-numeric:tabular-nums
    }
    :host([data-scale="sm"]){--pill-h:23px;--pill-fs:10.5px;--pill-px:9px}
    :host([data-scale="lg"]){--pill-h:31px;--pill-fs:12.5px;--pill-px:13px}
    *{box-sizing:border-box;-webkit-app-region:no-drag}
    button{font:inherit;color:inherit;border:0;padding:0;cursor:pointer;background:none}
    button:focus-visible,summary:focus-visible{outline:2px solid var(--primary,#538df1);outline-offset:1px}
    .pill{
      display:inline-flex;align-items:center;white-space:nowrap;
      height:var(--pill-h);
      border:1px solid color-mix(in srgb,var(--pill-color) 34%,var(--line));
      background:color-mix(in srgb,var(--pill-color) var(--pill-tint),var(--paper));
      border-radius:var(--pill-radius);
      gap:7px;padding:0 var(--pill-px);line-height:1;font-weight:500;font-size:var(--pill-fs);
      transition:background .15s,border-color .15s
    }
    .pill:hover,.pill[aria-expanded=true]{background:color-mix(in srgb,var(--pill-color) calc(var(--pill-tint) + 8%),var(--paper))}
    .dot{width:6px;height:6px;border-radius:50%;background:var(--pill-color);box-shadow:0 0 0 3px color-mix(in srgb,var(--pill-color) 16%,transparent);flex:none}
    .pill[data-live=true] .dot{animation:pulse 1.6s ease infinite}
    @keyframes pulse{50%{opacity:.42}}
    @media(prefers-reduced-motion:reduce){.dot{animation:none!important}}
    .track{height:4px;background:var(--line);border-radius:4px;width:40px;overflow:hidden;flex:none}
    .fill{display:block;height:100%;background:var(--pill-color);transition:width .2s}
    .tok-pill{
      font-size:calc(var(--pill-fs) - 0.5px);
      color:var(--ink);
      opacity:.82;
      padding:1px 6px;
      border-radius:999px;
      background:color-mix(in srgb,var(--pill-color) 13%,transparent);
      border:1px solid color-mix(in srgb,var(--pill-color) 24%,transparent)
    }
    .tok-pill:empty{display:none}
    .arrow{width:6px;height:6px;transform:rotate(45deg);border:solid var(--muted);border-width:0 1.5px 1.5px 0;margin:0 1px 3px 2px;flex:none}
    [aria-expanded=true] .arrow{transform:rotate(225deg);margin:3px 1px 0 2px}
    .count,.muted,.meta{color:var(--muted)}
    .panel{position:fixed;inset:auto;margin:0;padding:14px;background:var(--paper);color:var(--ink);border:1px solid var(--line);box-shadow:0 12px 40px #0004;border-radius:16px;max-height:min(65vh,530px);overflow:auto;overscroll-behavior:contain;user-select:text;font-size:12px}
    .header,.row{display:flex;align-items:center;gap:8px}
    .header{font-size:13px;font-weight:600;padding:0 2px 9px}
    .header .meta{font-size:11px;font-weight:400}
    .hdr-act{margin-left:auto;display:inline-flex;align-items:center;gap:4px}
    .mini-btn{border-radius:7px;padding:2px 7px;font-size:11px;color:var(--muted);border:1px solid var(--line)}
    .mini-btn:hover{color:var(--ink);background:color-mix(in srgb,var(--ink) 6%,transparent)}
    .mini-btn.danger{color:var(--err);border-color:color-mix(in srgb,var(--err) 35%,transparent)}
    .mini-btn.danger:hover{background:color-mix(in srgb,var(--err) 12%,transparent)}
    .close{border-radius:8px;width:23px;height:23px;font-size:18px;line-height:20px;color:var(--muted)}
    .close:hover,summary:hover{background:color-mix(in srgb,var(--ink) 5%,transparent)}
    details{border:1px solid var(--line);border-radius:11px;overflow:hidden}
    details+details{margin-top:9px}
    summary{list-style:none;padding:11px 12px;cursor:pointer}
    summary::-webkit-details-marker{display:none}
    .row{font-size:11px;flex-wrap:wrap;gap:6px}
    strong{font-weight:650;font-size:12.5px}
    .prov,.tok-chip{font-size:10.5px;padding:1px 6px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}
    .tok-chip{background:color-mix(in srgb,var(--accent) 9%,transparent);color:var(--ink);border-color:color-mix(in srgb,var(--accent) 26%,var(--line))}
    .tok-chip:empty{display:none}
    .done{color:var(--accent)}.running{color:var(--running)}.failed,.canceled,.error{color:var(--err)}
    .duration{margin-left:auto;color:var(--muted)}
    .task,.note{font-size:12.5px;line-height:1.65;overflow-wrap:anywhere;white-space:pre-wrap}
    .task{margin-top:5px}
    details:not([open]) .task{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
    .note{font-size:12px;color:var(--muted);padding:10px 12px;border-top:1px solid var(--line)}
    .foot{font-size:11px;color:var(--muted);margin:10px 1px 0}
    :host([narrow]) .track,:host([narrow]) .caption{display:none}
    :host([hide-track]) .track{display:none}
    :host([hide-tokens]) .tok-pill,:host([hide-tokens]) .tok-chip{display:none}
  `;

  const pill = dom('button', 'pill');
  const caption = dom('span', 'caption');
  const run = dom('span', '');
  const track = dom('span', 'track');
  const fill = dom('i', 'fill');
  const count = dom('span', 'count');
  const tokPill = dom('span', 'tok-pill');
  const panel = dom('section', 'panel');
  const header = dom('div', 'header');
  const meta = dom('span', 'meta');
  const hdrAct = dom('div', 'hdr-act');
  const clearBtn = dom('button', 'mini-btn', '');
  const close = dom('button', 'close', '×');
  const list = dom('div', 'list');
  const foot = dom('div', 'foot');

  panel.id = 'subagent-hub-details';
  panel.setAttribute('popover', 'manual');
  pill.type = close.type = clearBtn.type = 'button';
  pill.setAttribute('aria-controls', panel.id);
  pill.setAttribute('aria-expanded', 'false');
  track.append(fill);
  pill.append(dom('span', 'dot'), caption, run, track, count, tokPill, dom('i', 'arrow'));
  hdrAct.append(clearBtn, close);
  header.append(dom('span', '', 'SubAgent Hub'), meta, hdrAct);
  panel.append(header, list, foot);
  root.append(style, pill, panel);

  const cards = new Map();
  const pendingActions = [];
  const events = new AbortController();
  const signal = events.signal;
  let path = '', wave = '', curOwner = '', last = Date.now(), opened = false, clearArmedUntil = 0, curT = I18N[resolveLang('auto')];
  const showText = (el, value) => { if (el.textContent !== value) el.textContent = value; };

  clearBtn.onclick = () => {
    const nowMs = Date.now();
    if (nowMs > clearArmedUntil) {
      clearArmedUntil = nowMs + 4000;
      clearBtn.className = 'mini-btn danger';
      showText(clearBtn, curT.clearConfirm);
      setTimeout(() => {
        if (Date.now() >= clearArmedUntil) {
          clearBtn.className = 'mini-btn';
          showText(clearBtn, curT.clearBtn);
        }
      }, 4100);
      return;
    }
    clearArmedUntil = 0;
    clearBtn.className = 'mini-btn';
    showText(clearBtn, curT.clearBtn);
    if (curOwner) pendingActions.push({ type: 'clear_chat', owner: curOwner });
    fold();
  };

  function fold() {
    opened = false;
    if (panel.matches(':popover-open')) panel.hidePopover();
    pill.setAttribute('aria-expanded', 'false');
    cards.clear();
    list.replaceChildren();
  }

  function position() {
    if (!host.isConnected) return;
    const bar = host.parentElement?.parentElement || host.parentElement;
    if (!bar) return;
    const area = bar.getBoundingClientRect();
    host.toggleAttribute('narrow', area.width < 680);
    if (!opened) return;
    const r = pill.getBoundingClientRect();
    const w = Math.min(450, innerWidth - 22, Math.max(290, area.width - 20));
    panel.style.width = w + 'px';
    panel.style.left = Math.max(10, Math.min(innerWidth - 10 - w, Math.max(area.left + 6, r.right - w))) + 'px';
    panel.style.top = r.bottom + 9 + 'px';
  }

  function expand() {
    if (!host.isConnected || path !== location.pathname) return;
    opened = true;
    pill.setAttribute('aria-expanded', 'true');
    list.textContent = curT.loading;
    panel.showPopover();
    position();
  }

  pill.onclick = () => (opened ? fold() : expand());
  close.onclick = () => { fold(); pill.focus({ preventScroll: true }); };
  document.addEventListener('pointerdown', (e) => { if (opened && !e.composedPath().includes(host)) fold(); }, { capture: true, signal });
  document.addEventListener('keydown', (e) => {
    if (opened && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); fold(); pill.focus({ preventScroll: true }); }
  }, { capture: true, signal });
  window.addEventListener('resize', position, { signal });

  function updateRow(job, index) {
    let parts = cards.get(job.id);
    if (!parts) {
      const d = dom('details', ''), s = dom('summary', ''), row = dom('div', 'row');
      const modelEl = dom('strong', '', job.model);
      modelEl.style.color = job.color || 'var(--running)';
      const modeEl = dom('span', 'muted');
      const state = dom('span', '');
      const tokEl = dom('span', 'tok-chip');
      const cancelBtn = dom('button', 'mini-btn danger', '');
      cancelBtn.type = 'button';
      cancelBtn.style.display = 'none';
      cancelBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        cancelBtn.disabled = true;
        showText(cancelBtn, curT.cancelingBtn);
        pendingActions.push({ type: 'cancel', jobId: job.id, owner: curOwner });
      };
      const time = dom('span', 'duration');
      const task = dom('div', 'task', job.task);
      const note = dom('div', 'note');
      row.append(modelEl);
      if (job.provider) row.append(dom('span', 'prov', job.provider));
      row.append(modeEl, state, tokEl, cancelBtn, time);
      s.append(row, task);
      d.append(s, note);
      parts = { d, modeEl, state, tokEl, cancelBtn, time, note };
      cards.set(job.id, parts);
    }
    const { d, modeEl, state, tokEl, cancelBtn, time, note } = parts;
    if (d !== list.children[index]) list.insertBefore(d, list.children[index] || null);
    showText(modeEl, job.mode === 'write' ? curT.write : curT.read);
    state.className = job.status;
    showText(state, curT.states[job.status] || job.status);
    if (job.status === 'running') {
      cancelBtn.style.display = '';
      if (!cancelBtn.disabled) showText(cancelBtn, curT.cancelBtn);
    } else {
      cancelBtn.style.display = 'none';
    }

    let tokText = '';
    if (job.totalTok > 0) {
      tokText = `↑${fmtTok(job.inTok)} ↓${fmtTok(job.outTok)}`;
      if (job.credits > 0) tokText += ` · ${job.credits.toFixed(2)}${curT.crUnit}`;
      else if (job.costUsd >= 0.0005) tokText += ` · $${job.costUsd.toFixed(3)}`;
      tokEl.title = curT.exactTip(job.inTok, job.outTok, job.cacheRead);
    } else {
      tokText = fmtUsageBadge(0, job.estTok, job.credits, job.costUsd, curT);
      tokEl.title = curT.estTip;
    }
    showText(tokEl, tokText);

    const sec = Math.max(0, Math.floor((job.end || Date.now() / 1000) - job.start));
    showText(time, sec < 60 ? curT.sec(sec) : curT.minSec(Math.floor(sec / 60), sec % 60));
    showText(note, job.note || curT.acts[job.activity] || curT.states[job.status] || job.status);
  }

  function resetRoute() {
    if (path && path !== location.pathname) { fold(); host.remove(); path = ''; wave = ''; }
  }
  window.navigation?.addEventListener('currententrychange', resetRoute, { signal });
  window.addEventListener('popstate', resetRoute, { signal });
  window.addEventListener('pagehide', () => { fold(); host.remove(); }, { signal });

  const watchdog = setInterval(() => {
    if (Date.now() - last > 5500) api.dispose();
    else resetRoute();
  }, 300);

  const api = (globalThis.__agySubAgentHubChat = {
    version: VERSION,
    isOpen: () => opened && path === location.pathname,
    drainActions: () => pendingActions.splice(0, pendingActions.length),
    update({ summary: q, rows, path: route, owner, lang, style: st }) {
      last = Date.now();
      curOwner = owner || '';
      const view = document.querySelector('[data-testid="conversation-view"]');
      const toolbar = document.querySelector('[data-testid="pane-titlebar-toolbar"]');
      const visibleId = location.pathname.split('/')[2];
      if (!owner || owner !== visibleId || route !== location.pathname || !toolbar || !view || document.querySelectorAll('[data-testid="conversation-view"]').length !== 1) {
        fold();
        host.remove();
        return;
      }
      curT = I18N[resolveLang(lang)] || I18N['zh-CN'];
      let showTokens = false;
      if (st && typeof st === 'object') {
        const accent = st.accent_color || '#10b981';
        const running = st.running_color || '#38bdf8';
        const err = st.error_color || '#f97316';
        const activeColor = q.bad > 0 ? err : q.run > 0 ? running : accent;
        showTokens = st.show_tokens === true;
        host.style.setProperty('--accent', accent);
        host.style.setProperty('--running', running);
        host.style.setProperty('--err', err);
        host.style.setProperty('--pill-color', activeColor);
        host.style.setProperty('--pill-tint', `${Math.max(0, Math.min(35, Number(st.bg_tint ?? 10)))}%`);
        host.style.setProperty('--pill-radius', `${Math.max(6, Math.min(24, Number(st.border_radius ?? 20)))}px`);
        host.dataset.scale = st.scale || 'md';
        host.toggleAttribute('hide-track', st.show_progress === false);
        host.toggleAttribute('hide-tokens', !showTokens);
      }

      if (path !== route || host.parentElement !== toolbar) fold();
      path = route;
      wave = q.wave;
      if (host.parentElement !== toolbar) toolbar.prepend(host);

      const bg = getComputedStyle(toolbar).getPropertyValue('--background').trim();
      host.style.colorScheme = (/^#[0-7]/i.test(bg) || document.documentElement.classList.contains('dark')) ? 'dark' : 'light';
      pill.dataset.live = String(q.run > 0);
      pill.title = curT.title;
      panel.setAttribute('aria-label', curT.panelLabel);
      close.setAttribute('aria-label', curT.closeLabel);
      showText(caption, curT.caption);
      showText(run, q.run > 0 ? curT.running(q.run) : '');
      count.className = q.bad ? 'error' : 'count';
      showText(count, `${q.done}/${q.total}${q.bad ? curT.badSuffix(q.bad) : ''}`);
      const usageTxt = showTokens ? fmtUsageBadge(q.totalTok, q.estTok, q.credits, q.costUsd, curT) : '';
      showText(tokPill, usageTxt);
      tokPill.title = q.totalTok > 0 ? curT.exactTip(q.inTok, q.outTok, 0) : curT.estTip;
      pill.setAttribute('aria-label', `SubAgent Hub, ${q.done}/${q.total}${usageTxt ? ', ' + usageTxt : ''}`);
      fill.style.width = `${(100 * q.done) / Math.max(1, q.total)}%`;
      showText(meta, curT.doneMeta(q.done, q.total) + (usageTxt ? ` · ${usageTxt}` : ''));
      if (Date.now() > clearArmedUntil) {
        clearBtn.className = 'mini-btn';
        showText(clearBtn, curT.clearBtn);
      }
      clearBtn.style.display = q.run === q.total ? 'none' : '';
      showText(foot, curT.foot);

      if (opened && rows.length) {
        if (!list.children.length) list.replaceChildren();
        for (const [id, item] of cards) {
          if (!rows.some((j) => j.id === id)) { item.d.remove(); cards.delete(id); }
        }
        rows.forEach(updateRow);
      }
      position();
    },
    dispose() {
      fold();
      events.abort();
      clearInterval(watchdog);
      host.remove();
      if (globalThis.__agySubAgentHubChat === api) delete globalThis.__agySubAgentHubChat;
    },
  });
}
