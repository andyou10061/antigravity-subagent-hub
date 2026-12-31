import { execFile } from 'node:child_process';
import { readdir, readFile, rename, stat, unlink, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const CAPSULE_VERSION = 4;
const home = homedir();
const isWin = process.platform === 'win32';

function resolvePortFile() {
  if (process.platform === 'darwin') {
    return join(home, 'Library', 'Application Support', 'Antigravity', 'DevToolsActivePort');
  }
  if (isWin) {
    return join(process.env.APPDATA || join(home, 'AppData', 'Roaming'), 'Antigravity', 'DevToolsActivePort');
  }
  return join(process.env.XDG_CONFIG_HOME || join(home, '.config'), 'Antigravity', 'DevToolsActivePort');
}

function defaultCacheDir() {
  if (process.env.SUBAGENT_HUB_CACHE_DIR) return process.env.SUBAGENT_HUB_CACHE_DIR;
  if (isWin) return join(process.env.LOCALAPPDATA || join(home, 'AppData', 'Local'), 'subagent-hub');
  return join(home, '.cache', 'subagent-hub');
}

function defaultConfigDir() {
  if (process.env.SUBAGENT_HUB_CONFIG_DIR) return process.env.SUBAGENT_HUB_CONFIG_DIR;
  if (isWin) return join(process.env.APPDATA || join(home, 'AppData', 'Roaming'), 'subagent-hub');
  return join(home, '.config', 'subagent-hub');
}

const portFile = resolvePortFile();
const cacheDir = defaultCacheDir();
const configDir = defaultConfigDir();
const statePath = join(cacheDir, 'state.json');
const configPath = join(configDir, 'config.json');
const historyDir = join(configDir, 'chat_history');
const rendererUrl = new URL('./capsule.js', import.meta.url);

const clients = new Map();
let stopped = false;
let stateStamp = '';
let configStamp = '';
let rendererStamp = '';
let rendererCode = '';
let liveJobs = [];
const historyCache = new Map(); // chatId -> { stamp, jobs: Map<jobId, job> }

const DEFAULT_SETTINGS = {
  language: 'auto',
  capsule: {
    enabled: true,
    accent_color: '#10b981',
    running_color: '#38bdf8',
    error_color: '#f97316',
    bg_tint: 10,
    border_radius: 20,
    scale: 'md',
    show_tokens: false,
    show_progress: true,
    linger_sec: 0,
  },
};

let settings = structuredClone(DEFAULT_SETTINGS);

const clean = (v, n) =>
  String(v || '')
    .replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, n);

