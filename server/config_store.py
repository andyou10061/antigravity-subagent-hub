#!/usr/bin/env python3
"""Persistent configuration, 0600 secrets, unified API profile library, and auto rules sync."""

from __future__ import annotations

import copy
import fcntl
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_RULES_PATH = PLUGIN_ROOT / "rules" / "AGENTS.md"

CONFIG_DIR = Path(
    os.environ.get("SUBAGENT_HUB_CONFIG_DIR")
    or (Path.home() / ".config" / "subagent-hub")
).expanduser()
CONFIG_PATH = CONFIG_DIR / "config.json"
SECRETS_PATH = CONFIG_DIR / "secrets.json"
CONFIG_LOCK_PATH = CONFIG_DIR / "config.lock"

PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,47}$")

# Objective runtime facts about each host Agent (NOT model-name guessing!)
# provider_id: (display_name, short_prefix, accent, supports_write, short_cap, agy_cap_desc)
PROVIDER_FACTS: dict[str, tuple[str, str, str, bool, str, str]] = {
    "qoder_cn": (
        "Qoder CLI (CN)", "qoder", "#38BDF8", True,
        "文件工具", "具备本机文件只读检索与限定路径编辑工具，无终端执行",
    ),
    "codex": (
        "Codex CLI", "codex", "#A78BFA", True,
        "沙箱代码工具", "具备本机沙箱代码检索、命令行检查与限定目录编辑能力",
    ),
    "claude_code": (
        "Claude Code", "claude", "#FB923C", True,
        "文件工具", "具备本机文件检索与限定路径编辑工具",
    ),
    "gemini_cli": (
        "Gemini CLI", "gemini", "#60A5FA", False,
        "文件只读", "具备本机工作区只读检索与长上下文分析能力",
    ),
    "cursor_agent": (
        "Cursor Agent CLI", "cursor", "#22D3EE", True,
        "文件工具", "具备本机代码库检索与编辑工具",
    ),
    "copilot_cli": (
        "GitHub Copilot CLI", "copilot", "#94A3B8", True,
        "文件工具", "具备本机代码库检索与命令/编辑辅助能力",
    ),
    "opencode": (
        "OpenCode", "opencode", "#34D399", True,
        "文件工具", "具备本机代码检索与编辑工具",
    ),
    "kimi_cli": (
        "Kimi Code CLI", "kimi", "#2DD4BF", True,
        "文件工具", "具备本机文件检索与编辑工具",
    ),
    "qwen_code": (
        "Qwen Code", "qwen", "#818CF8", True,
        "文件工具", "具备本机代码检索与编辑工具",
    ),
    "codebuddy": (
        "CodeBuddy CLI", "codebuddy", "#3B82F6", True,
        "文件工具", "具备本机代码检索与编辑工具",
    ),
    "aider": (
        "Aider", "aider", "#4ADE80", True,
        "Git 代码编辑", "开源多模型终端编码代理，擅长按文件进行精准代码修改",
    ),
    "cline_cli": (
        "Cline CLI", "cline", "#F472B6", True,
        "文件工具", "具备本机文件检索、代码修改与自动化执行能力",
    ),
    "goose_cli": (
        "Goose CLI", "goose", "#E2E8F0", True,
        "文件工具", "Block/Linux Foundation 开源终端代理，支持多模型扩展工具",
    ),
    "amp_cli": (
        "Amp CLI", "amp", "#F97316", True,
        "文件工具", "Sourcegraph Amp 终端编码代理，具备代码检索与编辑能力",
    ),
    "pi_cli": (
        "Pi Coding Agent", "pi", "#EC4899", True,
        "文件工具", "轻量开源终端编码代理（pi --mode json），具备本机文件读写与多模型能力",
    ),
    "openai_compat": (
        "直连 API (免 CLI)", "api", "#FBBF24", False,
        "纯文本 API", "纯文本 HTTP 接口（支持 OpenAI 与 Anthropic 协议），无本机文件系统访问能力（需在 prompt 中直接提供文本）",
    ),
}


def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except OSError:
        pass


HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VALID_LANGUAGES = ("auto", "zh-CN", "en", "zh-TW", "ja")
VALID_CAPSULE_SCALES = ("sm", "md", "lg")


