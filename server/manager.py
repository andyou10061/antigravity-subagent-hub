#!/usr/bin/env python3
"""Provider-agnostic JobManager for SubAgent Hub.

Safety & isolation guarantees:
- Atomic flock state store & dynamic max_concurrent enforcement
- Write isolation: either main-workspace path-overlap locks OR ephemeral Git Worktree isolation
  (parallel conflict-free writes -> binary-safe patch capture -> atomic `git apply --check` merge)
- Per-worker circuit breakers (2 consecutive failures -> 300s cooldown)
- Process-group isolation (start_new_session=True) + PGID SIGTERM->SIGKILL cancel
- Before/after Git & filesystem scope violation audit
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from config_store import _normalize_policy, get_provider_secret, read_config
from providers import (
    QODER_MODEL_ALIASES,
    build_subprocess_invocation,
    get_provider_meta,
    resolve_bound_api_profile,
    run_direct_api_chat_sync,
)
from state_store import (
    CIRCUIT_BREAKER_COOLDOWN_SEC,
    CIRCUIT_BREAKER_THRESHOLD,
    DEFAULT_WAIT_SEC,
    LOGS_DIR,
    MAX_BATCH_ITEM_CHARS,
    MAX_BATCH_TOTAL_CHARS,
    MAX_CONCURRENT_READS,
    MAX_SINGLE_RESULT_CHARS,
    MAX_WAIT_SEC,
    TERMINAL_STATUSES,
    ensure_cache_dirs,
    format_elapsed,
    is_job_process_alive,
    is_pgid_alive,
    mutate_state,
    paths_overlap,
    read_state,
    redact_secrets,
    save_chat_history_job,
    truncate_result,
)
from worktree import (
    WorktreeSession,
    apply_saved_patch,
    capture_and_cleanup_worktree,
    create_worktree,
    discard_saved_patch,
    prune_stale_worktrees,
    remove_worktree,
)


def _empty_usage() -> dict[str, Any]:
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 0,
        "credits": 0.0,
        "cost_usd": 0.0,
    }


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_n = len(text) - non_ascii
    return max(1, int(non_ascii * 0.72 + ascii_n * 0.27))


def _as_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (ValueError, TypeError):
        return 0


def _as_float(val: Any) -> float:
    try:
        return max(0.0, float(val or 0.0))
    except (ValueError, TypeError):
        return 0.0


def _harvest_usage_obj(acc: dict[str, Any], u: dict[str, Any], overwrite_highwater: bool = True) -> None:
    if not isinstance(u, dict):
        return
    in_tok = _as_int(
        u.get("input_tokens")
        or u.get("prompt_tokens")
        or u.get("inputTokens")
        or u.get("promptTokenCount")
        or u.get("input")
    )
    out_tok = _as_int(
        u.get("output_tokens")
        or u.get("completion_tokens")
        or u.get("outputTokens")
        or u.get("candidatesTokenCount")
        or u.get("output")
    )
    cache_obj = u.get("cache") if isinstance(u.get("cache"), dict) else {}
    ptd = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
    cr_tok = _as_int(
        u.get("cache_read_input_tokens")
        or u.get("cached_input_tokens")
        or u.get("cacheReadInputTokens")
        or u.get("cachedContentTokenCount")
        or u.get("cacheRead")
        or cache_obj.get("read")
        or ptd.get("cached_tokens")
    )
    cw_tok = _as_int(
        u.get("cache_creation_input_tokens")
        or u.get("cacheCreationInputTokens")
        or u.get("cacheWrite")
        or cache_obj.get("write")
    )
    tot_tok = _as_int(u.get("total_tokens") or u.get("totalTokens") or u.get("totalTokenCount"))
    if tot_tok == 0 and (in_tok or out_tok or cr_tok or cw_tok):
        tot_tok = in_tok + out_tok + cr_tok + cw_tok
    cred = _as_float(u.get("credits") or u.get("total_credits"))
    cost_raw = u.get("cost_usd") or u.get("costUSD") or u.get("total_cost_usd") or u.get("cost")
    cost = _as_float(cost_raw.get("total") if isinstance(cost_raw, dict) else cost_raw)

    if overwrite_highwater:
        if in_tok > acc["input_tokens"]:
            acc["input_tokens"] = in_tok
        if out_tok > acc["output_tokens"]:
            acc["output_tokens"] = out_tok
        if cr_tok > acc["cache_read_tokens"]:
            acc["cache_read_tokens"] = cr_tok
        if cw_tok > acc["cache_write_tokens"]:
            acc["cache_write_tokens"] = cw_tok
        if tot_tok > acc["total_tokens"]:
            acc["total_tokens"] = tot_tok
        if cred > acc["credits"]:
            acc["credits"] = cred
        if cost > acc["cost_usd"]:
            acc["cost_usd"] = cost
    else:
        acc["input_tokens"] += in_tok
        acc["output_tokens"] += out_tok
        acc["cache_read_tokens"] += cr_tok
        acc["cache_write_tokens"] += cw_tok
        acc["total_tokens"] += tot_tok
        acc["credits"] += cred
        acc["cost_usd"] += cost


def _harvest_event_usage(acc: dict[str, Any], ev: dict[str, Any]) -> None:
    if not isinstance(ev, dict):
        return
    ev_type = ev.get("type")
    if ev.get("total_credits") is not None:
        acc["credits"] = max(acc["credits"], _as_float(ev.get("total_credits")))
    if ev.get("total_cost_usd") is not None:
        acc["cost_usd"] = max(acc["cost_usd"], _as_float(ev.get("total_cost_usd")))

    # Codex turn.completed & OpenCode step_finish are cumulative per-turn deltas
    if ev_type in ("turn.completed", "step_finish"):
        u = ev.get("usage") or (ev.get("part") or {}).get("tokens")
        if isinstance(u, dict):
            _harvest_usage_obj(acc, u, overwrite_highwater=False)
        if isinstance(ev.get("part"), dict) and ev["part"].get("cost") is not None:
            acc["cost_usd"] += _as_float(ev["part"].get("cost"))
        return

    if isinstance(ev.get("usage"), dict):
        _harvest_usage_obj(acc, ev["usage"], overwrite_highwater=True)
    if isinstance(ev.get("usageMetadata"), dict):
        _harvest_usage_obj(acc, ev["usageMetadata"], overwrite_highwater=True)
    msg = ev.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
        _harvest_usage_obj(acc, msg["usage"], overwrite_highwater=True)
    mu = ev.get("modelUsage")
    if isinstance(mu, dict) and mu:
        summed = _empty_usage()
        for m_u in mu.values():
            if isinstance(m_u, dict):
                _harvest_usage_obj(summed, m_u, overwrite_highwater=False)
        _harvest_usage_obj(acc, summed, overwrite_highwater=True)
    stats = ev.get("stats")
    if isinstance(stats, dict):
        _harvest_usage_obj(acc, stats, overwrite_highwater=True)
        s_models = stats.get("models")
        if isinstance(s_models, dict):
            summed = _empty_usage()
            for mv in s_models.values():
                if isinstance(mv, dict) and isinstance(mv.get("tokens"), dict):
                    _harvest_usage_obj(summed, mv["tokens"], overwrite_highwater=False)
            _harvest_usage_obj(acc, summed, overwrite_highwater=True)


def _apply_usage_to_job(job: dict[str, Any], acc: dict[str, Any], est_tokens: int) -> None:
    tot = int(acc.get("total_tokens") or 0)
    if tot == 0:
        tot = int(acc.get("input_tokens") or 0) + int(acc.get("output_tokens") or 0) + int(acc.get("cache_read_tokens") or 0) + int(acc.get("cache_write_tokens") or 0)
    job["input_tokens"] = int(acc.get("input_tokens") or 0)
    job["output_tokens"] = int(acc.get("output_tokens") or 0)
    job["cache_read_tokens"] = int(acc.get("cache_read_tokens") or 0)
    job["cache_write_tokens"] = int(acc.get("cache_write_tokens") or 0)
    job["total_tokens"] = tot
    job["est_tokens"] = max(int(job.get("est_tokens") or 0), int(est_tokens))
    job["credits"] = round(float(acc.get("credits") or 0.0), 4)
    job["cost_usd"] = round(float(acc.get("cost_usd") or 0.0), 6)

STREAM_BUFFER_LIMIT = 16 * 1024 * 1024
BROAD_FORBIDDEN_CWDS = {Path("/").resolve(), Path.home().resolve()}


def _normalize_and_validate_cwd(cwd: str) -> tuple[str | None, str | None]:
    if not isinstance(cwd, str) or not cwd.strip():
        return None, "cwd 必须是非空的绝对目录路径。"
    resolved = Path(os.path.expanduser(cwd.strip())).resolve()
    if not resolved.is_dir():
        return None, f"cwd 不存在或不是目录: {resolved}"
    if resolved in BROAD_FORBIDDEN_CWDS or resolved == Path(resolved.anchor):
        return None, f"拒绝过宽的工作目录 '{resolved}'，请传入具体项目路径。"
    return str(resolved), None


def _normalize_allowed_paths(
    abs_cwd: str, allowed_paths: list[str] | None
) -> tuple[list[str], str | None]:
    if not allowed_paths:
        return [], None
    base = Path(abs_cwd).resolve()
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in allowed_paths:
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = Path(os.path.expanduser(raw.strip()))
        resolved = p.resolve() if p.is_absolute() else (base / p).resolve()
        if not resolved.is_relative_to(base):
            return [], f"allowed_path '{raw}' 超出 cwd '{abs_cwd}' 范围。"
        s = str(resolved)
        if s not in seen:
            seen.add(s)
            normalized.append(s)
    return normalized, None


def _summarize_task(task: str, max_len: int = 80) -> str:
    first_line = " ".join((task or "").strip().splitlines()[:2]).strip()
    first_line = " ".join(first_line.split())
    return first_line if len(first_line) <= max_len else first_line[: max_len - 1].rstrip() + "…"


def _snapshot(abs_cwd: str, mode: str, paths: list[str]):
    root = Path(abs_cwd)
    snap: dict[str, Any] = {}
    try:
        top = subprocess.run(
            ["git", "-C", abs_cwd, "rev-parse", "--show-toplevel"],
            capture_output=True,
            timeout=4,
            check=True,
        )
        git_root = Path(os.fsdecode(top.stdout.rstrip(b"\n"))).resolve()
        status = subprocess.run(
            ["git", "-C", str(git_root), "status", "--porcelain=v1", "-z", "--no-renames", "-uall"],
            capture_output=True,
            timeout=5,
            check=True,
        )
        for record in status.stdout.split(b"\0"):
            if len(record) < 4:
                continue
            rel = os.fsdecode(record[3:])
            try:
                st = (git_root / rel).lstat()
                snap[rel] = (record[:2], st.st_mtime_ns, st.st_size)
            except OSError:
                snap[rel] = (record[:2], -1, -1)
        return git_root, snap
    except (OSError, subprocess.SubprocessError):
        if mode == "read":
            return None, {}

    deadline = time.monotonic() + 0.4

    def add(fp: Path) -> None:
        try:
            st = fp.lstat()
            snap[str(fp.relative_to(root))] = ("file", st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            snap[""] = None

    for path in paths:
        if not Path(path).is_dir():
            add(Path(path))

    for folder, dirs, files in os.walk(root, onerror=lambda _: snap.__setitem__("", None)):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            add(Path(folder) / name)
            if len(snap) > 8000 or time.monotonic() > deadline:
                snap[""] = None
                return root, snap
        if time.monotonic() > deadline:
            snap[""] = None
            break
    return root, snap


def _diff_snapshots(
    abs_cwd: str,
    before: tuple[Path | None, dict[str, Any]],
    after: tuple[Path | None, dict[str, Any]],
    mode: str,
    allowed_paths: list[str],
) -> tuple[list[str], list[str]]:
    git_root = after[0] or before[0]
    if git_root is None:
        return [], []
    b_map, a_map = before[1], after[1]
    cwd_path = Path(abs_cwd).resolve()
    changed_abs = [
        (git_root / rel).resolve()
        for rel in sorted((set(b_map) | set(a_map)) - {""})
        if b_map.get(rel) != a_map.get(rel)
    ]
    changed_display: list[str] = []
    violations: list[str] = []
    allowed_resolved = [Path(p).resolve() for p in allowed_paths]

    for fp in changed_abs:
        try:
            disp = str(fp.relative_to(cwd_path))
        except ValueError:
            disp = str(fp)
        changed_display.append(disp)
        if mode == "read":
            violations.append(disp)
        elif allowed_resolved:
            if not any(fp == ap or fp.is_relative_to(ap) for ap in allowed_resolved):
                violations.append(disp)
        elif not (fp == cwd_path or fp.is_relative_to(cwd_path)):
            violations.append(disp)
    return changed_display, violations


def _build_effective_prompt(
    mode: str,
    task: str,
    cwd: str,
    allowed_paths: list[str],
    worktree_isolated: bool = False,
) -> str:
    parts = [task.strip()]
    if mode == "read":
        parts.append("【只读硬约束】本次任务为严格只读模式，严禁创建、修改、删除任何文件或执行任何改变系统/仓库状态的命令。")
    if allowed_paths:
        bullet_list = "\n".join(f"- {p}" for p in allowed_paths)
        verb = "读取" if mode == "read" else "修改"
        parts.append(
            f"【路径白名单硬约束】仅允许在以下路径范围内{verb}文件，严禁触及范围外文件：\n{bullet_list}"
        )
    else:
        parts.append(f"【工作区约束】严格将操作限制在当前工作目录（{cwd}）内。")

    if worktree_isolated:
        parts.append("【隔离工作区】你正在独立的临时 Git Worktree 中工作，可直接完成允许范围内的修改，无需自行 git commit。")

    parts.append("只返回精简结论、涉及文件路径行号及未完成项，避免粘贴大段原文。你是末级执行者，禁止再委派其他代理。")
    return "\n\n".join(parts)


class _RunningJobHandle:
    def __init__(
        self,
        job_id: str,
        profile_id: str,
        provider_id: str,
        expected_model: str,
        mode: str,
        cwd: str,
        allowed_paths: list[str],
        git_before: tuple[Path | None, dict[str, Any]],
        proc: asyncio.subprocess.Process | None,
        pgid: int | None,
        log_path: Path,
        done_event: asyncio.Event,
        worktree_session: WorktreeSession | None = None,
    ) -> None:
        self.job_id = job_id
        self.profile_id = profile_id
        self.provider_id = provider_id
        self.expected_model = expected_model
        self.mode = mode
        self.cwd = cwd
        self.allowed_paths = allowed_paths
        self.git_before = git_before
        self.proc = proc
        self.pgid = pgid
        self.log_path = log_path
        self.done_event = done_event
        self.worktree_session = worktree_session
        self.cancel_requested = False
        self.watcher_task: asyncio.Task[None] | None = None


class HubManager:
    def __init__(self) -> None:
        ensure_cache_dirs()
        self._handles: dict[str, _RunningJobHandle] = {}
        try:
            st = self._reconcile_orphaned_jobs()
            active_ids = {
                jid for jid, j in (st.get("jobs") or {}).items()
                if isinstance(j, dict) and j.get("status") == "running" and is_job_process_alive(j)
            }
            prune_stale_worktrees(active_ids)
        except Exception:
            pass

    @staticmethod
    def _reconcile_dead_jobs_locked(st: dict[str, Any]) -> None:
        now = time.time()
        for job in st.get("jobs", {}).values():
            if not isinstance(job, dict) or job.get("status") != "running":
                continue
            if not is_job_process_alive(job):
                job["status"] = "failed"
                job["ended_at"] = now
                job["error"] = "Process exited unexpectedly (reconciled via PID/PGID)"
                job["last_line"] = job["error"]

    def _reconcile_orphaned_jobs(self) -> dict[str, Any]:
        state = read_state()
        needs_fix = any(
            isinstance(job, dict)
            and job.get("status") == "running"
            and jid not in self._handles
            and not is_job_process_alive(job)
            for jid, job in state.get("jobs", {}).items()
        )
        if not needs_fix:
            return state
        state, _ = mutate_state(self._reconcile_dead_jobs_locked)
        active_ids = {
            jid for jid, j in (state.get("jobs") or {}).items()
            if isinstance(j, dict) and j.get("status") == "running" and is_job_process_alive(j)
        }
        try:
            prune_stale_worktrees(active_ids)
        except Exception:
            pass
        return state

    @staticmethod
    def _ensure_cb(st: dict[str, Any], channel: str) -> dict[str, Any]:
        cbs = st.setdefault("circuit_breakers", {})
        if channel not in cbs or not isinstance(cbs[channel], dict):
            cbs[channel] = {
                "consecutive_failures": 0,
                "tripped": False,
                "tripped_at": None,
                "last_error": None,
            }
        return cbs[channel]

    @classmethod
    def _check_circuit_breaker_locked(cls, st: dict[str, Any], channel: str) -> dict[str, Any] | None:
        cb = cls._ensure_cb(st, channel)
        if not cb.get("tripped"):
            return None
        tripped_at = cb.get("tripped_at")
        now = time.time()
        if isinstance(tripped_at, (int, float)) and (now - tripped_at) >= CIRCUIT_BREAKER_COOLDOWN_SEC:
            cb.update({"tripped": False, "consecutive_failures": 0, "tripped_at": None, "last_error": None})
            return None
        remaining = (
            max(0, int(CIRCUIT_BREAKER_COOLDOWN_SEC - (now - tripped_at)))
            if isinstance(tripped_at, (int, float))
            else CIRCUIT_BREAKER_COOLDOWN_SEC
        )
        return {
            "circuit_breaker_tripped": True,
            "profile": channel,
            "consecutive_failures": cb.get("consecutive_failures", CIRCUIT_BREAKER_THRESHOLD),
            "cooldown_remaining_sec": remaining,
            "last_error": cb.get("last_error"),
            "suggested_fallback": "agy",
            "action_required": f"熔断触发：子代理 '{channel}' 连续失败 {cb.get('consecutive_failures', 2)} 次（冷却剩余 {remaining}s），请由主控接管或切换其他子代理。",
        }

    @classmethod
    def _bump_failure_locked(cls, st: dict[str, Any], channel: str, err_msg: str) -> dict[str, Any]:
        cb = cls._ensure_cb(st, channel)
        cb["consecutive_failures"] = int(cb.get("consecutive_failures", 0)) + 1
        cb["last_error"] = err_msg[:300]
        if cb["consecutive_failures"] >= CIRCUIT_BREAKER_THRESHOLD:
            cb["tripped"] = True
            cb["tripped_at"] = time.time()
        return cb

    @classmethod
    def _reset_failure_locked(cls, st: dict[str, Any], channel: str) -> None:
        cb = cls._ensure_cb(st, channel)
        cb.update({"consecutive_failures": 0, "tripped": False, "tripped_at": None, "last_error": None})

    async def spawn_and_maybe_wait(
        self,
        profile_id: str,
        task: str,
        cwd: str,
        agy_chat_id: str = "",
        mode: str | None = None,
        allowed_paths: list[str] | None = None,
        timeout_sec: int | None = None,
        wait_sec: int = DEFAULT_WAIT_SEC,
    ) -> dict[str, Any]:
        res = await self.spawn(
            profile_id=profile_id,
            task=task,
            cwd=cwd,
            agy_chat_id=agy_chat_id,
            mode=mode,
            allowed_paths=allowed_paths,
            timeout_sec=timeout_sec,
        )
        if not res.get("ok"):
            return res

        eff_wait = max(0, min(int(wait_sec if wait_sec is not None else DEFAULT_WAIT_SEC), MAX_WAIT_SEC))
        if eff_wait <= 0:
            return res

        job_id = res["job_id"]
        handle = self._handles.get(job_id)
        if handle is not None:
            try:
                await asyncio.wait_for(handle.done_event.wait(), timeout=eff_wait)
            except asyncio.TimeoutError:
                pass

        state = self._reconcile_orphaned_jobs()
        job = state.get("jobs", {}).get(job_id)
        if not job:
            return res
        view = self._format_job_view(job, state.get("circuit_breakers", {}), include_result=True, result_limit=MAX_SINGLE_RESULT_CHARS)
        if view.get("status") not in TERMINAL_STATUSES:
            view["ok"] = True
            view["still_running"] = True
            view["hint"] = f"任务已在后台继续运行；请调用 subagent_wait(job_ids=['{job_id}']) 回收结果。"
            return view
        view["ok"] = view.get("status") == "done"
        view["still_running"] = False
        return view

    async def spawn(
        self,
        profile_id: str,
        task: str,
        cwd: str,
        agy_chat_id: str = "",
        mode: str | None = None,
        allowed_paths: list[str] | None = None,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        cfg = read_config()
        policy = _normalize_policy(cfg.get("policy"))
        max_concurrent = policy["max_concurrent"]
        write_isolation = policy["write_isolation"]
        profiles = cfg.get("profiles") or {}
        profile = profiles.get(profile_id)
        if not profile:
            needle = (profile_id or "").strip().lower()
            for cand_id, cand in profiles.items():
                if not isinstance(cand, dict):
                    continue
                combo = f"{cand.get('provider', '')}/{cand.get('model', '')}".lower()
                mdl = str(cand.get("model") or "").lower()
                disp = str(cand.get("model_display") or "").lower()
                if needle in (combo, mdl, disp):
                    profile = cand
                    profile_id = cand_id
                    break
        if not profile:
            enabled_ids = [k for k, v in profiles.items() if v.get("enabled")]
            return {"ok": False, "error": f"未知子代理 '{profile_id}'。当前可用: {enabled_ids}"}
        if not profile.get("enabled", True):
            return {"ok": False, "error": f"子代理 '{profile_id}' 当前未启用，请在左侧 SubAgent Hub 页面开启。"}

        provider_id = str(profile.get("provider") or "")
        meta = get_provider_meta(provider_id, cfg)
        if not meta:
            return {"ok": False, "error": f"子代理 '{profile_id}' 指向未知厂商 '{provider_id}'。"}

        if not isinstance(task, str) or not task.strip():
            return {"ok": False, "error": "task 不能为空。"}

        abs_cwd, cwd_err = _normalize_and_validate_cwd(cwd)
        if cwd_err or abs_cwd is None:
            return {"ok": False, "error": cwd_err or "无效 cwd"}

        eff_mode = (mode or profile.get("default_mode") or "read").strip().lower()
        if eff_mode not in ("read", "write"):
            return {"ok": False, "error": f"不支持的 mode='{eff_mode}'，仅允许 read 或 write。"}
        if eff_mode == "write" and (not profile.get("allow_write", True) or not meta.supports_write):
            return {"ok": False, "error": f"子代理 '{profile_id}'（{meta.name}）仅允许只读模式。"}

        norm_allowed, ap_err = _normalize_allowed_paths(abs_cwd, allowed_paths)
        if ap_err:
            return {"ok": False, "error": ap_err}
        if eff_mode == "write" and not norm_allowed:
            return {"ok": False, "error": "写入模式必须显式传入 cwd 内的 allowed_paths 白名单。"}

        chosen_model = str(profile.get("model") or "").strip()
        chosen_effort = str(profile.get("reasoning_effort") or "default").strip()
        eff_timeout = max(15, min(int(timeout_sec or profile.get("timeout_sec") or 180), int(profile.get("max_timeout_sec") or 420)))

        provider_settings = (cfg.get("providers") or {}).get(provider_id) or {}
        exec_kind = "http" if meta.category == "api" else "cli"

        ensure_cache_dirs()
        job_id = f"{profile_id[:4]}-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}"
        log_path = LOGS_DIR / f"{job_id}.log"
        started_at = time.time()
        model_display = str(profile.get("model_display") or chosen_model or profile_id)

        # Optional Git Worktree isolation (write + CLI + policy == git_worktree)
        wt_session: WorktreeSession | None = None
        isolation_used = "none" if eff_mode == "read" else "path_lock"
        isolation_note: str | None = None
        exec_cwd = abs_cwd
        exec_allowed = norm_allowed

        if eff_mode == "write" and exec_kind == "cli" and write_isolation == "git_worktree":
            wt_session, wt_err = await asyncio.to_thread(create_worktree, job_id, abs_cwd, norm_allowed)
            if wt_session is not None:
                isolation_used = "git_worktree"
                exec_cwd = str(wt_session.effective_cwd)
                exec_allowed = wt_session.mapped_allowed_paths
            else:
                isolation_used = "path_lock"
                isolation_note = f"{wt_err}，已自动回退为主工作区路径锁"

        effective_prompt = _build_effective_prompt(
            eff_mode, task, exec_cwd, exec_allowed, worktree_isolated=(wt_session is not None)
        )
        cmd: list[str] = []
        env: dict[str, str] = {}
        bound_ap: dict[str, Any] | None = None
        bound_key = ""
        if exec_kind == "cli":
            cmd, env, inv_err = build_subprocess_invocation(
                provider_id, chosen_model, chosen_effort, eff_mode, effective_prompt, exec_cwd, cfg
            )
            if inv_err:
                if wt_session is not None:
                    remove_worktree(wt_session.git_root, wt_session.worktree_root)
                return {"ok": False, "error": inv_err}
        else:
            bound_ap, bound_key = resolve_bound_api_profile(provider_id, cfg)
            if not bound_ap:
                return {"ok": False, "error": "直连 API 尚未绑定 API 方案，请在左侧 SubAgent Hub 页面选择一个 API 方案。"}

        # Worktree-isolated writes do NOT hold main-workspace path locks (enabling true parallel writes!)
        if eff_mode == "write" and wt_session is None:
            lock_paths = norm_allowed if norm_allowed else [abs_cwd]
        else:
            lock_paths = []

        def _reserve_slot(st: dict[str, Any]) -> dict[str, Any] | None:
            self._reconcile_dead_jobs_locked(st)
            cb_alert = self._check_circuit_breaker_locked(st, profile_id)
            if cb_alert is not None:
                return {"ok": False, **cb_alert}

            alive_jobs = [
                j for j in st.get("jobs", {}).values()
                if isinstance(j, dict) and is_job_process_alive(j)
            ]
            if len(alive_jobs) >= max_concurrent:
                return {
                    "ok": False,
                    "error": f"子代理并发上限已满 ({len(alive_jobs)}/{max_concurrent})，请等待运行中任务结束或在 SubAgent Hub 调高上限。",
                    "active_job_ids": [j.get("job_id") for j in alive_jobs],
                }
            if lock_paths:
                for other in alive_jobs:
                    if other.get("mode") != "write":
                        continue
                    other_locks = other.get("lock_paths") or []
                    for lp in lock_paths:
                        for olp in other_locks:
                            if paths_overlap(lp, olp):
                                return {
                                    "ok": False,
                                    "error": f"写路径锁冲突：'{lp}' 与运行中任务 '{other.get('job_id')}' ({other.get('channel')}) 冲突。提示：可在 SubAgent Hub 开启「Git Worktree 隔离写入」以允许并发写。",
                                    "lock_conflict": True,
                                    "conflicting_job_id": other.get("job_id"),
                                }

            wave = next((j["wave"] for j in alive_jobs if j.get("wave")), job_id)
            chat_wave = next(
                (j["chat_wave"] for j in alive_jobs if j.get("chat_wave") and j.get("conversation_id") == agy_chat_id),
                job_id,
            )
            st["jobs"][job_id] = {
                "conversation_id": agy_chat_id,
                "chat_wave": chat_wave,
                "wave": wave,
                "job_id": job_id,
                "channel": profile_id,
                "profile_name": profile.get("name") or profile_id,
                "backend": provider_id,
                "provider_name": meta.name,
                "badge": profile.get("badge") or meta.badge,
                "badge_color": profile.get("badge_color") or meta.accent,
                "execution_kind": exec_kind,
                "owner_pid": os.getpid(),
                "mode": eff_mode,
                "isolation": isolation_used,
                "isolation_note": isolation_note,
                "git_root": str(wt_session.git_root) if wt_session else None,
                "dirty_main_tree": wt_session.dirty_main_tree if wt_session else False,
                "patch_path": None,
                "patch_status": None,
                "diff_stat": "",
                "model_id": chosen_model,
                "model_display": model_display,
                "observed_model_id": None,
                "reasoning_effort": chosen_effort,
                "task_summary": _summarize_task(task),
                "task_full": task.strip(),
                "status": "running",
                "started_at": started_at,
                "ended_at": None,
                "pid": None,
                "pgid": None,
                "cwd": abs_cwd,
                "allowed_paths": norm_allowed,
                "lock_paths": lock_paths,
                "timeout_sec": eff_timeout,
                "log_path": str(log_path),
                "last_line": f"Starting {meta.name} · {model_display}" + (" [Worktree隔离]…" if wt_session else "…"),
                "result_preview": "",
                "changed_files": [],
                "scope_violations": [],
                "error": None,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "total_tokens": 0,
                "est_tokens": _estimate_tokens(effective_prompt),
                "credits": 0.0,
                "cost_usd": 0.0,
            }
            return None

        st_after_res, rejection = mutate_state(_reserve_slot)
        if rejection is not None:
            if wt_session is not None:
                remove_worktree(wt_session.git_root, wt_session.worktree_root)
            return rejection
        save_chat_history_job((st_after_res.get("jobs") or {}).get(job_id))

        git_before = (None, {}) if wt_session is not None else _snapshot(abs_cwd, eff_mode, norm_allowed)
        done_event = asyncio.Event()

        if exec_kind == "http":
            handle = _RunningJobHandle(
                job_id=job_id,
                profile_id=profile_id,
                provider_id=provider_id,
                expected_model=chosen_model,
                mode=eff_mode,
                cwd=abs_cwd,
                allowed_paths=norm_allowed,
                git_before=git_before,
                proc=None,
                pgid=None,
                log_path=log_path,
                done_event=done_event,
            )
            self._handles[job_id] = handle
            handle.watcher_task = asyncio.create_task(
                self._watch_http_job(handle, effective_prompt, bound_ap, bound_key, eff_timeout),
                name=f"hub-http-{job_id}",
            )
            return {
                "ok": True,
                "job_id": job_id,
                "profile": profile_id,
                "provider": provider_id,
                "model_display": model_display,
                "mode": eff_mode,
                "isolation": isolation_used,
                "status": "running",
                "cwd": abs_cwd,
                "log_path": str(log_path),
            }

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=exec_cwd,
                env=env,
                start_new_session=True,
                limit=STREAM_BUFFER_LIMIT,
            )
        except Exception as exc:
            if wt_session is not None:
                remove_worktree(wt_session.git_root, wt_session.worktree_root)
            err_msg = f"启动 {meta.name} 失败: {exc}"
            ended_at = time.time()

            def _fail_reserved(st: dict[str, Any]) -> None:
                j = st["jobs"].get(job_id)
                if j:
                    j.update({"status": "failed", "ended_at": ended_at, "error": err_msg, "last_line": err_msg})
                self._bump_failure_locked(st, profile_id, err_msg)

            mutate_state(_fail_reserved)
            return {"ok": False, "job_id": job_id, "profile": profile_id, "error": err_msg}

        try:
            pgid = os.getpgid(proc.pid)
        except Exception:
            pgid = proc.pid

        def _attach_pid(st: dict[str, Any]) -> None:
            j = st["jobs"].get(job_id)
            if j and j.get("status") == "running":
                j["pid"] = proc.pid
                j["pgid"] = pgid
                j["last_line"] = f"Running {meta.name} · {model_display} (PID={proc.pid})"

        mutate_state(_attach_pid)

        handle = _RunningJobHandle(
            job_id=job_id,
            profile_id=profile_id,
            provider_id=provider_id,
            expected_model=chosen_model,
            mode=eff_mode,
            cwd=abs_cwd,
            allowed_paths=norm_allowed,
            git_before=git_before,
            proc=proc,
            pgid=pgid,
            log_path=log_path,
            done_event=done_event,
            worktree_session=wt_session,
        )
        self._handles[job_id] = handle
        handle.watcher_task = asyncio.create_task(
            self._watch_cli_job(handle, eff_timeout, _estimate_tokens(effective_prompt)),
            name=f"hub-cli-{job_id}",
        )

        return {
            "ok": True,
            "job_id": job_id,
            "profile": profile_id,
            "provider": provider_id,
            "model_display": model_display,
            "mode": eff_mode,
            "isolation": isolation_used,
            "isolation_note": isolation_note,
            "status": "running",
            "pid": proc.pid,
            "cwd": abs_cwd,
            "log_path": str(log_path),
        }

    async def _watch_http_job(
        self,
        handle: _RunningJobHandle,
        prompt: str,
        api_profile: dict[str, Any],
        api_key: str,
        timeout_sec: int,
    ) -> None:
        usage: dict[str, Any] = _empty_usage()
        try:
            try:
                ok, output, observed, usage = await asyncio.wait_for(
                    asyncio.to_thread(
                        run_direct_api_chat_sync, api_profile, api_key, handle.expected_model, prompt, float(timeout_sec)
                    ),
                    timeout=timeout_sec + 2,
                )
            except asyncio.TimeoutError:
                ok, output, observed = False, f"Timeout after {timeout_sec}s", None
            except asyncio.CancelledError:
                ok, output, observed = False, "Canceled", None
                handle.cancel_requested = True

            ended_at = time.time()
            handle.log_path.write_text(output or "", encoding="utf-8")
            preview = truncate_result(output if ok else "", str(handle.log_path), MAX_SINGLE_RESULT_CHARS)
            final_status = "canceled" if handle.cancel_requested else ("done" if ok and output else "failed")
            error_msg = None if final_status == "done" else (output[:300] or "API 返回空内容")
            est_tok = _estimate_tokens(prompt) + _estimate_tokens(output or "")

            def _finalize(st: dict[str, Any]) -> None:
                job = st["jobs"].get(handle.job_id)
                if not job:
                    return
                if job.get("status") == "canceled":
                    job["ended_at"] = job.get("ended_at") or ended_at
                    return
                job.update({
                    "status": final_status,
                    "ended_at": ended_at,
                    "observed_model_id": observed,
                    "result_preview": preview,
                    "error": redact_secrets(error_msg) if error_msg else None,
                    "last_line": redact_secrets((error_msg or (output.splitlines()[-1] if output else "完成"))[:220]),
                    "input_tokens": int(usage.get("input_tokens") or 0),
                    "output_tokens": int(usage.get("output_tokens") or 0),
                    "cache_read_tokens": int(usage.get("cache_read_tokens") or 0),
                    "cache_write_tokens": int(usage.get("cache_write_tokens") or 0),
                    "total_tokens": int(usage.get("total_tokens") or 0),
                    "est_tokens": est_tok,
                    "credits": round(float(usage.get("credits") or 0.0), 4),
                    "cost_usd": round(float(usage.get("cost_usd") or 0.0), 6),
                })
                if final_status == "done":
                    self._reset_failure_locked(st, handle.profile_id)
                elif final_status == "failed":
                    self._bump_failure_locked(st, handle.profile_id, error_msg or "failed")

            st_fin, _ = mutate_state(_finalize)
            save_chat_history_job((st_fin.get("jobs") or {}).get(handle.job_id))
        finally:
            handle.done_event.set()
            self._handles.pop(handle.job_id, None)

    async def _watch_cli_job(self, handle: _RunningJobHandle, timeout_sec: int, prompt_est_tokens: int = 0) -> None:
        proc = handle.proc
        assert proc is not None
        job_id = handle.job_id
        profile_id = handle.profile_id
        provider_id = handle.provider_id
        log_path = handle.log_path

        assistant_chunks: list[str] = []
        stderr_lines: list[str] = []
        final_result_text: str | None = None
        result_is_error = False
        explicit_error_msg: str | None = None
        observed_model_id: str | None = None
        last_line_holder = [f"Running {profile_id}…"]
        last_state_flush = [time.monotonic()]
        timed_out = False
        usage_acc: dict[str, Any] = _empty_usage()
        est_tokens_holder = [max(0, int(prompt_est_tokens))]

        def _append_log(lfh: Any, text: str) -> None:
            if not text:
                return
            est_tokens_holder[0] += _estimate_tokens(text)
            lfh.write(text)
            if not text.endswith("\n"):
                lfh.write("\n")
            lfh.flush()

        def _maybe_flush(new_line: str, force: bool = False) -> None:
            clean = " ".join(new_line.strip().split())
            if not clean:
                return
            if len(clean) > 220:
                clean = clean[:219] + "…"
            last_line_holder[0] = clean
            now = time.monotonic()
            if force or (now - last_state_flush[0]) >= 0.5:
                last_state_flush[0] = now

                def _upd(st: dict[str, Any]) -> None:
                    job = st["jobs"].get(job_id)
                    if job and job.get("status") == "running":
                        job["last_line"] = clean
                        if observed_model_id:
                            job["observed_model_id"] = observed_model_id
                        _apply_usage_to_job(job, usage_acc, est_tokens_holder[0])

                try:
                    mutate_state(_upd)
                except Exception:
                    pass

        async def _read_line_safe(stream: asyncio.StreamReader) -> bytes:
            try:
                return await stream.readline()
            except ValueError:
                return await stream.read(65536)

        with log_path.open("a", encoding="utf-8") as lfh:

            async def _pump_stdout() -> None:
                nonlocal final_result_text, result_is_error, explicit_error_msg, observed_model_id
                assert proc.stdout is not None
                while True:
                    raw = await _read_line_safe(proc.stdout)
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        _append_log(lfh, line)
                        if not line.startswith("WARNING:"):
                            assistant_chunks.append(line)
                            _maybe_flush(line)
                        continue
                    if not isinstance(ev, dict):
                        _append_log(lfh, line)
                        continue

                    ev_type = ev.get("type")
                    _harvest_event_usage(usage_acc, ev)
                    if ev_type == "system" and ev.get("subtype") == "init":
                        m = str(ev.get("model") or "")
                        if m:
                            observed_model_id = m
                        if provider_id == "qoder_cn" and m:
                            expected_set = {handle.expected_model, QODER_MODEL_ALIASES.get(handle.expected_model, "")}
                            if m not in expected_set and QODER_MODEL_ALIASES.get(m, "") not in expected_set:
                                explicit_error_msg = f"Qoder 返回非指定模型 {m}（期望 {handle.expected_model}），已停止"
                                result_is_error = True
                                await self._terminate_pgid_async(handle.pgid, proc)
                        msg = f"[init] model={m}"
                        _append_log(lfh, msg)
                        _maybe_flush(msg, force=True)

                    elif ev_type == "assistant":
                        msg_obj = ev.get("message") or {}
                        if isinstance(msg_obj, dict):
                            m_id = msg_obj.get("model")
                            if isinstance(m_id, str) and m_id:
                                observed_model_id = m_id
                            for block in msg_obj.get("content") or []:
                                if not isinstance(block, dict):
                                    continue
                                btype = block.get("type")
                                if btype == "text":
                                    txt = str(block.get("text") or "")
                                    if txt:
                                        assistant_chunks.append(txt)
                                        _append_log(lfh, txt)
                                        non_empty = [ln for ln in txt.splitlines() if ln.strip()]
                                        if non_empty:
                                            _maybe_flush(non_empty[-1])
                                elif btype == "tool_use":
                                    tname = block.get("name", "tool")
                                    tinp_s = json.dumps(block.get("input", {}), ensure_ascii=False)[:180]
                                    tmsg = f"[tool] {tname} {tinp_s}"
                                    _append_log(lfh, tmsg)
                                    _maybe_flush(tmsg)

                    elif ev_type == "result":
                        result_is_error = bool(ev.get("is_error", False))
                        res_val = ev.get("result")
                        if isinstance(res_val, str) and res_val.strip():
                            final_result_text = res_val.strip()
                        usage = ev.get("modelUsage")
                        if not observed_model_id and isinstance(usage, dict) and usage:
                            observed_model_id = str(next(iter(usage.keys())))
                        _append_log(lfh, f"[done] is_error={result_is_error} duration_ms={ev.get('duration_ms')}")

                    elif ev_type == "thread.started":
                        _append_log(lfh, f"[init] codex thread={ev.get('thread_id', '')}")
                        _maybe_flush(f"[init] Codex {handle.expected_model}", force=True)

                    elif ev_type in ("item.started", "item.completed"):
                        item = ev.get("item") or {}
                        if not isinstance(item, dict):
                            continue
                        itype = item.get("type")
                        if itype == "agent_message":
                            txt = str(item.get("text") or "").strip()
                            if txt:
                                assistant_chunks.append(txt)
                                final_result_text = txt
                                _append_log(lfh, txt)
                                _maybe_flush(txt.splitlines()[-1])
                        elif itype == "command_execution":
                            cmd_s = str(item.get("command") or "")[:140]
                            tmsg = f"[tool] Shell {cmd_s}"
                            _append_log(lfh, tmsg)
                            _maybe_flush(tmsg)
                        elif itype == "file_change":
                            tmsg = f"[tool] Edit {json.dumps(item.get('changes', []), ensure_ascii=False)[:140]}"
                            _append_log(lfh, tmsg)
                            _maybe_flush(tmsg)
                        elif itype == "error" and item.get("severity") != "warning":
                            err_t = str(item.get("message") or "")
                            if err_t:
                                _append_log(lfh, f"[error] {err_t}")

                    elif ev_type == "turn.failed":
                        err_obj = ev.get("error") or {}
                        err_msg_t = str(err_obj.get("message") if isinstance(err_obj, dict) else err_obj)
                        result_is_error = True
                        explicit_error_msg = err_msg_t or "Codex turn failed"
                        _append_log(lfh, f"[turn.failed] {explicit_error_msg}")

                    elif ev_type == "error" and ev.get("message"):
                        explicit_error_msg = str(ev["message"])
                        _append_log(lfh, f"[error] {explicit_error_msg}")

                    elif ev_type in ("text", "message", "content"):
                        txt = str(ev.get("text") or ev.get("content") or ev.get("part", {}).get("text") or "").strip()
                        if txt:
                            assistant_chunks.append(txt)
                            _append_log(lfh, txt)
                            _maybe_flush(txt.splitlines()[-1])

                    elif ev_type in ("message_end", "turn_end", "agent_end"):
                        mobj = ev.get("message") or {}
                        if isinstance(mobj, dict):
                            for blk in mobj.get("content") or []:
                                if isinstance(blk, dict) and blk.get("type") == "text":
                                    txt = str(blk.get("text") or "").strip()
                                    if txt:
                                        assistant_chunks.append(txt)
                                        final_result_text = txt
                                        _append_log(lfh, txt)
                                        _maybe_flush(txt.splitlines()[-1])

            async def _pump_stderr() -> None:
                assert proc.stderr is not None
                while True:
                    raw = await _read_line_safe(proc.stderr)
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        continue
                    stderr_lines.append(line)
                    if len(stderr_lines) > 40:
                        stderr_lines.pop(0)
                    _append_log(lfh, f"[stderr] {line}")

            pump_task = asyncio.gather(_pump_stdout(), _pump_stderr())
            try:
                await asyncio.wait_for(asyncio.gather(pump_task, proc.wait()), timeout=timeout_sec)
            except asyncio.TimeoutError:
                timed_out = True
                _append_log(lfh, f"\n[timeout] Exceeded {timeout_sec}s, terminating PGID {handle.pgid}…")
                await self._terminate_pgid_async(handle.pgid, proc)
                try:
                    await asyncio.wait_for(pump_task, timeout=2.0)
                except (Exception, asyncio.CancelledError):
                    pump_task.cancel()
            except asyncio.CancelledError:
                await self._terminate_pgid_async(handle.pgid, proc)
                if handle.worktree_session is not None:
                    remove_worktree(handle.worktree_session.git_root, handle.worktree_session.worktree_root)
                raise

            ended_at = time.time()
            rc = proc.returncode

            full_output = final_result_text if final_result_text is not None else ("\n\n".join(assistant_chunks).strip())
            preview = truncate_result(full_output, str(log_path), MAX_SINGLE_RESULT_CHARS)

            existing_job = read_state().get("jobs", {}).get(job_id, {})
            externally_canceled = existing_job.get("status") == "canceled"

            if handle.cancel_requested or externally_canceled:
                final_status = "canceled"
                error_msg = existing_job.get("error") or "Canceled"
            elif timed_out:
                final_status = "failed"
                error_msg = f"Timeout after {timeout_sec}s"
            elif rc != 0 or result_is_error or not full_output:
                final_status = "failed"
                stderr_tail = " | ".join(stderr_lines[-3:]) if stderr_lines else ""
                error_msg = (
                    explicit_error_msg
                    or stderr_tail
                    or (full_output[:300] if result_is_error and full_output else "")
                    or (f"{provider_id} 未返回有效结果" if rc == 0 else f"Process exited with code {rc}")
                )
            else:
                final_status = "done"
                error_msg = None

            # Capture changes & tear down worktree if isolated; otherwise diff main workspace snapshots
            wt_result: dict[str, Any] | None = None
            audit_warning: str | None = None
            if handle.worktree_session is not None:
                wt_result = await asyncio.to_thread(
                    capture_and_cleanup_worktree,
                    handle.worktree_session,
                    final_status == "done",
                )
                changed_files = wt_result["changed_files"]
                scope_violations = wt_result["scope_violations"]
                if wt_result.get("capture_error"):
                    audit_warning = f"Worktree 补丁捕获告警: {wt_result['capture_error']}"
                _append_log(lfh, f"\n[worktree] changed={changed_files} patch={wt_result.get('patch_path')} status={wt_result.get('patch_status')}")
            else:
                git_after = _snapshot(handle.cwd, handle.mode, handle.allowed_paths)
                changed_files, scope_violations = _diff_snapshots(
                    handle.cwd, handle.git_before, git_after, handle.mode, handle.allowed_paths
                )
                if "" in git_after[1] or "" in handle.git_before[1] or git_after[0] != handle.git_before[0]:
                    audit_warning = "目录过大或仓库状态变化，文件检查可能不完整，请复核。"
                if changed_files:
                    _append_log(lfh, f"\n[git-audit] changed_files={changed_files}")
                if scope_violations:
                    _append_log(lfh, f"[git-audit] SCOPE VIOLATIONS={scope_violations}")

            final_last_line = last_line_holder[0]
            if final_status == "done" and full_output:
                lines = [ln.strip() for ln in full_output.splitlines() if ln.strip()]
                if lines:
                    final_last_line = lines[-1][:220]
            elif error_msg:
                final_last_line = error_msg[:220]

            def _finalize(st: dict[str, Any]) -> None:
                job = st["jobs"].get(job_id)
                if not job:
                    return
                if audit_warning:
                    job["audit_warning"] = audit_warning
                job["changed_files"] = changed_files
                job["scope_violations"] = scope_violations
                if wt_result is not None:
                    job["git_root"] = wt_result.get("git_root")
                    job["diff_stat"] = wt_result.get("diff_stat") or ""
                    job["patch_path"] = wt_result.get("patch_path")
                    job["patch_status"] = wt_result.get("patch_status")
                    job["dirty_main_tree"] = bool(wt_result.get("dirty_main_tree"))
                if job.get("status") == "canceled":
                    job["ended_at"] = job.get("ended_at") or ended_at
                    if observed_model_id:
                        job["observed_model_id"] = observed_model_id
                    if preview and not job.get("result_preview"):
                        job["result_preview"] = preview
                    _apply_usage_to_job(job, usage_acc, est_tokens_holder[0])
                    return
                job.update({
                    "status": final_status,
                    "ended_at": ended_at,
                    "exit_code": rc,
                    "last_line": redact_secrets(final_last_line),
                    "result_preview": preview,
                    "error": redact_secrets(error_msg) if error_msg else None,
                })
                _apply_usage_to_job(job, usage_acc, est_tokens_holder[0])
                if observed_model_id:
                    job["observed_model_id"] = observed_model_id
                if final_status == "done":
                    self._reset_failure_locked(st, profile_id)
                elif final_status == "failed":
                    self._bump_failure_locked(st, profile_id, error_msg or "failed")

            st_fin, _ = mutate_state(_finalize)
            save_chat_history_job((st_fin.get("jobs") or {}).get(job_id))

        handle.done_event.set()
        self._handles.pop(job_id, None)

    async def apply_patch(self, job_id: str, allow_out_of_scope: bool = False) -> dict[str, Any]:
        state = read_state()
        job = (state.get("jobs") or {}).get(job_id)
        if not job:
            return {"ok": False, "error": f"Unknown job_id: {job_id}"}
        if job.get("isolation") != "git_worktree":
            return {"ok": False, "error": f"任务 {job_id} 不是 Git Worktree 隔离写入任务（isolation={job.get('isolation')}）。"}
        p_status = job.get("patch_status")
        if p_status == "applied":
            return {"ok": True, "job_id": job_id, "patch_status": "applied", "message": "该补丁之前已经合入主工作区。"}
        if p_status == "empty":
            return {"ok": True, "job_id": job_id, "patch_status": "empty", "message": "该任务没有产生任何文件改动。"}
        if p_status != "ready" or not job.get("patch_path"):
            return {"ok": False, "error": f"任务 {job_id} 没有可合入的补丁（当前状态: {p_status}）。"}

        violations = job.get("scope_violations") or []
        if violations and not allow_out_of_scope:
            return {
                "ok": False,
                "job_id": job_id,
                "scope_violations": violations,
                "error": f"拒绝合入：补丁包含越界改动 {violations}。请核对补丁 {job.get('patch_path')}，确需合入时传 allow_out_of_scope=True。",
            }

        ok, msg = await asyncio.to_thread(apply_saved_patch, str(job.get("git_root") or ""), str(job["patch_path"]))
        if not ok:
            return {
                "ok": False,
                "job_id": job_id,
                "patch_path": job.get("patch_path"),
                "error": msg,
            }

        discard_saved_patch(job.get("patch_path"))

        def _mark(st: dict[str, Any]) -> None:
            j = st.get("jobs", {}).get(job_id)
            if j:
                j["patch_status"] = "applied"
                j["patch_path"] = None

        mutate_state(_mark)
        return {
            "ok": True,
            "job_id": job_id,
            "patch_status": "applied",
            "changed_files": job.get("changed_files", []),
            "message": msg,
        }

    async def discard_patch(self, job_id: str) -> dict[str, Any]:
        state = read_state()
        job = (state.get("jobs") or {}).get(job_id)
        if not job:
            return {"ok": False, "error": f"Unknown job_id: {job_id}"}
        discard_saved_patch(job.get("patch_path"))

        def _mark(st: dict[str, Any]) -> None:
            j = st.get("jobs", {}).get(job_id)
            if j:
                j["patch_status"] = "discarded"
                j["patch_path"] = None

        mutate_state(_mark)
        return {"ok": True, "job_id": job_id, "patch_status": "discarded", "message": "已丢弃并清理隔离补丁。"}

    async def _terminate_pgid_async(
        self,
        pgid: int | None,
        proc: asyncio.subprocess.Process | None = None,
        grace_sec: float = 3.0,
    ) -> str:
        if not pgid or pgid <= 0:
            return "none"
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return "already_exited"
        except PermissionError:
            return "permission_denied"

        deadline = time.monotonic() + grace_sec
        while time.monotonic() < deadline:
            if (proc is not None and proc.returncode is not None and not is_pgid_alive(pgid)) or (
                proc is None and not is_pgid_alive(pgid)
            ):
                return "SIGTERM"
            await asyncio.sleep(0.1)

        try:
            os.killpg(pgid, signal.SIGKILL)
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

    def _format_job_view(
        self,
        job: dict[str, Any],
        circuit_breakers: dict[str, Any],
        include_result: bool = False,
        result_limit: int = MAX_SINGLE_RESULT_CHARS,
    ) -> dict[str, Any]:
        _, elapsed_human = format_elapsed(job.get("started_at"), job.get("ended_at"))
        ch = str(job.get("channel") or "")
        view: dict[str, Any] = {
            "job_id": job.get("job_id"),
            "profile": ch,
            "provider": job.get("backend"),
            "provider_name": job.get("provider_name"),
            "mode": job.get("mode"),
            "isolation": job.get("isolation"),
            "isolation_note": job.get("isolation_note"),
            "model_display": job.get("model_display"),
            "observed_model_id": job.get("observed_model_id"),
            "status": job.get("status"),
            "elapsed": elapsed_human,
            "task_summary": job.get("task_summary"),
            "cwd": job.get("cwd"),
            "changed_files": job.get("changed_files", []),
            "diff_stat": job.get("diff_stat") or None,
            "patch_path": job.get("patch_path"),
            "patch_status": job.get("patch_status"),
            "audit_warning": job.get("audit_warning"),
            "scope_violations": job.get("scope_violations", []),
            "last_line": job.get("last_line"),
            "log_path": job.get("log_path"),
            "error": job.get("error"),
        }
        tot_tok = int(job.get("total_tokens") or 0)
        est_tok = int(job.get("est_tokens") or 0)
        cred = float(job.get("credits") or 0.0)
        cost = float(job.get("cost_usd") or 0.0)
        if tot_tok > 0 or est_tok > 0 or cred > 0 or cost > 0:
            usage_view: dict[str, Any] = {}
            if tot_tok > 0:
                usage_view["input_tokens"] = int(job.get("input_tokens") or 0)
                usage_view["output_tokens"] = int(job.get("output_tokens") or 0)
                if int(job.get("cache_read_tokens") or 0) > 0:
                    usage_view["cache_read_tokens"] = int(job["cache_read_tokens"])
                usage_view["total_tokens"] = tot_tok
            elif est_tok > 0:
                usage_view["est_tokens"] = est_tok
            if cred > 0:
                usage_view["credits"] = round(cred, 3)
            if cost > 0:
                usage_view["cost_usd"] = round(cost, 4)
            view["usage"] = usage_view
        if job.get("isolation") == "git_worktree" and job.get("patch_status") == "ready":
            view["apply_hint"] = (
                f"改动已在独立 Git Worktree 中隔离完成并保存为补丁，主工作区未被修改；"
                f"验收后调用 subagent_apply_patch(job_id='{job.get('job_id')}') 合入，或 subagent_discard_patch 丢弃。"
            )
            if job.get("dirty_main_tree"):
                view["dirty_main_warning"] = "提示：派单时主工作区有未提交改动，Worktree 基于 HEAD 执行，合入前会自动执行 git apply --check 防冲突。"
        if include_result:
            view["result"] = truncate_result(
                str(job.get("result_preview") or ""),
                str(job.get("log_path") or ""),
                result_limit,
            )
        cb = circuit_breakers.get(ch, {})
        if cb.get("tripped") and job.get("status") == "failed":
            view["circuit_breaker_tripped"] = True
            view["circuit_breaker_warning"] = f"熔断触发：子代理 '{ch}' 连续失败，请由主控接管或切换其他子代理。"
        if view["scope_violations"]:
            view["scope_warning"] = f"越界改动告警：{view['scope_violations']}"
        return view

    async def wait(self, job_ids: list[str], timeout_sec: int = MAX_WAIT_SEC) -> dict[str, Any]:
        if not job_ids:
            return {"ok": False, "error": "job_ids 不能为空。"}
        unique_ids = list(dict.fromkeys(str(j).strip() for j in job_ids if str(j).strip()))
        wait_limit = max(1, min(int(timeout_sec or MAX_WAIT_SEC), MAX_WAIT_SEC))
        start = time.monotonic()
        deadline = start + wait_limit

        while True:
            state = self._reconcile_orphaned_jobs()
            jobs_map = state.get("jobs", {})
            pending_ids = [
                jid for jid in unique_ids
                if jid in jobs_map and jobs_map[jid].get("status") not in TERMINAL_STATUSES
            ]
            if not pending_ids:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            wait_coros = [
                asyncio.create_task(self._handles[jid].done_event.wait())
                for jid in pending_ids if jid in self._handles
            ]
            slice_timeout = min(0.5, remaining)
            if wait_coros:
                done_set, pending_set = await asyncio.wait(
                    wait_coros, timeout=slice_timeout, return_when=asyncio.FIRST_COMPLETED
                )
                for t in pending_set:
                    t.cancel()
                for t in done_set:
                    try:
                        await t
                    except Exception:
                        pass
            else:
                await asyncio.sleep(slice_timeout)

        state = self._reconcile_orphaned_jobs()
        jobs_map = state.get("jobs", {})
        cbs = state.get("circuit_breakers", {})
        results: list[dict[str, Any]] = []
        missing: list[str] = []
        still_running: list[str] = []
        total_budget = MAX_BATCH_TOTAL_CHARS
        per_item_cap = MAX_SINGLE_RESULT_CHARS if len(unique_ids) == 1 else MAX_BATCH_ITEM_CHARS

        for jid in unique_ids:
            job = jobs_map.get(jid)
            if not job:
                missing.append(jid)
                continue
            if job.get("status") not in TERMINAL_STATUSES:
                still_running.append(jid)
            item_limit = min(per_item_cap, total_budget)
            view = self._format_job_view(job, cbs, include_result=True, result_limit=item_limit)
            if item_limit < 200:
                view.pop("result", None)
                view["truncated"] = True
            total_budget = max(0, total_budget - len(view.get("result", "")))
            results.append(view)

        return {
            "ok": True,
            "completed": len(still_running) == 0 and len(missing) == 0,
            "timed_out": len(still_running) > 0,
            "elapsed_sec": round(time.monotonic() - start, 2),
            "still_running": still_running,
            "missing": missing,
            "results": results,
        }

    async def status(self, job_id: str | None = None, limit: int = 15, agy_chat_id: str = "") -> dict[str, Any]:
        state = self._reconcile_orphaned_jobs()
        jobs_map = state.get("jobs", {})
        if agy_chat_id:
            jobs_map = {k: v for k, v in jobs_map.items() if v.get("conversation_id") == agy_chat_id}
        cbs = state.get("circuit_breakers", {})
        if job_id:
            job = jobs_map.get(job_id)
            if not job:
                return {"ok": False, "error": f"Unknown job_id: {job_id}"}
            return {"ok": True, "job": self._format_job_view(job, cbs, include_result=True), "circuit_breakers": cbs}

        ordered = sorted(
            (j for j in jobs_map.values() if isinstance(j, dict)),
            key=lambda j: float(j.get("started_at") or 0.0),
            reverse=True,
        )
        counts = {"running": 0, "done": 0, "failed": 0, "canceled": 0}
        locks: list[dict[str, Any]] = []
        pending_patches: list[dict[str, Any]] = []
        for j in ordered:
            s = str(j.get("status") or "failed")
            counts[s] = counts.get(s, 0) + 1
            if s == "running" and j.get("mode") == "write" and j.get("lock_paths"):
                locks.append({"job_id": j.get("job_id"), "profile": j.get("channel"), "lock_paths": j.get("lock_paths", [])})
            if j.get("patch_status") == "ready":
                pending_patches.append({
                    "job_id": j.get("job_id"),
                    "profile": j.get("channel"),
                    "changed_files": j.get("changed_files", []),
                    "patch_path": j.get("patch_path"),
                })
        return {
            "ok": True,
            "counts": counts,
            "active_write_locks": locks,
            "pending_patches": pending_patches,
            "circuit_breakers": cbs,
            "jobs": [self._format_job_view(j, cbs, include_result=False) for j in ordered[: max(1, min(limit, 50))]],
        }

    async def cancel(self, job_id: str) -> dict[str, Any]:
        state = read_state()
        job = state.get("jobs", {}).get(job_id)
        if not job:
            return {"ok": False, "error": f"Unknown job_id: {job_id}"}
        if job.get("status") in TERMINAL_STATUSES:
            return {"ok": True, "job_id": job_id, "status": job.get("status"), "already_finished": True}

        handle = self._handles.get(job_id)
        if handle is not None:
            handle.cancel_requested = True

        pgid = job.get("pgid") or job.get("pid")
        proc = handle.proc if handle is not None else None
        now = time.time()

        def _mark_canceled(st: dict[str, Any]) -> None:
            j = st["jobs"].get(job_id)
            if j and j.get("status") not in TERMINAL_STATUSES:
                j.update({"status": "canceled", "ended_at": now, "error": "Canceled", "last_line": "Canceled"})

        st_can, _ = mutate_state(_mark_canceled)
        save_chat_history_job((st_can.get("jobs") or {}).get(job_id))

        if handle and handle.watcher_task and proc is None:
            handle.watcher_task.cancel()
        sig_used = await self._terminate_pgid_async(pgid, proc, grace_sec=3.0) if pgid else "task_cancel"
        still_alive = is_pgid_alive(pgid) if pgid else False
        return {"ok": not still_alive, "job_id": job_id, "status": "canceled", "signal_sent": sig_used}