const cleanHex = (v, fb) => (/^#[0-9a-fA-F]{6}$/.test(String(v || '').trim()) ? String(v).trim() : fb);

function alive(pid) {
  if (!Number.isSafeInteger(pid) || Math.abs(pid) < 2) return false;
  if (process.platform === 'win32' && pid < 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (e) {
    return e.code === 'EPERM';
  }
}

const lost = new Map();

async function loadRenderer() {
  const meta = await stat(rendererUrl).catch(() => null);
  if (!meta) return rendererCode;
  const v = `${meta.ino}:${meta.mtimeMs}:${meta.size}`;
  if (v !== rendererStamp || !rendererCode) {
    rendererCode = await readFile(rendererUrl, 'utf8');
    rendererStamp = v;
  }
  return rendererCode;
}

async function loadSettings() {
  const meta = await stat(configPath).catch(() => null);
  if (!meta) return settings;
  const v = `${meta.ino}:${meta.mtimeMs}:${meta.size}`;
  if (v === configStamp) return settings;
  try {
    const raw = JSON.parse(await readFile(configPath, 'utf8'));
    const ui = raw?.ui && typeof raw.ui === 'object' ? raw.ui : {};
    const cap = raw?.capsule && typeof raw.capsule === 'object' ? raw.capsule : {};
    const lang = ['auto', 'zh-CN', 'en', 'zh-TW', 'ja'].includes(ui.language) ? ui.language : 'auto';
    const scale = ['sm', 'md', 'lg'].includes(cap.scale) ? cap.scale : 'md';
    const bgTint = Math.max(0, Math.min(35, Number.isFinite(Number(cap.bg_tint)) ? Math.round(Number(cap.bg_tint)) : 10));
    const radius = Math.max(6, Math.min(24, Number.isFinite(Number(cap.border_radius)) ? Math.round(Number(cap.border_radius)) : 20));
    let linger = Number.isFinite(Number(cap.linger_sec)) ? Math.round(Number(cap.linger_sec)) : 0;
    if (linger < 0) linger = 0;
    else if (linger > 0) linger = Math.max(15, Math.min(3600, linger));
    settings = {
      language: lang,
      capsule: {
        enabled: cap.enabled !== false,
        accent_color: cleanHex(cap.accent_color, '#10b981'),
        running_color: cleanHex(cap.running_color, '#38bdf8'),
        error_color: cleanHex(cap.error_color, '#f97316'),
        bg_tint: bgTint,
        border_radius: radius,
        scale,
        show_tokens: cap.show_tokens === true,
        show_progress: cap.show_progress !== false,
        linger_sec: linger,
      },
    };
    configStamp = v;
  } catch {
    // keep last valid settings
  }
  return settings;
}

async function loadPersistentHistory() {
  const entries = await readdir(historyDir).catch(() => []);
  const liveFiles = new Set();
  for (const fname of entries) {
    if (!fname.endsWith('.json')) continue;
    const chatId = fname.slice(0, -5);
    if (!/^[A-Za-z0-9_~-]{1,128}$/.test(chatId)) continue;
    liveFiles.add(chatId);
    const fpath = join(historyDir, fname);
    const meta = await stat(fpath).catch(() => null);
    if (!meta || meta.size > 8 * 1024 * 1024) continue;
    const stamp = `${meta.ino}:${meta.mtimeMs}:${meta.size}`;
    if (historyCache.get(chatId)?.stamp === stamp) continue;
    try {
      const raw = JSON.parse(await readFile(fpath, 'utf8'));
      const map = new Map();
      for (const j of Object.values(raw?.jobs || {})) {
        if (j && j.job_id && ['running', 'done', 'failed', 'canceled'].includes(j.status)) {
          map.set(j.job_id, j);
        }
      }
      historyCache.set(chatId, { stamp, jobs: map });
    } catch {
      // ignore malformed history file
    }
  }
  for (const cid of historyCache.keys()) {
    if (!liveFiles.has(cid)) historyCache.delete(cid);
  }
}

async function snapshot(lingerSec) {
  const now = Date.now() / 1000;
  const meta = await stat(statePath).catch(() => null);
  if (meta && meta.size <= 32 * 1024 * 1024) {
    const version = `${meta.ino}:${meta.mtimeMs}:${meta.size}`;
    if (stateStamp !== version) {
      try {
        const raw = JSON.parse(await readFile(statePath, 'utf8'));
        liveJobs = Object.values(raw.jobs || {}).filter(
          (j) => j && j.job_id && ['running', 'done', 'failed', 'canceled'].includes(j.status),
        );
        stateStamp = version;
        for (const id of lost.keys()) {
          if (!liveJobs.some((j) => j.job_id === id && j.status === 'running')) lost.delete(id);
        }
      } catch {
        // keep previous liveJobs
      }
    }
  }

  await loadPersistentHistory();

  const status = (j, isLive) => {
    if (j.status !== 'running') return j.status;
    if (!isLive) return 'failed';
    if (j.execution_kind === 'http') {
      if (j.owner_pid ? alive(j.owner_pid) : now - (j.started_at || 0) < 15) return 'running';
    } else if (
      j.pid
        ? alive(j.pid) || (!isWin && Number.isSafeInteger(j.pgid) && j.pgid > 1 && alive(-j.pgid))
        : now - (j.started_at || 0) < 10
    ) {
      return 'running';
    }
    if (!lost.has(j.job_id)) lost.set(j.job_id, now);
    return now - lost.get(j.job_id) > 1.25 ? 'failed' : 'running';
  };

  // Merge persistent chat_history + live state.json per conversation (live overrides archived)
  const sessions = new Map(); // chatId -> Map<jobId, { job, isLive }>
  for (const [chatId, entry] of historyCache) {
    const m = new Map();
    for (const [jid, j] of entry.jobs) m.set(jid, { job: j, isLive: false });
    if (m.size) sessions.set(chatId, m);
  }
  for (const j of liveJobs) {
    const id = j.conversation_id;
    if (typeof id !== 'string' || !/^[A-Za-z0-9_~-]{1,128}$/.test(id)) continue;
    if (!sessions.has(id)) sessions.set(id, new Map());
    sessions.get(id).set(j.job_id, { job: j, isLive: true });
  }

  const visible = new Map();
  for (const [id, itemMap] of sessions) {
    const items = [...itemMap.values()];
    const snap = chatSnapshot(items, status, now, lingerSec);
    if (snap) visible.set(id, snap);
  }
  return visible;
}

function chatSnapshot(items, status, now, lingerSec) {
  if (!items.length) return null;

  // Keep ALL sub-agent jobs ever executed in this conversation: running pinned first, then newest-first
  const enriched = items
    .map(({ job: j, isLive }) => ({ j, st: status(j, isLive) }))
    .sort((a, b) => {
      const aRun = a.st === 'running' ? 1 : 0;
      const bRun = b.st === 'running' ? 1 : 0;
      if (aRun !== bRun) return bRun - aRun;
      return (b.j.started_at || 0) - (a.j.started_at || 0);
    });

  let sumIn = 0, sumOut = 0, sumTotal = 0, sumEst = 0, sumCredits = 0, sumCost = 0;

  const rows = enriched.map(({ j, st: state }) => {
    const modelLabel = clean(j.model_display || j.model_id || j.channel, 60);
    const providerLabel = clean(j.provider_name || j.backend || '', 30);
    const inTok = Math.max(0, Number(j.input_tokens) || 0);
    const outTok = Math.max(0, Number(j.output_tokens) || 0);
    const cacheRead = Math.max(0, Number(j.cache_read_tokens) || 0);
    const totalTok = Math.max(0, Number(j.total_tokens) || (inTok + outTok));
    const estTok = Math.max(0, Number(j.est_tokens) || 0);
    const credits = Math.max(0, Number(j.credits) || 0);
    const costUsd = Math.max(0, Number(j.cost_usd) || 0);

    sumIn += inTok;
    sumOut += outTok;
    sumTotal += totalTok;
    sumEst += totalTok > 0 ? totalTok : estTok;
    sumCredits += credits;
    sumCost += costUsd;

    return {
      id: j.job_id,
      model: modelLabel,
      provider: providerLabel,
      color: /^#[0-9a-fA-F]{3,8}$/.test(String(j.badge_color || '')) ? j.badge_color : '#38BDF8',
      channel: clean(j.channel, 32),
      mode: j.mode === 'write' ? 'write' : 'read',
      status: state,
      start: j.started_at || now,
      end: j.ended_at || lost.get(j.job_id) || 0,
      task: clean(j.task_full || j.task_summary, 1200),
      note: clean(j.error || (state === 'running' ? '' : j.result_preview || j.last_line), 450),
      activity: clean((/^\[tool\] (\w+)/.exec(j.last_line || '') || [])[1], 30),
      inTok,
      outTok,
      cacheRead,
      totalTok,
      estTok,
      credits: Math.round(credits * 1000) / 1000,
      costUsd: Math.round(costUsd * 10000) / 10000,
    };
  });

  const run = rows.filter((j) => j.status === 'running').length;
  const done = rows.filter((j) => j.status === 'done').length;
  const latest = Math.max(...rows.map((j) => j.end || j.start || 0));
  if (!run && lingerSec > 0 && (!latest || now - latest > lingerSec)) return null;

  const brief = {
    wave: rows[0]?.id || 'chat',
    run,
    done,
    total: rows.length,
    bad: rows.length - run - done,
    end: latest,
    inTok: sumIn,
    outTok: sumOut,
    totalTok: sumTotal,
    estTok: sumEst,
    credits: Math.round(sumCredits * 1000) / 1000,
    costUsd: Math.round(sumCost * 10000) / 10000,
  };
  return { brief, rows };
}

class DesktopConnection {
  constructor(endpoint) {
    this.endpoint = endpoint;
    this.socket = new WebSocket(endpoint);
    this.nextId = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Local renderer connection timed out')), 1500);
      this.socket.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
      this.socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('Local renderer unavailable')); }, { once: true });
    });
    this.socket.addEventListener('message', ({ data }) => {
      const reply = JSON.parse(data);
      const call = this.pending.get(reply.id);
      if (!call) return;
      this.pending.delete(reply.id);
      clearTimeout(call.timer);
      if (reply.error) call.reject(new Error(reply.error.message));
      else call.resolve(reply.result);
    });
    this.socket.addEventListener('close', () => {
      for (const call of this.pending.values()) {
        clearTimeout(call.timer);
        call.reject(new Error('Local renderer disconnected'));
      }
      this.pending.clear();
    });
  }

  async evaluate(expression) {
    await this.ready;
    if (this.socket.readyState !== WebSocket.OPEN) throw new Error('Local renderer disconnected');
    const id = ++this.nextId;
    const reply = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error('Local renderer request timed out'));
      }, 1600);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({
        id,
        method: 'Runtime.evaluate',
        params: { expression, returnByValue: true },
      }));
    });
    if (reply.exceptionDetails) throw new Error('Desktop capsule renderer reported an exception');
    return reply.result?.value;
  }

  close() {
    this.socket.close();
  }
}

