import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';
import { resolveUiLocale, tr, type ResolvedLocale, type UiLangPref } from './i18n';

type ModelItem = { id: string; name: string };
type ApiPreset = {
  id: string;
  name: string;
  group: string;
  protocol: 'openai' | 'anthropic' | 'dual';
  base_url: string;
  anthropic_base_url: string;
  wire_api: 'responses' | 'chat';
  key_placeholder: string;
  requires_key: boolean;
  sample_models: string[];
  docs_url?: string;
};
type ApiProfile = {
  id: string;
  name: string;
  preset_id: string;
  protocol: 'openai' | 'anthropic' | 'dual';
  base_url: string;
  anthropic_base_url: string;
  wire_api: 'responses' | 'chat';
  sample_models: string[];
  secret: { has_api_key: boolean; api_key_masked: string };
};
type Policy = {
  delegation_mode: 'proactive' | 'balanced' | 'manual';
  default_workers: number;
  max_concurrent: number;
  write_isolation: 'path_lock' | 'git_worktree';
  custom_rules: string;
};
type UiSettings = {
  language: UiLangPref;
};
type CapsuleSettings = {
  enabled: boolean;
  accent_color: string;
  running_color: string;
  error_color: string;
  bg_tint: number;
  border_radius: number;
  scale: 'sm' | 'md' | 'lg';
  show_tokens: boolean;
  show_progress: boolean;
  linger_sec: number;
};
type CustomProviderSpec = {
  id: string;
  name: string;
  vendor: string;
  binary: string;
  args_template: string;
  model_flag: string;
  write_args: string;
  output_format: 'auto' | 'stream_json' | 'plain';
  supports_write: boolean;
  supports_official_login: boolean;
  login_command: string;
  supports_api_switch: boolean;
  api_protocol_required: 'any' | 'openai' | 'anthropic' | 'none';
  install_command: string;
  docs_url: string;
  tagline: string;
  accent: string;
  default_models: string[];
};
type ProviderCard = {
  id: string;
  name: string;
  vendor: string;
  category: 'cli' | 'api';
  tagline: string;
  accent: string;
  badge: string;
  is_custom?: boolean;
  custom_spec?: CustomProviderSpec | null;
  install_command?: string;
  install_alt_command?: string;
  install_note?: string;
  docs_url?: string;
  install_hint: string;
  supports_write: boolean;
  supports_official_login: boolean;
  supports_api_switch: boolean;
  api_protocol_required: 'openai' | 'anthropic' | 'any' | 'none';
  default_efforts: string[];
  settings: Record<string, string>;
  probe: {
    status?: string;
    installed?: boolean;
    connected?: boolean;
    binary?: string;
    version?: string;
    account?: string;
    message?: string;
    local_info?: Record<string, any>;
    tested_at?: number;
  };
  models: ModelItem[];
};
type CircuitBreaker = {
  tripped: boolean;
  consecutive_failures: number;
  remaining_sec: number;
  last_error: string;
};
type Profile = {
  id: string;
  name: string;
  provider: string;
  provider_name?: string;
  provider_accent?: string;
  agent_capability_short?: string;
  agent_capability_desc?: string;
  model: string;
  model_display: string;
  reasoning_effort: string;
  allow_write: boolean;
  timeout_sec: number;
  badge: string;
  badge_color: string;
  user_rule?: string;
  enabled: boolean;
  circuit_breaker?: CircuitBreaker;
};
type HubState = {
  ok: boolean;
  plugin_root?: string;
  terminal_add_cmd?: string;
  terminal_add_bin?: string;
  policy: Policy;
  ui?: UiSettings;
  capsule?: CapsuleSettings;
  api_presets: ApiPreset[];
  api_profiles: ApiProfile[];
  providers: ProviderCard[];
  profiles: Profile[];
  rules_preview?: string;
};

const app = new App({ name: 'subagent-hub', version: '4.2.0' }, {});
const $ = (id: string) => document.getElementById(id)!;

const DEFAULT_CAPSULE: CapsuleSettings = {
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
};

let hostLocale = '';

function curLocale(): ResolvedLocale {
  return resolveUiLocale(state.ui?.language || 'auto', hostLocale);
}
const T = (key: string, vars?: Record<string, string | number>) => tr(curLocale(), key, vars);

let state: HubState = {
  ok: true,
  policy: {
    delegation_mode: 'balanced',
    default_workers: 2,
    max_concurrent: 4,
    write_isolation: 'path_lock',
    custom_rules: '',
  },
  ui: { language: 'auto' },
  capsule: { ...DEFAULT_CAPSULE },
  api_presets: [],
  api_profiles: [],
  providers: [],
  profiles: [],
  rules_preview: '',
};

let selectedProviderId = 'qoder_cn';
let modelQuery = '';
let busyProviders = new Set<string>();
let busyModels = new Set<string>();
let editingWorkerId: string | null = null;
let showCustomRules = false;
let showRulesPreview = false;
let profileTestState = new Map<string, { loading?: boolean; ok?: boolean; text: string }>();
let loginFeedback = new Map<string, { message: string; login_url?: string; device_code?: string; command?: string }>();
let showInstallForInstalled = new Set<string>();

async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall back to execCommand inside isolated iframe
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

// API Manager Modal state
let apiModalOpen = false;
let apiBindTarget = '';
let apiForm = {
  profile_id: '',
  preset_id: 'openai',
  name: 'OpenAI 官方',
  protocol: 'openai' as 'openai' | 'anthropic' | 'dual',
  base_url: 'https://api.openai.com/v1',
  anthropic_base_url: '',
  wire_api: 'responses' as 'responses' | 'chat',
  api_key: '',
  has_existing_key: false,
  existing_key_masked: '',
};
let apiTestMsg = new Map<string, { loading?: boolean; ok?: boolean; text: string }>();

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  cls = '',
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showToast(text: string, kind: 'info' | 'ok' | 'err' = 'info') {
  const box = $('toast');
  $('toast-text').textContent = text;
  box.className = `toast show ${kind === 'info' ? '' : kind}`;
}

$('toast-close').onclick = () => {
  $('toast').className = 'toast';
};

async function callServer(name: string, args: Record<string, unknown> = {}) {
  const res = await app.callServerTool({ name, arguments: args });
  const data: any = res.structuredContent || JSON.parse((res.content?.[0] as any)?.text || '{}');
  if (res.isError || data?.ok === false) {
    throw new Error(data?.error || data?.message || `调用 ${name} 失败`);
  }
  return data;
}

function statusBadge(p: ProviderCard): { text: string; cls: string } {
  if (busyProviders.has(p.id)) return { text: T('st_connecting'), cls: 'warn' };
  const st = p.probe?.status;
  if (st === 'connected' || p.probe?.connected) return { text: T('st_connected'), cls: 'ok' };
  if (st === 'needs_auth') return { text: T('st_needs_auth'), cls: 'warn' };
  if (st === 'not_configured') return { text: T('st_not_configured'), cls: 'muted' };
  if (st === 'not_installed') return { text: T('st_not_installed'), cls: 'muted' };
  return { text: T('st_click_probe'), cls: 'muted' };
}

function isApiCompatible(ap: ApiProfile, req: ProviderCard['api_protocol_required']): boolean {
  if (req === 'any') return true;
  if (req === 'anthropic') return ap.protocol === 'anthropic' || ap.protocol === 'dual' || Boolean(ap.anthropic_base_url);
  if (req === 'openai') return ap.protocol === 'openai' || ap.protocol === 'dual' || Boolean(ap.base_url);
  return false;
}

function updateStats() {
  const connected = state.providers.filter((p) => p.probe?.connected).length;
  const enabled = state.profiles.filter((p) => p.enabled).length;
  $('stat-connected').textContent = String(connected);
  $('stat-total').textContent = String(state.providers.length);
  $('stat-enabled').textContent = String(enabled);
  $('stat-conc').textContent = `${state.policy.default_workers} / ${state.policy.max_concurrent}`;
  $('stat-apis').textContent = String(state.api_profiles.length);
}

async function savePolicy(patch: Partial<Policy>, toastMsg?: string) {
  try {
    const res = await callServer('hub_update_policy', patch);
    if (res.state) state = res.state;
    renderAll();
    if (toastMsg) showToast(toastMsg, 'ok');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  }
}

function applyStaticI18n() {
  document.documentElement.lang = curLocale();
  $('brand-sub').textContent = T('brand_sub');
  $('lbl-connected').textContent = T('stat_connected');
  $('lbl-enabled').textContent = T('stat_enabled');
  $('lbl-conc').textContent = T('stat_conc');
  $('lbl-api-mgr').textContent = T('btn_api_mgr');
  $('btn-capsule-cfg').textContent = T('btn_capsule_cfg');
  $('btn-tools-mgr').textContent = T('btn_tools_mgr');
  const scanBtn = $('btn-scan-all') as HTMLButtonElement;
  if (!scanBtn.disabled) scanBtn.textContent = T('btn_scan_all');
  $('toast-close').textContent = T('btn_close');
  $('sec-pool-title').textContent = T('section_pool');
  $('sec-pool-sub').textContent = T('section_pool_sub');
  $('sec-agents-title').textContent = T('section_agents');
  $('sec-agents-sub').textContent = T('section_agents_sub');
  $('btn-add-custom-agent').textContent = T('btn_add_custom_agent');

  const sel = $('lang-select') as HTMLSelectElement;
  const pref = state.ui?.language || 'auto';
  sel.replaceChildren();
  const langOpts: Array<[UiLangPref, string]> = [
    ['auto', `🌐 ${T('lang_auto')}`],
    ['zh-CN', '简体中文'],
    ['en', 'English'],
    ['zh-TW', '繁體中文'],
    ['ja', '日本語'],
  ];
  for (const [val, lbl] of langOpts) {
    const o = el('option', '', lbl);
    o.value = val;
    if (val === pref) o.selected = true;
    sel.append(o);
  }
}

