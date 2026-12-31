#!/usr/bin/env python3
"""Official browser OAuth login launcher for CLI Agents (Linux, macOS & Windows).

Strategy:
1. On POSIX (Linux/macOS), for CLIs with non-interactive URL/device-auth login (e.g. `codex login`,
   `qoderclicn login`), launch in a real PTY, capture any printed OAuth `https://...` URL and device
   code, and open the URL in the user's default browser while keeping the callback listener alive.
2. For interactive TUI logins (or on Windows where POSIX PTY is unavailable), gracefully launch a
   native desktop terminal (`wt.exe` / PowerShell / `cmd.exe` on Windows, `Terminal.app` on macOS,
   or `gnome-terminal`/`kgx`/`kitty`/etc. on Linux) running the exact login command.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import webbrowser
from typing import Any

from platform_utils import IS_WINDOWS, terminate_process_tree_sync

if not IS_WINDOWS:
    import pty
    import select

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")
URL_RE = re.compile(r"https?://[^\s'\"<>)\]]+")
CODE_RE = re.compile(r"\b[A-Z0-9]{4,5}-[A-Z0-9]{4,5}\b")

# Active background OAuth callback processes kept alive until auth finishes
_ACTIVE_LOGIN_PROCS: dict[str, subprocess.Popen[bytes]] = {}

LOGIN_SPECS: dict[str, dict[str, Any]] = {
    "qoder_cn": {
        "args": ["login"],
        "mode": "pty_or_terminal",
        "command_hint": "qoderclicn login",
    },
    "codex": {
        "args": ["login"],
        "mode": "pty_or_terminal",
        "command_hint": "codex login",
    },
    "claude_code": {
        "args": ["auth", "login"],
        "fallback_args": [],
        "mode": "terminal",
        "command_hint": "claude",
    },
    "gemini_cli": {
        "args": [],
        "mode": "terminal",
        "command_hint": "gemini",
    },
    "opencode": {
        "args": ["auth", "login"],
        "mode": "terminal",
        "command_hint": "opencode auth login",
    },
    "kimi_cli": {
        "args": ["login"],
        "mode": "terminal",
        "command_hint": "kimi login",
    },
    "qwen_code": {
        "args": [],
        "mode": "terminal",
        "command_hint": "qwen",
    },
    "cursor_agent": {
        "args": ["login"],
        "mode": "pty_or_terminal",
        "command_hint": "agent login",
    },
    "copilot_cli": {
        "args": ["login"],
        "mode": "pty_or_terminal",
        "command_hint": "copilot login",
    },
    "codebuddy": {
        "args": [],
        "mode": "terminal",
        "command_hint": "codebuddy",
    },
    "cline_cli": {
        "args": ["auth"],
        "mode": "terminal",
        "command_hint": "cline auth",
    },
    "amp_cli": {
        "args": ["login"],
        "mode": "pty_or_terminal",
        "command_hint": "amp login",
    },
}


def _open_url_in_browser(url: str) -> bool:
    if IS_WINDOWS:
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        except Exception:
            try:
                return bool(webbrowser.open(url))
            except Exception:
                return False
    opener = shutil.which("open") if sys.platform == "darwin" else shutil.which("xdg-open")
    if not opener:
        return False
    try:
        subprocess.Popen(
            [opener, url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


def _ps_quote(arg: str) -> str:
    return "'" + arg.replace("'", "''") + "'"


def _launch_in_terminal(cmd: list[str], env: dict[str, str], title: str) -> tuple[bool, str]:
    if IS_WINDOWS:
        ps_bin = shutil.which("pwsh") or shutil.which("powershell")
        new_console = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
        if ps_bin:
            invoke = "& " + _ps_quote(cmd[0]) + "".join(" " + _ps_quote(a) for a in cmd[1:])
            ps_script = (
                f"$Host.UI.RawUI.WindowTitle = {_ps_quote(title)}; "
                f"{invoke}; "
                "Write-Host ''; "
                "Write-Host 'Login complete. Close this window and click Refresh in SubAgent Hub.'; "
                "Read-Host 'Press Enter to close'"
            )
            wt = shutil.which("wt")
            if wt:
                try:
                    subprocess.Popen(
                        [wt, "--title", title, ps_bin, "-NoProfile", "-Command", ps_script],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        env=env,
                    )
                    return True, "Windows Terminal"
                except Exception:
                    pass
            try:
                subprocess.Popen(
                    [ps_bin, "-NoProfile", "-Command", ps_script],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    creationflags=new_console,
                )
                return True, os.path.basename(ps_bin)
            except Exception:
                pass
        comspec = os.environ.get("COMSPEC") or shutil.which("cmd")
        if comspec:
            try:
                cmdline = subprocess.list2cmdline(cmd)
                # Pass a raw command string on Windows to avoid double list2cmdline escaping
                subprocess.Popen(
                    f'"{comspec}" /k "{cmdline}"',
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    creationflags=new_console,
                )
                return True, "Command Prompt"
            except Exception:
                pass
        return False, ""

    shell_cmd = " ".join(shlex.quote(c) for c in cmd)
    if sys.platform == "darwin":
        osa = shutil.which("osascript")
        if not osa:
            return False, ""
        # Prefix extra env exports if set (e.g. QODER_CONFIG_DIR)
        env_prefix = ""
        for k in ("QODER_CONFIG_DIR",):
            if k in env and env[k]:
                env_prefix += f"{k}={shlex.quote(env[k])} "
        mac_cmd = f"{env_prefix}{shell_cmd}"
        escaped = mac_cmd.replace("\\", "\\\\").replace('"', '\\"')
        try:
            subprocess.Popen(
                [osa, "-e", f'tell application "Terminal" to do script "{escaped}"', "-e", 'tell application "Terminal" to activate'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True, "Terminal.app"
        except Exception:
            return False, ""

    script = f"{shell_cmd}; echo ''; echo 'Login complete. You may close this window and click Refresh in SubAgent Hub.'; read -r -p 'Press Enter to close…' _"
    candidates = [
        ("gnome-terminal", ["gnome-terminal", "--title", title, "--", "bash", "-lc", script]),
        ("kgx", ["kgx", "--title", title, "-e", "bash", "-lc", script]),
        ("kitty", ["kitty", "--title", title, "bash", "-lc", script]),
        ("alacritty", ["alacritty", "-t", title, "-e", "bash", "-lc", script]),
        ("konsole", ["konsole", "-e", "bash", "-lc", script]),
        ("x-terminal-emulator", ["x-terminal-emulator", "-e", "bash", "-lc", script]),
    ]
    for bin_name, full_cmd in candidates:
        if shutil.which(bin_name):
            try:
                subprocess.Popen(
                    full_cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    start_new_session=True,
                )
                return True, bin_name
            except Exception:
                continue
    return False, ""


def _cleanup_old_login(provider_id: str) -> None:
    prev = _ACTIVE_LOGIN_PROCS.pop(provider_id, None)
    if prev and prev.poll() is None:
        terminate_process_tree_sync(prev.pid)


def _start_login_sync(
    provider_id: str,
    binary: str,
    extra_env: dict[str, str] | None = None,
    custom_login_args: list[str] | None = None,
) -> dict[str, Any]:
    spec = LOGIN_SPECS.get(provider_id)
    if not spec and custom_login_args is not None:
        spec = {
            "args": custom_login_args,
            "mode": "pty_or_terminal",
            "command_hint": " ".join([os.path.basename(binary), *custom_login_args]).strip(),
        }
    if not spec:
        return {"ok": False, "error": f"{provider_id} 不支持官方账号登录。"}

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)

    cmd = [binary, *(spec.get("args") or [])]
    hint_cmd = spec.get("command_hint") or " ".join(cmd)

    if spec.get("mode") == "terminal" or IS_WINDOWS:
        launched, term = _launch_in_terminal(cmd, env, f"SubAgent Hub · {provider_id} 登录")
        if launched:
            return {
                "ok": True,
                "mode": "terminal",
                "command": hint_cmd,
                "message": f"已在 {term} 中打开 `{hint_cmd}`，请按提示在浏览器完成登录后点击「尝试连接 / 刷新」。",
            }
        return {
            "ok": False,
            "mode": "manual",
            "command": hint_cmd,
            "error": f"未找到图形终端，请在终端手动运行 `{hint_cmd}` 完成登录。",
        }

    # PTY mode: capture OAuth URL and open browser directly while keeping callback listener alive
    _cleanup_old_login(provider_id)
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            close_fds=True,
            start_new_session=True,
        )
    except Exception as exc:
        os.close(master_fd)
        os.close(slave_fd)
        return {"ok": False, "error": f"启动登录进程失败: {exc}"}

    os.close(slave_fd)
    collected = ""
    found_url = ""
    found_code = ""
    deadline = time.monotonic() + 4.5

    try:
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([master_fd], [], [], 0.25)
            if rlist:
                try:
                    chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
                except OSError:
                    break
                if not chunk:
                    break
                collected += chunk
                clean = ANSI_RE.sub("", collected)
                if not found_url:
                    urls = [
                        u.rstrip(".,;:!?)")
                        for u in URL_RE.findall(clean)
                        if not u.startswith(("http://127.0.0.1", "http://localhost"))
                    ]
                    if urls:
                        found_url = urls[0]
                if not found_code:
                    cm = CODE_RE.search(clean)
                    if cm:
                        found_code = cm.group(0)
                if found_url:
                    # Wait a tiny bit in case a device code is printed on the next line
                    time.sleep(0.25)
                    while select.select([master_fd], [], [], 0.05)[0]:
                        try:
                            more = os.read(master_fd, 4096).decode("utf-8", errors="replace")
                            if not more:
                                break
                            collected += more
                        except OSError:
                            break
                    clean = ANSI_RE.sub("", collected)
                    if not found_code:
                        cm = CODE_RE.search(clean)
                        if cm:
                            found_code = cm.group(0)
                    break
            if proc.poll() is not None:
                break
    finally:
        # Close master_fd if process already exited or if we hand over to terminal
        pass

    clean_out = ANSI_RE.sub("", collected).strip()

    if found_url:
        _ACTIVE_LOGIN_PROCS[provider_id] = proc
        # Keep draining PTY output asynchronously via OS/ignore or close master safely?
        # Closing master_fd can send SIGHUP on some PTYs; detach a daemon reader thread to drain until exit!
        import threading

        def _drain(fd: int, p: subprocess.Popen[bytes]) -> None:
            try:
                while p.poll() is None:
                    r, _, _ = select.select([fd], [], [], 1.0)
                    if r:
                        try:
                            data = os.read(fd, 4096)
                            if not data:
                                break
                        except OSError:
                            break
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass

        threading.Thread(target=_drain, args=(master_fd, proc), daemon=True).start()
        opened = _open_url_in_browser(found_url)
        msg = "已自动在浏览器打开官方登录页，请完成授权后点击「刷新检测」。" if opened else "已获取官方登录链接，请点击下方链接前往浏览器登录。"
        if found_code:
            msg += f"（设备验证码：{found_code}）"
        return {
            "ok": True,
            "mode": "browser",
            "login_url": found_url,
            "device_code": found_code,
            "browser_opened": opened,
            "command": hint_cmd,
            "message": msg,
        }

    # No URL printed (either already opened browser itself, already exited, or needs interactive terminal)
    os.close(master_fd)
    if proc.poll() == 0:
        return {
            "ok": True,
            "mode": "completed",
            "command": hint_cmd,
            "message": clean_out[:180] or "官方登录命令已完成，正在刷新状态。",
        }

    # Terminate silent PTY proc and fall back to opening a real terminal window
    if proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    launched, term = _launch_in_terminal(cmd, env, f"SubAgent Hub · {provider_id} 登录")
    if launched:
        return {
            "ok": True,
            "mode": "terminal",
            "command": hint_cmd,
            "message": f"已在 {term} 中打开 `{hint_cmd}`，请完成浏览器登录后点击「尝试连接 / 刷新」。",
        }
    return {
        "ok": False,
        "mode": "manual",
        "command": hint_cmd,
        "error": f"未能自动捕获登录链接，请在终端运行 `{hint_cmd}` 完成登录。",
    }


async def start_browser_login(
    provider_id: str,
    binary: str,
    extra_env: dict[str, str] | None = None,
    custom_login_args: list[str] | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(_start_login_sync, provider_id, binary, extra_env, custom_login_args)