def get_provider_facts(
    provider_id: str,
    cfg: dict[str, Any] | None = None,
) -> tuple[str, str, str, bool, str, str]:
    if provider_id in PROVIDER_FACTS:
        return PROVIDER_FACTS[provider_id]
    custom = ((cfg or {}).get("custom_providers") or {}).get(provider_id)
    if isinstance(custom, dict):
        name = str(custom.get("name") or provider_id)
        accent = str(custom.get("accent") or "#38BDF8")
        supports_write = bool(custom.get("supports_write", True))
        short_cap = "自定义 CLI" if supports_write else "自定义只读 CLI"
        desc = str(custom.get("tagline") or "").strip() or (
            "用户自定义外部命令行代理（具备本机文件工具能力）"
            if supports_write
            else "用户自定义外部只读命令行代理"
        )
        prefix = re.sub(r"[^a-z0-9]+", "", provider_id.replace("custom-", "").lower())[:10] or "custom"
        return (name, prefix, accent, supports_write, short_cap, desc)
    return (provider_id, provider_id[:8], "#38BDF8", True, "CLI", "外部命令行代理")


def make_worker_id(provider_id: str, model_id: str, cfg: dict[str, Any] | None = None) -> str:
    facts = get_provider_facts(provider_id, cfg)
    prefix = facts[1] if facts else provider_id[:8]
    slug = re.sub(r"[^a-z0-9]+", "-", (model_id or "model").lower()).strip("-")
    raw = f"{prefix}-{slug}" if slug else prefix
    raw = re.sub(r"-{2,}", "-", raw)[:44].strip("-")
    return raw or "worker"


def make_custom_provider_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "agent").lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:28].strip("-") or f"agent-{int(time.time()) % 100000}"
    if slug in PROVIDER_FACTS or not slug.startswith("custom-"):
        slug = f"custom-{slug}"
    return slug[:44].strip("-")


def make_api_profile_id(name_or_preset: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name_or_preset or "api").lower()).strip("-")
    return (slug[:32].strip("-") or f"api-{int(time.time()) % 100000}")


def default_ui_settings() -> dict[str, Any]:
    return {
        "language": "auto",  # auto (follow AGY) | zh-CN | en | zh-TW | ja
    }


def normalize_ui_settings(raw: Any) -> dict[str, Any]:
    base = default_ui_settings()
    if not isinstance(raw, dict):
        return base
    lang = str(raw.get("language") or "auto").strip()
    if lang not in VALID_LANGUAGES:
        lang = "auto"
    return {"language": lang}


def default_capsule_settings() -> dict[str, Any]:
    return {
        "enabled": True,
        "accent_color": "#10b981",
        "running_color": "#38bdf8",
        "error_color": "#f97316",
        "bg_tint": 10,
        "border_radius": 20,
        "scale": "md",
        "show_tokens": False,
        "show_progress": True,
        "linger_sec": 0,
    }


def _clean_hex(val: Any, fallback: str) -> str:
    s = str(val or "").strip()
    return s if HEX_COLOR_RE.match(s) else fallback


def normalize_capsule_settings(raw: Any) -> dict[str, Any]:
    base = default_capsule_settings()
    if not isinstance(raw, dict):
        return base
    scale = str(raw.get("scale") or base["scale"]).strip().lower()
    if scale not in VALID_CAPSULE_SCALES:
        scale = "md"
    try:
        bg_tint = max(0, min(int(raw.get("bg_tint", base["bg_tint"])), 35))
    except (ValueError, TypeError):
        bg_tint = base["bg_tint"]
    try:
        radius = max(6, min(int(raw.get("border_radius", base["border_radius"])), 24))
    except (ValueError, TypeError):
        radius = base["border_radius"]
    try:
        linger = int(raw.get("linger_sec", base["linger_sec"]))
        if linger < 0:
            linger = 0
        elif linger > 0:
            linger = max(15, min(linger, 3600))
    except (ValueError, TypeError):
        linger = base["linger_sec"]
    return {
        "enabled": bool(raw.get("enabled", base["enabled"])),
        "accent_color": _clean_hex(raw.get("accent_color"), base["accent_color"]),
        "running_color": _clean_hex(raw.get("running_color"), base["running_color"]),
        "error_color": _clean_hex(raw.get("error_color"), base["error_color"]),
        "bg_tint": bg_tint,
        "border_radius": radius,
        "scale": scale,
        "show_tokens": bool(raw.get("show_tokens", base["show_tokens"])),
        "show_progress": bool(raw.get("show_progress", base["show_progress"])),
        "linger_sec": linger,
    }