function renderPolicySection() {
  const sec = $('policy-section');
  sec.replaceChildren();
  const pol = state.policy;
  const grid = el('div', 'policy-grid');

  // Block 1: Delegation Style
  const bMode = el('div', 'policy-block');
  const modeRow = el('div', 'policy-inline');
  modeRow.append(el('span', 'policy-label', T('policy_mode_label')));
  const segMode = el('div', 'seg');
  for (const [val, label] of [
    ['proactive', T('mode_proactive')],
    ['balanced', T('mode_balanced')],
    ['manual', T('mode_manual')],
  ] as Array<[Policy['delegation_mode'], string]>) {
    const b = el('button', pol.delegation_mode === val ? 'active' : '', label);
    b.type = 'button';
    b.onclick = () => { if (pol.delegation_mode !== val) void savePolicy({ delegation_mode: val }, `${T('policy_mode_label')}: ${label}`); };
    segMode.append(b);
  }
  modeRow.append(segMode);
  bMode.append(modeRow, el('div', 'policy-explain', T(`mode_${pol.delegation_mode}_desc`)));

  // Block 2: Write Isolation
  const bIso = el('div', 'policy-block');
  const isoRow = el('div', 'policy-inline');
  isoRow.append(el('span', 'policy-label', T('policy_iso_label')));
  const segIso = el('div', 'seg');
  for (const [val, label] of [
    ['path_lock', T('iso_path_lock')],
    ['git_worktree', T('iso_git_worktree')],
  ] as Array<[Policy['write_isolation'], string]>) {
    const b = el('button', pol.write_isolation === val ? 'active' : '', label);
    b.type = 'button';
    b.onclick = () => { if (pol.write_isolation !== val) void savePolicy({ write_isolation: val }, `${T('policy_iso_label')}: ${label}`); };
    segIso.append(b);
  }
  isoRow.append(segIso);
  bIso.append(isoRow, el('div', 'policy-explain', T(`iso_${pol.write_isolation}_desc`)));

  // Block 3: Concurrency Steppers
  const bConc = el('div', 'policy-block');
  const concRow = el('div', 'policy-inline');
  concRow.append(el('span', 'policy-label', T('policy_def_conc')));
  const stDef = el('div', 'stepper');
  const defM = el('button', '', '−');
  defM.type = 'button';
  defM.disabled = pol.default_workers <= 1;
  defM.onclick = () => void savePolicy({ default_workers: Math.max(1, pol.default_workers - 1) });
  const defP = el('button', '', '+');
  defP.type = 'button';
  defP.disabled = pol.default_workers >= pol.max_concurrent;
  defP.onclick = () => void savePolicy({ default_workers: Math.min(pol.max_concurrent, pol.default_workers + 1) });
  stDef.append(defM, el('span', '', String(pol.default_workers)), defP);
  concRow.append(stDef);

  concRow.append(el('span', 'policy-label', T('policy_max_conc')));
  const stMax = el('div', 'stepper');
  const maxM = el('button', '', '−');
  maxM.type = 'button';
  maxM.disabled = pol.max_concurrent <= 1;
  maxM.onclick = () => void savePolicy({ max_concurrent: Math.max(1, pol.max_concurrent - 1) });
  const maxP = el('button', '', '+');
  maxP.type = 'button';
  maxP.disabled = pol.max_concurrent >= 8;
  maxP.onclick = () => void savePolicy({ max_concurrent: Math.min(8, pol.max_concurrent + 1) });
  stMax.append(maxM, el('span', '', String(pol.max_concurrent)), maxP);
  concRow.append(stMax);

  bConc.append(
    concRow,
    el(
      'div',
      pol.max_concurrent > 4 ? 'warn-inline' : 'policy-explain',
      pol.max_concurrent > 4 ? T('conc_warn') : T('conc_hint'),
    ),
  );

  grid.append(bMode, bIso, bConc);
  sec.append(grid);

  const foot = el('div', 'policy-foot');
  foot.append(el('span', 'sync-tag', T('sync_tag')));
  const right = el('div', 'row-inline');
  const btnCustom = el('button', 'ghost sm', showCustomRules ? T('btn_custom_rules_hide') : (pol.custom_rules ? `${T('btn_custom_rules')} ●` : T('btn_custom_rules')));
  btnCustom.type = 'button';
  btnCustom.onclick = () => { showCustomRules = !showCustomRules; renderPolicySection(); };
  const btnPrev = el('button', 'ghost sm', showRulesPreview ? T('btn_preview_rules_hide') : T('btn_preview_rules'));
  btnPrev.type = 'button';
  btnPrev.onclick = () => { showRulesPreview = !showRulesPreview; renderPolicySection(); };
  right.append(btnCustom, btnPrev);
  foot.append(right);
  sec.append(foot);

  if (showCustomRules) {
    const wrap = el('div');
    wrap.append(el('label', '', T('custom_rules_label')));
    const ta = el('textarea');
    ta.placeholder = T('custom_rules_ph');
    ta.value = pol.custom_rules || '';
    const bar = el('div', 'row-inline');
    bar.style.marginTop = '7px';
    const saveBtn = el('button', 'sm primary', T('btn_save_rules'));
    saveBtn.onclick = () => void savePolicy({ custom_rules: ta.value }, T('rules_saved'));
    bar.append(saveBtn);
    wrap.append(ta, bar);
    sec.append(wrap);
  }
  if (showRulesPreview) {
    sec.append(el('pre', 'rules-preview', state.rules_preview || ''));
  }
}

function renderProfiles() {
  const container = $('profiles-grid');
  container.replaceChildren();
  if (!state.profiles.length) {
    container.append(el('div', 'pool-empty', T('pool_empty')));
    return;
  }

  const list = el('div', 'pool-list');
  for (const prof of state.profiles) {
    const rowWrap = el('div', `pool-row${prof.enabled ? '' : ' disabled'}`);
    const main = el('div', 'pool-main');

    const dot = el('span', 'dot');
    dot.style.background = prof.badge_color || prof.provider_accent || '#38bdf8';

    const name = el('span', 'pool-model', prof.model_display || prof.model);
    name.title = `${prof.id} (${prof.model})`;

    const provBadge = el('span', 'badge', prof.provider_name || prof.provider);
    const capShort = `${prof.agent_capability_short || 'CLI'} · ${prof.allow_write ? T('cap_write') : T('cap_readonly')}`;
    const capBadge = el('span', 'badge muted', capShort);
    if (prof.agent_capability_desc) capBadge.title = prof.agent_capability_desc;

    main.append(dot, name, provBadge, capBadge);

    // Live Circuit-Breaker Status Badge + Reset Button
    const cb = prof.circuit_breaker;
    if (cb?.tripped) {
      const cbBadge = el('span', 'badge err', T('cb_tripped', { sec: cb.remaining_sec }));
      cbBadge.title = cb.last_error || '';
      main.append(cbBadge);
    }

    const hasRule = Boolean((prof.user_rule || '').trim());
    const ruleText = el(
      'span',
      `pool-rule${hasRule ? ' custom' : ''}`,
      hasRule ? `${T('rule_prefix')}${prof.user_rule}` : T('rule_default'),
    );
    ruleText.title = hasRule ? `${T('rule_prefix')}${prof.user_rule}` : T('rule_input_hint');

    const actions = el('div', 'pool-actions');

    if (cb?.tripped) {
      const resetBtn = el('button', 'sm warn-btn', T('btn_reset_cb'));
      resetBtn.onclick = async () => {
        try {
          const res = await callServer('hub_reset_circuit_breaker', { profile_id: prof.id });
          if (res.state) state = res.state;
          renderAll();
          showToast(`${T('btn_reset_cb')}: ${prof.model_display || prof.model}`, 'ok');
        } catch (e: any) {
          showToast(e.message || String(e), 'err');
        }
      };
      actions.append(resetBtn);
    }

    const ts = profileTestState.get(prof.id);
    const testBtn = el('button', 'sm ghost', ts?.loading ? T('btn_testing') : T('btn_test'));
    testBtn.disabled = Boolean(ts?.loading);
    testBtn.onclick = async () => {
      profileTestState.set(prof.id, { loading: true, text: T('btn_testing') });
      renderProfiles();
      try {
        const res = await callServer('hub_test_profile', { profile_id: prof.id });
        if (res.state) state = res.state;
        profileTestState.set(prof.id, { ok: true, text: res.message || 'OK' });
      } catch (e: any) {
        profileTestState.set(prof.id, { ok: false, text: e.message || String(e) });
      }
      renderAll();
    };

    const isEditing = editingWorkerId === prof.id;
    const ruleBtn = el('button', `sm ${isEditing ? 'primary' : ''}`, isEditing ? T('btn_collapse') : (hasRule ? `${T('btn_rule')} ●` : T('btn_rule')));
    ruleBtn.onclick = () => { editingWorkerId = isEditing ? null : prof.id; renderProfiles(); };

    const toggle = el('button', 'switch');
    toggle.type = 'button';
    toggle.setAttribute('role', 'switch');
    toggle.setAttribute('aria-checked', String(prof.enabled));
    toggle.title = prof.enabled ? T('tip_pause_model') : T('tip_enable_model');
    toggle.onclick = async () => {
      toggle.disabled = true;
      const nextEnabled = !prof.enabled;
      try {
        const res = await callServer('hub_toggle_profile', { profile_id: prof.id, enabled: nextEnabled });
        if (res.state) state = res.state;
        renderAll();
        showToast(T(nextEnabled ? 'toast_model_enabled' : 'toast_model_paused', { name: prof.model_display || prof.model }), 'ok');
      } catch (e: any) {
        showToast(e.message || String(e), 'err');
      } finally {
        toggle.disabled = false;
      }
    };

    const delBtn = el('button', 'icon-btn', '×');
    delBtn.title = T('tip_remove_pool');
    delBtn.onclick = async () => {
      try {
        const res = await callServer('hub_delete_profile', { profile_id: prof.id });
        if (res.state) state = res.state;
        if (editingWorkerId === prof.id) editingWorkerId = null;
        renderAll();
        showToast(T('toast_model_removed', { name: prof.model_display || prof.model }), 'ok');
      } catch (e: any) {
        showToast(e.message || String(e), 'err');
      }
    };

    actions.append(testBtn, ruleBtn, toggle, delBtn);
    main.append(ruleText, actions);
    rowWrap.append(main);

    if (ts?.text) {
      rowWrap.append(el('div', `pool-test ${ts.ok === true ? 'ok' : ts.ok === false ? 'err' : ''}`, ts.text));
    }

    if (isEditing) {
      const pMeta = state.providers.find((x) => x.id === prof.provider);
      const drawer = el('div', 'rule-drawer');

      const fRule = el('div');
      fRule.append(el('label', '', T('rule_input_label')));
      const ruleInput = el('input');
      ruleInput.value = prof.user_rule || '';
      ruleInput.placeholder = T('rule_input_ph');
      fRule.append(ruleInput, el('div', 'rule-hint', T('rule_input_hint')));
      drawer.append(fRule);

      const opts = el('div', 'rule-opts');
      const fEff = el('div');
      fEff.append(el('label', '', T('effort_label')));
      const effSel = el('select');
      const efforts = Array.from(new Set(['default', ...(pMeta?.default_efforts || ['none', 'low', 'medium', 'high']), prof.reasoning_effort]));
      for (const ef of efforts) {
        const opt = el('option', '', ef === 'default' ? T('effort_default') : ef);
        opt.value = ef;
        if (ef === prof.reasoning_effort) opt.selected = true;
        effSel.append(opt);
      }
      fEff.append(effSel);
      opts.append(fEff);

      const fTime = el('div');
      fTime.append(el('label', '', T('timeout_label')));
      const timeInput = el('input');
      timeInput.type = 'number';
      timeInput.min = '30';
      timeInput.max = '600';
      timeInput.value = String(prof.timeout_sec);
      fTime.append(timeInput);
      opts.append(fTime);

      let writeChk: HTMLInputElement | null = null;
      if (pMeta?.supports_write !== false) {
        const fW = el('div');
        const wLabel = el('label', 'check-label');
        writeChk = el('input');
        writeChk.type = 'checkbox';
        writeChk.checked = prof.allow_write;
        wLabel.append(writeChk, document.createTextNode(T('allow_write_label')));
        fW.append(wLabel);
        opts.append(fW);
      }

      const btnBar = el('div', 'row-inline');
      const saveBtn = el('button', 'sm primary', T('btn_save_settings'));
      saveBtn.onclick = async () => {
        saveBtn.disabled = true;
        try {
          const res = await callServer('hub_upsert_profile', {
            profile_id: prof.id,
            provider: prof.provider,
            model: prof.model,
            model_display: prof.model_display,
            name: prof.name,
            reasoning_effort: effSel.value,
            user_rule: ruleInput.value.trim(),
            allow_write: writeChk ? writeChk.checked : false,
            timeout_sec: Number(timeInput.value) || prof.timeout_sec,
            enabled: prof.enabled,
          });
          if (res.state) state = res.state;
          editingWorkerId = null;
          renderAll();
          showToast(`${T('btn_save_settings')}: ${prof.model_display || prof.model}`, 'ok');
        } catch (e: any) {
          showToast(e.message || String(e), 'err');
        } finally {
          saveBtn.disabled = false;
        }
      };
      btnBar.append(saveBtn);
      if (hasRule) {
        const clrBtn = el('button', 'sm ghost', T('btn_clear_rule'));
        clrBtn.onclick = () => { ruleInput.value = ''; saveBtn.click(); };
        btnBar.append(clrBtn);
      }
      opts.append(btnBar);
      drawer.append(opts);
      rowWrap.append(drawer);
    }

    list.append(rowWrap);
  }
  container.append(list);
}

