#!/usr/bin/env python3
"""Multi-vendor external agent adapters + unified cc-switch API profile routing."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from config_store import (
    get_api_profile_secret,
    get_api_profile_secret_status,
    get_provider_secret,
    get_provider_secret_status,
)
from platform_utils import (
    extra_bin_dirs,
    find_executable_in_dir,
    prepare_exec_command,
    resolve_explicit_binary,
    split_cli_args,
    subprocess_no_window_kwargs,
    terminate_process_tree_sync,
)


@dataclass
class ProviderMeta:
    id: str
    name: str
    vendor: str
    category: str  # "cli" | "api"
    tagline: str
    accent: str
    badge: str
    binary_candidates: tuple[str, ...] = ()
    default_efforts: tuple[str, ...] = ("none", "low", "medium", "high")
    default_models: tuple[dict[str, str], ...] = ()
    install_command: str = ""
    install_alt_command: str = ""
    install_note: str = ""
    docs_url: str = ""
    install_hint: str = ""
    supports_write: bool = True
    supports_official_login: bool = True
    supports_api_switch: bool = True
    api_protocol_required: str = "openai"  # "openai" | "anthropic" | "any" | "none"
    tier: str = "ready"
    is_custom: bool = False
    custom_spec: dict[str, Any] | None = None


PROVIDERS: dict[str, ProviderMeta] = {
    "qoder_cn": ProviderMeta(
        id="qoder_cn",
        name="Qoder CLI (CN)",
        vendor="Qoder",
        category="cli",
        tagline="阿里 Qoder 中国版 CLI，支持官方账号浏览器登录与 --list-models 动态拉取全部模型。",
        accent="#38BDF8",
        badge="[Qoder]",
        binary_candidates=(str(Path.home() / ".local/bin/qoderclicn"), "qoderclicn"),
        default_efforts=("none", "low", "medium", "high"),
        default_models=(
            {"id": "DeepSeek-Flash", "name": "DeepSeek-Flash"},
            {"id": "Kimi-K3.2-Flash", "name": "Kimi-K3.2-Flash"},
            {"id": "MiniMax-M4", "name": "MiniMax-M4"},
            {"id": "Qwen3.8-Max", "name": "Qwen3.8-Max"},
        ),
        install_command="curl -fsSL https://qoder.com.cn/install | bash",
        install_note="官方独立安装脚本（无需 sudo），自动识别 amd64 / arm64；装完后点击「官方账号浏览器登录」。",
        docs_url="https://qoder.com.cn/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=False,
        api_protocol_required="none",
        tier="verified",
    ),
    "codex": ProviderMeta(
        id="codex",
        name="Codex CLI",
        vendor="OpenAI / Relay",
        category="cli",
        tagline="OpenAI Codex CLI，支持官方 ChatGPT 浏览器登录、跟随 config.toml 或一键切换任意 API 方案。",
        accent="#A78BFA",
        badge="[Codex]",
        binary_candidates=(str(Path.home() / ".local/bin/codex"), "codex"),
        default_efforts=("low", "medium", "high", "xhigh"),
        default_models=(
            {"id": "gpt-6.1-terra", "name": "gpt-6.1-terra"},
            {"id": "gpt-5.4", "name": "gpt-5.4"},
            {"id": "gpt-5.3-codex", "name": "gpt-5.3-codex"},
            {"id": "gpt-5.4-mini", "name": "gpt-5.4-mini"},
        ),
        install_command="npm install -g @openai/codex",
        install_note="需要 Node.js ≥ 18；装完后可使用 ChatGPT 官方登录或绑定 OpenAI 兼容 API 方案。",
        docs_url="https://github.com/openai/codex",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="openai",
        tier="verified",
    ),
    "claude_code": ProviderMeta(
        id="claude_code",
        name="Claude Code",
        vendor="Anthropic",
        category="cli",
        tagline="Anthropic Claude Code CLI，支持官方登录或一键切换任意 Anthropic 兼容 API（如千帆/DeepSeek/百炼/智谱/Kimi/OpenCode）。",
        accent="#FB923C",
        badge="[Claude]",
        binary_candidates=(str(Path.home() / ".local/bin/claude"), "claude"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "claude-sonnet-4-6", "name": "claude-sonnet-4-6"},
            {"id": "claude-haiku-4-5", "name": "claude-haiku-4-5"},
            {"id": "claude-opus-4-6", "name": "claude-opus-4-6"},
        ),
        install_command="npm install -g @anthropic-ai/claude-code",
        install_alt_command="curl -fsSL https://claude.ai/install.sh | bash",
        install_note="需要 Node.js ≥ 18（或用备用原生脚本免 Node 安装）；支持官方登录或切换国内 Anthropic 兼容 API。",
        docs_url="https://docs.anthropic.com/en/docs/claude-code",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="anthropic",
        tier="ready",
    ),
    "gemini_cli": ProviderMeta(
        id="gemini_cli",
        name="Gemini CLI",
        vendor="Google",
        category="cli",
        tagline="Google Gemini CLI，支持 Google 账号浏览器登录或绑定 Gemini API Key。",
        accent="#60A5FA",
        badge="[Gemini]",
        binary_candidates=(str(Path.home() / ".local/bin/gemini"), "gemini"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "gemini-2.5-flash", "name": "gemini-2.5-flash"},
            {"id": "gemini-2.5-pro", "name": "gemini-2.5-pro"},
            {"id": "gemini-2.5-flash-lite", "name": "gemini-2.5-flash-lite"},
        ),
        install_command="npm install -g @google/gemini-cli",
        install_note="需要 Node.js ≥ 20；装完后支持 Google 账号免费登录或填写 Gemini API Key。",
        docs_url="https://github.com/google-gemini/gemini-cli",
        supports_write=False,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="openai",
        tier="ready",
    ),
    "cursor_agent": ProviderMeta(
        id="cursor_agent",
        name="Cursor Agent CLI",
        vendor="Cursor",
        category="cli",
        tagline="Cursor 官方终端代理 CLI（`agent -p`），复用 Cursor 订阅或指定模型进行无头代码分析与编辑。",
        accent="#22D3EE",
        badge="[Cursor]",
        binary_candidates=(str(Path.home() / ".local/bin/agent"), str(Path.home() / ".local/bin/cursor-agent"), "agent", "cursor-agent"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "auto", "name": "auto"},
            {"id": "sonnet-4.5", "name": "sonnet-4.5"},
            {"id": "gpt-5.3-codex", "name": "gpt-5.3-codex"},
        ),
        install_command="curl https://cursor.com/install -fsS | bash",
        install_note="官方独立脚本（无需 sudo），安装到 `~/.local/bin/agent`；装完后点「官方账号浏览器登录」。",
        docs_url="https://cursor.com/cli",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=False,
        api_protocol_required="none",
        tier="ready",
    ),
    "copilot_cli": ProviderMeta(
        id="copilot_cli",
        name="GitHub Copilot CLI",
        vendor="GitHub",
        category="cli",
        tagline="GitHub 官方独立 Copilot CLI（`@github/copilot`），复用 GitHub Copilot 订阅执行非交互任务。",
        accent="#94A3B8",
        badge="[Copilot]",
        binary_candidates=(str(Path.home() / ".local/bin/copilot"), "copilot"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "claude-sonnet-4.5", "name": "claude-sonnet-4.5"},
            {"id": "gpt-5", "name": "gpt-5"},
        ),
        install_command="npm install -g @github/copilot",
        install_alt_command="curl -fsSL https://gh.io/copilot-install | bash",
        install_note="需要 Node.js ≥ 22（或用官方安装脚本）；装完后通过 GitHub 账号登录。",
        docs_url="https://github.com/features/copilot/cli",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=False,
        api_protocol_required="none",
        tier="ready",
    ),
    "opencode": ProviderMeta(
        id="opencode",
        name="OpenCode",
        vendor="OpenCode",
        category="cli",
        tagline="开源多模型 CLI 编码代理，支持官方登录、OpenCode Zen 或切换任意 OpenAI / Anthropic 兼容 API。",
        accent="#34D399",
        badge="[OpenCode]",
        binary_candidates=(str(Path.home() / ".opencode/bin/opencode"), str(Path.home() / ".local/bin/opencode"), "opencode"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "anthropic/claude-sonnet-4-5", "name": "anthropic/claude-sonnet-4-5"},
            {"id": "openai/gpt-5.3-codex", "name": "openai/gpt-5.3-codex"},
        ),
        install_command="curl -fsSL https://opencode.ai/install | bash",
        install_alt_command="npm install -g opencode-ai",
        install_note="官方独立脚本（无需 sudo），支持 75+ 模型提供商与 `opencode models` 自动发现。",
        docs_url="https://opencode.ai/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="ready",
    ),
    "kimi_cli": ProviderMeta(
        id="kimi_cli",
        name="Kimi Code CLI",
        vendor="Moonshot",
        category="cli",
        tagline="月之暗面 Kimi Code CLI，支持官方账号登录或切换 Moonshot / 兼容 API 方案。",
        accent="#2DD4BF",
        badge="[KimiCLI]",
        binary_candidates=(str(Path.home() / ".local/bin/kimi"), "kimi"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "kimi-k2-turbo-preview", "name": "kimi-k2-turbo-preview"},
            {"id": "kimi-k2-thinking", "name": "kimi-k2-thinking"},
        ),
        install_command="curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash",
        install_alt_command="npm install -g @moonshot-ai/kimi-code",
        install_note="推荐官方独立脚本（无需 sudo），或用 npm（需 Node.js ≥ 22）。",
        docs_url="https://code.kimi.com/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="openai",
        tier="ready",
    ),
    "qwen_code": ProviderMeta(
        id="qwen_code",
        name="Qwen Code",
        vendor="Alibaba",
        category="cli",
        tagline="通义千问 Qwen Code CLI，支持官方登录或一键切换阿里云百炼 / 任意 OpenAI 兼容 API。",
        accent="#818CF8",
        badge="[Qwen]",
        binary_candidates=(str(Path.home() / ".local/bin/qwen"), "qwen"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "qwen3-coder-plus", "name": "qwen3-coder-plus"},
            {"id": "qwen3-coder-flash", "name": "qwen3-coder-flash"},
        ),
        install_command="npm install -g @qwen-code/qwen-code",
        install_note="需要 Node.js ≥ 20；装完后支持通义官方登录或绑定阿里云百炼 API。",
        docs_url="https://github.com/QwenLM/qwen-code",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="openai",
        tier="ready",
    ),
    "codebuddy": ProviderMeta(
        id="codebuddy",
        name="CodeBuddy CLI",
        vendor="Tencent",
        category="cli",
        tagline="腾讯 CodeBuddy Code CLI，支持官方登录或接入兼容 API 执行终端代码检索与编辑。",
        accent="#3B82F6",
        badge="[CodeBuddy]",
        binary_candidates=(str(Path.home() / ".local/bin/codebuddy"), "codebuddy"),
        default_efforts=("low", "medium", "high"),
        default_models=(
            {"id": "deepseek-v3", "name": "deepseek-v3"},
            {"id": "hunyuan-turbos", "name": "hunyuan-turbos"},
        ),
        install_command="npm install -g @tencent-ai/codebuddy-code",
        install_alt_command="curl -fsSL https://copilot.tencent.com/cli/install.sh | bash",
        install_note="需要 Node.js ≥ 18.20，或直接使用腾讯官方一键脚本安装。",
        docs_url="https://copilot.tencent.com/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="openai",
        tier="ready",
    ),
    "aider": ProviderMeta(
        id="aider",
        name="Aider",
        vendor="Open-Source",
        category="cli",
        tagline="经典开源终端 AI 结对编程工具，全面兼容 OpenAI / Anthropic / DeepSeek / Ollama 等 API。",
        accent="#4ADE80",
        badge="[Aider]",
        binary_candidates=(str(Path.home() / ".local/bin/aider"), "aider"),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(
            {"id": "openai/deepseek-chat", "name": "openai/deepseek-chat"},
            {"id": "anthropic/claude-sonnet-4-5", "name": "anthropic/claude-sonnet-4-5"},
        ),
        install_command="curl -LsSf https://aider.chat/install.sh | sh",
        install_alt_command="python3 -m pip install -U aider-chat",
        install_note="官方独立安装脚本（自动配置隔离 Python 环境，无需 sudo）；直接配合 API 配置库使用。",
        docs_url="https://aider.chat/",
        supports_write=True,
        supports_official_login=False,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="ready",
    ),
    "cline_cli": ProviderMeta(
        id="cline_cli",
        name="Cline CLI",
        vendor="Cline",
        category="cli",
        tagline="Cline 官方终端无头代理 CLI（`cline --json`），支持官方账号或自定义 API 提供商。",
        accent="#F472B6",
        badge="[Cline]",
        binary_candidates=(str(Path.home() / ".local/bin/cline"), "cline"),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(
            {"id": "claude-sonnet-4-5", "name": "claude-sonnet-4-5"},
            {"id": "deepseek-chat", "name": "deepseek-chat"},
        ),
        install_command="npm install -g cline",
        install_note="需要 Node.js ≥ 18；装完后可运行 `cline auth` 登录或绑定 API 方案。",
        docs_url="https://cline.bot/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="ready",
    ),
    "goose_cli": ProviderMeta(
        id="goose_cli",
        name="Goose CLI",
        vendor="Block / Linux Foundation",
        category="cli",
        tagline="Block 开源、捐赠给 Linux 基金会的本地终端代理（`goose run`），支持多厂商 API 与本机 Ollama。",
        accent="#E2E8F0",
        badge="[Goose]",
        binary_candidates=(str(Path.home() / ".local/bin/goose"), "goose"),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(
            {"id": "gpt-5.4", "name": "gpt-5.4"},
            {"id": "claude-sonnet-4-5", "name": "claude-sonnet-4-5"},
        ),
        install_command="curl -fsSL https://github.com/block/goose/releases/download/stable/download_cli.sh | CONFIGURE=false bash",
        install_note="官方独立脚本（已附带 CONFIGURE=false 非交互参数，无需 sudo）。",
        docs_url="https://block.github.io/goose/",
        supports_write=True,
        supports_official_login=False,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="ready",
    ),
    "amp_cli": ProviderMeta(
        id="amp_cli",
        name="Amp CLI",
        vendor="Sourcegraph",
        category="cli",
        tagline="Sourcegraph Amp 终端编码代理（`amp --execute`），支持官方账号登录执行非交互代码任务。",
        accent="#F97316",
        badge="[Amp]",
        binary_candidates=(str(Path.home() / ".local/bin/amp"), "amp"),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(
            {"id": "amp-default", "name": "Amp Default"},
        ),
        install_command="curl -fsSL https://ampcode.com/install.sh | bash",
        install_alt_command="npm install -g @sourcegraph/amp",
        install_note="官方脚本或 npm 安装；装完后点击「官方账号浏览器登录」。",
        docs_url="https://ampcode.com/",
        supports_write=True,
        supports_official_login=True,
        supports_api_switch=False,
        api_protocol_required="none",
        tier="ready",
    ),
    "pi_cli": ProviderMeta(
        id="pi_cli",
        name="Pi Coding Agent",
        vendor="Pi / Open-Source",
        category="cli",
        tagline="轻量极简开源终端编程代理（`pi --mode json`），内置文件读写与扩展机制，支持多厂商 API。",
        accent="#EC4899",
        badge="[Pi]",
        binary_candidates=(str(Path.home() / ".local/bin/pi"), "pi"),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(
            {"id": "claude-sonnet-4-5", "name": "claude-sonnet-4-5"},
            {"id": "gpt-5.4", "name": "gpt-5.4"},
            {"id": "deepseek-chat", "name": "deepseek-chat"},
        ),
        install_command="npm install -g @mariozechner/pi-coding-agent",
        install_note="需要 Node.js ≥ 20；支持在「API 配置库」中绑定 OpenAI / Anthropic / DeepSeek 等方案或直接使用本机 Pi 配置。",
        docs_url="https://github.com/badlogic/pi-mono",
        supports_write=True,
        supports_official_login=False,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="ready",
    ),
    "openai_compat": ProviderMeta(
        id="openai_compat",
        name="直连 API (免 CLI)",
        vendor="纯文本 HTTP · 无需装软件",
        category="api",
        tagline="不通过任何 CLI 代理，直接用 HTTP 调用 API 配置库中的 OpenAI / Anthropic / 国内 / Ollama 模型（纯文本任务、不读写本地文件）。",
        accent="#FBBF24",
        badge="[API]",
        binary_candidates=(),
        default_efforts=("default", "low", "medium", "high"),
        default_models=(),
        install_note="无需安装任何命令行工具！只需在「API 配置库」填入任意厂商 API Key 并绑定即可使用。",
        supports_write=False,
        supports_official_login=False,
        supports_api_switch=True,
        api_protocol_required="any",
        tier="verified",
    ),
}

PROVIDER_ORDER = (
    "qoder_cn",
    "codex",
    "claude_code",
    "gemini_cli",
    "cursor_agent",
    "copilot_cli",
    "opencode",
    "kimi_cli",
    "qwen_code",
    "codebuddy",
    "aider",
    "cline_cli",
    "goose_cli",
    "amp_cli",
    "pi_cli",
    "openai_compat",
)


def _build_custom_provider_meta(cid: str, raw: dict[str, Any]) -> ProviderMeta:
    binary = str(raw.get("binary") or "").strip()
    cands: list[str] = []
    if binary:
        expanded = os.path.expanduser(binary)
        if os.path.sep not in expanded:
            cands.append(str(Path.home() / ".local" / "bin" / expanded))
        cands.append(expanded)
    models = tuple({"id": m, "name": m} for m in (raw.get("default_models") or []) if str(m).strip())
    short_tag = str(raw.get("name") or cid).strip()[:12]
    return ProviderMeta(
        id=cid,
        name=str(raw.get("name") or cid),
        vendor=str(raw.get("vendor") or "Custom CLI"),
        category="cli",
        tagline=str(raw.get("tagline") or "") or f"用户自定义 CLI Agent（命令: {binary or cid}，模板: {raw.get('args_template') or '-p {prompt}'}）",
        accent=str(raw.get("accent") or "#38BDF8"),
        badge=f"[{short_tag}]",
        binary_candidates=tuple(cands),
        default_efforts=("default", "low", "medium", "high"),
        default_models=models,
        install_command=str(raw.get("install_command") or ""),
        install_note="自定义 Agent 终端安装命令（复制后在终端运行）。" if raw.get("install_command") else "",
        docs_url=str(raw.get("docs_url") or ""),
        supports_write=bool(raw.get("supports_write", True)),
        supports_official_login=bool(raw.get("supports_official_login", False)),
        supports_api_switch=bool(raw.get("supports_api_switch", True)),
        api_protocol_required=str(raw.get("api_protocol_required") or "any"),
        tier="custom",
        is_custom=True,
        custom_spec=dict(raw),
    )


def get_provider_meta(provider_id: str, cfg: dict[str, Any] | None = None) -> ProviderMeta | None:
    if provider_id in PROVIDERS:
        return PROVIDERS[provider_id]
    custom_map = (cfg or {}).get("custom_providers") or {}
    raw = custom_map.get(provider_id)
    if isinstance(raw, dict):
        return _build_custom_provider_meta(provider_id, raw)
    return None


def get_provider_order(cfg: dict[str, Any] | None = None) -> list[str]:
    base = list(PROVIDER_ORDER)
    custom_map = (cfg or {}).get("custom_providers") or {}
    # Insert custom CLI agents right before direct API (openai_compat)
    custom_ids = [cid for cid in custom_map.keys() if cid not in PROVIDERS]
    if "openai_compat" in base:
        idx = base.index("openai_compat")
        return base[:idx] + custom_ids + base[idx:]
    return base + custom_ids


QODER_MODEL_ALIASES: dict[str, str] = {
    "dfmodel": "DeepSeek-Flash",
    "kmodel": "Kimi-K3.2-Flash",
}


_EXTRA_BIN_DIRS = extra_bin_dirs()

_SENSITIVE_ENV_DENY = frozenset({
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "NPM_TOKEN",
    "PYPI_TOKEN",
    "DATABASE_URL",
    "PGPASSWORD",
    "SLACK_BOT_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "DOCKER_PASSWORD",
    "STRIPE_SECRET_KEY",
})


def _build_child_env(provider_id: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _SENSITIVE_ENV_DENY}
    if provider_id != "copilot_cli":
        env.pop("GH_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)
    env.setdefault("NO_COLOR", "1")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def resolve_binary(
    provider_id: str,
    settings: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> str | None:
    meta = get_provider_meta(provider_id, cfg)
    if not meta:
        return None
    custom = str((settings or {}).get("binary_path") or "").strip()
    if custom:
        explicit = resolve_explicit_binary(custom)
        if explicit:
            return explicit
        found = shutil.which(os.path.expanduser(custom))
        if found:
            return found
        return None
    search_dirs = extra_bin_dirs()
    for cand in meta.binary_candidates:
        if os.path.sep in cand or (os.path.altsep and os.path.altsep in cand):
            explicit = resolve_explicit_binary(cand)
            if explicit:
                return explicit
        else:
            found = shutil.which(cand)
            if found:
                return found
            for d in search_dirs:
                hit = find_executable_in_dir(d, cand)
                if hit:
                    return hit
    return None


def resolve_bound_api_profile(
    provider_id: str,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """Return (api_profile_dict, secret_key) if provider currently binds a saved API profile."""
    settings = (cfg.get("providers") or {}).get(provider_id) or {}
    aid = str(settings.get("api_profile_id") or "").strip()
    if not aid:
        return None, ""
    ap = (cfg.get("api_profiles") or {}).get(aid)
    if not isinstance(ap, dict):
        return None, ""
    return ap, get_api_profile_secret(aid)


def _run_cmd_sync(
    cmd: list[str],
    timeout: float = 8.0,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
) -> tuple[int, str, str]:
    exec_cmd = prepare_exec_command(cmd)
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            exec_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=cwd,
            **subprocess_no_window_kwargs(),
        )
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, (out or "").strip(), (err or "").strip()
    except subprocess.TimeoutExpired:
        if proc is not None:
            terminate_process_tree_sync(proc.pid)
            try:
                proc.communicate(timeout=2.0)
            except Exception:
                pass
        return 124, "", f"命令超时 ({timeout}s)"
    except FileNotFoundError:
        return 127, "", f"未找到命令: {cmd[0]}"
    except Exception as exc:
        return 1, "", str(exc)


def _fetch_openai_models_sync(base_url: str, api_key: str = "", timeout: float = 7.0) -> tuple[list[dict[str, str]], str | None]:
    url = base_url.rstrip("/")
    if not url.endswith("/models"):
        url = url + "/models"
    headers = {"Accept": "application/json", "User-Agent": "SubAgent-Hub/1.0"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(400).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        return [], f"HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:
        return [], str(exc)

    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        mid = str(item.get("id") or item.get("name") or "").strip() if isinstance(item, dict) else str(item).strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append({"id": mid, "name": mid})
    return models, None


def _fetch_anthropic_models_sync(base_url: str, api_key: str = "", timeout: float = 7.0) -> tuple[list[dict[str, str]], str | None]:
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        url = url + "/models"
    elif not url.endswith("/v1/models"):
        url = url + "/v1/models"
    headers = {
        "Accept": "application/json",
        "anthropic-version": "2023-06-01",
        "User-Agent": "SubAgent-Hub/1.0",
    }
    if api_key:
        headers["x-api-key"] = api_key
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(400).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        return [], f"HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:
        return [], str(exc)

    items = data.get("data") if isinstance(data, dict) else []
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        mid = str(item.get("id") or "").strip() if isinstance(item, dict) else ""
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append({"id": mid, "name": str(item.get("display_name") or mid)})
    return models, None


async def probe_api_profile(ap: dict[str, Any], api_key: str) -> dict[str, Any]:
    """Probe a single saved API profile (OpenAI or Anthropic) and return discovered models."""
    proto = ap.get("protocol") or "openai"
    base_url = (ap.get("base_url") or "").strip()
    anth_url = (ap.get("anthropic_base_url") or "").strip()
    samples = [{"id": m, "name": m} for m in (ap.get("sample_models") or [])]

    if proto == "anthropic" and not base_url:
        base_url = anth_url

    if proto == "anthropic":
        if not anth_url and not base_url:
            return {"ok": False, "message": "缺少 Anthropic Base URL", "models": samples}
        discovered, err = await asyncio.to_thread(_fetch_anthropic_models_sync, anth_url or base_url, api_key)
    else:
        if not base_url:
            return {"ok": False, "message": "缺少 Base URL", "models": samples}
        discovered, err = await asyncio.to_thread(_fetch_openai_models_sync, base_url, api_key)

    if discovered:
        return {
            "ok": True,
            "connected": True,
            "message": f"已连接 {ap.get('name')}，拉取到 {len(discovered)} 个可用模型",
            "models": _dedupe_models([discovered, samples]),
        }
    if err and ("401" in err or "403" in err or "未提供令牌" in err):
        return {
            "ok": False,
            "connected": False,
            "message": f"{ap.get('name')} 鉴权失败（请检查 API Key）：{err}",
            "models": samples,
        }
    if err and ("404" in err or "405" in err) and (api_key or "localhost" in base_url or "127.0.0.1" in base_url):
        # Some compatible proxies disable /models while chat completions still work
        return {
            "ok": True,
            "connected": True,
            "message": f"已配置 {ap.get('name')}（该服务端未开放 /models 枚举，可直接选用预设或手动输入模型 ID）",
            "models": samples,
        }
    return {
        "ok": False,
        "connected": False,
        "message": f"连接 {ap.get('name')} 失败：{err or '无响应'}",
        "models": samples,
    }


def _read_codex_local_info() -> dict[str, Any]:
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()
    info: dict[str, Any] = {
        "codex_home": str(codex_home),
        "config_exists": False,
        "auth_exists": False,
        "auth_mode": "",
        "has_chatgpt_tokens": False,
        "configured_model": "",
        "configured_effort": "",
        "configured_provider": "",
        "provider_name": "",
        "base_url": "",
        "env_key": "",
        "wire_api": "responses",
        "cached_models": [],
    }
    cfg_path = codex_home / "config.toml"
    if cfg_path.is_file():
        info["config_exists"] = True
        try:
            data = tomllib.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
            info["configured_model"] = str(data.get("model") or "")
            info["configured_effort"] = str(data.get("model_reasoning_effort") or "medium")
            mp = str(data.get("model_provider") or "")
            info["configured_provider"] = mp
            providers_tbl = data.get("model_providers") or {}
            if mp and isinstance(providers_tbl, dict) and isinstance(providers_tbl.get(mp), dict):
                pblk = providers_tbl[mp]
                info["provider_name"] = str(pblk.get("name") or mp)
                info["base_url"] = str(pblk.get("base_url") or "")
                info["env_key"] = str(pblk.get("env_key") or "")
                info["wire_api"] = str(pblk.get("wire_api") or "responses")
        except Exception:
            pass

    auth_path = codex_home / "auth.json"
    if auth_path.is_file():
        info["auth_exists"] = True
        try:
            auth = json.loads(auth_path.read_text(encoding="utf-8", errors="ignore"))
            info["auth_mode"] = str(auth.get("auth_mode") or "")
            tokens = auth.get("tokens")
            info["has_chatgpt_tokens"] = bool(isinstance(tokens, dict) and tokens.get("access_token"))
            info["has_openai_api_key_in_auth"] = bool(auth.get("OPENAI_API_KEY"))
        except Exception:
            pass

    cache_path = codex_home / "models_cache.json"
    if cache_path.is_file():
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8", errors="ignore"))
            models = raw.get("models") if isinstance(raw, dict) else raw
            for m in models or []:
                if isinstance(m, dict) and (m.get("slug") or m.get("id")):
                    slug = str(m.get("slug") or m.get("id"))
                    disp = str(m.get("display_name") or m.get("name") or slug)
                    info["cached_models"].append({"id": slug, "name": disp})
        except Exception:
            pass
    return info


def _dedupe_models(groups: list[list[dict[str, str]]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for grp in groups:
        for item in grp:
            mid = str(item.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            out.append({"id": mid, "name": str(item.get("name") or mid)})
    return out


async def probe_provider(
    provider_id: str,
    full_cfg: dict[str, Any],
    run_live_ping: bool = False,
) -> dict[str, Any]:
    """Detect installation, official/API auth state, available models, and optional live ping."""
    meta = get_provider_meta(provider_id, full_cfg)
    if not meta:
        return {"ok": False, "status": "error", "message": f"未知厂商: {provider_id}"}
    settings = dict((full_cfg.get("providers") or {}).get(provider_id) or {})
    now = time.time()

    # --- 1. Qoder CLI CN ---
    if provider_id == "qoder_cn":
        binary = resolve_binary(provider_id, settings)
        if not binary:
            return {
                "ok": False, "status": "not_installed", "installed": False, "connected": False,
                "binary": "", "version": "", "account": "",
                "message": "未找到 qoderclicn，请先安装 Qoder CLI CN。",
                "models": list(meta.default_models), "tested_at": now,
            }
        _, out_v, _ = await asyncio.to_thread(_run_cmd_sync, [binary, "--version"], 6.0)
        version = out_v.splitlines()[0] if out_v else ""
        qdir = Path(os.path.expanduser(settings.get("config_dir") or str(Path.home() / ".qoder-cn")))
        logged_in = False
        account = ""
        status_file = qdir / ".qoder-app-status.json"
        if status_file.is_file():
            try:
                st = json.loads(status_file.read_text(encoding="utf-8", errors="ignore"))
                logged_in = bool(st.get("logged_in"))
                account = str(st.get("name") or st.get("email") or "")
            except Exception:
                pass
        env = os.environ.copy()
        env["QODER_CONFIG_DIR"] = str(qdir)
        rc_m, out_m, err_m = await asyncio.to_thread(_run_cmd_sync, [binary, "--list-models"], 10.0, env)
        discovered: list[dict[str, str]] = []
        if rc_m == 0 and out_m:
            for ln in out_m.splitlines():
                name = ln.strip()
                if not name or name.upper() == "MODEL" or name.startswith("-") or name in ("Auto", "Fast"):
                    continue
                discovered.append({"id": name, "name": name})
            logged_in = True

        ping_note = ""
        connected = bool(discovered or logged_in)
        if run_live_ping and connected:
            ping_model = "DeepSeek-Flash" if any(m["id"] == "DeepSeek-Flash" for m in discovered) else (discovered[0]["id"] if discovered else "DeepSeek-Flash")
            p_res = await run_quick_ping(provider_id, ping_model, "none", full_cfg)
            connected = bool(p_res.get("ok"))
            ping_note = p_res.get("message") or ""

        models = _dedupe_models([discovered, list(meta.default_models)]) if discovered else list(meta.default_models)
        msg = (
            f"已连接 Qoder CLI CN {version}"
            + (f"（官方账号: {account}）" if account else "")
            + f"，发现 {len(discovered)} 个可用模型"
            if connected
            else f"已检测到 {binary}（{version}），尚未登录：{err_m or '请点击「官方账号浏览器登录」'}"
        )
        if ping_note:
            msg = f"{msg} · {ping_note}"
        return {
            "ok": connected, "status": "connected" if connected else "needs_auth",
            "installed": True, "connected": connected, "binary": binary,
            "version": version, "account": account, "message": msg,
            "models": models, "tested_at": now,
        }

    # --- 2. Codex CLI ---
    if provider_id == "codex":
        binary = resolve_binary(provider_id, settings)
        local = _read_codex_local_info()
        if not binary:
            return {
                "ok": False, "status": "not_installed", "installed": False, "connected": False,
                "binary": "", "version": "", "local_info": local,
                "message": "未找到 codex 命令，请先安装 Codex CLI。",
                "models": list(meta.default_models), "tested_at": now,
            }
        _, out_v, _ = await asyncio.to_thread(_run_cmd_sync, [binary, "--version"], 6.0)
        version = out_v.splitlines()[0] if out_v else ""
        auth_mode = str(settings.get("auth_mode") or "config_default")
        if auth_mode == "openai_auth":
            auth_mode = "official"
        bound_ap, bound_key = resolve_bound_api_profile("codex", full_cfg)
        legacy_secret = get_provider_secret("codex")

        discovered: list[dict[str, str]] = []
        connected = False
        status = "needs_auth"
        account_label = ""
        detail_parts: list[str] = [f"Codex {version}"]

        if auth_mode == "official":
            if local.get("has_chatgpt_tokens") or local.get("has_openai_api_key_in_auth"):
                connected = True
                status = "connected"
                account_label = "ChatGPT 官方登录"
                detail_parts.append("已使用本机 ChatGPT / OpenAI 官方登录态")
            else:
                detail_parts.append("尚未登录官方账号，请点击「官方账号浏览器登录」")
        elif auth_mode == "api_profile":
            if not bound_ap:
                status = "not_configured"
                detail_parts.append("请从下方选择一个已保存的 API 方案，或点「+ 配置 API」新建")
            else:
                account_label = bound_ap.get("name") or bound_ap["id"]
                p_api = await probe_api_profile(bound_ap, bound_key)
                discovered = p_api.get("models") or []
                connected = bool(p_api.get("connected"))
                status = "connected" if connected else "needs_auth"
                detail_parts.append(p_api.get("message") or "")
        elif auth_mode == "relay":
            eff_url = str(settings.get("base_url") or local.get("base_url") or "").strip()
            eff_key = legacy_secret or (os.environ.get(local.get("env_key") or "", "") if local.get("env_key") else "")
            if not eff_url or not eff_key:
                detail_parts.append("中转站缺少 Base URL 或 API Key，建议直接切到「API 方案切换」管理")
            else:
                discovered, err = await asyncio.to_thread(_fetch_openai_models_sync, eff_url, eff_key)
                if discovered:
                    connected = True
                    status = "connected"
                    account_label = eff_url
                    detail_parts.append(f"中转站拉取到 {len(discovered)} 个模型")
                elif err and ("401" in err or "403" in err):
                    detail_parts.append(f"API Key 鉴权失败: {err}")
                else:
                    connected = True
                    status = "connected"
                    account_label = eff_url
                    detail_parts.append("中转站配置已就绪")
        else:  # config_default
            prov = local.get("provider_name") or local.get("configured_provider") or "openai"
            account_label = prov
            env_key_name = str(settings.get("env_key") or local.get("env_key") or "").strip()
            env_key_val = os.environ.get(env_key_name, "") if env_key_name else ""
            eff_key = bound_key or legacy_secret or env_key_val
            eff_url = str(settings.get("base_url") or local.get("base_url") or "").strip()
            if local.get("configured_provider") and local.get("configured_provider") != "openai":
                if eff_key:
                    if eff_url:
                        discovered, err = await asyncio.to_thread(_fetch_openai_models_sync, eff_url, eff_key)
                    else:
                        err = None
                    if discovered:
                        connected = True
                        status = "connected"
                        detail_parts.append(f"跟随 config.toml（{prov}），拉取到 {len(discovered)} 个模型")
                    elif err and ("401" in err or "403" in err):
                        detail_parts.append(f"{prov} API Key 鉴权失败: {err}")
                    else:
                        connected = True
                        status = "connected"
                        detail_parts.append(f"跟随 config.toml（{prov}），Key 已就绪")
                else:
                    detail_parts.append(
                        f"config.toml 指向 {prov}，未读到环境变量 `{env_key_name}`；可切换到「API 方案」或「官方登录」"
                    )
            else:
                if local.get("has_chatgpt_tokens") or os.environ.get("OPENAI_API_KEY") or eff_key:
                    connected = True
                    status = "connected"
                    detail_parts.append("使用本机默认 Codex 登录态")
                else:
                    detail_parts.append("未检测到登录态，请点击「官方账号浏览器登录」或切换 API 方案")

        configured_list = [{"id": local["configured_model"], "name": local["configured_model"]}] if local.get("configured_model") else []
        models = _dedupe_models([configured_list, discovered, local.get("cached_models") or [], list(meta.default_models)])

        if run_live_ping and connected:
            ping_model = local.get("configured_model") or (models[0]["id"] if models else "gpt-5.4")
            p_res = await run_quick_ping(provider_id, ping_model, "low", full_cfg)
            connected = bool(p_res.get("ok"))
            status = "connected" if connected else "needs_auth"
            if p_res.get("message"):
                detail_parts.append(p_res["message"])

        return {
            "ok": connected, "status": status, "installed": True, "connected": connected,
            "binary": binary, "version": version, "account": account_label,
            "local_info": {
                "configured_provider": local.get("configured_provider"),
                "provider_name": local.get("provider_name"),
                "configured_model": local.get("configured_model"),
                "base_url": local.get("base_url"),
                "env_key": local.get("env_key"),
                "has_chatgpt_tokens": bool(local.get("has_chatgpt_tokens")),
            },
            "message": " · ".join(p for p in detail_parts if p),
            "models": models, "tested_at": now,
        }

    # --- 3. Direct HTTP API (No CLI) ---
    if provider_id == "openai_compat":
        bound_ap, bound_key = resolve_bound_api_profile("openai_compat", full_cfg)
        if not bound_ap:
            # Clean neutral unconfigured state (NO scary 401 yellow warning!)
            return {
                "ok": False, "status": "not_configured", "installed": True, "connected": False,
                "account": "",
                "message": "尚未选择 API 方案。点击「选择 / 配置 API」即可从 OpenAI、Anthropic、DeepSeek、百度千帆、OpenCode、Ollama 或自定义中转站中一键启用。",
                "models": [], "tested_at": now,
            }
        p_api = await probe_api_profile(bound_ap, bound_key)
        connected = bool(p_api.get("connected"))
        msg = p_api.get("message") or ""
        models = p_api.get("models") or []
        if run_live_ping and connected and models:
            p_res = await run_quick_ping(provider_id, models[0]["id"], "default", full_cfg)
            connected = bool(p_res.get("ok"))
            if p_res.get("message"):
                msg = f"{msg} · {p_res['message']}"
        return {
            "ok": connected,
            "status": "connected" if connected else "needs_auth",
            "installed": True,
            "connected": connected,
            "account": bound_ap.get("name") or bound_ap["id"],
            "message": msg,
            "models": models,
            "tested_at": now,
        }

    # --- 4. Other CLI Agents (including Pi & Custom Agents) ---
    binary = resolve_binary(provider_id, settings, full_cfg)
    if not binary:
        hint_bin = meta.binary_candidates[-1] if meta.binary_candidates else provider_id
        return {
            "ok": False, "status": "not_installed", "installed": False, "connected": False,
            "binary": "", "version": "",
            "message": f"本机未检测到 `{hint_bin}` 命令。可复制下方安装命令到终端下载安装，或检查命令路径。",
            "models": list(meta.default_models), "tested_at": now,
        }
    _, out_v, _ = await asyncio.to_thread(_run_cmd_sync, [binary, "--version"], 6.0)
    version = out_v.splitlines()[0] if out_v else "installed"
    default_auth = "official" if meta.supports_official_login else ("api_profile" if meta.supports_api_switch else "official")
    auth_mode = str(settings.get("auth_mode") or default_auth)
    bound_ap, bound_key = resolve_bound_api_profile(provider_id, full_cfg)
    discovered: list[dict[str, str]] = []
    connected = True
    status = "connected"
    account = "官方账号" if meta.supports_official_login else "本机配置"
    msg = f"已检测到 {meta.name}（{version}），当前为{account}模式。"

    if auth_mode == "api_profile" and meta.supports_api_switch:
        if not bound_ap:
            if meta.is_custom or provider_id in ("pi_cli", "aider", "goose_cli"):
                # Many open-source CLIs work with their own local config even without binding an API profile
                connected = True
                status = "connected"
                account = "本机默认配置"
                msg = f"已检测到 {meta.name}（{version}），未绑定 API 方案时将使用本机默认环境变量/配置；也可绑定 API 方案一键切换。"
            else:
                connected = False
                status = "not_configured"
                account = "未绑定 API"
                msg = f"已检测到 {meta.name}（{version}），请从下方选择一个 API 方案或切回官方账号登录。"
        else:
            account = bound_ap.get("name") or bound_ap["id"]
            p_api = await probe_api_profile(bound_ap, bound_key)
            discovered = p_api.get("models") or []
            connected = bool(p_api.get("connected"))
            status = "connected" if connected else "needs_auth"
            msg = f"{meta.name}（{version}）已切换至 API 方案「{account}」· {p_api.get('message', '')}"
    elif provider_id == "opencode":
        rc_m, out_m, _ = await asyncio.to_thread(_run_cmd_sync, [binary, "models"], 8.0)
        if rc_m == 0 and out_m:
            for ln in out_m.splitlines():
                s = ln.strip()
                if s and "/" in s:
                    discovered.append({"id": s, "name": s})

    models = _dedupe_models([discovered, list(meta.default_models)])
    if run_live_ping and connected:
        ping_model = models[0]["id"] if models else ""
        p_res = await run_quick_ping(provider_id, ping_model, "default", full_cfg)
        connected = bool(p_res.get("ok"))
        status = "connected" if connected else "needs_auth"
        if p_res.get("message"):
            msg = f"{msg} · {p_res['message']}"
    return {
        "ok": connected, "status": status, "installed": True, "connected": connected,
        "binary": binary, "version": version, "account": account,
        "message": msg, "models": models, "tested_at": now,
    }


def build_subprocess_invocation(
    provider_id: str,
    model: str,
    effort: str,
    mode: str,
    prompt: str,
    cwd: str,
    full_cfg: dict[str, Any],
) -> tuple[list[str], dict[str, str], str | None]:
    """Return (cmd, env, error_message) for CLI-based providers using official or cc-switch API auth."""
    settings = dict((full_cfg.get("providers") or {}).get(provider_id) or {})
    binary = resolve_binary(provider_id, settings, full_cfg)
    if not binary:
        return [], {}, f"未找到 {provider_id} 可执行文件，请在 SubAgent Hub 中检查连接状态。"

    env = _build_child_env(provider_id)
    auth_mode = str(settings.get("auth_mode") or ("config_default" if provider_id == "codex" else "official"))
    bound_ap, bound_key = resolve_bound_api_profile(provider_id, full_cfg)
    legacy_secret = get_provider_secret(provider_id)

    if provider_id == "qoder_cn":
        qdir = os.path.expanduser(str(settings.get("config_dir") or str(Path.home() / ".qoder-cn")))
        env["QODER_CONFIG_DIR"] = qdir
        tools = ["Read", "Glob", "Grep"]
        if mode == "write":
            tools.extend(["Write", "Edit"])
        cmd = [
            binary,
            "--no-session-persistence",
            "-m", model,
            "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}',
            "--permission-mode", "accept_edits" if mode == "write" else "default",
            "--tools", *tools,
            "--output-format", "stream-json",
            "-p", prompt,
        ]
        if effort and effort != "default":
            cmd[4:4] = ["--reasoning-effort", effort]
        return cmd, env, None

    if provider_id == "codex":
        local = _read_codex_local_info()
        sandbox = "workspace-write" if mode == "write" else "read-only"
        cmd = [
            binary,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--no-subagents",
            "--json",
            "-C", cwd,
            "-s", sandbox,
            "-c", 'approval_policy="never"',
            "-c", "mcp_servers={}",
        ]
        if model:
            cmd.extend(["-m", model])
        if effort and effort not in ("none", "default"):
            cmd.extend(["-c", f"model_reasoning_effort={json.dumps(effort)}"])

        if auth_mode in ("official", "openai_auth"):
            cmd.extend(["-c", 'model_provider="openai"'])
        elif auth_mode == "api_profile":
            if not bound_ap:
                return [], {}, "Codex 当前未绑定 API 方案，请在 SubAgent Hub 中选择一个 API 方案。"
            base_url = str(bound_ap.get("base_url") or "").strip()
            wire_api = str(bound_ap.get("wire_api") or "responses").strip()
            if not base_url:
                return [], {}, f"API 方案「{bound_ap.get('name')}」缺少 OpenAI Base URL。"
            if bound_key:
                env["SUBAGENT_HUB_CODEX_KEY"] = bound_key
            elif "localhost" in base_url or "127.0.0.1" in base_url:
                env["SUBAGENT_HUB_CODEX_KEY"] = "local-no-key"
            else:
                return [], {}, f"API 方案「{bound_ap.get('name')}」缺少 API Key。"
            cmd.extend([
                "-c", 'model_provider="subagent_hub_api"',
                "-c", f"model_providers.subagent_hub_api.name={json.dumps(str(bound_ap.get('name') or 'SubAgentHubAPI'))}",
                "-c", f"model_providers.subagent_hub_api.base_url={json.dumps(base_url)}",
                "-c", 'model_providers.subagent_hub_api.env_key="SUBAGENT_HUB_CODEX_KEY"',
                "-c", f"model_providers.subagent_hub_api.wire_api={json.dumps(wire_api)}",
            ])
        elif auth_mode == "relay":
            base_url = str(settings.get("base_url") or local.get("base_url") or "").strip()
            wire_api = str(settings.get("wire_api") or local.get("wire_api") or "responses").strip()
            eff_key = bound_key or legacy_secret or (os.environ.get(local.get("env_key") or "", "") if local.get("env_key") else "")
            if not base_url or not eff_key:
                return [], {}, "Codex 中转配置不完整，请在 SubAgent Hub 中重新选择 API 方案。"
            env["SUBAGENT_HUB_CODEX_KEY"] = eff_key
            cmd.extend([
                "-c", 'model_provider="subagent_hub_relay"',
                "-c", 'model_providers.subagent_hub_relay.name="SubAgentHubRelay"',
                "-c", f"model_providers.subagent_hub_relay.base_url={json.dumps(base_url)}",
                "-c", 'model_providers.subagent_hub_relay.env_key="SUBAGENT_HUB_CODEX_KEY"',
                "-c", f"model_providers.subagent_hub_relay.wire_api={json.dumps(wire_api)}",
            ])
        else:  # config_default
            env_key_name = str(settings.get("env_key") or local.get("env_key") or "").strip()
            eff_key = bound_key or legacy_secret
            if env_key_name and eff_key:
                env[env_key_name] = eff_key

        cmd.append(prompt)
        return cmd, env, None

    if provider_id == "claude_code":
        if auth_mode == "api_profile":
            if not bound_ap:
                return [], {}, "Claude Code 当前未绑定 API 方案，请在 SubAgent Hub 中选择一个 Anthropic 兼容 API 方案。"
            anth_url = str(bound_ap.get("anthropic_base_url") or bound_ap.get("base_url") or "").strip()
            if anth_url:
                env["ANTHROPIC_BASE_URL"] = anth_url
            if bound_key:
                env["ANTHROPIC_API_KEY"] = bound_key
                env["ANTHROPIC_AUTH_TOKEN"] = bound_key
        elif legacy_secret:
            env["ANTHROPIC_API_KEY"] = legacy_secret
        tools = "Read,Glob,Grep" if mode == "read" else "Read,Glob,Grep,Edit,Write"
        cmd = [
            binary,
            "-p", prompt,
            "--output-format", "stream-json",
            "--verbose",
            "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}',
            "--tools", tools,
            "--permission-mode", "acceptEdits" if mode == "write" else "default",
        ]
        if model:
            cmd.extend(["--model", model])
        return cmd, env, None

    if provider_id == "gemini_cli":
        if auth_mode == "api_profile" and bound_key:
            env["GEMINI_API_KEY"] = bound_key
        elif legacy_secret:
            env["GEMINI_API_KEY"] = legacy_secret
        cmd = [binary, "-o", "stream-json", "-p", prompt]
        if model:
            cmd[1:1] = ["-m", model]
        return cmd, env, None

    if provider_id == "opencode":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_ap.get("anthropic_base_url"):
                env["ANTHROPIC_BASE_URL"] = bound_ap["anthropic_base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
                env["OPENCODE_API_KEY"] = bound_key
        cmd = [binary, "run", "--format", "json"]
        if model:
            cmd.extend(["-m", model])
        cmd.append(prompt)
        return cmd, env, None

    if provider_id == "kimi_cli":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
                env["KIMI_BASE_URL"] = bound_ap["base_url"]
            if bound_key:
                env["MOONSHOT_API_KEY"] = bound_key
                env["KIMI_API_KEY"] = bound_key
        elif legacy_secret:
            env["MOONSHOT_API_KEY"] = legacy_secret
        cmd = [binary, "--print", "--output-format", "stream-json"]
        if model:
            cmd.extend(["-m", model])
        cmd.extend(["-p", prompt])
        return cmd, env, None

    if provider_id == "qwen_code":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_key:
                env["DASHSCOPE_API_KEY"] = bound_key
                env["OPENAI_API_KEY"] = bound_key
        elif legacy_secret:
            env["DASHSCOPE_API_KEY"] = legacy_secret
        cmd = [binary, "--output-format", "stream-json", "-p", prompt]
        if model:
            cmd[1:1] = ["-m", model]
        return cmd, env, None

    if provider_id == "cursor_agent":
        cmd = [binary, "-p", prompt, "--output-format", "json"]
        if mode == "write":
            cmd.append("--force")
        if model and model != "auto":
            cmd.extend(["--model", model])
        return cmd, env, None

    if provider_id == "copilot_cli":
        cmd = [binary, "-sp", prompt]
        if model:
            cmd.extend(["--model", model])
        return cmd, env, None

    if provider_id == "codebuddy":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
        cmd = [binary, "-p", prompt, "--output-format", "stream-json"]
        if model:
            cmd.extend(["-m", model])
        return cmd, env, None

    if provider_id == "aider":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_API_BASE"] = bound_ap["base_url"]
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_ap.get("anthropic_base_url"):
                env["ANTHROPIC_BASE_URL"] = bound_ap["anthropic_base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
        cmd = [binary, "--no-auto-commits", "--yes-always", "--message", prompt]
        if model:
            cmd[1:1] = ["--model", model]
        return cmd, env, None

    if provider_id == "cline_cli":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
        cmd = [binary, "--json"]
        if mode == "write":
            cmd.extend(["--auto-approve", "true"])
        cmd.append(prompt)
        return cmd, env, None

    if provider_id == "goose_cli":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_HOST"] = bound_ap["base_url"]
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
        cmd = [binary, "run", "--text", prompt]
        if model:
            cmd.extend(["--model", model])
        return cmd, env, None

    if provider_id == "amp_cli":
        cmd = [binary, "--execute", prompt]
        return cmd, env, None

    if provider_id == "pi_cli":
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
            if bound_ap.get("anthropic_base_url"):
                env["ANTHROPIC_BASE_URL"] = bound_ap["anthropic_base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
        cmd = [binary, "--mode", "json"]
        if model:
            cmd.extend(["--model", model])
        cmd.append(prompt)
        return cmd, env, None

    # User-defined Custom CLI Agents
    meta = get_provider_meta(provider_id, full_cfg)
    if meta and meta.is_custom and meta.custom_spec:
        spec = meta.custom_spec
        if auth_mode == "api_profile" and bound_ap:
            if bound_ap.get("base_url"):
                env["OPENAI_BASE_URL"] = bound_ap["base_url"]
                env["OPENAI_API_BASE"] = bound_ap["base_url"]
            if bound_ap.get("anthropic_base_url"):
                env["ANTHROPIC_BASE_URL"] = bound_ap["anthropic_base_url"]
            if bound_key:
                env["OPENAI_API_KEY"] = bound_key
                env["ANTHROPIC_API_KEY"] = bound_key
        tmpl = str(spec.get("args_template") or "-p {prompt}").strip()
        try:
            raw_parts = split_cli_args(tmpl)
        except ValueError as exc:
            return [], {}, f"自定义 Agent 参数模板语法错误: {exc}"

        model_flag = str(spec.get("model_flag") or "").strip()
        has_model_ph = any("{model}" in part for part in raw_parts)
        has_prompt_ph = any("{prompt}" in part for part in raw_parts)

        cmd = [binary]
        if model and model_flag and not has_model_ph:
            cmd.extend(split_cli_args(model_flag))
            cmd.append(model)
        if mode == "write" and str(spec.get("write_args") or "").strip():
            try:
                cmd.extend(split_cli_args(str(spec["write_args"])))
            except ValueError:
                pass
        for part in raw_parts:
            if part == "{prompt}":
                cmd.append(prompt)
            elif part == "{model}":
                if model:
                    cmd.append(model)
            elif part == "{cwd}":
                cmd.append(cwd)
            else:
                replaced = part.replace("{prompt}", prompt).replace("{model}", model or "").replace("{cwd}", cwd)
                if replaced:
                    cmd.append(replaced)
        if not has_prompt_ph:
            cmd.append(prompt)
        return cmd, env, None

    return [], {}, f"不支持子进程执行的厂商: {provider_id}"


def run_direct_api_chat_sync(
    ap: dict[str, Any],
    api_key: str,
    model: str,
    prompt: str,
    timeout: float = 90.0,
) -> tuple[bool, str, str | None, dict[str, Any]]:
    """Execute a direct HTTP request against OpenAI-compatible OR Anthropic-compatible API."""
    empty_usage: dict[str, Any] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 0,
        "credits": 0.0,
        "cost_usd": 0.0,
    }
    proto = ap.get("protocol") or "openai"
    if proto == "anthropic":
        base = (ap.get("anthropic_base_url") or ap.get("base_url") or "").rstrip("/")
        if not base:
            return False, "缺少 Anthropic Base URL", None, empty_usage
        url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        body = json.dumps({
            "model": model,
            "max_tokens": 2048,
            "system": "You are a concise, precise assistant sub-agent. Follow constraints strictly.",
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "anthropic-version": "2023-06-01",
            "User-Agent": "SubAgent-Hub/1.0",
        }
        if api_key:
            headers["x-api-key"] = api_key
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
            blocks = data.get("content") or []
            text = "\n".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
            u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            in_tok = int(u.get("input_tokens") or 0)
            out_tok = int(u.get("output_tokens") or 0)
            cr_tok = int(u.get("cache_read_input_tokens") or 0)
            cw_tok = int(u.get("cache_creation_input_tokens") or 0)
            usage = {
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cache_read_tokens": cr_tok,
                "cache_write_tokens": cw_tok,
                "total_tokens": in_tok + out_tok + cr_tok + cw_tok,
                "credits": 0.0,
                "cost_usd": 0.0,
            }
            return bool(text), text or "Anthropic API 返回空内容", str(data.get("model") or model), usage
        except urllib.error.HTTPError as exc:
            err_body = exc.read(400).decode("utf-8", errors="replace").strip() if hasattr(exc, "read") else ""
            return False, f"HTTP {exc.code}: {err_body or exc.reason}", None, empty_usage
        except Exception as exc:
            return False, str(exc), None, empty_usage

    # OpenAI Chat Completions
    base = (ap.get("base_url") or "").rstrip("/")
    if not base:
        return False, "缺少 OpenAI Base URL", None, empty_usage
    url = base if base.endswith("/chat/completions") else (base + "/chat/completions")
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise, precise assistant sub-agent. Follow constraints strictly."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "SubAgent-Hub/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
        choices = data.get("choices") or []
        if not choices:
            return False, f"API 未返回 choices: {raw[:240]}", None, empty_usage
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        in_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        out_tok = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        ptd = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
        cr_tok = int(ptd.get("cached_tokens") or u.get("cached_tokens") or 0)
        tot_tok = int(u.get("total_tokens") or (in_tok + out_tok))
        usage = {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cache_read_tokens": cr_tok,
            "cache_write_tokens": 0,
            "total_tokens": tot_tok,
            "credits": 0.0,
            "cost_usd": 0.0,
        }
        return True, content, str(data.get("model") or model), usage
    except urllib.error.HTTPError as exc:
        err_body = exc.read(400).decode("utf-8", errors="replace").strip() if hasattr(exc, "read") else ""
        return False, f"HTTP {exc.code}: {err_body or exc.reason}", None, empty_usage
    except Exception as exc:
        return False, str(exc), None, empty_usage


async def run_quick_ping(
    provider_id: str,
    model: str,
    effort: str,
    full_cfg: dict[str, Any],
) -> dict[str, Any]:
    """Run a tiny real round-trip PONG ping to confirm end-to-end connectivity."""
    t0 = time.monotonic()
    if provider_id == "openai_compat":
        ap, api_key = resolve_bound_api_profile("openai_compat", full_cfg)
        if not ap:
            return {"ok": False, "message": "未绑定 API 方案，请先选择一个 API 方案"}
        ok, text, obs, _usage = await asyncio.to_thread(
            run_direct_api_chat_sync, ap, api_key, model, "Reply with exactly: PONG", 25.0
        )
        ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": ok, "latency_ms": ms, "observed_model": obs or model, "reply": text[:120],
            "message": f"连通测试通过 ({ms}ms): {text[:40]}" if ok else f"连通测试失败: {text[:160]}",
        }

    tmp_cwd = tempfile.gettempdir()
    cmd, env, err = build_subprocess_invocation(
        provider_id, model, effort, "read", "Reply with exactly: PONG", tmp_cwd, full_cfg
    )
    if err:
        return {"ok": False, "message": err}

    if provider_id == "qoder_cn" and "--tools" in cmd:
        idx = cmd.index("--tools")
        end_idx = cmd.index("--output-format")
        cmd[idx + 1 : end_idx] = [""]

    rc, out, stderr = await asyncio.to_thread(_run_cmd_sync, cmd, 30.0, env, tmp_cwd)
    ms = int((time.monotonic() - t0) * 1000)
    reply = ""
    fatal_err = ""
    observed = model

    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            if not reply and not line.startswith("WARNING:"):
                reply = line
            continue
        if not isinstance(ev, dict):
            continue
        et = ev.get("type")
        if et == "result":
            if ev.get("is_error"):
                fatal_err = str(ev.get("result") or "error")
            elif isinstance(ev.get("result"), str):
                reply = ev["result"].strip()
        elif et == "assistant":
            mobj = ev.get("message") or {}
            if isinstance(mobj, dict):
                if mobj.get("model"):
                    observed = str(mobj["model"])
                for blk in mobj.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "text":
                        reply = str(blk.get("text") or "").strip()
        elif et == "item.completed":
            item = ev.get("item") or {}
            if isinstance(item, dict) and item.get("type") == "agent_message":
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    reply = txt.strip()
        elif et in ("message_end", "turn_end", "agent_end"):
            mobj = ev.get("message") or {}
            if isinstance(mobj, dict):
                for blk in mobj.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                        reply = str(blk["text"]).strip()
        elif et in ("text", "message", "content"):
            txt = str(ev.get("text") or ev.get("content") or (ev.get("part") or {}).get("text") or "").strip()
            if txt:
                reply = txt
        elif et == "turn.failed":
            err_o = ev.get("error") or {}
            fatal_err = str(err_o.get("message") if isinstance(err_o, dict) else err_o)
        elif et == "error" and ev.get("message"):
            fatal_err = str(ev["message"])

    if rc == 0 and reply and not fatal_err:
        return {
            "ok": True, "latency_ms": ms, "observed_model": observed, "reply": reply[:120],
            "message": f"连通测试通过 ({ms}ms): {reply[:40]}",
        }
    err_msg = fatal_err or (stderr.splitlines()[-1] if stderr else "") or f"退出码 {rc}"
    return {
        "ok": False, "latency_ms": ms, "observed_model": observed,
        "message": f"连通测试失败 ({ms}ms): {err_msg[:180]}",
    }


def serialize_provider_card(provider_id: str, cfg: dict[str, Any]) -> dict[str, Any]:
    meta = get_provider_meta(provider_id, cfg)
    assert meta is not None
    settings = dict((cfg.get("providers") or {}).get(provider_id) or {})
    probe = dict((cfg.get("probe_cache") or {}).get(provider_id) or {})
    secret_info = get_provider_secret_status(provider_id)
    models = probe.get("models") if isinstance(probe.get("models"), list) and probe.get("models") else list(meta.default_models)
    return {
        "id": meta.id,
        "name": meta.name,
        "vendor": meta.vendor,
        "category": meta.category,
        "tagline": meta.tagline,
        "accent": meta.accent,
        "badge": meta.badge,
        "tier": meta.tier,
        "is_custom": meta.is_custom,
        "custom_spec": meta.custom_spec,
        "install_command": meta.install_command,
        "install_alt_command": meta.install_alt_command,
        "install_note": meta.install_note,
        "docs_url": meta.docs_url,
        "install_hint": meta.install_hint or meta.install_note,
        "supports_write": meta.supports_write,
        "supports_official_login": meta.supports_official_login,
        "supports_api_switch": meta.supports_api_switch,
        "api_protocol_required": meta.api_protocol_required,
        "default_efforts": list(meta.default_efforts),
        "settings": settings,
        "secret": secret_info,
        "probe": probe,
        "models": models,
    }


def serialize_api_profiles(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for aid, ap in (cfg.get("api_profiles") or {}).items():
        if not isinstance(ap, dict):
            continue
        item = dict(ap)
        item["secret"] = get_api_profile_secret_status(aid)
        out.append(item)
    return out