def normalize_custom_provider(pid: str, raw: dict[str, Any]) -> dict[str, Any]:
    proto = str(raw.get("api_protocol_required") or "any").strip().lower()
    if proto not in ("any", "openai", "anthropic", "none"):
        proto = "any"
    out_fmt = str(raw.get("output_format") or "auto").strip().lower()
    if out_fmt not in ("auto", "stream_json", "plain"):
        out_fmt = "auto"
    raw_models = raw.get("default_models")
    models: list[str] = []
    if isinstance(raw_models, list):
        for m in raw_models:
            if isinstance(m, dict):
                ms = str(m.get("id") or m.get("name") or "").strip()
            else:
                ms = str(m).strip()
            if ms and ms not in models:
                models.append(ms)
    elif isinstance(raw_models, str):
        for part in re.split(r"[\n,;]+", raw_models):
            ms = part.strip()
            if ms and ms not in models:
                models.append(ms)
    login_cmd = str(raw.get("login_command") or "").strip()[:120]
    supports_api = bool(raw.get("supports_api_switch", proto != "none")) and proto != "none"
    return {
        "id": pid,
        "name": str(raw.get("name") or pid).strip()[:64],
        "vendor": str(raw.get("vendor") or "Custom CLI").strip()[:48],
        "binary": str(raw.get("binary") or "").strip()[:240],
        "args_template": str(raw.get("args_template") or "-p {prompt}").strip()[:320] or "-p {prompt}",
        "model_flag": str(raw.get("model_flag") if raw.get("model_flag") is not None else "-m").strip()[:40],
        "write_args": str(raw.get("write_args") or "").strip()[:160],
        "output_format": out_fmt,
        "supports_write": bool(raw.get("supports_write", True)),
        "supports_official_login": bool(raw.get("supports_official_login", bool(login_cmd))),
        "login_command": login_cmd,
        "supports_api_switch": supports_api,
        "api_protocol_required": proto if supports_api else "none",
        "install_command": str(raw.get("install_command") or "").strip()[:240],
        "docs_url": str(raw.get("docs_url") or "").strip()[:240],
        "tagline": str(raw.get("tagline") or "").strip()[:200],
        "accent": _clean_hex(raw.get("accent"), "#38BDF8"),
        "default_models": models[:24],
        "updated_at": float(raw.get("updated_at") or time.time()),
    }


def default_policy() -> dict[str, Any]:
    return {
        "delegation_mode": "balanced",  # proactive | balanced | manual
        "default_workers": 2,
        "max_concurrent": 4,
        "write_isolation": "path_lock",  # path_lock | git_worktree
        "custom_rules": "",
    }


def default_config() -> dict[str, Any]:
    """Clean, zero-personal-hardcoding default config for fresh open-source installs."""
    return {
        "schema_version": 5,
        "updated_at": time.time(),
        "policy": default_policy(),
        "ui": default_ui_settings(),
        "capsule": default_capsule_settings(),
        "api_profiles": {},
        "custom_providers": {},
        "providers": {
            "qoder_cn": {
                "binary_path": "",
                "auth_mode": "official",
                "config_dir": str(Path.home() / ".qoder-cn"),
            },
            "codex": {
                "binary_path": "",
                "auth_mode": "config_default",  # config_default | official | api_profile | relay
                "api_profile_id": "",
                "base_url": "",
                "env_key": "",
                "wire_api": "responses",
            },
            "claude_code": {
                "binary_path": "",
                "auth_mode": "official",  # official | api_profile
                "api_profile_id": "",
            },
            "gemini_cli": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "opencode": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "kimi_cli": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "qwen_code": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "cursor_agent": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "copilot_cli": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "codebuddy": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "aider": {
                "binary_path": "",
                "auth_mode": "api_profile",
                "api_profile_id": "",
            },
            "cline_cli": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "goose_cli": {
                "binary_path": "",
                "auth_mode": "api_profile",
                "api_profile_id": "",
            },
            "amp_cli": {
                "binary_path": "",
                "auth_mode": "official",
                "api_profile_id": "",
            },
            "pi_cli": {
                "binary_path": "",
                "auth_mode": "api_profile",
                "api_profile_id": "",
            },
            "openai_compat": {
                "auth_mode": "api_profile",
                "api_profile_id": "",
                "base_url": "",
            },
        },
        "probe_cache": {},
        "profiles": {},
    }