function renderProviderList() {
  const list = $('provider-list');
  list.replaceChildren();
  for (const p of state.providers) {
    const item = el('button', `provider-item${p.id === selectedProviderId ? ' active' : ''}`);
    item.type = 'button';

    const avatar = el('div', 'p-avatar', p.name.slice(0, 2).toUpperCase());
    avatar.style.background = p.accent;

    const info = el('div', 'p-info');
    const titleRow = el('div', 'p-title');
    titleRow.append(el('span', 'p-name', p.name));
    const st = statusBadge(p);
    titleRow.append(el('span', `badge ${st.cls}`, st.text));

    const enabledCount = state.profiles.filter((x) => x.provider === p.id && x.enabled).length;
    const baseSub = p.is_custom ? `${T('badge_custom')} · ${p.probe?.version || p.vendor}` : (p.probe?.account || p.probe?.version || p.vendor);
    const subText = enabledCount > 0 ? `${baseSub} · ${T('stat_enabled')} ${enabledCount}` : baseSub;
    info.append(titleRow, el('div', 'p-sub', subText));

    item.append(avatar, info);
    item.onclick = () => {
      selectedProviderId = p.id;
      modelQuery = '';
      renderAll();
      if (!p.probe?.tested_at && !busyProviders.has(p.id)) {
        void runProbe(p.id, false);
      }
    };
    list.append(item);
  }
}

async function runProbe(providerId: string, livePing: boolean) {
  busyProviders.add(providerId);
  renderProviderList();
  renderInspector();
  try {
    const res = await callServer('hub_probe_provider', { provider_id: providerId, run_live_ping: livePing });
    if (res.state) state = res.state;
    const p = res.probe;
    showToast(p?.message || T('toast_probe_done'), p?.connected ? 'ok' : 'info');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  } finally {
    busyProviders.delete(providerId);
    renderAll();
  }
}

async function bindProviderAuth(providerId: string, authMode: 'official' | 'api_profile' | 'config_default', apiProfileId = '') {
  busyProviders.add(providerId);
  renderProviderList();
  renderInspector();
  try {
    const res = await callServer('hub_bind_provider_auth', {
      provider_id: providerId,
      auth_mode: authMode,
      api_profile_id: apiProfileId,
    });
    if (res.state) state = res.state;
    showToast(res.probe?.message || T('toast_auth_switched'), res.probe?.connected ? 'ok' : 'info');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  } finally {
    busyProviders.delete(providerId);
    renderAll();
  }
}

async function toggleModelInPool(providerId: string, modelId: string, nextEnabled: boolean) {
  const key = `${providerId}::${modelId}`;
  busyModels.add(key);
  renderInspector();
  try {
    const res = await callServer('hub_toggle_model', { provider_id: providerId, model_id: modelId, enabled: nextEnabled });
    if (res.state) state = res.state;
    renderAll();
    showToast(T(nextEnabled ? 'toast_model_added' : 'toast_model_removed', { name: modelId }), 'ok');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  } finally {
    busyModels.delete(key);
    renderAll();
  }
}

function renderInspector() {
  const box = $('inspector');
  box.replaceChildren();
  const p = state.providers.find((x) => x.id === selectedProviderId) || state.providers[0];
  if (!p) {
    box.append(el('div', 'hint-text', T('err_no_provider')));
    return;
  }
  const busy = busyProviders.has(p.id);

  const head = el('div', 'insp-head');
  const titleWrap = el('div', 'insp-title');
  const av = el('div', 'p-avatar', p.name.slice(0, 2).toUpperCase());
  av.style.background = p.accent;
  const txt = el('div');
  txt.append(el('h2', '', p.name), el('div', 'sub', p.tagline));
  titleWrap.append(av, txt);

  const btns = el('div', 'insp-btns');
  if (p.is_custom) {
    const editCustomBtn = el('button', 'sm', T('btn_edit_agent'));
    editCustomBtn.onclick = () => openCustomAgentModal(p);
    const delCustomBtn = el('button', 'sm danger', T('btn_delete'));
    delCustomBtn.onclick = async () => {
      try {
        const res = await callServer('hub_delete_custom_provider', { provider_id: p.id });
        if (res.state) state = res.state;
        selectedProviderId = state.providers[0]?.id || 'qoder_cn';
        renderAll();
        showToast(`${T('btn_delete')}: ${p.name}`, 'ok');
      } catch (e: any) {
        showToast(e.message || String(e), 'err');
      }
    };
    btns.append(editCustomBtn, delCustomBtn);
  }
  const connectBtn = el('button', 'primary sm', busy ? T('btn_probing') : T('btn_refresh_probe'));
  connectBtn.disabled = busy;
  connectBtn.onclick = () => void runProbe(p.id, false);
  const pingBtn = el('button', 'sm', T('btn_pong'));
  pingBtn.disabled = busy;
  pingBtn.onclick = () => void runProbe(p.id, true);
  btns.append(connectBtn, pingBtn);
  head.append(titleWrap, btns);
  box.append(head);

  // Status banner (clean neutral styling for not_configured/not_installed; amber only for genuine needs_auth)
  const stCls = p.probe?.connected ? 'ok' : p.probe?.status === 'needs_auth' ? 'warn' : '';
  const stBox = el('div', `status-box ${stCls}`);
  stBox.append(el('div', '', p.probe?.message || p.name));
  const kv = el('div', 'status-kv');
  if (p.probe?.binary) kv.append(el('span', 'mono', `CLI: ${p.probe.binary}`));
  if (p.probe?.version) kv.append(el('span', 'mono', `v: ${p.probe.version}`));
  if (p.probe?.account) kv.append(el('span', '', `→ ${p.probe.account}`));
  if (p.category === 'cli' && p.install_command && p.probe?.installed) {
    const togInst = el('button', 'ghost sm', showInstallForInstalled.has(p.id) ? T('install_toggle_hide') : T('install_toggle_show'));
    togInst.type = 'button';
    togInst.style.padding = '0 4px';
    togInst.onclick = () => {
      if (showInstallForInstalled.has(p.id)) showInstallForInstalled.delete(p.id);
      else showInstallForInstalled.add(p.id);
      renderInspector();
    };
    kv.append(togInst);
  }
  if (kv.childNodes.length) stBox.append(kv);
  box.append(stBox);

  // Direct API clear explanation banner
  if (p.category === 'api') {
    const info = el('div', 'direct-info');
    info.textContent = T('direct_api_explain');
    box.append(info);
  }

  // One-Click Copy Install Clipboard Card (always shown when CLI not installed, or toggled open when installed)
  if (p.category === 'cli' && p.install_command && (!p.probe?.installed || showInstallForInstalled.has(p.id))) {
    const ibox = el('div', 'install-box');
    const ihead = el('div', 'install-head');
    ihead.append(el('span', 'section-title', p.probe?.installed ? T('install_title_upd', { name: p.name }) : T('install_title_new', { name: p.name })));
    if (p.docs_url) {
      const docBtn = el('button', 'ghost sm', T('btn_docs'));
      docBtn.type = 'button';
      docBtn.onclick = () => void app.openLink({ url: p.docs_url! });
      ihead.append(docBtn);
    }
    ibox.append(ihead);

    const desc = el(
      'div',
      'install-desc',
      T('install_desc', { name: p.name }) + (p.install_note ? ` (${p.install_note})` : ''),
    );
    ibox.append(desc);

    const bar = el('div', 'cmd-bar');
    bar.append(el('code', 'cmd-code', p.install_command));
    const copyBtn = el('button', 'sm primary', T('btn_copy_cmd'));
    copyBtn.type = 'button';
    copyBtn.onclick = async () => {
      const ok = await copyTextToClipboard(p.install_command!);
      if (ok) {
        copyBtn.textContent = T('btn_copied_cmd');
        showToast(T('btn_copied_cmd'), 'ok');
        setTimeout(() => { copyBtn.textContent = T('btn_copy_cmd'); }, 2400);
      } else {
        showToast('Ctrl+C', 'info');
      }
    };
    bar.append(copyBtn);
    ibox.append(bar);

    if (p.install_alt_command) {
      const alt = el('div', 'cmd-alt');
      alt.append(el('span', '', T('alt_cmd_label')), el('code', '', p.install_alt_command));
      const altCopy = el('button', 'sm ghost', T('btn_copy_alt'));
      altCopy.type = 'button';
      altCopy.onclick = async () => {
        const ok = await copyTextToClipboard(p.install_alt_command!);
        if (ok) {
          altCopy.textContent = '✓';
          showToast(T('btn_copied_cmd'), 'ok');
          setTimeout(() => { altCopy.textContent = T('btn_copy_alt'); }, 2200);
        }
      };
      alt.append(altCopy);
      ibox.append(alt);
    }

    box.append(ibox);
  }

  // Dual-Mode Auth & cc-switch Card
  const authBox = el('div', 'auth-box');
  const authHead = el('div', 'auth-head');
  authHead.append(el('span', 'section-title', T('auth_section')));

  const currentMode = p.settings.auth_mode || (p.id === 'codex' ? 'config_default' : p.category === 'api' || !p.supports_official_login ? 'api_profile' : 'official');
  const normMode = currentMode === 'openai_auth' ? 'official' : currentMode === 'relay' ? 'api_profile' : currentMode;

  if (p.supports_official_login && p.supports_api_switch) {
    const seg = el('div', 'seg');
    const opts: Array<['official' | 'api_profile' | 'config_default', string]> = [
      ['official', T('auth_official')],
      ['api_profile', T('auth_api')],
    ];
    if (p.id === 'codex') opts.push(['config_default', T('auth_toml')]);
    for (const [m, label] of opts) {
      const b = el('button', normMode === m ? 'active' : '', label);
      b.type = 'button';
      b.onclick = () => {
        if (normMode !== m) {
          void bindProviderAuth(p.id, m, p.settings.api_profile_id || '');
        }
      };
      seg.append(b);
    }
    authHead.append(seg);
  }
  authBox.append(authHead);

  // Official Account Browser Login Panel
  if (normMode === 'official' && p.supports_official_login) {
    const row = el('div', 'row-inline');
    const loginBtn = el('button', 'primary sm', T('btn_browser_login'));
    loginBtn.disabled = p.probe?.status === 'not_installed';
    loginBtn.onclick = async () => {
      loginBtn.disabled = true;
      loginBtn.textContent = T('btn_browser_logging');
      try {
        const res = await callServer('hub_start_browser_login', { provider_id: p.id });
        loginFeedback.set(p.id, {
          message: res.message || T('btn_browser_login'),
          login_url: res.login_url,
          device_code: res.device_code,
          command: res.command,
        });
        showToast(res.message || T('btn_browser_login'), 'ok');
        renderInspector();
      } catch (e: any) {
        showToast(e.message || String(e), 'err');
      } finally {
        loginBtn.disabled = false;
        loginBtn.textContent = T('btn_browser_login');
      }
    };
    const refreshBtn = el('button', 'sm', T('btn_logged_in_refresh'));
    refreshBtn.onclick = () => void runProbe(p.id, false);
    row.append(loginBtn, refreshBtn);
    authBox.append(row);

    const fb = loginFeedback.get(p.id);
    if (fb) {
      const ban = el('div', 'login-banner');
      ban.append(el('div', '', fb.message));
      if (fb.device_code) ban.append(el('div', 'mono', `Code: ${fb.device_code}`));
      if (fb.login_url) {
        const linkBtn = el('button', 'login-link', fb.login_url);
        linkBtn.type = 'button';
        linkBtn.onclick = () => void app.openLink({ url: fb.login_url! });
        ban.append(linkBtn);
      }
      authBox.append(ban);
    }
  }

  // API Profile One-Click Switch Panel (cc-switch)
  if (normMode === 'api_profile' && p.supports_api_switch) {
    const compat = state.api_profiles.filter((ap) => isApiCompatible(ap, p.api_protocol_required));
    const pills = el('div', 'api-pills');
    const boundId = p.settings.api_profile_id || '';

    for (const ap of compat) {
      const isAct = ap.id === boundId;
      const pill = el('button', `api-pill${isAct ? ' active' : ''}`);
      pill.type = 'button';
      const protoLbl = ap.protocol === 'dual' ? 'OpenAI+Anthropic' : ap.protocol === 'anthropic' ? 'Anthropic' : 'OpenAI';
      pill.append(el('span', '', ap.name), el('span', 'badge', protoLbl));
      pill.onclick = () => void bindProviderAuth(p.id, 'api_profile', ap.id);
      pills.append(pill);
    }

    const addBtn = el('button', 'sm primary', T('btn_manage_api'));
    addBtn.type = 'button';
    addBtn.onclick = () => openApiModal(p.id);
    pills.append(addBtn);
    authBox.append(pills);
  }

  if (normMode === 'config_default' && p.id === 'codex') {
    const row = el('div', 'row-inline');
    const info = p.probe?.local_info;
    row.append(
      el(
        'span',
        'hint-text',
        info?.configured_provider
          ? `~/.codex/config.toml (${info.provider_name || info.configured_provider} · ${info.base_url || 'default'})`
          : '~/.codex/config.toml',
      ),
    );
    authBox.append(row);
  }

  box.append(authBox);

  // Available Models Grid (One-Click Toggle)
  const mHead = el('div', 'models-toolbar');
  mHead.append(el('div', 'section-title', T('models_title', { n: p.models.length })));
  const search = el('input', 'models-search');
  search.placeholder = T('models_search_ph');
  search.value = modelQuery;
  search.oninput = () => { modelQuery = search.value; renderModelsGrid(p, modelsList); };
  mHead.append(search);
  box.append(mHead);

  const modelsList = el('div', 'models-list');
  renderModelsGrid(p, modelsList);
  box.append(modelsList);

  const customRow = el('div', 'row-inline');
  const customInput = el('input');
  customInput.style.flex = '1';
  customInput.placeholder = T('custom_model_ph');
  const customBtn = el('button', 'sm primary', T('btn_enable_now'));
  customBtn.style.whiteSpace = 'nowrap';
  customBtn.onclick = () => {
    const mid = customInput.value.trim();
    if (!mid) return showToast(T('err_enter_model_id'), 'err');
    customInput.value = '';
    void toggleModelInPool(p.id, mid, true);
  };
  customRow.append(customInput, customBtn);
  box.append(customRow);
}

