#!/usr/bin/env python3
"""Dynamic SubAgent Hub routing reminder for the main AGY thread. No LLM or network access."""
import json
import os
import re
import sys
import time

IS_WINDOWS = os.name == "nt"


def _default_config_dir():
    env_dir = os.environ.get("SUBAGENT_HUB_CONFIG_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, "subagent-hub")
    return os.path.expanduser("~/.config/subagent-hub")


def _default_cache_dir():
    env_dir = os.environ.get("SUBAGENT_HUB_CACHE_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "subagent-hub")
    return os.path.expanduser("~/.cache/subagent-hub")


CONFIG_PATH = os.path.join(_default_config_dir(), "config.json")
STATE_PATH = os.path.join(_default_cache_dir(), "state.json")


def _is_pid_alive(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            handle = k32.OpenProcess(0x1000 | 0x00100000, False, pid)
            if not handle:
                return ctypes.get_last_error() == 5
            try:
                code = wintypes.DWORD(0)
                if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _is_broad_root(path_str):
    if not path_str:
        return True
    rp = os.path.realpath(path_str)
    home = os.path.realpath(os.path.expanduser("~"))
    if os.path.normcase(rp) == os.path.normcase(home):
        return True
    # Reject filesystem roots ("/", "C:\\", "\\\\server\\share\\")
    return os.path.dirname(rp) == rp


def _load_hub_summary():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            cfg = json.load(fh)
        pol = cfg.get("policy") or {}
        mode = str(pol.get("delegation_mode") or "balanced").lower()
        max_c = max(1, min(int(pol.get("max_concurrent") or 4), 8))
        def_w = max(1, min(int(pol.get("default_workers") or 2), max_c))
        iso = str(pol.get("write_isolation") or "path_lock").lower()
        items = []
        for pid, p in (cfg.get("profiles") or {}).items():
            if isinstance(p, dict) and p.get("enabled"):
                model = p.get("model_display") or p.get("model") or pid
                prov = p.get("provider") or ""
                rule = re.sub(r"[\x00-\x1f\x7f]+", " ", str(p.get("user_rule") or "")).strip()
                suffix = f"·用户规则:{rule[:24]}" if rule else ""
                items.append(f"{pid}({prov}/{model}{suffix})")
        return mode, def_w, max_c, iso, items
    except (OSError, ValueError, TypeError):
        return "balanced", 2, 4, "path_lock", []


def route(data):
    if data.get("rootConversationId") and data["rootConversationId"] != data.get("conversationId"):
        return {}
    n = int(data.get("invocationNum") or 0)
    text = str(data.get("lastUserInput") or "").strip()
    if re.search(
        r"直做|直接做|自己做|亲自做|(?:别|不用|不要|禁止|不许|无需|不准|不可|不使用).{0,6}(?:派单|外包|委派|分派|子代理|子智能体|分发|subagent|qoder|codex)|no (?:delegat|subagent)|don.t delegate|do not delegate",
        text,
        re.I,
    ):
        return {}
    if not n and re.fullmatch(
        r"(你好|您好|hi|hello|hey|谢谢|感谢|多谢|ok|okay|好的|好|明白|收到|嗯|哈哈|早安|晚安)[!！。.?？~～\s]*",
        text,
        re.I,
    ):
        return {}

    mode, def_w, max_c, iso, enabled = _load_hub_summary()

    roots = [
        os.path.normcase(os.path.realpath(p))
        for p in (data.get("workspacePaths") or [data.get("cwd")])
        if p and not _is_broad_root(p)
    ]
    running = []
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            jobs = json.load(fh).get("jobs") or {}
        owner = data.get("rootConversationId") or data.get("conversationId")
        for jid, j in jobs.items():
            if not isinstance(j, dict) or j.get("status") != "running":
                continue
            if not owner or j.get("conversation_id") != owner:
                continue
            if roots:
                jcwd = j.get("cwd") or ""
                if not jcwd:
                    continue
                jcwd_norm = os.path.normcase(os.path.realpath(jcwd))
                try:
                    if not any(os.path.commonpath((p, jcwd_norm)) == p for p in roots):
                        continue
                except ValueError:
                    continue
            pid = j.get("pid")
            if pid:
                if not _is_pid_alive(pid):
                    continue
            elif time.time() - float(j.get("started_at") or 0) > 15:
                continue
            running.append(jid)
    except (OSError, KeyError, ValueError, TypeError):
        pass

    if not enabled:
        if running:
            return {
                "injectSteps": [{
                    "systemMessage": {
                        "systemMessage": f"[SubAgent Hub] 本对话有运行中的外部子代理 {', '.join(running[:6])}，请用 subagent_wait 回收。"
                    }
                }]
            }
        return {}

    if mode == "manual":
        if running and n % 4 == 0:
            return {
                "injectSteps": [{
                    "systemMessage": {
                        "systemMessage": f"[SubAgent Hub] 本对话有运行中任务 {', '.join(running[:6])}，请用 subagent_wait 回收。"
                    }
                }]
            }
        return {}

    iso_tag = "，写入采用 Git Worktree 隔离" if iso == "git_worktree" else ""

    if mode == "balanced":
        if n != 0 and not (running and n % 6 == 0):
            return {}
        slots = "、".join(enabled[:6])
        msg = (
            f"[SubAgent Hub] 可用子代理：{slots}（默认并发≤{def_w}，上限 {max_c}{iso_tag}）。"
            "遇到大范围代码盘点、多文件检索或长文档汇总时，结合模型特长与所属 Agent 能力按需调用 subagent-hub_hub（有用户规则者优先遵守）。"
        )
        if running:
            msg += f" 本对话运行中 {', '.join(running[:6])}，请用 subagent_wait 回收。"
        return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}

    # proactive mode
    if n % 6 != 0:
        return {}
    head = "本轮先分工" if not n else f"第 {n} 步复查剩余工作"
    slots = "、".join(enabled[:6])
    msg = (
        f"[SubAgent Hub] {head}。可用子代理：{slots}（默认并发≤{def_w}，上限 {max_c}{iso_tag}）。"
        "遇到独立低风险批量任务时，结合各模型特长与所属 Agent 工具能力主动派给 subagent-hub_hub（有用户规则者优先；并行只读用 subagent_batch_read，单项用 subagent_run，回收用 subagent_wait）。核心自做，勿重复派单。"
    )
    if running:
        msg += " 本对话运行中 " + ",".join(running[:6]) + "，请用 subagent_wait 回收。"
    elif n:
        msg += " 收尾前核对已派任务结果。"
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


if __name__ == "__main__":
    try:
        raw_in = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        out = json.dumps(route(json.loads(raw_in)), ensure_ascii=False)
    except Exception:
        out = "{}"
    try:
        sys.stdout.buffer.write((out + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    except Exception:
        print(out)