def _safe_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _normalize_policy(raw: Any) -> dict[str, Any]:
    base = default_policy()
    if not isinstance(raw, dict):
        return base
    mode = str(raw.get("delegation_mode") or base["delegation_mode"]).strip().lower()
    if mode not in ("proactive", "balanced", "manual"):
        mode = "balanced"
    max_c = max(1, min(_safe_int(raw.get("max_concurrent"), 4), 8))
    def_w = max(1, min(_safe_int(raw.get("default_workers"), 2), max_c))
    iso = str(raw.get("write_isolation") or base["write_isolation"]).strip().lower()
    if iso not in ("path_lock", "git_worktree"):
        iso = "path_lock"
    custom = str(raw.get("custom_rules") or "").strip()[:1000]
    return {
        "delegation_mode": mode,
        "default_workers": def_w,
        "max_concurrent": max_c,
        "write_isolation": iso,
        "custom_rules": custom,
    }


def normalize_api_profile(aid: str, raw: dict[str, Any]) -> dict[str, Any]:
    proto = str(raw.get("protocol") or "openai").strip().lower()
    if proto not in ("openai", "anthropic", "dual"):
        proto = "openai"
    wire = str(raw.get("wire_api") or "chat").strip().lower()
    if wire not in ("responses", "chat"):
        wire = "chat"
    samples = raw.get("sample_models")
    if not isinstance(samples, list):
        samples = []
    return {
        "id": aid,
        "name": str(raw.get("name") or aid).strip()[:64],
        "preset_id": str(raw.get("preset_id") or "custom").strip()[:32],
        "protocol": proto,
        "base_url": str(raw.get("base_url") or "").strip(),
        "anthropic_base_url": str(raw.get("anthropic_base_url") or "").strip(),
        "wire_api": wire,
        "sample_models": [str(m).strip() for m in samples if str(m).strip()][:20],
        "updated_at": float(raw.get("updated_at") or time.time()),
    }


def _normalize_profile(pid: str, raw: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    provider = str(raw.get("provider") or "qoder_cn").strip()
    model = str(raw.get("model") or "").strip()
    model_display = str(raw.get("model_display") or model or pid).strip()
    facts = get_provider_facts(provider, cfg)
    _, _, accent, supports_write, _, _ = facts

    default_mode = str(raw.get("default_mode") or "read").strip().lower()
    if default_mode not in ("read", "write"):
        default_mode = "read"
    allow_write = bool(raw.get("allow_write", supports_write)) and supports_write
    timeout_sec = max(15, min(_safe_int(raw.get("timeout_sec"), 180), 600))
    max_timeout = max(timeout_sec, min(_safe_int(raw.get("max_timeout_sec"), 420), 900))
    user_rule = str(raw.get("user_rule") if "user_rule" in raw else raw.get("custom_note") or "").strip()[:240]

    return {
        "id": pid,
        "name": str(raw.get("name") or model_display or pid).strip()[:64],
        "provider": provider,
        "model": model,
        "model_display": model_display[:80],
        "reasoning_effort": str(raw.get("reasoning_effort") or "default").strip().lower() or "default",
        "default_mode": default_mode,
        "allow_write": allow_write,
        "write_requires_allowed_paths": bool(raw.get("write_requires_allowed_paths", True)),
        "timeout_sec": timeout_sec,
        "max_timeout_sec": max_timeout,
        "badge": str(raw.get("badge") or f"[{pid[:10]}]").strip()[:18],
        "badge_color": str(raw.get("badge_color") or accent).strip()[:20],
        "user_rule": user_rule,
        "enabled": bool(raw.get("enabled", True)),
    }


def _atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(tmp, path)
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _atomic_write_json(path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
    ensure_config_dir()
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2), mode=mode)


def _merge_defaults(raw: Any) -> dict[str, Any]:
    base = default_config()
    if not isinstance(raw, dict):
        return base
    out = copy.deepcopy(base)
    out["policy"] = _normalize_policy(raw.get("policy"))
    out["ui"] = normalize_ui_settings(raw.get("ui"))
    out["capsule"] = normalize_capsule_settings(raw.get("capsule"))
    if isinstance(raw.get("api_profiles"), dict):
        out["api_profiles"] = {}
        for aid, ap in raw["api_profiles"].items():
            if isinstance(ap, dict) and PROFILE_ID_RE.match(str(aid)):
                out["api_profiles"][str(aid)] = normalize_api_profile(str(aid), ap)
    if isinstance(raw.get("custom_providers"), dict):
        out["custom_providers"] = {}
        for cid, cp in raw["custom_providers"].items():
            scid = str(cid)
            if isinstance(cp, dict) and PROFILE_ID_RE.match(scid) and scid not in PROVIDER_FACTS:
                out["custom_providers"][scid] = normalize_custom_provider(scid, cp)
    if isinstance(raw.get("providers"), dict):
        for pid, cfg in raw["providers"].items():
            if isinstance(cfg, dict):
                out["providers"].setdefault(pid, {}).update(cfg)
    if isinstance(raw.get("probe_cache"), dict):
        out["probe_cache"] = raw["probe_cache"]
    if isinstance(raw.get("profiles"), dict):
        out["profiles"] = {}
        for pid, prof in raw["profiles"].items():
            if isinstance(prof, dict) and PROFILE_ID_RE.match(str(pid)):
                out["profiles"][str(pid)] = _normalize_profile(str(pid), prof, out)
    out["updated_at"] = raw.get("updated_at", time.time())
    return out