function renderModelsGrid(p: ProviderCard, container: HTMLElement) {
  container.replaceChildren();
  const q = modelQuery.trim().toLowerCase();
  const filtered = p.models.filter((m) => !q || m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q));
  if (!filtered.length) {
    container.append(el('div', 'hint-text', p.models.length ? T('models_no_match') : T('models_empty_hint')));
    return;
  }

  for (const m of filtered) {
    const matched = state.profiles.find((x) => x.provider === p.id && x.model === m.id);
    const isEnabled = Boolean(matched?.enabled);
    const key = `${p.id}::${m.id}`;
    const card = el('div', `model-card${isEnabled ? ' enabled' : ''}`);
    const info = el('div', 'model-info');
    const nameEl = el('div', 'model-name', m.name);
    nameEl.title = m.id;
    info.append(nameEl);
    if (m.id !== m.name) {
      const meta = el('div', 'model-meta');
      meta.append(el('span', 'hint-text mono', m.id));
      info.append(meta);
    }
    const sw = el('button', 'switch');
    sw.type = 'button';
    sw.disabled = busyModels.has(key);
    sw.setAttribute('role', 'switch');
    sw.setAttribute('aria-checked', String(isEnabled));
    sw.title = isEnabled ? T('tip_remove_pool') : T('tip_enable_subagent');
    sw.onclick = () => void toggleModelInPool(p.id, m.id, !isEnabled);
    card.append(info, sw);
    container.append(card);
  }
}

// ===================== Built-in cc-switch API Manager Modal =====================

function applyPresetToForm(preset: ApiPreset) {
  apiForm = {
    profile_id: '',
    preset_id: preset.id,
    name: preset.id === 'custom' ? '' : preset.name,
    protocol: preset.protocol,
    base_url: preset.base_url,
    anthropic_base_url: preset.anthropic_base_url,
    wire_api: preset.wire_api,
    api_key: '',
    has_existing_key: false,
    existing_key_masked: '',
  };
}

function openApiModal(bindProviderId = '') {
  apiBindTarget = bindProviderId;
  apiModalOpen = true;
  if (!apiForm.base_url && !apiForm.anthropic_base_url && state.api_presets.length) {
    applyPresetToForm(state.api_presets[0]);
  }
  renderApiModal();
}

function closeApiModal() {
  apiModalOpen = false;
  $('api-modal-backdrop').className = 'modal-backdrop';
}

