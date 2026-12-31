#!/usr/bin/env python3
"""Cross-platform OS utilities (Linux, macOS, Windows) using Python stdlib only.

Centralizes platform-specific concerns so the rest of SubAgent Hub stays portable:
- Default config/cache & Antigravity DevToolsActivePort paths
- Cross-process exclusive file locking (fcntl.flock on POSIX, msvcrt.locking on Windows)
- Retry-safe atomic file replacement (handles transient Windows AV/reader locks)
- Safe process & process-group liveness checks (never calls os.kill(pid, 0) on Windows!)
- Process-tree termination (killpg on POSIX, taskkill /T /F on Windows)
- Windows .cmd/.bat/.ps1 invocation wrapping & npm shim direct-node unwrapping
- Read-only safe recursive deletion (handles Windows .git/objects read-only files)
- Platform-aware executable lookup and CLI argument splitting
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt
else:
    import fcntl


# ---------------------------------------------------------------------------
# Standard Directories & Paths
# ---------------------------------------------------------------------------


def default_config_dir() -> Path:
    env_dir = os.environ.get("SUBAGENT_HUB_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "subagent-hub"
    return Path.home() / ".config" / "subagent-hub"


def default_cache_dir() -> Path:
    env_dir = os.environ.get("SUBAGENT_HUB_CACHE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "subagent-hub"
    return Path.home() / ".cache" / "subagent-hub"


def resolve_antigravity_port_file() -> Path:
    if IS_MACOS:
        return Path.home() / "Library" / "Application Support" / "Antigravity" / "DevToolsActivePort"
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Antigravity" / "DevToolsActivePort"
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "Antigravity" / "DevToolsActivePort"


def extra_bin_dirs() -> tuple[Path, ...]:
    home = Path.home()
    if IS_WINDOWS:
        dirs: list[Path] = []
        appdata = os.environ.get("APPDATA")
        localappdata = os.environ.get("LOCALAPPDATA")
        programfiles = os.environ.get("ProgramFiles")
        if appdata:
            dirs.append(Path(appdata) / "npm")
        if localappdata:
            dirs.append(Path(localappdata) / "npm")
            dirs.append(Path(localappdata) / "Programs")
            dirs.append(Path(localappdata) / "pnpm")
            dirs.append(Path(localappdata) / "Volta" / "bin")
        dirs.extend([
            home / ".local" / "bin",
            home / ".cargo" / "bin",
            home / "scoop" / "shims",
            home / ".bun" / "bin",
        ])
        if programfiles:
            dirs.append(Path(programfiles) / "nodejs")
        return tuple(dirs)
    return (
        home / ".local" / "bin",
        home / ".npm-global" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    )


def windows_pathext() -> tuple[str, ...]:
    raw = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD;.PS1"
    exts = [e.strip().lower() for e in raw.split(";") if e.strip()]
    for required in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if required not in exts:
            exts.append(required)
    return tuple(exts)


def is_executable_file(path: Path | str) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    if IS_WINDOWS:
        return p.suffix.lower() in windows_pathext()
    return os.access(str(p), os.X_OK)


def find_executable_in_dir(directory: Path, name: str) -> str | None:
    if not directory.is_dir():
        return None
    direct = directory / name
    if is_executable_file(direct):
        return str(direct)
    if IS_WINDOWS and not Path(name).suffix:
        for ext in windows_pathext():
            cand = directory / f"{name}{ext}"
            if cand.is_file():
                return str(cand)
    return None


def resolve_explicit_binary(path_str: str) -> str | None:
    """Resolve a user-supplied explicit binary path (handling Windows PATHEXT)."""
    exp = os.path.expanduser(path_str.strip())
    if not exp:
        return None
    p = Path(exp)
    if is_executable_file(p):
        return str(p)
    if IS_WINDOWS and not p.suffix:
        for ext in windows_pathext():
            cand = Path(f"{exp}{ext}")
            if cand.is_file():
                return str(cand)
    return None


# ---------------------------------------------------------------------------
# Cross-Process File Locking & Atomic Replace
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def exclusive_file_lock(lock_path: Path, timeout_sec: float = 60.0) -> Iterator[None]:
    """Acquire an advisory/mandatory cross-process exclusive file lock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        with lock_path.open("a+", encoding="utf-8") as lfh:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
        return

    # Windows: use non-blocking msvcrt.locking on byte 0 with bounded polling
    # (msvcrt.LK_LOCK only retries 10 times before raising EDEADLK).
    with lock_path.open("a+b") as lfh:
        fd = lfh.fileno()
        if os.fstat(fd).st_size == 0:
            lfh.write(b"\x00")
            lfh.flush()
        deadline = time.monotonic() + max(1.0, timeout_sec)
        delay = 0.005
        locked = False
        while True:
            try:
                lfh.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out acquiring file lock: {lock_path}")
                time.sleep(delay)
                delay = min(0.05, delay * 1.5)
        try:
            yield
        finally:
            if locked:
                try:
                    lfh.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass


def atomic_replace(src: Path, dst: Path, retries: int = 12) -> None:
    """Replace dst with src atomically, retrying transient Windows sharing locks."""
    if not IS_WINDOWS:
        os.replace(src, dst)
        return
    delay = 0.008
    last_err: OSError | None = None
    for attempt in range(max(1, retries)):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            if attempt + 1 >= retries:
                break
            time.sleep(delay)
            delay = min(0.08, delay * 1.5)
        except OSError as exc:
            # WinError 32 (ERROR_SHARING_VIOLATION) or 5 (ERROR_ACCESS_DENIED)
            if getattr(exc, "winerror", None) in (5, 32) and attempt + 1 < retries:
                last_err = exc
                time.sleep(delay)
                delay = min(0.08, delay * 1.5)
                continue
            raise
    if last_err is not None:
        raise last_err


# ---------------------------------------------------------------------------
# Process Liveness & Process-Tree Termination
# ---------------------------------------------------------------------------


if IS_WINDOWS:
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _SYNCHRONIZE = 0x00100000
    _STILL_ACTIVE = 259
    _ERROR_ACCESS_DENIED = 5

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def is_pid_alive(pid: int | None) -> bool:
    """Safely check whether a process is alive without signaling/terminating it."""
    if not isinstance(pid, int) or pid <= 1:
        return False
    if IS_WINDOWS:
        handle = _kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE,
            False,
            pid,
        )
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD(0)
            if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            _kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


def is_pgid_alive(pgid: int | None) -> bool:
    """Check whether a POSIX process group is alive (always False on Windows)."""
    if IS_WINDOWS or not isinstance(pgid, int) or pgid <= 1:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


def subprocess_no_window_kwargs() -> dict[str, Any]:
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def subprocess_group_kwargs() -> dict[str, Any]:
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
        return {"creationflags": flags}
    return {"start_new_session": True}


def terminate_process_tree_sync(pid: int | None, pgid: int | None = None) -> None:
    """Best-effort synchronous process-tree termination."""
    if IS_WINDOWS:
        if isinstance(pid, int) and pid > 1 and is_pid_alive(pid):
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=5.0,
                    **subprocess_no_window_kwargs(),
                )
            except Exception:
                pass
        return

    target_pgid = pgid if (isinstance(pgid, int) and pgid > 1) else None
    if target_pgid:
        try:
            os.killpg(target_pgid, signal.SIGTERM)
            return
        except Exception:
            pass
    if isinstance(pid, int) and pid > 1:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass


async def terminate_process_tree_async(
    pid: int | None,
    pgid: int | None = None,
    proc: asyncio.subprocess.Process | None = None,
    grace_sec: float = 3.0,
) -> str:
    """Gracefully terminate a process group/tree, escalating to force kill if needed."""
    if IS_WINDOWS:
        target_pid = pid or (proc.pid if proc is not None else None) or pgid
        if not isinstance(target_pid, int) or target_pid <= 1:
            return "none"
        if not is_pid_alive(target_pid) and (proc is None or proc.returncode is not None):
            return "already_exited"

        # Step 1: try graceful tree termination (`taskkill /PID <pid> /T` without /F)
        try:
            tk = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(target_pid),
                "/T",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                **subprocess_no_window_kwargs(),
            )
            await asyncio.wait_for(tk.wait(), timeout=3.0)
        except Exception:
            pass

        deadline = time.monotonic() + min(grace_sec, 1.5)
        while time.monotonic() < deadline:
            if not is_pid_alive(target_pid) and (proc is None or proc.returncode is not None):
                return "SIGTERM"
            await asyncio.sleep(0.1)

        # Step 2: force kill entire process tree (`taskkill /PID <pid> /T /F`)
        try:
            tkf = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(target_pid),
                "/T",
                "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                **subprocess_no_window_kwargs(),
            )
            await asyncio.wait_for(tkf.wait(), timeout=5.0)
        except Exception:
            pass

        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass
        return "SIGKILL"

    # POSIX: process-group SIGTERM -> grace -> SIGKILL
    target_pgid = pgid if (isinstance(pgid, int) and pgid > 1) else pid
    if not isinstance(target_pgid, int) or target_pgid <= 0:
        return "none"
    try:
        os.killpg(target_pgid, signal.SIGTERM)
    except ProcessLookupError:
        return "already_exited"
    except PermissionError:
        return "permission_denied"

    deadline = time.monotonic() + grace_sec
    while time.monotonic() < deadline:
        if (proc is not None and proc.returncode is not None and not is_pgid_alive(target_pgid)) or (
            proc is None and not is_pgid_alive(target_pgid)
        ):
            return "SIGTERM"
        await asyncio.sleep(0.1)

    try:
        os.killpg(target_pgid, signal.SIGKILL)
        sig_used = "SIGKILL"
    except ProcessLookupError:
        sig_used = "SIGTERM"
    except PermissionError:
        return "permission_denied"

    if proc is not None:
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            pass
    return sig_used