def render_plugin_rules(cfg: dict[str, Any]) -> str:
    """Generate compact, objective, prompt-cache-friendly global plugin rules for AGY."""
    policy = _normalize_policy(cfg.get("policy"))
    mode = policy["delegation_mode"]
    def_w = policy["default_workers"]
    max_c = policy["max_concurrent"]
    iso = policy["write_isolation"]
    custom = policy["custom_rules"]

    enabled = [
        p for p in (cfg.get("profiles") or {}).values()
        if isinstance(p, dict) and p.get("enabled")
    ]

    if not enabled:
        return (
            "# SubAgent Hub 外部子代理\n\n"
            "本机已安装 SubAgent Hub 插件，但用户当前未启用任何外部子代理模型，常规任务无需调用 `subagent-hub_hub`。\n"
            "用户可在左侧「SubAgent Hub」页面连接厂商并勾选启用模型。\n"
        )

    mode_desc = {
        "proactive": (
            "委派风格：**主动分工**。遇到新会话下的多文件代码库调研/架构摸底、跨模块排查、大日志或长文档归纳、i18n/配置对照、或可拆分的独立低风险批量子任务时，优先通过 `subagent_batch_read` 并行派给合适的外部子代理以节省主上下文并提速，主控同步推进核心决策；仅简单问答、1~2 个已知小文件读取、涉及敏感凭据或用户明确要求直做时由主控完成。"
        ),
        "balanced": (
            "委派风格：**按需委派**。仅在明显耗时的大范围代码盘点、多文件并行检索、超长文档/日志汇总或批量机械替换时派给外部子代理；普通小改动与核心实现由主控直接完成。"
        ),
        "manual": (
            "委派风格：**仅手动点名**。日常任务不要自动派单；仅当用户明确要求使用子代理或点名下方模型时才调用 `subagent-hub_hub`。"
        ),
    }[mode]

    if iso == "git_worktree":
        iso_desc = (
            "写入隔离：**Git Worktree 隔离写入**（Git 仓库的 `mode=\"write\"` 任务会在独立临时 worktree 中执行，多模型可并行写而不污染主工作区；结束后返回 `diff_stat` 与 `patch_path`，主控验收无误后调 `subagent_apply_patch(job_id)` 合入主目录，或 `subagent_discard_patch(job_id)` 丢弃；只读任务始终直读主工作区）。"
        )
    else:
        iso_desc = (
            "写入隔离：**主工作区路径锁**（写入任务需经用户授权并传入最小 `allowed_paths` 白名单，冲突路径自动加锁防干扰，主控必须核对 `changed_files` 与 `scope_violations`）。"
        )

    lines = [
        "# SubAgent Hub 外部子代理（自动同步）",
        "",
        mode_desc,
        f"并发限制：常规任务建议并行 ≤{def_w} 个子代理，同时运行硬上限 {max_c} 个。",
        iso_desc,
        "",
        "当前已启用的外部子代理（未填专属规则的模型，由你结合模型本身特长与所属 Agent 的客观工具能力自主分配；填写了「用户指定规则」的模型必须优先遵守）：",
    ]

    for p in enabled:
        facts = get_provider_facts(str(p.get("provider") or ""), cfg)
        pname, _, _, _, _, agy_cap_desc = facts
        w_flag = "可限域写" if p.get("allow_write") else "仅只读"
        eff = p.get("reasoning_effort") or "default"
        eff_str = f" · effort:{eff}" if eff != "default" else ""
        model_label = p.get("model_display") or p.get("model")
        rule = (p.get("user_rule") or "").strip()
        if rule:
            rule_part = f"｜**用户指定规则（优先）**：{rule}"
        else:
            rule_part = "｜未设专属规则（由主控结合模型特长与 Agent 能力自主分配）"
        lines.append(
            f"- `{p['id']}`：{pname} / `{model_label}`（{agy_cap_desc}；{w_flag}{eff_str}）{rule_part}"
        )

    lines.extend([
        "",
        "调用方式（MCP 服务名 `subagent-hub_hub`，懒加载时直接用 `call_mcp_tool`）：",
        f"- 并行只读（最多 {max_c} 项）：`subagent_batch_read(jobs=[{{\"profile\":\"<id>\",\"task\":\"短标题+范围+验收\",\"cwd\":\"/abs/project\"}}], wait_sec=90)`",
        "- 单项任务：`subagent_run(profile=\"<id>\", task=\"...\", cwd=\"/abs/project\", mode=\"read\"|\"write\", allowed_paths=[\"...\"], wait_sec=90)`",
        "- 后台回收 / 状态 / 取消：`subagent_wait(job_ids=[...])`、`subagent_status()`、`subagent_cancel(job_id=\"...\")`",
    ])
    if iso == "git_worktree":
        lines.append("- 隔离补丁合入 / 丢弃：`subagent_apply_patch(job_id=\"...\")`、`subagent_discard_patch(job_id=\"...\")`")
    lines.append("- 通用护栏：默认只读；连续失败 2 次触发 300s 熔断时改由主控或换其他可用模型接管，切勿反复重试。")

    if custom:
        lines.extend(["", "用户全局补充规则（优先遵守）：", custom])

    return "\n".join(lines) + "\n"