function renderApiModal() {
  const backdrop = $('api-modal-backdrop');
  if (!apiModalOpen) {
    backdrop.className = 'modal-backdrop';
    return;
  }
  backdrop.className = 'modal-backdrop open';
  const modal = $('api-modal');
  modal.replaceChildren();

  const head = el('div', 'modal-head');
  const titleText = apiBindTarget
    ? T('api_modal_bind', { name: state.providers.find((x) => x.id === apiBindTarget)?.name || apiBindTarget })
    : T('api_modal_title');
  head.append(el('h2', '', titleText));
  const closeBtn = el('button', 'ghost sm', T('btn_close'));
  closeBtn.onclick = closeApiModal;
  head.append(closeBtn);
  modal.append(head);

  // 1. Saved API Profiles List
  if (state.api_profiles.length) {
    const secSaved = el('div');
    secSaved.append(el('div', 'section-title', T('api_saved_list', { n: state.api_profiles.length })));
    const list = el('div', 'saved-api-list');
    list.style.marginTop = '7px';
    for (const ap of state.api_profiles) {
      const row = el('div', 'saved-api-row');
      const protoLbl = ap.protocol === 'dual' ? 'OpenAI+Anthropic' : ap.protocol === 'anthropic' ? 'Anthropic' : 'OpenAI';
      row.append(
        el('strong', '', ap.name),
        el('span', 'badge', protoLbl),
        el('span', 'saved-api-url mono', ap.base_url || ap.anthropic_base_url),
        el('span', 'badge muted', ap.secret.has_api_key ? ap.secret.api_key_masked : T('api_no_key')),
      );

      const tState = apiTestMsg.get(ap.id);
      const testBtn = el('button', 'sm', tState?.loading ? T('api_btn_testing') : T('api_btn_test'));
      testBtn.disabled = Boolean(tState?.loading);
      testBtn.onclick = async () => {
        apiTestMsg.set(ap.id, { loading: true, text: T('api_btn_testing') });
        renderApiModal();
        try {
          const res = await callServer('hub_test_api_profile', { api_profile_id: ap.id });
          apiTestMsg.set(ap.id, { ok: true, text: res.message || T('api_test_ok') });
        } catch (e: any) {
          apiTestMsg.set(ap.id, { ok: false, text: e.message || String(e) });
        }
        renderApiModal();
      };

      const editBtn = el('button', 'sm ghost', T('btn_edit'));
      editBtn.onclick = () => {
        apiForm = {
          profile_id: ap.id,
          preset_id: ap.preset_id || 'custom',
          name: ap.name,
          protocol: ap.protocol,
          base_url: ap.base_url,
          anthropic_base_url: ap.anthropic_base_url,
          wire_api: ap.wire_api || 'chat',
          api_key: '',
          has_existing_key: ap.secret.has_api_key,
          existing_key_masked: ap.secret.api_key_masked,
        };
        renderApiModal();
      };

      const delBtn = el('button', 'sm danger', T('btn_delete'));
      delBtn.onclick = async () => {
        try {
          const res = await callServer('hub_delete_api_profile', { api_profile_id: ap.id });
          if (res.state) state = res.state;
          renderAll();
          renderApiModal();
          showToast(T('api_deleted', { name: ap.name }), 'ok');
        } catch (e: any) {
          showToast(e.message || String(e), 'err');
        }
      };

      row.append(testBtn, editBtn, delBtn);
      if (apiBindTarget) {
        const useBtn = el('button', 'sm primary', T('btn_use_api'));
        useBtn.onclick = async () => {
          closeApiModal();
          await bindProviderAuth(apiBindTarget, 'api_profile', ap.id);
        };
        row.append(useBtn);
      }
      list.append(row);
      if (tState?.text) {
        list.append(el('div', `pool-test ${tState.ok === true ? 'ok' : tState.ok === false ? 'err' : ''}`, tState.text));
      }
    }
    secSaved.append(list);
    modal.append(secSaved);
  }

  // 2. Built-in Official & Mainstream Presets
  const secPresets = el('div');
  secPresets.append(
    el('div', 'section-title', apiForm.profile_id ? T('api_edit_title', { name: apiForm.name }) : T('api_choose_preset')),
  );
  const groups = new Map<string, ApiPreset[]>();
  for (const pr of state.api_presets) {
    const arr = groups.get(pr.group) || [];
    arr.push(pr);
    groups.set(pr.group, arr);
  }
  for (const [gName, items] of groups) {
    secPresets.append(el('div', 'preset-group-title', gName));
    const grid = el('div', 'preset-grid');
    for (const pr of items) {
      const chip = el('button', `preset-chip${apiForm.preset_id === pr.id && !apiForm.profile_id ? ' active' : ''}`, pr.name);
      chip.type = 'button';
      chip.onclick = () => {
        applyPresetToForm(pr);
        renderApiModal();
      };
      grid.append(chip);
    }
    secPresets.append(grid);
  }
  modal.append(secPresets);

  // 3. Form Fields
  const formWrap = el('div', 'auth-box');
  const formGrid = el('div', 'form-grid');

  const fName = el('div');
  fName.append(el('label', '', T('api_name')));
  const nameIn = el('input');
  nameIn.placeholder = T('api_name_ph');
  nameIn.value = apiForm.name;
  nameIn.oninput = () => (apiForm.name = nameIn.value);
  fName.append(nameIn);
  formGrid.append(fName);

  const fProto = el('div');
  fProto.append(el('label', '', T('api_proto')));
  const protoSel = el('select');
  for (const [v, k] of [
    ['openai', 'api_proto_openai'],
    ['anthropic', 'api_proto_anthropic'],
    ['dual', 'api_proto_dual'],
  ] as const) {
    const opt = el('option', '', T(k));
    opt.value = v;
    if (apiForm.protocol === v) opt.selected = true;
    protoSel.append(opt);
  }
  protoSel.onchange = () => { apiForm.protocol = protoSel.value as any; renderApiModal(); };
  fProto.append(protoSel);
  formGrid.append(fProto);

  if (apiForm.protocol === 'openai' || apiForm.protocol === 'dual') {
    const fUrl = el('div');
    fUrl.append(el('label', '', T('api_url_openai')));
    const urlIn = el('input');
    urlIn.placeholder = 'https://api.example.com/v1';
    urlIn.value = apiForm.base_url;
    urlIn.oninput = () => (apiForm.base_url = urlIn.value);
    fUrl.append(urlIn);
    formGrid.append(fUrl);
  }

  if (apiForm.protocol === 'anthropic' || apiForm.protocol === 'dual') {
    const fAnth = el('div');
    fAnth.append(el('label', '', T('api_url_anthropic')));
    const anthIn = el('input');
    anthIn.placeholder = 'https://api.anthropic.com';
    anthIn.value = apiForm.anthropic_base_url;
    anthIn.oninput = () => (apiForm.anthropic_base_url = anthIn.value);
    fAnth.append(anthIn);
    formGrid.append(fAnth);
  }

  const fKey = el('div');
  const activePreset = state.api_presets.find((x) => x.id === apiForm.preset_id);
  fKey.append(
    el(
      'label',
      '',
      apiForm.has_existing_key
        ? T('api_key_keep', { masked: apiForm.existing_key_masked })
        : T('api_key_label'),
    ),
  );
  const keyIn = el('input');
  keyIn.type = 'password';
  keyIn.placeholder = activePreset?.key_placeholder || 'sk-...';
  keyIn.value = apiForm.api_key;
  keyIn.oninput = () => (apiForm.api_key = keyIn.value);
  fKey.append(keyIn);
  formGrid.append(fKey);

  if (apiForm.protocol === 'openai' || apiForm.protocol === 'dual') {
    const fWire = el('div');
    fWire.append(el('label', '', T('api_wire_label')));
    const wireSel = el('select');
    for (const [v, k] of [
      ['responses', 'api_wire_responses'],
      ['chat', 'api_wire_chat'],
    ] as const) {
      const opt = el('option', '', T(k));
      opt.value = v;
      if (apiForm.wire_api === v) opt.selected = true;
      wireSel.append(opt);
    }
    wireSel.onchange = () => (apiForm.wire_api = wireSel.value as any);
    fWire.append(wireSel);
    formGrid.append(fWire);
  }

  formWrap.append(formGrid);

  const btnRow = el('div', 'row-inline');
  const saveBtn = el('button', 'primary sm', apiBindTarget ? T('btn_save_bind_api') : T('btn_save_api'));
  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const res = await callServer('hub_save_api_profile', {
        profile_id: apiForm.profile_id,
        name: apiForm.name.trim(),
        preset_id: apiForm.preset_id,
        protocol: apiForm.protocol,
        base_url: apiForm.base_url.trim(),
        anthropic_base_url: apiForm.anthropic_base_url.trim(),
        wire_api: apiForm.wire_api,
        api_key: apiForm.api_key.trim() || null,
        bind_to_provider: apiBindTarget,
      });
      if (res.state) state = res.state;
      apiForm.profile_id = '';
      apiForm.api_key = '';
      renderAll();
      if (apiBindTarget) {
        closeApiModal();
        showToast(res.probe?.message || T('api_saved_bound'), res.probe?.connected ? 'ok' : 'info');
      } else {
        renderApiModal();
        showToast(T('api_saved_ok'), 'ok');
      }
    } catch (e: any) {
      showToast(e.message || String(e), 'err');
    } finally {
      saveBtn.disabled = false;
    }
  };
  btnRow.append(saveBtn);

  if (apiForm.profile_id) {
    const newBtn = el('button', 'sm ghost', T('btn_cancel_edit'));
    newBtn.onclick = () => {
      if (state.api_presets.length) applyPresetToForm(state.api_presets[0]);
      renderApiModal();
    };
    btnRow.append(newBtn);
  }
  formWrap.append(btnRow);
  modal.append(formWrap);
}

// ===================== Custom Agent Modal =====================

let customModalOpen = false;
let customModalTab: 'terminal' | 'form' = 'terminal';
let customTermBinary = '';
let customShowAdvanced = false;
let customForm = {
  provider_id: '',
  name: '',
  vendor: 'Custom CLI',
  binary: '',
  args_template: '-p {prompt}',
  model_flag: '-m',
  write_args: '',
  output_format: 'auto' as 'auto' | 'stream_json' | 'plain',
  supports_write: true,
  supports_api_switch: true,
  api_protocol_required: 'any' as 'any' | 'openai' | 'anthropic' | 'none',
  login_command: '',
  install_command: '',
  docs_url: '',
  tagline: '',
  accent: '#38BDF8',
  default_models: '',
};

const CUSTOM_AGENT_TEMPLATES = [
  {
    key: 'tpl_pi',
    data: {
      name: 'Pi Coding Agent (Custom)',
      vendor: 'Pi',
      binary: 'pi',
      args_template: '--mode json {prompt}',
      model_flag: '--model',
      write_args: '',
      output_format: 'stream_json' as const,
      supports_write: true,
      supports_api_switch: true,
      api_protocol_required: 'any' as const,
      login_command: '',
      install_command: 'npm install -g @mariozechner/pi-coding-agent',
      docs_url: 'https://github.com/badlogic/pi-mono',
      tagline: 'Pi Coding Agent (pi --mode json)',
      accent: '#EC4899',
      default_models: 'claude-sonnet-4-5, gpt-5.4, deepseek-chat',
    },
  },
  {
    key: 'tpl_droid',
    data: {
      name: 'Factory Droid CLI',
      vendor: 'Factory',
      binary: 'droid',
      args_template: 'exec --output-format json {prompt}',
      model_flag: '-m',
      write_args: '--auto high',
      output_format: 'auto' as const,
      supports_write: true,
      supports_api_switch: false,
      api_protocol_required: 'none' as const,
      login_command: 'login',
      install_command: 'curl -fsSL https://app.factory.ai/cli | sh',
      docs_url: 'https://docs.factory.ai/',
      tagline: 'Factory Droid CLI non-interactive agent',
      accent: '#F59E0B',
      default_models: 'claude-sonnet-4-5, gpt-5.4',
    },
  },
  {
    key: 'tpl_generic_p',
    data: {
      name: '',
      vendor: 'Custom CLI',
      binary: '',
      args_template: '-p {prompt}',
      model_flag: '-m',
      write_args: '',
      output_format: 'auto' as const,
      supports_write: true,
      supports_api_switch: true,
      api_protocol_required: 'any' as const,
      login_command: '',
      install_command: '',
      docs_url: '',
      tagline: '',
      accent: '#38BDF8',
      default_models: '',
    },
  },
  {
    key: 'tpl_generic_pos',
    data: {
      name: '',
      vendor: 'Custom CLI',
      binary: '',
      args_template: 'run {prompt}',
      model_flag: '--model',
      write_args: '',
      output_format: 'plain' as const,
      supports_write: true,
      supports_api_switch: true,
      api_protocol_required: 'any' as const,
      login_command: '',
      install_command: '',
      docs_url: '',
      tagline: '',
      accent: '#22D3EE',
      default_models: '',
    },
  },
];

function openCustomAgentModal(existing?: ProviderCard) {
  customModalOpen = true;
  customModalTab = existing?.is_custom ? 'form' : 'terminal';
  customTermBinary = '';
  customShowAdvanced = Boolean(existing?.is_custom);
  if (existing?.is_custom && existing.custom_spec) {
    const s = existing.custom_spec;
    customForm = {
      provider_id: existing.id,
      name: s.name || existing.name,
      vendor: s.vendor || 'Custom CLI',
      binary: s.binary || '',
      args_template: s.args_template || '-p {prompt}',
      model_flag: s.model_flag ?? '-m',
      write_args: s.write_args || '',
      output_format: s.output_format || 'auto',
      supports_write: s.supports_write !== false,
      supports_api_switch: s.supports_api_switch !== false,
      api_protocol_required: s.api_protocol_required || 'any',
      login_command: s.login_command || '',
      install_command: s.install_command || '',
      docs_url: s.docs_url || '',
      tagline: s.tagline || '',
      accent: s.accent || '#38BDF8',
      default_models: (s.default_models || []).join(', '),
    };
  } else {
    customForm = {
      provider_id: '',
      name: '',
      vendor: 'Custom CLI',
      binary: '',
      args_template: '-p {prompt}',
      model_flag: '-m',
      write_args: '',
      output_format: 'auto',
      supports_write: true,
      supports_api_switch: true,
      api_protocol_required: 'any',
      login_command: '',
      install_command: '',
      docs_url: '',
      tagline: '',
      accent: '#38BDF8',
      default_models: '',
    };
  }
  renderCustomAgentModal();
}