function desktopTarget(target, port) {
  if (target?.type !== 'page') return null;
  try {
    const url = new URL(target.url);
    const ws = new URL(target.webSocketDebuggerUrl);
    if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(url.hostname)) return null;
    if (ws.protocol !== 'ws:' || !['127.0.0.1', 'localhost'].includes(ws.hostname) || Number(ws.port) !== port) return null;
    if (!/^\/devtools\/page\/[A-Za-z0-9-]+$/.test(ws.pathname) || ws.username || ws.password) return null;
    return { id: target.id, origin: url.origin, endpoint: ws.href };
  } catch {
    return null;
  }
}

async function atomicWriteJson(fpath, obj) {
  const tmp = `${fpath}.tmp.${process.pid}.${Math.random().toString(16).slice(2, 8)}`;
  await writeFile(tmp, JSON.stringify(obj), 'utf8');
  const maxAttempts = isWin ? 12 : 1;
  let lastErr = null;
  for (let i = 0; i < maxAttempts; i++) {
    try {
      await rename(tmp, fpath);
      return;
    } catch (err) {
      lastErr = err;
      if (!isWin || !['EPERM', 'EACCES', 'EBUSY'].includes(err?.code) || i + 1 >= maxAttempts) break;
      await delay(20 * (i + 1));
    }
  }
  await unlink(tmp).catch(() => {});
  throw lastErr;
}

