#!/usr/bin/env python3
"""Terminal CLI helper to register, list, or remove custom CLI Agents in SubAgent Hub.

Examples:
  subagent-hub-add "pi"
  subagent-hub-add "/usr/local/bin/my-agent" --name "My Agent" --args "--mode json {prompt}"
  subagent-hub-add                    # interactive wizard
  subagent-hub-add --list
  subagent-hub-add --remove custom-my-agent
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = PLUGIN_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from config_store import (  # noqa: E402
    PROFILE_ID_RE,
    make_custom_provider_id,
    mutate_config,
    normalize_custom_provider,
    read_config,
)
from platform_utils import (  # noqa: E402
    extra_bin_dirs,
    find_executable_in_dir,
    prepare_exec_command,
    resolve_explicit_binary,
    split_cli_args,
    subprocess_no_window_kwargs,
)
from providers import PROVIDERS, probe_provider  # noqa: E402


def _resolve_cli(binary: str) -> str | None:
    b = binary.strip()
    if not b:
        return None
    exp = os.path.expanduser(b)
    if os.path.sep in exp or (os.path.altsep and os.path.altsep in exp):
        return resolve_explicit_binary(exp)
    found = shutil.which(exp)
    if found:
        return found
    for d in extra_bin_dirs():
        hit = find_executable_in_dir(d, exp)
        if hit:
            return hit
    return None


def _sniff_cli_defaults(binary_path: str) -> dict[str, Any]:
    """Run `<binary> --help` (safely, read-only) to guess sensible invocation flags."""
    res: dict[str, Any] = {
        "args_template": "-p {prompt}",
        "model_flag": "-m",
        "output_format": "auto",
        "login_command": "",
    }
    try:
        proc = subprocess.run(
            prepare_exec_command([binary_path, "--help"]),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.5,
            **subprocess_no_window_kwargs(),
        )
        help_txt = ((proc.stdout or "") + "\n" + (proc.stderr or "")).lower()
    except Exception:
        return res

    if "--mode" in help_txt and "json" in help_txt:
        res["args_template"] = "--mode json {prompt}"
        res["output_format"] = "stream_json"
    elif "--output-format" in help_txt and "stream-json" in help_txt:
        res["args_template"] = "-p {prompt} --output-format stream-json"
        res["output_format"] = "stream_json"
    elif "--output-format" in help_txt and "json" in help_txt:
        res["args_template"] = "-p {prompt} --output-format json"
        res["output_format"] = "stream_json"
    elif "--print" in help_txt:
        res["args_template"] = "--print {prompt}"
    elif "exec" in help_txt and "--json" in help_txt:
        res["args_template"] = "exec --json {prompt}"
        res["output_format"] = "stream_json"
    elif "-p," in help_txt or " -p " in help_txt or "--prompt" in help_txt:
        res["args_template"] = "-p {prompt}"

    if "--model" in help_txt:
        res["model_flag"] = "--model"
    elif " -m," in help_txt or " -m " in help_txt:
        res["model_flag"] = "-m"
    else:
        res["model_flag"] = ""

    if "\n  login" in help_txt or " auth login" in help_txt:
        res["login_command"] = "auth login" if "auth login" in help_txt else "login"
    return res


def _prompt_interactive(binary_arg: str) -> dict[str, Any]:
    print("=== SubAgent Hub · 终端添加自定义 Agent ===")
    binary = binary_arg.strip()
    while not binary:
        try:
            binary = input("1) 请输入 Agent 命令名或绝对路径（例如 pi / droid / /usr/local/bin/mycli）: ").strip()
        except EOFError:
            print("已取消：未输入 Agent 命令。", file=sys.stderr)
            sys.exit(1)

    resolved = _resolve_cli(binary)
    guessed = _sniff_cli_defaults(resolved) if resolved else {
        "args_template": "-p {prompt}",
        "model_flag": "-m",
        "output_format": "auto",
        "login_command": "",
    }
    if resolved:
        print(f"   ✓ 已检测到可执行文件: {resolved}")
        print(f"   ✓ 自动推测调用模板: {guessed['args_template']}  (模型参数: {guessed['model_flag'] or '无'})")
    else:
        print(f"   ! 当前 PATH 中尚未找到 `{binary}`（仍可先注册，装完后在 SubAgent Hub 刷新即可）")

    default_name = Path(binary).stem.replace("-", " ").replace("_", " ").title() or binary
    try:
        name = input(f"2) 显示名称 [默认: {default_name}]: ").strip() or default_name
        args_t = input(f"3) 调用参数模板 [默认: {guessed['args_template']}]: ").strip() or guessed["args_template"]
        m_flag = input(f"4) 模型参数标志（留空省略） [默认: {guessed['model_flag'] or '无'}]: ").strip()
        if not m_flag:
            m_flag = guessed["model_flag"]
        models = input("5) 默认模型 ID（逗号分隔，可留空稍后在页面填）: ").strip()
    except EOFError:
        name, args_t, m_flag, models = default_name, guessed["args_template"], guessed["model_flag"], ""

    return {
        "name": name,
        "binary": binary,
        "args_template": args_t,
        "model_flag": m_flag,
        "output_format": guessed["output_format"],
        "login_command": guessed["login_command"],
        "default_models": models,
    }


def _cmd_list() -> int:
    cfg = read_config()
    customs = cfg.get("custom_providers") or {}
    if not customs:
        print("当前暂无自定义 Agent。")
        return 0
    print(f"已添加的自定义 Agent（{len(customs)}）：")
    for cid, spec in customs.items():
        print(f"  - {cid:<24} | {spec.get('name')} | cmd: {spec.get('binary')} {spec.get('args_template')}")
    return 0


def _cmd_remove(provider_id: str) -> int:
    pid = provider_id.strip()
    if pid in PROVIDERS:
        print(f"错误：内置 Agent `{pid}` 不可删除。", file=sys.stderr)
        return 1

    def _del(c: dict[str, Any]) -> bool:
        removed = (c.get("custom_providers") or {}).pop(pid, None) is not None
        (c.get("providers") or {}).pop(pid, None)
        (c.get("probe_cache") or {}).pop(pid, None)
        profs = c.get("profiles") or {}
        for k in [k for k, v in profs.items() if isinstance(v, dict) and v.get("provider") == pid]:
            profs.pop(k, None)
        return removed

    _, ok = mutate_config(_del)
    if not ok:
        print(f"未找到自定义 Agent: {pid}", file=sys.stderr)
        return 1
    print(f"✓ 已删除自定义 Agent: {pid}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="subagent-hub-add",
        description="向 SubAgent Hub 添加、查看或删除自定义 CLI Agent",
    )
    parser.add_argument("binary", nargs="?", default="", help="Agent 命令名或绝对路径（如 pi、droid；留空则进入交互向导）")
    parser.add_argument("--name", default="", help="显示名称（默认自动取命令名）")
    parser.add_argument("--args", dest="args_template", default="", help="非交互调用参数模板（支持 {prompt} {model} {cwd}）")
    parser.add_argument("--model-flag", default=None, help="模型参数标志（如 --model 或 -m）")
    parser.add_argument("--write-args", default="", help="写入模式附加参数（如 --yes）")
    parser.add_argument("--output", choices=("auto", "stream_json", "plain"), default="", help="输出解析格式")
    parser.add_argument("--models", default="", help="默认模型列表（逗号分隔）")
    parser.add_argument("--protocol", choices=("any", "openai", "anthropic", "none"), default="any", help="API 方案协议支持")
    parser.add_argument("--login-cmd", default="", help="官方登录子命令（如 login）")
    parser.add_argument("--install-cmd", default="", help="终端安装命令")
    parser.add_argument("--read-only", action="store_true", help="限制为仅只读 Agent")
    parser.add_argument("--accent", default="#38BDF8", help="图标主题色 (#RRGGBB)")
    parser.add_argument("--id", dest="provider_id", default="", help="自定义 ID（可选）")
    parser.add_argument("--list", action="store_true", help="列出已添加的自定义 Agent")
    parser.add_argument("--remove", metavar="ID", default="", help="删除指定 ID 的自定义 Agent")
    args = parser.parse_args()

    if args.list:
        return _cmd_list()
    if args.remove:
        return _cmd_remove(args.remove)

    binary = (args.binary or "").strip()
    if not binary:
        if not sys.stdin.isatty():
            print("用法: subagent-hub-add <Agent命令或路径> [--name 名称] [--args '-p {prompt}']", file=sys.stderr)
            print("示例: subagent-hub-add pi", file=sys.stderr)
            return 2
        info = _prompt_interactive("")
    else:
        resolved = _resolve_cli(binary)
        guessed = _sniff_cli_defaults(resolved) if resolved else {
            "args_template": "-p {prompt}",
            "model_flag": "-m",
            "output_format": "auto",
            "login_command": "",
        }
        default_name = Path(binary).stem.replace("-", " ").replace("_", " ").title() or binary
        info = {
            "name": args.name.strip() or default_name,
            "binary": binary,
            "args_template": args.args_template.strip() or guessed["args_template"],
            "model_flag": guessed["model_flag"] if args.model_flag is None else args.model_flag.strip(),
            "output_format": args.output or guessed["output_format"],
            "login_command": args.login_cmd.strip() or guessed["login_command"],
            "default_models": args.models.strip(),
        }

    try:
        split_cli_args(info["args_template"])
    except ValueError as exc:
        print(f"参数模板语法错误: {exc}", file=sys.stderr)
        return 1

    req_id = args.provider_id.strip().lower()
    if req_id:
        if req_id in PROVIDERS:
            print(f"错误：不能覆盖内置 Agent `{req_id}`。", file=sys.stderr)
            return 1
        if not PROFILE_ID_RE.match(req_id):
            print("错误：自定义 ID 仅允许小写字母、数字及 - _ .", file=sys.stderr)
            return 1

    def _put(c: dict[str, Any]) -> str:
        cmap = c.setdefault("custom_providers", {})
        target_id = req_id
        if not target_id:
            # Reuse existing custom agent if same binary already added
            for existing_id, existing_spec in cmap.items():
                if isinstance(existing_spec, dict) and str(existing_spec.get("binary") or "").strip() == info["binary"]:
                    target_id = existing_id
                    break
        if not target_id:
            base_id = make_custom_provider_id(info["name"])
            target_id = base_id
            idx = 2
            while target_id in cmap or target_id in PROVIDERS:
                target_id = f"{base_id}-{idx}"
                idx += 1
        spec = normalize_custom_provider(
            target_id,
            {
                "name": info["name"],
                "vendor": "Custom CLI",
                "binary": info["binary"],
                "args_template": info["args_template"],
                "model_flag": info["model_flag"],
                "write_args": args.write_args.strip(),
                "output_format": info["output_format"],
                "supports_write": not args.read_only,
                "supports_official_login": bool(info["login_command"]),
                "login_command": info["login_command"],
                "supports_api_switch": args.protocol != "none",
                "api_protocol_required": args.protocol,
                "install_command": args.install_cmd.strip(),
                "accent": args.accent,
                "default_models": info["default_models"],
                "updated_at": time.time(),
            },
        )
        cmap[target_id] = spec
        p_cfg = c.setdefault("providers", {}).setdefault(target_id, {})
        p_cfg.setdefault("binary_path", "")
        p_cfg.setdefault("auth_mode", "api_profile" if spec["supports_api_switch"] else "official")
        p_cfg.setdefault("api_profile_id", "")
        return target_id

    cfg, saved_id = mutate_config(_put)

    import asyncio
    probe_res = asyncio.run(probe_provider(saved_id, full_cfg=cfg, run_live_ping=False))
    mutate_config(lambda c: c.setdefault("probe_cache", {}).__setitem__(saved_id, probe_res))

    print(f"\n✓ 已将自定义 Agent 写入 SubAgent Hub！")
    print(f"  ID       : {saved_id}")
    print(f"  名称     : {info['name']}")
    print(f"  命令     : {info['binary']} {info['args_template']}")
    print(f"  探测状态 : {probe_res.get('message')}")
    print("  提示     : 回到 Antigravity 左侧「SubAgent Hub」点击「刷新列表」即可启用模型。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