function closeCustomAgentModal() {
  customModalOpen = false;
  $('custom-agent-backdrop').className = 'modal-backdrop';
}

function renderCustomAgentModal() {
  const backdrop = $('custom-agent-backdrop');
  if (!customModalOpen) {
    backdrop.className = 'modal-backdrop';
    return;
  }
  backdrop.className = 'modal-backdrop open';
  const modal = $('custom-agent-modal');
  modal.replaceChildren();

  const head = el('div', 'modal-head');
  head.append(el('h2', '', customForm.provider_id ? T('custom_modal_edit', { name: customForm.name }) : T('custom_modal_add')));
  const closeBtn = el('button', 'ghost sm', T('btn_close'));
  closeBtn.onclick = closeCustomAgentModal;
  head.append(closeBtn);
  modal.append(head);

  if (!customForm.provider_id) {
    const modeRow = el('div', 'row-inline');
    const seg = el('div', 'seg');
    for (const [tabId, k] of [['terminal', 'custom_tab_term'], ['form', 'custom_tab_form']] as const) {
      const b = el('button', customModalTab === tabId ? 'active' : '', T(k));
      b.type = 'button';
      b.onclick = () => { customModalTab = tabId; renderCustomAgentModal(); };
      seg.append(b);
    }
    modeRow.append(seg);
    modal.append(modeRow);
  }

  if (!customForm.provider_id && customModalTab === 'terminal') {
    const cliBin = state.terminal_add_bin || '~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add';
    const buildCmd = () => {
      const b = customTermBinary.trim();
      return b ? `${cliBin} "${b.replace(/"/g, '\\"')}"` : `${cliBin} ""`;
    };

    const ibox = el('div', 'install-box');
    ibox.append(el('div', 'section-title', T('term_add_title')));

    const stepsBar = el('div', 'steps-bar');
    for (const [n, k] of [['①', 'term_step1'], ['②', 'term_step2'], ['③', 'term_step3']] as const) {
      const chip = el('span', 'step-chip');
      chip.append(el('b', '', n), document.createTextNode(T(k)));
      stepsBar.append(chip);
    }
    ibox.append(stepsBar, el('div', 'install-desc', T('term_add_desc')));

    const inWrap = el('div');
    inWrap.append(el('label', '', T('term_input_label')));
    const binIn = el('input');
    binIn.placeholder = T('term_input_ph');
    binIn.value = customTermBinary;
    inWrap.append(binIn);
    ibox.append(inWrap);

    ibox.append(el('label', '', T('term_add_blank_label')));
    const bar = el('div', 'cmd-bar');
    const codeEl = el('code', 'cmd-code', buildCmd());
    binIn.oninput = () => {
      customTermBinary = binIn.value;
      codeEl.textContent = buildCmd();
    };
    const copyBtn = el('button', 'sm primary', T('btn_copy_cmd'));
    copyBtn.type = 'button';
    copyBtn.onclick = async () => {
      const ok = await copyTextToClipboard(buildCmd());
      if (ok) {
        copyBtn.textContent = T('btn_copied_cmd');
        showToast(T('btn_copied_cmd'), 'ok');
        setTimeout(() => { copyBtn.textContent = T('btn_copy_cmd'); }, 2400);
      }
    };
    bar.append(codeEl, copyBtn);
    ibox.append(bar);

    const wizRow = el('div', 'cmd-alt');
    wizRow.append(el('span', '', T('term_wizard_label')), el('code', '', cliBin));
    const wizBtn = el('button', 'sm ghost', T('term_btn_copy_wizard'));
    wizBtn.type = 'button';
    wizBtn.onclick = async () => {
      if (await copyTextToClipboard(cliBin)) {
        wizBtn.textContent = '✓';
        showToast(T('btn_copied_cmd'), 'ok');
        setTimeout(() => { wizBtn.textContent = T('term_btn_copy_wizard'); }, 2000);
      }
    };
    wizRow.append(wizBtn);
    ibox.append(wizRow);

    const exBox = el('div', 'auth-box');
    exBox.append(el('label', '', T('term_add_examples_label')));
    const examples: Array<[string, string]> = [
      [T('term_add_ex1'), `${cliBin} "pi"`],
      [T('term_add_ex2'), `${cliBin} "my-agent" --name "My Agent" --args "--mode json {prompt}"`],
      [T('term_add_ex3'), `${cliBin} --list`],
    ];
    for (const [descTxt, cmdTxt] of examples) {
      const row = el('div', 'cmd-alt');
      row.append(el('span', '', descTxt + ':'), el('code', '', cmdTxt));
      const cp = el('button', 'sm ghost', T('btn_copy_alt'));
      cp.type = 'button';
      cp.onclick = async () => {
        if (await copyTextToClipboard(cmdTxt)) {
          cp.textContent = '✓';
          setTimeout(() => { cp.textContent = T('btn_copy_alt'); }, 1800);
        }
      };
      row.append(cp);
      exBox.append(row);
    }

    const actRow = el('div', 'row-inline');
    const refreshBtn = el('button', 'sm primary', T('btn_term_refreshed'));
    refreshBtn.onclick = async () => {
      refreshBtn.disabled = true;
      try {
        const data = (await callServer('hub_get_state')) as HubState;
        if (Array.isArray(data.providers)) {
          const prevIds = new Set(state.providers.map((x) => x.id));
          state = data;
          const added = state.providers.find((x) => !prevIds.has(x.id));
          if (added) selectedProviderId = added.id;
          closeCustomAgentModal();
          renderAll();
          showToast(T('term_refreshed_ok'), 'ok');
        }
      } catch (e: any) {
        showToast(e.message || String(e), 'err');
      } finally {
        refreshBtn.disabled = false;
      }
    };
    actRow.append(refreshBtn);
    modal.append(ibox, exBox, actRow);
    return;
  }

  if (!customForm.provider_id) {
    const tplSec = el('div');
    tplSec.append(el('div', 'preset-group-title', T('custom_templates')));
    const grid = el('div', 'preset-grid');
    for (const tpl of CUSTOM_AGENT_TEMPLATES) {
      const chip = el('button', 'preset-chip', T(tpl.key));
      chip.type = 'button';
      chip.onclick = () => {
        customForm = { ...customForm, ...tpl.data, provider_id: '' };
        renderCustomAgentModal();
      };
      grid.append(chip);
    }
    tplSec.append(grid);
    modal.append(tplSec);
  }

  const formWrap = el('div', 'auth-box');
  const fgBasic = el('div', 'form-grid');

  const addTextTo = (parent: HTMLElement, labelKey: string, phKey: string, val: string, onChange: (v: string) => void) => {
    const d = el('div');
    d.append(el('label', '', T(labelKey)));
    const inp = el('input');
    inp.placeholder = T(phKey);
    inp.value = val;
    inp.oninput = () => onChange(inp.value);
    d.append(inp);
    parent.append(d);
  };

  addTextTo(fgBasic, 'cf_name', 'cf_name_ph', customForm.name, (v) => (customForm.name = v));
  addTextTo(fgBasic, 'cf_binary', 'cf_binary_ph', customForm.binary, (v) => (customForm.binary = v));
  formWrap.append(fgBasic);

  const advToggle = el('button', 'ghost sm', customShowAdvanced ? T('cf_advanced_hide') : T('cf_advanced_show'));
  advToggle.type = 'button';
  advToggle.style.alignSelf = 'flex-start';
  advToggle.onclick = () => { customShowAdvanced = !customShowAdvanced; renderCustomAgentModal(); };
  formWrap.append(advToggle);

  if (customShowAdvanced) {
    const fg = el('div', 'form-grid');
    addTextTo(fg, 'cf_args', 'cf_args_ph', customForm.args_template, (v) => (customForm.args_template = v));
    addTextTo(fg, 'cf_model_flag', 'cf_model_flag_ph', customForm.model_flag, (v) => (customForm.model_flag = v));
    addTextTo(fg, 'cf_write_args', 'cf_write_args_ph', customForm.write_args, (v) => (customForm.write_args = v));

    const fOut = el('div');
    fOut.append(el('label', '', T('cf_output')));
    const outSel = el('select');
    for (const [v, k] of [['auto', 'cf_out_auto'], ['stream_json', 'cf_out_json'], ['plain', 'cf_out_plain']] as const) {
      const o = el('option', '', T(k));
      o.value = v;
      if (customForm.output_format === v) o.selected = true;
      outSel.append(o);
    }
    outSel.onchange = () => (customForm.output_format = outSel.value as any);
    fOut.append(outSel);
    fg.append(fOut);

    const fProto = el('div');
    fProto.append(el('label', '', T('cf_proto')));
    const protoSel = el('select');
    for (const [v, k] of [['any', 'cf_proto_any'], ['openai', 'cf_proto_openai'], ['anthropic', 'cf_proto_anthropic'], ['none', 'cf_proto_none']] as const) {
      const o = el('option', '', T(k));
      o.value = v;
      if (customForm.api_protocol_required === v) o.selected = true;
      protoSel.append(o);
    }
    protoSel.onchange = () => {
      customForm.api_protocol_required = protoSel.value as any;
      customForm.supports_api_switch = protoSel.value !== 'none';
    };
    fProto.append(protoSel);
    fg.append(fProto);

    addTextTo(fg, 'cf_login', 'cf_login_ph', customForm.login_command, (v) => (customForm.login_command = v));
    addTextTo(fg, 'cf_install', 'cf_install_ph', customForm.install_command, (v) => (customForm.install_command = v));
    addTextTo(fg, 'cf_models', 'cf_models_ph', customForm.default_models, (v) => (customForm.default_models = v));
    addTextTo(fg, 'cf_tagline', 'cf_tagline_ph', customForm.tagline, (v) => (customForm.tagline = v));

    const fColor = el('div');
    fColor.append(el('label', '', T('cf_accent')));
    const cRow = el('div', 'color-input-row');
    const cPick = el('input');
    cPick.type = 'color';
    cPick.value = /^#[0-9a-fA-F]{6}$/.test(customForm.accent) ? customForm.accent : '#38bdf8';
    const cText = el('input');
    cText.value = customForm.accent;
    cPick.oninput = () => { customForm.accent = cPick.value; cText.value = cPick.value; };
    cText.oninput = () => { customForm.accent = cText.value; if (/^#[0-9a-fA-F]{6}$/.test(cText.value)) cPick.value = cText.value; };
    cRow.append(cPick, cText);
    fColor.append(cRow);
    fg.append(fColor);

    formWrap.append(fg);
  }

  const wLabel = el('label', 'check-label');
  const wChk = el('input');
  wChk.type = 'checkbox';
  wChk.checked = customForm.supports_write;
  wChk.onchange = () => (customForm.supports_write = wChk.checked);
  wLabel.append(wChk, document.createTextNode(T('cf_supports_write')));
  formWrap.append(wLabel);

  const btnRow = el('div', 'row-inline');
  const saveBtn = el('button', 'primary sm', T('btn_save_custom_agent'));
  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const res = await callServer('hub_save_custom_provider', {
        provider_id: customForm.provider_id,
        name: customForm.name.trim(),
        vendor: customForm.vendor.trim() || 'Custom CLI',
        binary: customForm.binary.trim(),
        args_template: customForm.args_template.trim() || '-p {prompt}',
        model_flag: customForm.model_flag.trim(),
        write_args: customForm.write_args.trim(),
        output_format: customForm.output_format,
        supports_write: customForm.supports_write,
        supports_api_switch: customForm.api_protocol_required !== 'none',
        api_protocol_required: customForm.api_protocol_required,
        login_command: customForm.login_command.trim(),
        install_command: customForm.install_command.trim(),
        docs_url: customForm.docs_url.trim(),
        tagline: customForm.tagline.trim(),
        accent: customForm.accent.trim() || '#38BDF8',
        default_models: customForm.default_models,
      });
      if (res.state) state = res.state;
      if (res.provider_id) selectedProviderId = res.provider_id;
      closeCustomAgentModal();
      renderAll();
      showToast(res.probe?.message || customForm.name, res.probe?.connected ? 'ok' : 'info');
    } catch (e: any) {
      showToast(e.message || String(e), 'err');
    } finally {
      saveBtn.disabled = false;
    }
  };
  btnRow.append(saveBtn);
  formWrap.append(btnRow);
  modal.append(formWrap);
}

