#!/usr/bin/env python3
"""SubAgent Hub MCP Server & MCP App host for Antigravity."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from mcp import types
from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from api_presets import API_PRESETS, API_PRESETS_BY_ID  # noqa: E402
from config_store import (  # noqa: E402
    CONFIG_PATH,
    PLUGIN_ROOT,
    PROFILE_ID_RE,
    PROVIDER_FACTS,
    SECRETS_PATH,
    _normalize_policy,
    _normalize_profile,
    default_capsule_settings,
    get_api_profile_secret,
    get_provider_facts,
    make_api_profile_id,
    make_custom_provider_id,
    make_worker_id,
    mutate_config,
    normalize_api_profile,
    normalize_capsule_settings,
    normalize_custom_provider,
    normalize_ui_settings,
    read_config,
    render_plugin_rules,
    set_api_profile_secret,
    set_provider_secret,
    sync_plugin_rules,
)
from manager import HubManager  # noqa: E402
from oauth_launcher import start_browser_login  # noqa: E402
from platform_utils import (  # noqa: E402
    IS_WINDOWS,
    prepare_exec_command,
    resolve_antigravity_port_file,
    split_cli_args,
    subprocess_no_window_kwargs,
)
from providers import (  # noqa: E402
    PROVIDERS,
    get_provider_meta,
    get_provider_order,
    probe_api_profile,
    probe_provider,
    resolve_binary,
    run_quick_ping,
    serialize_api_profiles,
    serialize_provider_card,
)
from state_store import (  # noqa: E402
    CIRCUIT_BREAKER_COOLDOWN_SEC,
    DEFAULT_WAIT_SEC,
    MAX_WAIT_SEC,
    mutate_state,
    read_state,
)

logging.basicConfig(
    level=logging.WARNING,
    stream=sys.stderr,
    format="%(asctime)s [subagent-hub] %(levelname)s %(message)s",
)

HUB_URI = "ui://subagent-hub/hub.html"
HUB_HTML_PATH = Path(os.environ.get("SUBAGENT_HUB_HTML") or (SCRIPT_DIR / "hub.html"))

GLOBAL_HUB_META: dict[str, Any] = {
    "ui": {
        "resourceUri": HUB_URI,
        "visibility": ["model", "app"],
    },
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "global", "title": "SubAgent Hub"},
        ]
    },
}

APP_ONLY_META: dict[str, Any] = {
    "ui": {"visibility": ["app"]},
}

manager = HubManager()
mcp = _MCPServer(
    name="subagent_hub",
    instructions=(
        "多厂商外部子代理中心（SubAgent Hub）。"
        "按全局规则中已启用的模型池（结合模型特长、所属 Agent 的客观工具能力与用户自定义规则）分配任务："
        "并行只读用 subagent_batch_read，单项用 subagent_run，后台用 subagent_wait 回收；"
        "Git Worktree 隔离写入完成后用 subagent_apply_patch 合入或 subagent_discard_patch 丢弃。"
    ),
)


def _dump(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _brief_result(value: Any) -> Any:
    if isinstance(value, list):
        return [_brief_result(item) for item in value]
    if not isinstance(value, dict):
        return value
    omit = {"pid", "pgid", "started_at", "ended_at", "wave", "elapsed_sec", "timeout_sec"}
    if value.get("result"):
        omit.update({"last_line", "task_summary"})
    if value.get("status") == "done" and "已截断" not in str(value.get("result", "")):
        omit.add("log_path")
    return {
        k: _brief_result(v)
        for k, v in value.items()
        if k not in omit
        and v is not None
        and v != ""
        and (v != [] or k in {"job_ids", "jobs", "results", "still_running", "missing", "errors", "scope_violations", "changed_files", "pending_patches"})
    }


def _compute_cb_view(cbs: dict[str, Any], worker_id: str) -> dict[str, Any]:
    cb = cbs.get(worker_id)
    if not isinstance(cb, dict) or not cb.get("tripped"):
        return {"tripped": False, "consecutive_failures": int((cb or {}).get("consecutive_failures", 0)), "remaining_sec": 0, "last_error": ""}
    tripped_at = cb.get("tripped_at")
    now = time.time()
    if isinstance(tripped_at, (int, float)):
        rem = int(CIRCUIT_BREAKER_COOLDOWN_SEC - (now - tripped_at))
        if rem <= 0:
            return {"tripped": False, "consecutive_failures": 0, "remaining_sec": 0, "last_error": ""}
    else:
        rem = CIRCUIT_BREAKER_COOLDOWN_SEC
    return {
        "tripped": True,
        "consecutive_failures": int(cb.get("consecutive_failures", 2)),
        "remaining_sec": rem,
        "last_error": str(cb.get("last_error") or ""),
    }


def _build_hub_ui_state() -> dict[str, Any]:
    cfg = read_config()
    runtime = read_state()
    cbs = runtime.get("circuit_breakers") or {}
    providers_list = [serialize_provider_card(pid, cfg) for pid in get_provider_order(cfg) if get_provider_meta(pid, cfg)]
    profiles_map = cfg.get("profiles") or {}
    profiles_list = []
    for pid, prof in profiles_map.items():
        prov_id = str(prof.get("provider") or "")
        facts = get_provider_facts(prov_id, cfg)
        item = dict(prof)
        item["provider_name"] = facts[0]
        item["provider_accent"] = facts[2]
        item["agent_capability_short"] = facts[4]
        item["agent_capability_desc"] = facts[5]
        item["circuit_breaker"] = _compute_cb_view(cbs, pid)
        profiles_list.append(item)
    add_cli_name = "subagent-hub-add.cmd" if IS_WINDOWS else "subagent-hub-add"
    add_cli_path = PLUGIN_ROOT / "bin" / add_cli_name
    try:
        rel_home = ("~\\" if IS_WINDOWS else "~/") + str(add_cli_path.relative_to(Path.home()))
    except ValueError:
        rel_home = str(add_cli_path)
    return {
        "ok": True,
        "plugin_root": str(PLUGIN_ROOT),
        "terminal_add_cmd": f'"{rel_home}" ""' if IS_WINDOWS and " " in rel_home else f'{rel_home} ""',
        "terminal_add_bin": rel_home,
        "policy": _normalize_policy(cfg.get("policy")),
        "ui": normalize_ui_settings(cfg.get("ui")),
        "capsule": normalize_capsule_settings(cfg.get("capsule")),
        "api_presets": API_PRESETS,
        "api_profiles": serialize_api_profiles(cfg),
        "providers": providers_list,
        "profiles": profiles_list,
        "rules_preview": render_plugin_rules(cfg),
        "updated_at": cfg.get("updated_at"),
    }


class BatchReadJobSpec(BaseModel):
    profile: str = Field(description="Enabled worker ID from the SubAgent Hub model pool.")
    task: str = Field(description="Clear, bounded read-only prompt.")
    cwd: str = Field(description="Absolute project working directory (never / or $HOME).")
    allowed_paths: list[str] | None = Field(default=None, description="Optional path scope inside cwd.")
    timeout_sec: int | None = Field(default=None, description="Optional subprocess timeout in seconds.")


@mcp.resource(
    HUB_URI,
    name="SubAgent Hub",
    title="SubAgent Hub",
    description="连接多厂商外部 Agent，支持官方浏览器登录与内置 cc-switch API 方案一键切换。",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def subagent_hub_html() -> str:
    if HUB_HTML_PATH.is_file():
        return HUB_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><p>SubAgent Hub UI not built yet.</p></body></html>"


@mcp.tool(title="SubAgent Hub", meta=GLOBAL_HUB_META)
async def subagent_hub_open() -> types.CallToolResult:
    """Open SubAgent Hub configuration center."""
    state = _build_hub_ui_state()
    enabled = [
        f"{p['id']} ({p['provider_name']} · {p['model_display']})"
        for p in state["profiles"]
        if p.get("enabled")
    ]
    summary = {
        "ok": True,
        "enabled_workers": enabled,
        "policy": state["policy"],
        "api_profiles_count": len(state["api_profiles"]),
        "hint": "请在左侧 SubAgent Hub 页面连接厂商（官方登录或一键切换 API 方案）并勾选可用模型。",
    }
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_dump(summary))],
        structured_content=state,
    )


@mcp.tool()
async def subagent_list_profiles(include_disabled: bool = False) -> str:
    """List configured SubAgent Hub models, objective host Agent capabilities, user rules, and policy."""
    cfg = read_config()
    profiles = []
    for pid, prof in (cfg.get("profiles") or {}).items():
        if not include_disabled and not prof.get("enabled"):
            continue
        prov_id = str(prof.get("provider") or "")
        facts = get_provider_facts(prov_id, cfg)
        profiles.append({
            "profile": pid,
            "provider": prov_id,
            "provider_name": facts[0],
            "agent_capability": facts[5],
            "model": prof.get("model_display") or prof.get("model"),
            "reasoning_effort": prof.get("reasoning_effort"),
            "allow_write": bool(prof.get("allow_write") and facts[3]),
            "timeout_sec": prof.get("timeout_sec"),
            "user_rule": prof.get("user_rule") or "",
            "enabled": bool(prof.get("enabled")),
        })
    return _dump({"ok": True, "policy": _normalize_policy(cfg.get("policy")), "profiles": profiles})


@mcp.tool()
async def subagent_run(
    profile: str,
    task: str,
    cwd: str,
    mode: Literal["read", "write"] = "read",
    allowed_paths: list[str] | None = None,
    timeout_sec: int | None = None,
    wait_sec: int = DEFAULT_WAIT_SEC,
    agy_chat_id: str = "",
) -> str:
    """Run a single sub-agent task on any enabled model in the SubAgent Hub pool."""
    res = await manager.spawn_and_maybe_wait(
        profile_id=profile,
        task=task,
        cwd=cwd,
        agy_chat_id=agy_chat_id,
        mode=mode,
        allowed_paths=allowed_paths,
        timeout_sec=timeout_sec,
        wait_sec=wait_sec,
    )
    return _dump(_brief_result(res))


@mcp.tool()
async def subagent_batch_read(
    jobs: list[BatchReadJobSpec],
    wait_sec: int = DEFAULT_WAIT_SEC,
    agy_chat_id: str = "",
) -> str:
    """Concurrently launch read-only sub-agent tasks (bounded by configured max_concurrent)."""
    cfg = read_config()
    max_c = _normalize_policy(cfg.get("policy"))["max_concurrent"]
    if not jobs:
        return _dump({"ok": False, "error": "jobs 不能为空。"})
    if len(jobs) > max_c:
        return _dump({"ok": False, "error": f"当前配置的最大并发上限为 {max_c}，单批不能超过 {max_c} 项。"})

    outcomes = await asyncio.gather(
        *[
            manager.spawn(
                profile_id=j.profile,
                task=j.task,
                cwd=j.cwd,
                agy_chat_id=agy_chat_id,
                mode="read",
                allowed_paths=j.allowed_paths,
                timeout_sec=j.timeout_sec,
            )
            for j in jobs
        ]
    )
    job_ids = [o["job_id"] for o in outcomes if o.get("ok") and o.get("job_id")]
    errors = [o for o in outcomes if not o.get("ok")]

    eff_wait = max(0, min(int(wait_sec if wait_sec is not None else DEFAULT_WAIT_SEC), MAX_WAIT_SEC))
    if not job_ids or eff_wait <= 0:
        return _dump(_brief_result({"ok": len(job_ids) > 0, "job_ids": job_ids, "spawned": outcomes, "errors": errors}))

    waited = await manager.wait(job_ids=job_ids, timeout_sec=eff_wait)
    if errors:
        waited["spawn_errors"] = errors
    return _dump(_brief_result(waited))


def _check_job_owner(job_id: str, agy_chat_id: str) -> str | None:
    if not agy_chat_id:
        return None
    job = (read_state().get("jobs") or {}).get(job_id)
    if not isinstance(job, dict):
        return None
    owner = str(job.get("conversation_id") or "")
    if owner and owner != agy_chat_id:
        return "任务不属于当前对话。"
    return None


@mcp.tool()
async def subagent_wait(
    job_ids: list[str],
    timeout_sec: int = MAX_WAIT_SEC,
    agy_chat_id: str = "",
) -> str:
    """Wait for one or more background sub-agent jobs and return truncated summaries + audit/patch info."""
    if agy_chat_id:
        for k in job_ids:
            err = _check_job_owner(k, agy_chat_id)
            if err:
                return _dump({"ok": False, "error": err})
    res = await manager.wait(job_ids=job_ids, timeout_sec=timeout_sec)
    return _dump(_brief_result(res))


@mcp.tool()
async def subagent_status(
    job_id: str | None = None,
    limit: int = 12,
    agy_chat_id: str = "",
) -> str:
    """Inspect status of background sub-agent jobs, active write locks, pending patches, and circuit breakers."""
    res = await manager.status(job_id=job_id, limit=limit, agy_chat_id=agy_chat_id)
    return _dump(_brief_result(res))


@mcp.tool()
async def subagent_cancel(job_id: str, agy_chat_id: str = "") -> str:
    """Cancel a running sub-agent job (kills process group) and immediately release locks/worktree."""
    err = _check_job_owner(job_id, agy_chat_id)
    if err:
        return _dump({"ok": False, "error": err})
    res = await manager.cancel(job_id=job_id)
    return _dump(res)


@mcp.tool()
async def subagent_apply_patch(job_id: str, allow_out_of_scope: bool = False, agy_chat_id: str = "") -> str:
    """Verify (`git apply --check`) and merge a Git Worktree isolated write patch into the main workspace."""
    err = _check_job_owner(job_id, agy_chat_id)
    if err:
        return _dump({"ok": False, "error": err})
    res = await manager.apply_patch(job_id=job_id, allow_out_of_scope=allow_out_of_scope)
    return _dump(res)


@mcp.tool()
async def subagent_discard_patch(job_id: str, agy_chat_id: str = "") -> str:
    """Discard and delete a saved Git Worktree isolated write patch without touching the main workspace."""
    err = _check_job_owner(job_id, agy_chat_id)
    if err:
        return _dump({"ok": False, "error": err})
    res = await manager.discard_patch(job_id=job_id)
    return _dump(res)


# ===================== App-Only UI Configuration Tools =====================

@mcp.tool(meta=APP_ONLY_META)
async def hub_get_state() -> types.CallToolResult:
    """App-only: return full SubAgent Hub catalog, API profiles, model pool, circuit breakers, and rules."""
    return types.CallToolResult(content=[], structured_content=_build_hub_ui_state())


@mcp.tool(meta=APP_ONLY_META)
async def hub_probe_provider(
    provider_id: str,
    run_live_ping: bool = False,
) -> types.CallToolResult:
    """App-only: detect CLI/API connectivity, discover available models, and cache probe status."""
    cfg = read_config()
    if not get_provider_meta(provider_id, cfg):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider_id}"})
    probe_res = await probe_provider(provider_id, full_cfg=cfg, run_live_ping=run_live_ping)

    def _save_probe(c: dict[str, Any]) -> None:
        c.setdefault("probe_cache", {})[provider_id] = probe_res

    mutate_config(_save_probe)
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "probe": probe_res, "state": _build_hub_ui_state()},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_start_browser_login(provider_id: str) -> types.CallToolResult:
    """App-only: trigger official browser OAuth login for a CLI Agent."""
    cfg = read_config()
    meta = get_provider_meta(provider_id, cfg)
    if not meta:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider_id}"})
    if not meta.supports_official_login:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"{meta.name} 不支持官方账号登录。"})
    settings = (cfg.get("providers") or {}).get(provider_id) or {}
    binary = resolve_binary(provider_id, settings, cfg)
    if not binary:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"本机未安装 {meta.name}，{meta.install_hint}"})
    extra_env = {}
    if provider_id == "qoder_cn":
        extra_env["QODER_CONFIG_DIR"] = os.path.expanduser(str(settings.get("config_dir") or str(Path.home() / ".qoder-cn")))
    custom_args: list[str] | None = None
    if meta.is_custom and meta.custom_spec and meta.custom_spec.get("login_command"):
        try:
            custom_args = split_cli_args(str(meta.custom_spec["login_command"]))
        except ValueError:
            custom_args = []
    res = await start_browser_login(provider_id, binary, extra_env=extra_env, custom_login_args=custom_args)
    return types.CallToolResult(content=[], structured_content=res)


@mcp.tool(meta=APP_ONLY_META)
async def hub_bind_provider_auth(
    provider_id: str,
    auth_mode: Literal["official", "api_profile", "config_default"],
    api_profile_id: str = "",
    binary_path: str | None = None,
) -> types.CallToolResult:
    """App-only: cc-switch style one-click auth/API switch for an Agent, followed by live probe."""
    if not get_provider_meta(provider_id, read_config()):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider_id}"})

    def _upd(c: dict[str, Any]) -> None:
        p = c.setdefault("providers", {}).setdefault(provider_id, {})
        p["auth_mode"] = auth_mode
        if auth_mode == "api_profile":
            p["api_profile_id"] = api_profile_id.strip()
        if binary_path is not None:
            p["binary_path"] = binary_path.strip()

    cfg, _ = mutate_config(_upd)
    probe_res = await probe_provider(provider_id, full_cfg=cfg, run_live_ping=False)
    mutate_config(lambda c: c.setdefault("probe_cache", {}).__setitem__(provider_id, probe_res))
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "probe": probe_res, "state": _build_hub_ui_state()},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_save_api_profile(
    name: str,
    preset_id: str = "custom",
    protocol: Literal["openai", "anthropic", "dual"] = "openai",
    base_url: str = "",
    anthropic_base_url: str = "",
    wire_api: Literal["responses", "chat"] = "chat",
    api_key: str | None = None,
    clear_api_key: bool = False,
    profile_id: str = "",
    bind_to_provider: str = "",
) -> types.CallToolResult:
    """App-only: create or update a reusable API provider profile in the cc-switch library."""
    clean_name = name.strip()
    if not clean_name:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "请填写 API 方案名称。"})
    preset = API_PRESETS_BY_ID.get(preset_id) or {}
    eff_base = base_url.strip() or str(preset.get("base_url") or "")
    eff_anth = anthropic_base_url.strip() or str(preset.get("anthropic_base_url") or "")
    if not eff_base and not eff_anth:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "请填写 Base URL。"})

    aid = profile_id.strip().lower()
    if aid and not PROFILE_ID_RE.match(aid):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "方案 ID 格式不合法。"})

    def _put(c: dict[str, Any]) -> str:
        aps = c.setdefault("api_profiles", {})
        target_id = aid
        if not target_id:
            base_id = make_api_profile_id(preset_id if preset_id != "custom" else clean_name)
            target_id = base_id
            idx = 2
            while target_id in aps:
                target_id = f"{base_id}-{idx}"
                idx += 1
        aps[target_id] = normalize_api_profile(
            target_id,
            {
                "name": clean_name,
                "preset_id": preset_id,
                "protocol": protocol,
                "base_url": eff_base,
                "anthropic_base_url": eff_anth,
                "wire_api": wire_api,
                "sample_models": preset.get("sample_models") or [],
            },
        )
        if bind_to_provider and get_provider_meta(bind_to_provider, c):
            p = c.setdefault("providers", {}).setdefault(bind_to_provider, {})
            p["auth_mode"] = "api_profile"
            p["api_profile_id"] = target_id
        return target_id

    cfg, saved_id = mutate_config(_put)
    if clear_api_key:
        set_api_profile_secret(saved_id, None)
    elif api_key is not None and api_key.strip():
        set_api_profile_secret(saved_id, api_key.strip())

    # Auto-probe bound provider if requested
    probe_res = None
    if bind_to_provider and get_provider_meta(bind_to_provider, read_config()):
        cfg = read_config()
        probe_res = await probe_provider(bind_to_provider, full_cfg=cfg, run_live_ping=False)
        mutate_config(lambda c: c.setdefault("probe_cache", {}).__setitem__(bind_to_provider, probe_res))

    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "api_profile_id": saved_id, "probe": probe_res, "state": _build_hub_ui_state()},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_delete_api_profile(api_profile_id: str) -> types.CallToolResult:
    """App-only: delete a saved API profile and clear any provider bindings pointing to it."""
    def _del(c: dict[str, Any]) -> bool:
        removed = (c.get("api_profiles") or {}).pop(api_profile_id, None) is not None
        for p in (c.get("providers") or {}).values():
            if isinstance(p, dict) and p.get("api_profile_id") == api_profile_id:
                p["api_profile_id"] = ""
        return removed

    _, removed = mutate_config(_del)
    set_api_profile_secret(api_profile_id, None)
    if not removed:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到 API 方案: {api_profile_id}"})
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_test_api_profile(api_profile_id: str) -> types.CallToolResult:
    """App-only: test connectivity and model discovery for a saved API profile."""
    cfg = read_config()
    ap = (cfg.get("api_profiles") or {}).get(api_profile_id)
    if not ap:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到 API 方案: {api_profile_id}"})
    res = await probe_api_profile(ap, get_api_profile_secret(api_profile_id))
    return types.CallToolResult(content=[], structured_content=res)


@mcp.tool(meta=APP_ONLY_META)
async def hub_save_provider_config(
    provider_id: str,
    binary_path: str | None = None,
    auth_mode: str | None = None,
    api_profile_id: str | None = None,
    config_dir: str | None = None,
) -> types.CallToolResult:
    """App-only: update provider binary/config_dir/auth binding."""
    if not get_provider_meta(provider_id, read_config()):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider_id}"})

    def _upd(c: dict[str, Any]) -> None:
        p = c.setdefault("providers", {}).setdefault(provider_id, {})
        if binary_path is not None:
            p["binary_path"] = binary_path.strip()
        if auth_mode is not None:
            p["auth_mode"] = auth_mode.strip()
        if api_profile_id is not None:
            p["api_profile_id"] = api_profile_id.strip()
        if config_dir is not None:
            p["config_dir"] = config_dir.strip()

    mutate_config(_upd)
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_toggle_model(
    provider_id: str,
    model_id: str,
    enabled: bool,
) -> types.CallToolResult:
    """App-only: one-click enable or remove a provider model in the sub-agent pool."""
    cfg_now = read_config()
    meta = get_provider_meta(provider_id, cfg_now)
    if not meta:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider_id}"})
    mid = model_id.strip()
    if not mid:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "模型 ID 不能为空。"})

    def _toggle(c: dict[str, Any]) -> dict[str, Any]:
        profs = c.setdefault("profiles", {})
        existing_key = next(
            (k for k, v in profs.items() if isinstance(v, dict) and v.get("provider") == provider_id and v.get("model") == mid),
            None,
        )
        if not enabled:
            if existing_key:
                profs.pop(existing_key, None)
            return {"action": "removed", "worker_id": existing_key or ""}

        if existing_key:
            profs[existing_key]["enabled"] = True
            return {"action": "enabled", "worker_id": existing_key}

        wid = make_worker_id(provider_id, mid, c)
        if wid in profs:
            idx = 2
            while f"{wid}-{idx}" in profs:
                idx += 1
            wid = f"{wid}-{idx}"

        profs[wid] = _normalize_profile(
            wid,
            {
                "name": mid,
                "provider": provider_id,
                "model": mid,
                "model_display": mid,
                "reasoning_effort": "default",
                "default_mode": "read",
                "allow_write": meta.supports_write,
                "write_requires_allowed_paths": True,
                "timeout_sec": 180,
                "max_timeout_sec": 420,
                "badge": meta.badge,
                "badge_color": meta.accent,
                "user_rule": "",
                "enabled": True,
            },
            c,
        )
        return {"action": "added", "worker_id": wid}

    _, info = mutate_config(_toggle)
    return types.CallToolResult(content=[], structured_content={"ok": True, **info, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_update_policy(
    delegation_mode: Literal["proactive", "balanced", "manual"] | None = None,
    default_workers: int | None = None,
    max_concurrent: int | None = None,
    write_isolation: Literal["path_lock", "git_worktree"] | None = None,
    custom_rules: str | None = None,
) -> types.CallToolResult:
    """App-only: update global delegation policy, concurrency, and write isolation mode."""
    def _upd(c: dict[str, Any]) -> None:
        pol = _normalize_policy(c.get("policy"))
        if delegation_mode is not None:
            pol["delegation_mode"] = delegation_mode
        if max_concurrent is not None:
            pol["max_concurrent"] = max(1, min(int(max_concurrent), 8))
        if default_workers is not None:
            pol["default_workers"] = max(1, min(int(default_workers), pol["max_concurrent"]))
        else:
            pol["default_workers"] = min(pol["default_workers"], pol["max_concurrent"])
        if write_isolation is not None:
            pol["write_isolation"] = write_isolation
        if custom_rules is not None:
            pol["custom_rules"] = custom_rules.strip()[:1000]
        c["policy"] = pol

    mutate_config(_upd)
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_upsert_profile(
    profile_id: str,
    provider: str,
    model: str,
    name: str = "",
    model_display: str = "",
    reasoning_effort: str = "default",
    user_rule: str = "",
    allow_write: bool = True,
    timeout_sec: int = 180,
    badge: str = "",
    badge_color: str = "",
    enabled: bool = True,
) -> types.CallToolResult:
    """App-only: update per-model invocation rule and execution settings."""
    pid = profile_id.strip().lower()
    if not PROFILE_ID_RE.match(pid):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "ID 格式不合法。"})
    cfg_now = read_config()
    meta = get_provider_meta(provider, cfg_now)
    if not meta:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未知厂商: {provider}"})
    if not model.strip():
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "模型 ID 不能为空。"})

    norm = _normalize_profile(
        pid,
        {
            "name": name or model.strip(),
            "provider": provider,
            "model": model.strip(),
            "model_display": model_display.strip() or model.strip(),
            "reasoning_effort": reasoning_effort,
            "default_mode": "read",
            "allow_write": bool(allow_write and meta.supports_write),
            "write_requires_allowed_paths": True,
            "timeout_sec": timeout_sec,
            "max_timeout_sec": max(timeout_sec, 420),
            "badge": badge.strip() or meta.badge,
            "badge_color": badge_color.strip() or meta.accent,
            "user_rule": user_rule.strip(),
            "enabled": enabled,
        },
        cfg_now,
    )
    mutate_config(lambda c: c.setdefault("profiles", {}).__setitem__(pid, norm))
    return types.CallToolResult(content=[], structured_content={"ok": True, "profile": norm, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_toggle_profile(profile_id: str, enabled: bool) -> types.CallToolResult:
    """App-only: enable or disable a worker in the pool."""
    def _tog(c: dict[str, Any]) -> bool:
        p = (c.get("profiles") or {}).get(profile_id)
        if not p:
            return False
        p["enabled"] = bool(enabled)
        return True

    _, found = mutate_config(_tog)
    if not found:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到模型项: {profile_id}"})
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_delete_profile(profile_id: str) -> types.CallToolResult:
    """App-only: remove a worker from the pool."""
    _, removed = mutate_config(lambda c: (c.get("profiles") or {}).pop(profile_id, None) is not None)
    if not removed:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到模型项: {profile_id}"})
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_test_profile(profile_id: str) -> types.CallToolResult:
    """App-only: run a live round-trip PONG test; on success, mark provider connected & reset breaker."""
    cfg = read_config()
    prof = (cfg.get("profiles") or {}).get(profile_id)
    if not prof:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到模型项: {profile_id}"})
    prov_id = str(prof.get("provider") or "")
    res = await run_quick_ping(prov_id, str(prof.get("model") or ""), str(prof.get("reasoning_effort") or "default"), cfg)

    if res.get("ok"):
        # Auto-refresh provider badge to green & clear any tripped circuit breaker!
        def _mark_connected(c: dict[str, Any]) -> None:
            pc = c.setdefault("probe_cache", {}).setdefault(prov_id, {})
            pc["ok"] = True
            pc["installed"] = True
            pc["connected"] = True
            pc["status"] = "connected"
            pc["message"] = f"实测通过（{prof.get('model_display') or prof.get('model')} · {res.get('latency_ms')}ms）"
            pc["tested_at"] = time.time()

        mutate_config(_mark_connected)

        def _clear_cb(st: dict[str, Any]) -> None:
            cb = (st.get("circuit_breakers") or {}).get(profile_id)
            if isinstance(cb, dict):
                cb.update({"consecutive_failures": 0, "tripped": False, "tripped_at": None, "last_error": None})

        mutate_state(_clear_cb)

    return types.CallToolResult(content=[], structured_content={**res, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_reset_circuit_breaker(profile_id: str = "") -> types.CallToolResult:
    """App-only: manually reset a tripped circuit breaker (or all if profile_id is empty)."""
    def _reset(st: dict[str, Any]) -> int:
        cbs = st.setdefault("circuit_breakers", {})
        targets = [profile_id] if profile_id else list(cbs.keys())
        count = 0
        for tid in targets:
            if isinstance(cbs.get(tid), dict):
                cbs[tid].update({"consecutive_failures": 0, "tripped": False, "tripped_at": None, "last_error": None})
                count += 1
        return count

    _, count = mutate_state(_reset)
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "reset_count": count, "state": _build_hub_ui_state()},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_update_ui_settings(
    language: Literal["auto", "zh-CN", "en", "zh-TW", "ja"],
) -> types.CallToolResult:
    """App-only: update UI & capsule display language ('auto' follows AGY locale)."""
    def _upd(c: dict[str, Any]) -> None:
        c["ui"] = normalize_ui_settings({"language": language})

    mutate_config(_upd)
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_update_capsule_settings(
    enabled: bool | None = None,
    accent_color: str | None = None,
    running_color: str | None = None,
    error_color: str | None = None,
    bg_tint: int | None = None,
    border_radius: int | None = None,
    scale: Literal["sm", "md", "lg"] | None = None,
    show_tokens: bool | None = None,
    show_progress: bool | None = None,
    linger_sec: int | None = None,
    reset: bool = False,
) -> types.CallToolResult:
    """App-only: customize conversation capsule colors, geometry, token display, and linger duration."""
    def _upd(c: dict[str, Any]) -> None:
        if reset:
            c["capsule"] = default_capsule_settings()
            return
        cur = normalize_capsule_settings(c.get("capsule"))
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        if accent_color is not None:
            cur["accent_color"] = accent_color
        if running_color is not None:
            cur["running_color"] = running_color
        if error_color is not None:
            cur["error_color"] = error_color
        if bg_tint is not None:
            cur["bg_tint"] = int(bg_tint)
        if border_radius is not None:
            cur["border_radius"] = int(border_radius)
        if scale is not None:
            cur["scale"] = scale
        if show_tokens is not None:
            cur["show_tokens"] = bool(show_tokens)
        if show_progress is not None:
            cur["show_progress"] = bool(show_progress)
        if linger_sec is not None:
            cur["linger_sec"] = int(linger_sec)
        c["capsule"] = normalize_capsule_settings(cur)

    mutate_config(_upd)
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_save_custom_provider(
    name: str,
    binary: str,
    args_template: str = "-p {prompt}",
    model_flag: str = "-m",
    write_args: str = "",
    output_format: Literal["auto", "stream_json", "plain"] = "auto",
    supports_write: bool = True,
    supports_api_switch: bool = True,
    api_protocol_required: Literal["any", "openai", "anthropic", "none"] = "any",
    login_command: str = "",
    install_command: str = "",
    docs_url: str = "",
    tagline: str = "",
    vendor: str = "Custom CLI",
    accent: str = "#38BDF8",
    default_models: str | list[str] = "",
    provider_id: str = "",
) -> types.CallToolResult:
    """App-only: create or update a user-defined custom CLI Agent and probe it immediately."""
    clean_name = name.strip()
    clean_bin = binary.strip()
    if not clean_name:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "请填写自定义 Agent 名称。"})
    if not clean_bin:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "请填写可执行命令名或绝对路径。"})
    try:
        split_cli_args(args_template.strip() or "-p {prompt}")
    except ValueError as exc:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"参数模板语法错误: {exc}"})

    cid = provider_id.strip().lower()
    if cid:
        if cid in PROVIDERS:
            return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"不能覆盖内置 Agent: {cid}"})
        if not PROFILE_ID_RE.match(cid):
            return types.CallToolResult(content=[], structured_content={"ok": False, "error": "自定义 Agent ID 格式不合法。"})

    def _put(c: dict[str, Any]) -> str:
        cmap = c.setdefault("custom_providers", {})
        target_id = cid
        if not target_id:
            base_id = make_custom_provider_id(clean_name)
            target_id = base_id
            idx = 2
            while target_id in cmap or target_id in PROVIDERS:
                target_id = f"{base_id}-{idx}"
                idx += 1
        spec = normalize_custom_provider(
            target_id,
            {
                "name": clean_name,
                "vendor": vendor,
                "binary": clean_bin,
                "args_template": args_template,
                "model_flag": model_flag,
                "write_args": write_args,
                "output_format": output_format,
                "supports_write": supports_write,
                "supports_official_login": bool(login_command.strip()),
                "login_command": login_command,
                "supports_api_switch": supports_api_switch,
                "api_protocol_required": api_protocol_required,
                "install_command": install_command,
                "docs_url": docs_url,
                "tagline": tagline,
                "accent": accent,
                "default_models": default_models,
            },
        )
        cmap[target_id] = spec
        p_cfg = c.setdefault("providers", {}).setdefault(target_id, {})
        p_cfg.setdefault("binary_path", "")
        p_cfg.setdefault("auth_mode", "api_profile" if spec["supports_api_switch"] else "official")
        p_cfg.setdefault("api_profile_id", "")
        return target_id

    cfg, saved_id = mutate_config(_put)
    probe_res = await probe_provider(saved_id, full_cfg=cfg, run_live_ping=False)
    mutate_config(lambda c: c.setdefault("probe_cache", {}).__setitem__(saved_id, probe_res))
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "provider_id": saved_id, "probe": probe_res, "state": _build_hub_ui_state()},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_delete_custom_provider(provider_id: str) -> types.CallToolResult:
    """App-only: delete a user-defined custom CLI Agent and its profiles."""
    if provider_id in PROVIDERS:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "内置 Agent 不可删除。"})

    def _del(c: dict[str, Any]) -> bool:
        removed = (c.get("custom_providers") or {}).pop(provider_id, None) is not None
        (c.get("providers") or {}).pop(provider_id, None)
        (c.get("probe_cache") or {}).pop(provider_id, None)
        profs = c.get("profiles") or {}
        for k in [k for k, v in profs.items() if isinstance(v, dict) and v.get("provider") == provider_id]:
            profs.pop(k, None)
        return removed

    _, removed = mutate_config(_del)
    if not removed:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"未找到自定义 Agent: {provider_id}"})
    return types.CallToolResult(content=[], structured_content={"ok": True, "state": _build_hub_ui_state()})


@mcp.tool(meta=APP_ONLY_META)
async def hub_export_config() -> types.CallToolResult:
    """App-only: export a portable, secret-free JSON snapshot of SubAgent Hub configuration."""
    cfg = read_config()
    bundle = {
        "export_version": 1,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "note": "No API keys or secrets are included. Safe to share or back up.",
        "policy": _normalize_policy(cfg.get("policy")),
        "ui": normalize_ui_settings(cfg.get("ui")),
        "capsule": normalize_capsule_settings(cfg.get("capsule")),
        "custom_providers": cfg.get("custom_providers") or {},
        "api_profiles": cfg.get("api_profiles") or {},
        "providers": {
            k: {
                sk: sv
                for sk, sv in v.items()
                if sk in ("auth_mode", "api_profile_id", "wire_api", "base_url", "binary_path")
            }
            for k, v in (cfg.get("providers") or {}).items()
            if isinstance(v, dict)
        },
        "profiles": cfg.get("profiles") or {},
    }
    text = json.dumps(bundle, ensure_ascii=False, indent=2)
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "config_json": text},
    )


@mcp.tool(meta=APP_ONLY_META)
async def hub_import_config(
    config_json: str,
    merge: bool = True,
) -> types.CallToolResult:
    """App-only: validate and import a portable SubAgent Hub JSON snapshot (never touches secrets)."""
    try:
        raw = json.loads(config_json)
    except Exception as exc:
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": f"JSON 解析失败: {exc}"})
    if not isinstance(raw, dict):
        return types.CallToolResult(content=[], structured_content={"ok": False, "error": "配置必须是 JSON 对象。"})

    def _apply(c: dict[str, Any]) -> dict[str, int]:
        counts = {"custom_providers": 0, "api_profiles": 0, "profiles": 0}
        if isinstance(raw.get("policy"), dict):
            c["policy"] = _normalize_policy(raw["policy"])
        if isinstance(raw.get("ui"), dict):
            c["ui"] = normalize_ui_settings(raw["ui"])
        if isinstance(raw.get("capsule"), dict):
            c["capsule"] = normalize_capsule_settings(raw["capsule"])
        if isinstance(raw.get("custom_providers"), dict):
            target = c.setdefault("custom_providers", {}) if merge else {}
            if not merge:
                c["custom_providers"] = target
            for cid, spec in raw["custom_providers"].items():
                scid = str(cid)
                if isinstance(spec, dict) and PROFILE_ID_RE.match(scid) and scid not in PROVIDER_FACTS:
                    target[scid] = normalize_custom_provider(scid, spec)
                    counts["custom_providers"] += 1
        if isinstance(raw.get("api_profiles"), dict):
            target = c.setdefault("api_profiles", {}) if merge else {}
            if not merge:
                c["api_profiles"] = target
            for aid, ap in raw["api_profiles"].items():
                said = str(aid)
                if isinstance(ap, dict) and PROFILE_ID_RE.match(said):
                    target[said] = normalize_api_profile(said, ap)
                    counts["api_profiles"] += 1
        if isinstance(raw.get("providers"), dict):
            pmap = c.setdefault("providers", {})
            for pid, pcfg in raw["providers"].items():
                if isinstance(pcfg, dict):
                    pmap.setdefault(str(pid), {}).update({
                        sk: sv for sk, sv in pcfg.items()
                        if sk in ("auth_mode", "api_profile_id", "wire_api", "base_url", "binary_path")
                    })
        if isinstance(raw.get("profiles"), dict):
            target = c.setdefault("profiles", {}) if merge else {}
            if not merge:
                c["profiles"] = target
            for pid, prof in raw["profiles"].items():
                spid = str(pid)
                if isinstance(prof, dict) and PROFILE_ID_RE.match(spid):
                    target[spid] = _normalize_profile(spid, prof, c)
                    counts["profiles"] += 1
        return counts

    _, counts = mutate_config(_apply)
    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "imported": counts, "state": _build_hub_ui_state()},
    )


def _run_ver_sync(cmd: list[str]) -> str:
    try:
        r = subprocess.run(
            prepare_exec_command(cmd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            **subprocess_no_window_kwargs(),
        )
        out = (r.stdout or r.stderr or "").strip()
        return out.splitlines()[0][:80] if out else ""
    except Exception:
        return ""


@mcp.tool(meta=APP_ONLY_META)
async def hub_run_doctor() -> types.CallToolResult:
    """App-only: run environment & plugin health diagnostics and return a sanitized Markdown report."""
    cfg = read_config()
    runtime = read_state()
    checks: list[dict[str, str]] = []
    home_str = str(Path.home())

    def _mask(s: str) -> str:
        return s.replace(home_str, "~")

    # 1. OS & Python
    os_desc = f"{platform.system()} {platform.release()} ({platform.machine()})"
    py_ok = sys.version_info >= (3, 11)
    checks.append({
        "name": "OS & Python",
        "status": "ok" if py_ok else "fail",
        "detail": f"{os_desc} · Python {platform.python_version()}" + ("" if py_ok else " (requires >= 3.11)"),
    })

    # 2. Node.js (for capsule sidecar)
    node_bin = shutil.which("node")
    node_ver = await asyncio.to_thread(_run_ver_sync, [node_bin, "--version"]) if node_bin else ""
    node_major = 0
    if node_ver.startswith("v"):
        try:
            node_major = int(node_ver[1:].split(".")[0])
        except ValueError:
            pass
    checks.append({
        "name": "Node.js (Capsule Sidecar)",
        "status": "ok" if node_major >= 22 else ("warn" if node_ver else "fail"),
        "detail": f"{node_ver}" if node_ver else "node not found on PATH (Antigravity built-in sidecar runner still works)",
    })

    # 3. Git (for Worktree isolation & file audit)
    git_bin = shutil.which("git")
    git_ver = await asyncio.to_thread(_run_ver_sync, [git_bin, "--version"]) if git_bin else ""
    checks.append({
        "name": "Git (Audit & Worktree)",
        "status": "ok" if git_ver else "warn",
        "detail": git_ver or "git not installed (Worktree isolation unavailable)",
    })

    # 4. Antigravity DevToolsActivePort (needed by capsule)
    port_file = resolve_antigravity_port_file()
    checks.append({
        "name": "Antigravity Capsule Bridge",
        "status": "ok" if port_file.is_file() else "warn",
        "detail": f"DevToolsActivePort ready ({_mask(str(port_file))})" if port_file.is_file() else "DevToolsActivePort not found (desktop app not running?)",
    })

    # 5. Config & Secrets permissions
    sec_status = "ok"
    sec_detail = "No local API secrets stored yet"
    if SECRETS_PATH.is_file():
        if IS_WINDOWS:
            sec_status = "ok"
            sec_detail = "secrets.json present (protected by Windows user-profile ACL)"
        else:
            mode = SECRETS_PATH.stat().st_mode & 0o777
            sec_status = "ok" if mode == 0o600 else "warn"
            sec_detail = f"secrets.json mode={oct(mode)} (expected 0o600)"
    checks.append({
        "name": "Config & Secrets Storage",
        "status": sec_status,
        "detail": f"schema v{cfg.get('schema_version')} · {sec_detail}",
    })

    # 6. Installed CLI Agents & enabled workers
    installed_names = []
    for pid in get_provider_order(cfg):
        meta = get_provider_meta(pid, cfg)
        if not meta or meta.category != "cli":
            continue
        if resolve_binary(pid, (cfg.get("providers") or {}).get(pid), cfg):
            installed_names.append(meta.name)
    enabled_cnt = sum(1 for p in (cfg.get("profiles") or {}).values() if isinstance(p, dict) and p.get("enabled"))
    checks.append({
        "name": "Detected CLI Agents",
        "status": "ok" if installed_names else "warn",
        "detail": f"{len(installed_names)} installed ({', '.join(installed_names[:8]) or 'none'}) · {enabled_cnt} model(s) enabled",
    })

    # 7. Circuit breakers
    tripped = [k for k, v in (runtime.get("circuit_breakers") or {}).items() if isinstance(v, dict) and v.get("tripped")]
    checks.append({
        "name": "Circuit Breakers",
        "status": "warn" if tripped else "ok",
        "detail": f"Tripped: {', '.join(tripped)}" if tripped else "All workers healthy",
    })

    lines = [
        "### SubAgent Hub Doctor Report",
        f"- **Platform**: {os_desc}",
        f"- **Policy**: mode=`{(cfg.get('policy') or {}).get('delegation_mode')}`, isolation=`{(cfg.get('policy') or {}).get('write_isolation')}`, max_concurrent=`{(cfg.get('policy') or {}).get('max_concurrent')}`",
        "",
    ]
    for c in checks:
        icon = "✅" if c["status"] == "ok" else ("⚠️" if c["status"] == "warn" else "❌")
        lines.append(f"- {icon} **{c['name']}**: {c['detail']}")

    return types.CallToolResult(
        content=[],
        structured_content={"ok": True, "checks": checks, "markdown": "\n".join(lines)},
    )


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", default="")
    parser.parse_known_args()
    try:
        os.umask(0o077)
    except OSError:
        pass
    try:
        sync_plugin_rules(read_config())
    except Exception:
        pass
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