def sync_plugin_rules(cfg: dict[str, Any]) -> str:
    content = render_plugin_rules(cfg)
    try:
        if not PLUGIN_RULES_PATH.exists() or PLUGIN_RULES_PATH.read_text(encoding="utf-8") != content:
            _atomic_write_text(PLUGIN_RULES_PATH, content, mode=0o644)
    except OSError:
        pass
    return content


def read_config() -> dict[str, Any]:
    ensure_config_dir()
    if not CONFIG_PATH.exists():
        cfg = default_config()
        try:
            _atomic_write_json(CONFIG_PATH, cfg, mode=0o600)
            sync_plugin_rules(cfg)
        except OSError:
            pass
        return cfg
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as fh:
            return _merge_defaults(json.load(fh))
    except Exception:
        return default_config()


def mutate_config(mutator: Callable[[dict[str, Any]], Any]) -> tuple[dict[str, Any], Any]:
    ensure_config_dir()
    with CONFIG_LOCK_PATH.open("a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            cfg = read_config()
            result = mutator(cfg)
            cfg["schema_version"] = 5
            cfg["policy"] = _normalize_policy(cfg.get("policy"))
            cfg["ui"] = normalize_ui_settings(cfg.get("ui"))
            cfg["capsule"] = normalize_capsule_settings(cfg.get("capsule"))
            cfg["updated_at"] = time.time()
            _atomic_write_json(CONFIG_PATH, cfg, mode=0o600)
            sync_plugin_rules(cfg)
            return cfg, result
        finally:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)


def _read_secrets_raw() -> dict[str, str]:
    ensure_config_dir()
    if not SECRETS_PATH.exists():
        return {}
    try:
        with SECRETS_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v}
    except Exception:
        pass
    return {}


def get_provider_secret(provider_id: str) -> str:
    return _read_secrets_raw().get(provider_id, "")


def get_api_profile_secret(api_profile_id: str) -> str:
    return _read_secrets_raw().get(f"api:{api_profile_id}", "")


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "••••"
    return f"{val[:4]}••••{val[-4:]}"


def get_provider_secret_status(provider_id: str) -> dict[str, Any]:
    val = get_provider_secret(provider_id)
    return {"has_api_key": bool(val), "api_key_masked": mask_secret(val)}


def get_api_profile_secret_status(api_profile_id: str) -> dict[str, Any]:
    val = get_api_profile_secret(api_profile_id)
    return {"has_api_key": bool(val), "api_key_masked": mask_secret(val)}


def set_provider_secret(provider_id: str, secret: str | None) -> None:
    ensure_config_dir()
    with CONFIG_LOCK_PATH.open("a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            data = _read_secrets_raw()
            if secret and secret.strip():
                data[provider_id] = secret.strip()
            else:
                data.pop(provider_id, None)
            _atomic_write_json(SECRETS_PATH, data, mode=0o600)
        finally:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)


def set_api_profile_secret(api_profile_id: str, secret: str | None) -> None:
    set_provider_secret(f"api:{api_profile_id}", secret)