// ===================== Capsule Appearance Settings Modal =====================

let capsuleModalOpen = false;
const CAPSULE_COLOR_PRESETS = [
  { name: 'Emerald', accent: '#10b981', running: '#38bdf8', error: '#f97316' },
  { name: 'Sky', accent: '#0ea5e9', running: '#6366f1', error: '#f43f5e' },
  { name: 'Violet', accent: '#a855f7', running: '#38bdf8', error: '#fb7185' },
  { name: 'Amber', accent: '#f59e0b', running: '#22d3ee', error: '#ef4444' },
  { name: 'Rose', accent: '#f43f5e', running: '#a78bfa', error: '#fb923c' },
  { name: 'Slate', accent: '#94a3b8', running: '#60a5fa', error: '#f87171' },
];

function curCapsule(): CapsuleSettings {
  return { ...DEFAULT_CAPSULE, ...(state.capsule || {}) };
}

async function saveCapsulePatch(patch: Partial<CapsuleSettings> & { reset?: boolean }, toast = false) {
  try {
    const res = await callServer('hub_update_capsule_settings', patch);
    if (res.state) state = res.state;
    if (capsuleModalOpen) renderCapsuleModal();
    if (toast) showToast(T('cap_saved'), 'ok');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  }
}

function openCapsuleModal() {
  capsuleModalOpen = true;
  renderCapsuleModal();
}

function closeCapsuleModal() {
  capsuleModalOpen = false;
  $('capsule-modal-backdrop').className = 'modal-backdrop';
}

function buildDemoPill(cap: CapsuleSettings, isRunning: boolean): HTMLElement {
  const color = isRunning ? cap.running_color : cap.accent_color;
  const h = cap.scale === 'sm' ? '23px' : cap.scale === 'lg' ? '31px' : '27px';
  const fs = cap.scale === 'sm' ? '10.5px' : cap.scale === 'lg' ? '12.5px' : '11.5px';
  const px = cap.scale === 'sm' ? '9px' : cap.scale === 'lg' ? '13px' : '11px';

  const pill = el('div', 'cap-demo-pill');
  pill.style.height = h;
  pill.style.fontSize = fs;
  pill.style.padding = `0 ${px}`;
  pill.style.borderRadius = `${cap.border_radius}px`;
  pill.style.border = `1px solid color-mix(in srgb, ${color} 40%, var(--line-strong))`;
  pill.style.background = `color-mix(in srgb, ${color} ${cap.bg_tint}%, var(--bg-elev))`;
  pill.style.opacity = cap.enabled ? '1' : '0.4';

  const dot = el('span', 'cap-demo-dot');
  dot.style.background = color;
  dot.style.boxShadow = `0 0 0 3px color-mix(in srgb, ${color} 18%, transparent)`;
  pill.append(dot, el('span', '', T('cap_demo_caption')));
  if (isRunning) pill.append(el('span', '', T('cap_preview_run')));
  if (cap.show_progress) {
    const trk = el('span', 'cap-demo-track');
    const fl = el('i', 'cap-demo-fill');
    fl.style.width = isRunning ? '50%' : '100%';
    fl.style.background = color;
    trk.append(fl);
    pill.append(trk);
  }
  pill.append(el('span', 'hint-text', isRunning ? '1/2' : T('cap_preview_done')));
  if (cap.show_tokens) {
    const tok = el('span', 'cap-demo-tok', isRunning ? '6.2k tok' : '14.8k tok');
    tok.style.background = `color-mix(in srgb, ${color} 14%, transparent)`;
    tok.style.border = `1px solid color-mix(in srgb, ${color} 28%, transparent)`;
    pill.append(tok);
  }
  return pill;
}