function killJobProcessTree(pid, pgid) {
  if (isWin) {
    if (pid > 1) {
      try {
        execFile('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true }, () => {});
      } catch {}
    }
    return;
  }
  try {
    if (pgid > 1) process.kill(-pgid, 'SIGTERM');
    else if (pid > 1) process.kill(pid, 'SIGTERM');
  } catch {}
}

async function handleCapsuleActions(actions, chatId) {
  if (!Array.isArray(actions) || !actions.length || !chatId) return false;
  let changed = false;
  for (const act of actions) {
    if (!act || typeof act !== 'object') continue;
    if (act.type === 'cancel' && typeof act.jobId === 'string') {
      try {
        const raw = JSON.parse(await readFile(statePath, 'utf8'));
        const job = raw?.jobs?.[act.jobId];
        if (job && job.conversation_id === chatId && job.status === 'running') {
          const pgid = Number(job.pgid || 0);
          const pid = Number(job.pid || 0);
          killJobProcessTree(pid, pgid);
          job.status = 'canceled';
          job.ended_at = Date.now() / 1000;
          job.error = 'Canceled from capsule';
          job.last_line = 'Canceled';
          raw.updated_at = Date.now() / 1000;
          await atomicWriteJson(statePath, raw);
          const hpath = join(historyDir, `${chatId}.json`);
          try {
            const hraw = JSON.parse(await readFile(hpath, 'utf8'));
            if (hraw?.jobs?.[act.jobId]) {
              hraw.jobs[act.jobId].status = 'canceled';
              hraw.jobs[act.jobId].ended_at = job.ended_at;
              hraw.jobs[act.jobId].error = job.error;
              await atomicWriteJson(hpath, hraw);
            }
          } catch {}
          stateStamp = '';
          historyCache.delete(chatId);
          changed = true;
        }
      } catch {}
    } else if (act.type === 'clear_chat' && act.owner === chatId) {
      try {
        await unlink(join(historyDir, `${chatId}.json`)).catch(() => {});
        const raw = JSON.parse(await readFile(statePath, 'utf8'));
        if (raw?.jobs && typeof raw.jobs === 'object') {
          for (const [jid, j] of Object.entries(raw.jobs)) {
            if (j && j.conversation_id === chatId && j.status !== 'running') {
              delete raw.jobs[jid];
            }
          }
          raw.updated_at = Date.now() / 1000;
          await atomicWriteJson(statePath, raw);
        }
        stateStamp = '';
        historyCache.delete(chatId);
        changed = true;
      } catch {}
    }
  }
  return changed;
}

async function updateDesktop(target, sessions, curSettings, renderer) {
  let client = clients.get(target.id);
  if (client?.endpoint !== target.endpoint) {
    client?.close();
    client = new DesktopConnection(target.endpoint);
    clients.set(target.id, client);
  }
  try {
    const info = await client.evaluate(`(() => {
      if (location.origin !== ${JSON.stringify(target.origin)} || !/\\bAntigravity\\/[0-9]/.test(navigator.userAgent)) return null;
      const api = globalThis.__agySubAgentHubChat;
      return {
        path: location.pathname,
        installed: !!api,
        version: Number(api?.version || 0),
        open: !!api?.isOpen(),
        actions: typeof api?.drainActions === 'function' ? api.drainActions() : [],
      };
    })()`);
    if (!info) return;
    const chat = /^\/c\/([A-Za-z0-9_~-]{1,128})(?:\/|$)/.exec(info.path)?.[1];
    if (chat && info.actions?.length) {
      const mutated = await handleCapsuleActions(info.actions, chat);
      if (mutated) {
        const refreshed = await snapshot(curSettings.capsule.linger_sec);
        if (refreshed) sessions = refreshed;
      }
    }
    const data = chat && sessions.get(chat);
    const lingerSec = curSettings.capsule.linger_sec;
    const withinLinger = data && (lingerSec === 0 || (Date.now() / 1000 - data.brief.end < lingerSec));
    const show = Boolean(curSettings.capsule.enabled && data && chat && (data.brief.run || withinLinger || info.open));
    if (!show) {
      if (info.installed) await client.evaluate('globalThis.__agySubAgentHubChat?.dispose()');
      return;
    }
    if (!info.installed || info.version !== CAPSULE_VERSION) {
      if (info.installed) await client.evaluate('globalThis.__agySubAgentHubChat?.dispose()');
      await client.evaluate(`(${renderer})(${JSON.stringify(target.origin)})`);
    }
    const payload = JSON.stringify({
      summary: data.brief,
      rows: info.open ? data.rows : [],
      path: info.path,
      owner: chat,
      lang: curSettings.language,
      style: curSettings.capsule,
    });
    await client.evaluate(`if (location.pathname === ${JSON.stringify(info.path)}) globalThis.__agySubAgentHubChat?.update(${payload})`);
  } catch (err) {
    client.close();
    clients.delete(target.id);
    console.warn('SubAgent Hub capsule: ' + err.message);
  }
}

async function tick() {
  const curSettings = await loadSettings();
  if (!curSettings.capsule.enabled) {
    if (clients.size) await closeAll();
    return;
  }
  const lingerSec = curSettings.capsule.linger_sec;
  const sessions = await snapshot(lingerSec);
  if (!sessions?.size) {
    if (clients.size) await closeAll();
    return;
  }
  const active = [...sessions.values()].some(
    ({ brief }) => brief.run || lingerSec === 0 || (Date.now() / 1000 - brief.end < lingerSec),
  );
  if (!active && !clients.size) return;

  const renderer = await loadRenderer();
  const port = Number((await readFile(portFile, 'utf8')).split('\n', 1)[0]);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return;
  const reply = await fetch(`http://127.0.0.1:${port}/json/list`, {
    signal: AbortSignal.timeout(1500),
    redirect: 'error',
  });
  if (!reply.ok) throw Error('Local Antigravity renderer unavailable');
  const targets = (await reply.json()).map((item) => desktopTarget(item, port)).filter(Boolean);
  const live = new Set(targets.map((t) => t.id));
  for (const [id, c] of clients) {
    if (!live.has(id)) {
      c.close();
      clients.delete(id);
    }
  }
  await Promise.all(targets.map((t) => updateDesktop(t, sessions, curSettings, renderer)));
  if (!active) {
    for (const [id, c] of clients) {
      if (!(await c.evaluate('Boolean(globalThis.__agySubAgentHubChat?.isOpen())'))) {
        c.close();
        clients.delete(id);
      }
    }
  }
}

async function closeAll() {
  await Promise.allSettled(
    [...clients.values()].map(async (c) => {
      try {
        await c.evaluate('globalThis.__agySubAgentHubChat?.dispose()');
      } finally {
        c.close();
      }
    }),
  );
  clients.clear();
}

for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { stopped = true; });
console.log('SubAgent Hub conversation capsule v3 started (persistent per-chat history, optional tokens, custom style)');
let lastFault = '';
while (!stopped) {
  try {
    await tick();
    lastFault = '';
  } catch (error) {
    if (error.message !== lastFault) {
      lastFault = error.message;
      console.warn('SubAgent Hub capsule: ' + lastFault);
    }
  }
  if (!stopped) await delay(clients.size ? 420 : 700);
}
await closeAll();