# ---------------------------------------------------------------------------
# Windows .cmd / .bat / .ps1 Command Wrapping & npm Shim Unwrapping
# ---------------------------------------------------------------------------

# Matches standard npm/pnpm/yarn cmd-shim lines like:
#   "%_prog%"  "%dp0%\node_modules\...\cli.js" %*
#   node "%~dp0\..\pkg\bin\cli.mjs" %*
_NPM_SHIM_JS_RE = re.compile(
    r'"(?:%~dp0|%dp0%)\\?([^"]+\.(?:[cm]?js))"\s+%\*',
    re.IGNORECASE,
)


def _unwrap_npm_cmd_shim(cmd_path: Path) -> list[str] | None:
    """If cmd_path is a standard npm/pnpm/yarn Node.js .cmd shim, resolve directly to [node, script].

    Running `node.exe <entry.js>` directly via CreateProcess avoids cmd.exe's 8191-char command
    line limit, %VAR%/&/|/^ escaping pitfalls, and orphan wrapper processes.
    """
    try:
        if not cmd_path.is_file() or cmd_path.stat().st_size > 16384:
            return None
        content = cmd_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    if "node" not in content.lower():
        return None

    matches = _NPM_SHIM_JS_RE.findall(content)
    if not matches:
        return None

    # Prefer the last matched target (npm shims sometimes list fallback then primary)
    for rel in reversed(matches):
        target = (cmd_path.parent / rel.replace("\\", os.sep)).resolve()
        if target.is_file():
            local_node = cmd_path.parent / "node.exe"
            node_bin = str(local_node) if local_node.is_file() else (shutil.which("node") or "")
            if node_bin:
                return [node_bin, str(target)]
    return None


def prepare_exec_command(cmd: list[str], *, force_windows: bool = False) -> list[str]:
    """Prepare a command list for direct CreateProcess / create_subprocess_exec without shell=True.

    On POSIX, returns cmd unchanged.
    On Windows:
    - Unwraps npm Node.js .cmd shims to [node.exe, script.js, *args] when possible.
    - Wraps generic .cmd/.bat scripts via `cmd.exe /d /c ...`.
    - Wraps .ps1 scripts via `pwsh`/`powershell -NoProfile -ExecutionPolicy Bypass -File ...`.
    """
    if not cmd:
        return cmd
    if not (IS_WINDOWS or force_windows):
        return cmd

    exe = cmd[0]
    lower = exe.lower()

    if lower.endswith((".cmd", ".bat")):
        unwrapped = _unwrap_npm_cmd_shim(Path(exe))
        if unwrapped:
            return [*unwrapped, *cmd[1:]]
        comspec = os.environ.get("COMSPEC") or shutil.which("cmd") or "cmd.exe"
        return [comspec, "/d", "/c", *cmd]

    if lower.endswith(".ps1"):
        ps = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
        return [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *cmd[1:]]

    return cmd


# ---------------------------------------------------------------------------
# Cross-Platform CLI Arg Splitting & Safe Force Removal
# ---------------------------------------------------------------------------

_WIN_DRIVE_PATH_RE = re.compile(r"(?:^|[\s\"'])[A-Za-z]:\\")


def split_cli_args(text: str, *, force_windows: bool = False) -> list[str]:
    """Split a CLI args template safely without mangling Windows drive-letter backslashes."""
    s = (text or "").strip()
    if not s:
        return []
    use_win = IS_WINDOWS or force_windows
    if use_win and ("\\" in s or _WIN_DRIVE_PATH_RE.search(s)):
        raw = shlex.split(s, posix=False)
        out: list[str] = []
        for tok in raw:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                out.append(tok[1:-1])
            else:
                out.append(tok)
        return out
    return shlex.split(s, posix=True)


def rmtree_force(path: Path | str, retries: int = 4) -> None:
    """Recursively remove a directory even if files are read-only (common in .git on Windows)."""
    target = Path(path)
    if not target.exists():
        return

    def _handle_readonly(func: Any, fpath: str, _exc: Any) -> None:
        try:
            os.chmod(fpath, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        try:
            func(fpath)
        except OSError:
            pass

    delay = 0.08
    for attempt in range(max(1, retries)):
        if not target.exists():
            return
        try:
            # Python 3.12+ uses onexc; Python 3.11 uses onerror
            if sys.version_info >= (3, 12):
                shutil.rmtree(target, onexc=_handle_readonly)
            else:
                shutil.rmtree(target, onerror=_handle_readonly)
            if not target.exists():
                return
        except OSError:
            pass
        if attempt + 1 < retries:
            time.sleep(delay)
            delay *= 2.0
    shutil.rmtree(target, ignore_errors=True)
