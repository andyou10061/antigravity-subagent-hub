#!/usr/bin/env python3
"""Atomic runtime state store, cross-process write locks, and per-profile circuit breakers.

State directory: ~/.cache/subagent-hub/
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import signal
import time
import uuid
from pathlib import Path
from typing import Any, Callable

CACHE_DIR = Path(
    os.environ.get("SUBAGENT_HUB_CACHE_DIR")
    or (Path.home() / ".cache" / "subagent-hub")
).expanduser()
CONFIG_DIR = Path(
    os.environ.get("SUBAGENT_HUB_CONFIG_DIR")
    or (Path.home() / ".config" / "subagent-hub")
).expanduser()
CHAT_HISTORY_DIR = CONFIG_DIR / "chat_history"
LOGS_DIR = CACHE_DIR / "logs"
STATE_PATH = CACHE_DIR / "state.json"
LOCK_PATH = CACHE_DIR / "state.lock"

MAX_SINGLE_RESULT_CHARS = 2500
MAX_BATCH_ITEM_CHARS = 1500
MAX_BATCH_TOTAL_CHARS = 6000
MAX_CONCURRENT_READS = 4
MAX_STORED_JOBS = 2000
MAX_CHAT_HISTORY_JOBS = 300
MAX_WAIT_SEC = 110
DEFAULT_WAIT_SEC = 90
CIRCUIT_BREAKER_THRESHOLD = 2
CIRCUIT_BREAKER_COOLDOWN_SEC = 300

TERMINAL_STATUSES = frozenset({"done", "failed", "canceled"})
CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_~-]{1,128}$")
SECRET_REDACT_RE = re.compile(
    r"(?i)(Bearer\s+[A-Za-z0-9._\-/+=]{12,}|sk-[A-Za-z0-9_\-]{12,}|AIza[A-Za-z0-9_\-]{20,}|bce-v3/[A-Za-z0-9_\-/]{16,})"
)


def redact_secrets(text: str | None) -> str:
    if not text:
        return ""
    return SECRET_REDACT_RE.sub("[REDACTED]", str(text))


def ensure_cache_dirs() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)


def default_state() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "updated_at": time.time(),
        "jobs": {},
        "circuit_breakers": {},
    }


def _normalize_state(raw: Any) -> dict[str, Any]:
    base = default_state()
    if not isinstance(raw, dict):
        return base
    if isinstance(raw.get("jobs"), dict):
        base["jobs"] = raw["jobs"]
    if isinstance(raw.get("circuit_breakers"), dict):
        for ch, cb in raw["circuit_breakers"].items():
            if isinstance(cb, dict):
                base["circuit_breakers"][ch] = {
                    "consecutive_failures": int(cb.get("consecutive_failures", 0)),
                    "tripped": bool(cb.get("tripped", False)),
                    "tripped_at": cb.get("tripped_at"),
                    "last_error": cb.get("last_error"),
                }
    base["updated_at"] = raw.get("updated_at", time.time())
    return base


def read_state() -> dict[str, Any]:
    ensure_cache_dirs()
    if not STATE_PATH.exists():
        return default_state()
    try:
        with STATE_PATH.open("r", encoding="utf-8") as fh:
            return _normalize_state(json.load(fh))
    except Exception:
        return default_state()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


_HISTORY_KEYS = (
    "job_id",
    "conversation_id",
    "chat_wave",
    "wave",
    "channel",
    "profile_name",
    "backend",
    "provider_name",
    "badge",
    "badge_color",
    "mode",
    "isolation",
    "model_id",
    "model_display",
    "observed_model_id",
    "task_summary",
    "task_full",
    "status",
    "started_at",
    "ended_at",
    "last_line",
    "result_preview",
    "error",
    "changed_files",
    "patch_status",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "total_tokens",
    "est_tokens",
    "credits",
    "cost_usd",
)


def _compact_history_record(job: dict[str, Any]) -> dict[str, Any]:
    rec = {k: job.get(k) for k in _HISTORY_KEYS if k in job}
    if rec.get("result_preview"):
        rec["result_preview"] = redact_secrets(str(rec["result_preview"])[:1200])
    if rec.get("error"):
        rec["error"] = redact_secrets(str(rec["error"])[:500])
    if rec.get("last_line"):
        rec["last_line"] = redact_secrets(str(rec["last_line"])[:260])
    return rec


def save_chat_history_job(job: dict[str, Any] | None) -> None:
    """Persist a sub-agent job into ~/.config/subagent-hub/chat_history/<conversation_id>.json."""
    if not isinstance(job, dict):
        return
    cid = str(job.get("conversation_id") or "").strip()
    jid = str(job.get("job_id") or "").strip()
    if not cid or not jid or not CHAT_ID_RE.match(cid):
        return
    CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    hpath = CHAT_HISTORY_DIR / f"{cid}.json"
    hlock = CHAT_HISTORY_DIR / f"{cid}.lock"
    with hlock.open("a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            data: dict[str, Any] = {"conversation_id": cid, "updated_at": time.time(), "jobs": {}}
            if hpath.is_file():
                try:
                    loaded = json.loads(hpath.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict) and isinstance(loaded.get("jobs"), dict):
                        data["jobs"] = loaded["jobs"]
                except Exception:
                    pass
            data["jobs"][jid] = _compact_history_record(job)
            if len(data["jobs"]) > MAX_CHAT_HISTORY_JOBS:
                ordered = sorted(
                    data["jobs"].items(),
                    key=lambda kv: float((kv[1] or {}).get("started_at") or 0.0),
                )
                for old_id, _ in ordered[: len(data["jobs"]) - MAX_CHAT_HISTORY_JOBS]:
                    data["jobs"].pop(old_id, None)
            data["updated_at"] = time.time()
            _atomic_write_json(hpath, data)
        finally:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)


def backfill_chat_history_from_state() -> int:
    """Ensure all conversation-scoped jobs in state.json are persisted in chat_history/."""
    st = read_state()
    count = 0
    for job in (st.get("jobs") or {}).values():
        if isinstance(job, dict) and job.get("conversation_id"):
            save_chat_history_job(job)
            count += 1
    return count


def _prune_old_jobs(state: dict[str, Any]) -> None:
    jobs = state.get("jobs", {})
    if len(jobs) <= MAX_STORED_JOBS:
        return
    terminal = [
        (jid, float(j.get("ended_at") or j.get("started_at") or 0.0))
        for jid, j in jobs.items()
        if isinstance(j, dict) and j.get("status") in TERMINAL_STATUSES
    ]
    terminal.sort(key=lambda pair: pair[1])
    overflow = len(jobs) - MAX_STORED_JOBS
    for jid, _ in terminal[:overflow]:
        jobs.pop(jid, None)


def mutate_state(mutator: Callable[[dict[str, Any]], Any]) -> tuple[dict[str, Any], Any]:
    ensure_cache_dirs()
    with LOCK_PATH.open("a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            state = read_state()
            result = mutator(state)
            _prune_old_jobs(state)
            state["updated_at"] = time.time()
            _atomic_write_json(STATE_PATH, state)
            return state, result
        finally:
            fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)


def is_pid_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        return False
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
    if not isinstance(pgid, int) or pgid <= 1:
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


def is_job_process_alive(job: dict[str, Any]) -> bool:
    if job.get("status") != "running":
        return False
    # Pure HTTP jobs (no subprocess) track liveness via owner_pid
    if job.get("execution_kind") == "http":
        owner_pid = job.get("owner_pid")
        return is_pid_alive(owner_pid) if owner_pid else (time.time() - float(job.get("started_at") or 0)) < 15.0
    pid = job.get("pid")
    pgid = job.get("pgid")
    if pid is None and pgid is None:
        return (time.time() - float(job.get("started_at") or 0.0)) < 10.0
    return is_pid_alive(pid) or is_pgid_alive(pgid)


def paths_overlap(path_a: str, path_b: str) -> bool:
    pa = Path(path_a).resolve()
    pb = Path(path_b).resolve()
    if pa == pb:
        return True
    return pa.is_relative_to(pb) or pb.is_relative_to(pa)


def truncate_result(text: str, log_path: str, limit: int = MAX_SINGLE_RESULT_CHARS) -> str:
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    suffix = f"\n\n[...已截断，完整日志见: {log_path}]"
    keep = max(0, limit - len(suffix))
    return s[:keep].rstrip() + suffix


def format_elapsed(started_at: float | None, ended_at: float | None = None) -> tuple[float, str]:
    if not isinstance(started_at, (int, float)):
        return 0.0, "0s"
    end = float(ended_at) if isinstance(ended_at, (int, float)) else time.time()
    sec = max(0.0, end - float(started_at))
    if sec < 60:
        return round(sec, 1), f"{int(sec)}s"
    mins = int(sec // 60)
    rem = int(sec % 60)
    return round(sec, 1), f"{mins}m{rem:02d}s"


def current_wave(state: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = sorted(
        (j for j in state.get("jobs", {}).values() if isinstance(j, dict) and j.get("wave")),
        key=lambda j: float(j.get("started_at") or 0),
        reverse=True,
    )
    wave = next((j["wave"] for j in jobs if is_job_process_alive(j)), jobs[0]["wave"] if jobs else None)
    if not wave:
        return []
    return list(reversed([j for j in jobs if j["wave"] == wave or is_job_process_alive(j)]))