function renderCapsuleModal() {
  const backdrop = $('capsule-modal-backdrop');
  if (!capsuleModalOpen) {
    backdrop.className = 'modal-backdrop';
    return;
  }
  backdrop.className = 'modal-backdrop open';
  const modal = $('capsule-modal');
  modal.replaceChildren();
  const cap = curCapsule();

  const head = el('div', 'modal-head');
  head.append(el('h2', '', T('cap_modal_title')));
  const closeBtn = el('button', 'ghost sm', T('btn_close'));
  closeBtn.onclick = closeCapsuleModal;
  head.append(closeBtn);
  modal.append(head);

  // Live preview stage
  const prevWrap = el('div');
  prevWrap.append(el('label', '', T('cap_preview_label')));
  const stage = el('div', 'cap-preview-stage');
  stage.append(buildDemoPill(cap, true), buildDemoPill(cap, false));
  prevWrap.append(stage);
  modal.append(prevWrap);

  const box = el('div', 'auth-box');

  // Enable toggle
  const enLbl = el('label', 'check-label');
  const enChk = el('input');
  enChk.type = 'checkbox';
  enChk.checked = cap.enabled;
  enChk.onchange = () => void saveCapsulePatch({ enabled: enChk.checked }, true);
  enLbl.append(enChk, document.createTextNode(T('cap_enabled')));
  box.append(enLbl);

  // Preset swatches
  const swWrap = el('div');
  swWrap.append(el('label', '', T('cap_presets')));
  const swRow = el('div', 'swatch-row');
  for (const pr of CAPSULE_COLOR_PRESETS) {
    const b = el('button', 'swatch-btn');
    b.type = 'button';
    const d = el('span', 'swatch-dot');
    d.style.background = pr.accent;
    b.append(d, document.createTextNode(pr.name));
    b.onclick = () => void saveCapsulePatch({ accent_color: pr.accent, running_color: pr.running, error_color: pr.error }, true);
    swRow.append(b);
  }
  swWrap.append(swRow);
  box.append(swWrap);

  // Color pickers
  const fg = el('div', 'form-grid');
  const addColor = (labelKey: string, val: string, field: 'accent_color' | 'running_color' | 'error_color') => {
    const d = el('div');
    d.append(el('label', '', T(labelKey)));
    const r = el('div', 'color-input-row');
    const pk = el('input');
    pk.type = 'color';
    pk.value = val;
    const tx = el('input');
    tx.value = val;
    pk.onchange = () => void saveCapsulePatch({ [field]: pk.value }, true);
    tx.onchange = () => { if (/^#[0-9a-fA-F]{6}$/.test(tx.value.trim())) void saveCapsulePatch({ [field]: tx.value.trim() }, true); };
    r.append(pk, tx);
    d.append(r);
    fg.append(d);
  };
  addColor('cap_accent', cap.accent_color, 'accent_color');
  addColor('cap_running', cap.running_color, 'running_color');
  addColor('cap_error', cap.error_color, 'error_color');

  // Tint slider
  const fTint = el('div');
  fTint.append(el('label', '', `${T('cap_tint')}: ${cap.bg_tint}%`));
  const rRow = el('div', 'range-row');
  const rng = el('input');
  rng.type = 'range';
  rng.min = '0';
  rng.max = '35';
  rng.value = String(cap.bg_tint);
  rng.onchange = () => void saveCapsulePatch({ bg_tint: Number(rng.value) }, true);
  rRow.append(rng);
  fTint.append(rRow);
  fg.append(fTint);

  // Border radius
  const fRad = el('div');
  fRad.append(el('label', '', T('cap_radius')));
  const segRad = el('div', 'seg');
  for (const [v, k] of [[20, 'cap_r_pill'], [10, 'cap_r_soft'], [6, 'cap_r_sharp']] as const) {
    const b = el('button', cap.border_radius === v ? 'active' : '', T(k));
    b.type = 'button';
    b.onclick = () => void saveCapsulePatch({ border_radius: v }, true);
    segRad.append(b);
  }
  fRad.append(segRad);
  fg.append(fRad);

  // Scale
  const fScale = el('div');
  fScale.append(el('label', '', T('cap_scale')));
  const segSc = el('div', 'seg');
  for (const [v, k] of [['sm', 'cap_s_sm'], ['md', 'cap_s_md'], ['lg', 'cap_s_lg']] as const) {
    const b = el('button', cap.scale === v ? 'active' : '', T(k));
    b.type = 'button';
    b.onclick = () => void saveCapsulePatch({ scale: v }, true);
    segSc.append(b);
  }
  fScale.append(segSc);
  fg.append(fScale);

  // Linger duration
  const fLing = el('div');
  fLing.append(el('label', '', T('cap_linger')));
  const lingSel = el('select');
  for (const [v, k] of [[30, 'cap_linger_30'], [60, 'cap_linger_60'], [300, 'cap_linger_300'], [0, 'cap_linger_0']] as const) {
    const o = el('option', '', T(k));
    o.value = String(v);
    if (cap.linger_sec === v) o.selected = true;
    lingSel.append(o);
  }
  lingSel.onchange = () => void saveCapsulePatch({ linger_sec: Number(lingSel.value) }, true);
  fLing.append(lingSel);
  fg.append(fLing);

  box.append(fg);

  const chkRow = el('div', 'row-inline');
  const tokLbl = el('label', 'check-label');
  const tokChk = el('input');
  tokChk.type = 'checkbox';
  tokChk.checked = cap.show_tokens;
  tokChk.onchange = () => void saveCapsulePatch({ show_tokens: tokChk.checked }, true);
  tokLbl.append(tokChk, document.createTextNode(T('cap_show_tokens')));

  const progLbl = el('label', 'check-label');
  const progChk = el('input');
  progChk.type = 'checkbox';
  progChk.checked = cap.show_progress;
  progChk.onchange = () => void saveCapsulePatch({ show_progress: progChk.checked }, true);
  progLbl.append(progChk, document.createTextNode(T('cap_show_progress')));

  chkRow.append(tokLbl, progLbl);
  box.append(chkRow);

  box.append(el('div', 'hint-text', T('cap_follow_tip')));

  const foot = el('div', 'row-inline');
  const resetBtn = el('button', 'sm ghost', T('btn_reset_capsule'));
  resetBtn.onclick = () => void saveCapsulePatch({ reset: true }, true);
  foot.append(resetBtn);
  box.append(foot);

  modal.append(box);
}

// ===================== Doctor & Config Export/Import Modal =====================

let toolsModalOpen = false;
let toolsTab: 'doctor' | 'port' = 'doctor';
let doctorLoading = false;
let doctorChecks: Array<{ name: string; status: string; detail: string }> = [];
let doctorMarkdown = '';
let importJsonText = '';
let importMerge = true;

async function runDoctorCheck() {
  doctorLoading = true;
  renderToolsModal();
  try {
    const res = await callServer('hub_run_doctor');
    doctorChecks = res.checks || [];
    doctorMarkdown = res.markdown || '';
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  } finally {
    doctorLoading = false;
    renderToolsModal();
  }
}

function openToolsModal(tab: 'doctor' | 'port' = 'doctor') {
  toolsTab = tab;
  toolsModalOpen = true;
  renderToolsModal();
  if (tab === 'doctor' && !doctorChecks.length) void runDoctorCheck();
}

function closeToolsModal() {
  toolsModalOpen = false;
  $('tools-modal-backdrop').className = 'modal-backdrop';
}

function renderToolsModal() {
  const backdrop = $('tools-modal-backdrop');
  if (!toolsModalOpen) {
    backdrop.className = 'modal-backdrop';
    return;
  }
  backdrop.className = 'modal-backdrop open';
  const modal = $('tools-modal');
  modal.replaceChildren();

  const head = el('div', 'modal-head');
  head.append(el('h2', '', T('tools_modal_title')));
  const closeBtn = el('button', 'ghost sm', T('btn_close'));
  closeBtn.onclick = closeToolsModal;
  head.append(closeBtn);
  modal.append(head);

  const tabRow = el('div', 'row-inline');
  const seg = el('div', 'seg');
  for (const [id, k] of [['doctor', 'tools_tab_doctor'], ['port', 'tools_tab_port']] as const) {
    const b = el('button', toolsTab === id ? 'active' : '', T(k));
    b.type = 'button';
    b.onclick = () => {
      toolsTab = id;
      renderToolsModal();
      if (id === 'doctor' && !doctorChecks.length) void runDoctorCheck();
    };
    seg.append(b);
  }
  tabRow.append(seg);
  modal.append(tabRow);

  if (toolsTab === 'doctor') {
    const box = el('div', 'auth-box');
    if (doctorLoading) {
      box.append(el('div', 'hint-text', T('doc_running')));
    } else {
      const list = el('div', 'doc-list');
      for (const c of doctorChecks) {
        const row = el('div', 'doc-row');
        const cls = c.status === 'ok' ? 'ok' : c.status === 'warn' ? 'warn' : 'err';
        const lbl = c.status === 'ok' ? 'OK' : c.status === 'warn' ? 'WARN' : 'FAIL';
        row.append(
          el('span', `badge ${cls}`, lbl),
          el('span', 'doc-name', c.name),
          el('span', 'doc-detail mono', c.detail),
        );
        list.append(row);
      }
      box.append(list);
    }
    const bar = el('div', 'row-inline');
    const rerunBtn = el('button', 'sm', T('doc_rerun'));
    rerunBtn.disabled = doctorLoading;
    rerunBtn.onclick = () => void runDoctorCheck();
    const copyMdBtn = el('button', 'sm primary', T('doc_copy_md'));
    copyMdBtn.disabled = !doctorMarkdown;
    copyMdBtn.onclick = async () => {
      if (await copyTextToClipboard(doctorMarkdown)) {
        showToast(T('doc_copied_md'), 'ok');
      }
    };
    bar.append(rerunBtn, copyMdBtn);
    box.append(bar);
    modal.append(box);
    return;
  }

  // Export / Import tab
  const expBox = el('div', 'auth-box');
  expBox.append(el('div', 'section-title', T('port_export_title')), el('div', 'hint-text', T('port_export_desc')));
  const expBar = el('div', 'row-inline');
  const copyExpBtn = el('button', 'sm primary', T('port_btn_copy'));
  copyExpBtn.onclick = async () => {
    try {
      const res = await callServer('hub_export_config');
      if (res.config_json && (await copyTextToClipboard(res.config_json))) {
        showToast(T('port_exported'), 'ok');
      }
    } catch (e: any) {
      showToast(e.message || String(e), 'err');
    }
  };
  const dlBtn = el('button', 'sm', T('port_btn_download'));
  dlBtn.onclick = async () => {
    try {
      const res = await callServer('hub_export_config');
      const blob = new Blob([res.config_json || '{}'], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `subagent-hub-config-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showToast(T('port_exported'), 'ok');
    } catch (e: any) {
      showToast(e.message || String(e), 'err');
    }
  };
  expBar.append(copyExpBtn, dlBtn);
  expBox.append(expBar);

  const impBox = el('div', 'auth-box');
  impBox.append(el('div', 'section-title', T('port_import_title')));
  const ta = el('textarea');
  ta.rows = 6;
  ta.placeholder = T('port_import_ph');
  ta.value = importJsonText;
  ta.oninput = () => (importJsonText = ta.value);
  impBox.append(ta);

  const mLbl = el('label', 'check-label');
  const mChk = el('input');
  mChk.type = 'checkbox';
  mChk.checked = importMerge;
  mChk.onchange = () => (importMerge = mChk.checked);
  mLbl.append(mChk, document.createTextNode(T('port_merge_lbl')));
  impBox.append(mLbl);

  const impBar = el('div', 'row-inline');
  const fileIn = el('input');
  fileIn.type = 'file';
  fileIn.accept = '.json,application/json';
  fileIn.style.display = 'none';
  fileIn.onchange = async () => {
    const f = fileIn.files?.[0];
    if (!f) return;
    importJsonText = await f.text();
    ta.value = importJsonText;
  };
  const fileBtn = el('button', 'sm', T('port_btn_file'));
  fileBtn.type = 'button';
  fileBtn.onclick = () => fileIn.click();

  const impBtn = el('button', 'sm primary', T('port_btn_import'));
  impBtn.onclick = async () => {
    if (!importJsonText.trim()) return;
    impBtn.disabled = true;
    try {
      const res = await callServer('hub_import_config', { config_json: importJsonText, merge: importMerge });
      if (res.state) state = res.state;
      importJsonText = '';
      closeToolsModal();
      renderAll();
      const c = res.imported || {};
      showToast(T('port_imported', { cp: c.custom_providers || 0, ap: c.api_profiles || 0, pr: c.profiles || 0 }), 'ok');
    } catch (e: any) {
      showToast(e.message || String(e), 'err');
    } finally {
      impBtn.disabled = false;
    }
  };
  impBar.append(fileIn, fileBtn, impBtn);
  impBox.append(impBar);
  modal.append(expBox, impBox);
}

$('api-modal-backdrop').onclick = (e) => {
  if (e.target === $('api-modal-backdrop')) closeApiModal();
};
$('custom-agent-backdrop').onclick = (e) => {
  if (e.target === $('custom-agent-backdrop')) closeCustomAgentModal();
};
$('capsule-modal-backdrop').onclick = (e) => {
  if (e.target === $('capsule-modal-backdrop')) closeCapsuleModal();
};
$('tools-modal-backdrop').onclick = (e) => {
  if (e.target === $('tools-modal-backdrop')) closeToolsModal();
};
$('btn-api-mgr').onclick = () => openApiModal('');
$('btn-add-custom-agent').onclick = () => openCustomAgentModal();
$('btn-capsule-cfg').onclick = () => openCapsuleModal();
$('btn-tools-mgr').onclick = () => openToolsModal('doctor');
($('lang-select') as HTMLSelectElement).onchange = async () => {
  const lang = ($('lang-select') as HTMLSelectElement).value as UiLangPref;
  try {
    const res = await callServer('hub_update_ui_settings', { language: lang });
    if (res.state) state = res.state;
    renderAll();
    showToast(T('lang_saved'), 'ok');
  } catch (e: any) {
    showToast(e.message || String(e), 'err');
  }
};

function renderAll() {
  applyStaticI18n();
  updateStats();
  renderPolicySection();
  renderProfiles();
  renderProviderList();
  renderInspector();
  if (apiModalOpen) renderApiModal();
  if (customModalOpen) renderCustomAgentModal();
  if (capsuleModalOpen) renderCapsuleModal();
  if (toolsModalOpen) renderToolsModal();
}

$('btn-scan-all').onclick = async () => {
  const btn = $('btn-scan-all') as HTMLButtonElement;
  btn.disabled = true;
  btn.textContent = T('btn_scanning');
  try {
    for (const p of state.providers) busyProviders.add(p.id);
    renderProviderList();
    for (const p of state.providers) {
      try {
        const res = await callServer('hub_probe_provider', { provider_id: p.id, run_live_ping: false });
        if (res.state) state = res.state;
      } catch {
        // continue
      } finally {
        busyProviders.delete(p.id);
        renderAll();
      }
    }
    showToast(T('scan_done'), 'ok');
  } finally {
    btn.disabled = false;
    btn.textContent = T('btn_scan_all');
  }
};

function applyTheme(ctx: any) {
  if (ctx?.locale) hostLocale = String(ctx.locale);
  if (ctx?.theme) {
    applyDocumentTheme(ctx.theme);
    document.documentElement.dataset.theme = ctx.theme;
  }
  if (ctx?.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
  if (state.providers.length) applyStaticI18n();
}

app.ontoolresult = (result) => {
  const sc = result.structuredContent as HubState | undefined;
  if (sc && Array.isArray(sc.providers)) {
    state = sc;
    renderAll();
  }
};

app.onhostcontextchanged = applyTheme;

async function boot() {
  await app.connect();
  applyTheme(app.getHostContext());
  try {
    const data = (await callServer('hub_get_state')) as HubState;
    if (Array.isArray(data.providers)) {
      state = data;
      renderAll();
    }
  } catch (e: any) {
    showToast(`${T('err_init_failed')}: ${e.message || String(e)}`, 'err');
  }
}

boot().catch((e) => showToast(`${T('err_host_failed')}: ${e?.message || String(e)}`, 'err'));
