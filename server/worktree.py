#!/usr/bin/env python3
"""Ephemeral Git Worktree isolation engine for concurrent write sub-agents.

Design:
- Applies ONLY to write jobs inside a Git repository with a valid HEAD commit.
- Creates a detached worktree at ~/.cache/subagent-hub/worktrees/<job_id>.
- After the job finishes, captures a complete binary-safe unified diff (tracked edits,
  new untracked non-ignored files, deletions) to ~/.cache/subagent-hub/patches/<job_id>.patch,
  computes changed files and scope violations relative to cwd/allowed_paths, and immediately
  removes the temporary worktree so `.git/worktrees` never leaks.
- Applying back to the main working tree runs `git apply --check` first (atomic dry-run).
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from platform_utils import (
    IS_WINDOWS,
    exclusive_file_lock,
    rmtree_force,
    subprocess_no_window_kwargs,
)
from state_store import CACHE_DIR

WORKTREES_DIR = CACHE_DIR / "worktrees"
PATCHES_DIR = CACHE_DIR / "patches"


def ensure_worktree_dirs() -> None:
    WORKTREES_DIR.mkdir(parents=True, exist_ok=True)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class WorktreeSession:
    job_id: str
    git_root: Path
    worktree_root: Path
    effective_cwd: Path
    rel_subpath: Path
    mapped_allowed_paths: list[str]
    orig_cwd: Path
    orig_allowed_paths: list[str]
    dirty_main_tree: bool


def _git(cwd: Path | str, args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[bytes]:
    prefix = ["git", "-c", "core.quotepath=false"]
    if IS_WINDOWS:
        prefix.extend(["-c", "core.longpaths=true"])
    return subprocess.run(
        [*prefix, "-C", str(cwd), *args],
        capture_output=True,
        timeout=timeout,
        **subprocess_no_window_kwargs(),
    )


def detect_git_repo(abs_cwd: str) -> tuple[Path | None, bool, str | None]:
    """Return (git_root, has_head, reason_if_unavailable)."""
    try:
        top = _git(abs_cwd, ["rev-parse", "--show-toplevel"], timeout=5.0)
        if top.returncode != 0:
            return None, False, "当前目录不是 Git 仓库"
        git_root = Path(os.fsdecode(top.stdout.rstrip(b"\r\n"))).resolve()
        head = _git(git_root, ["rev-parse", "--verify", "HEAD"], timeout=5.0)
        if head.returncode != 0:
            return git_root, False, "Git 仓库尚无任何提交（HEAD 不存在）"
        return git_root, True, None
    except FileNotFoundError:
        return None, False, "系统未安装 git"
    except Exception as exc:
        return None, False, f"Git 检测失败: {exc}"


def create_worktree(
    job_id: str,
    abs_cwd: str,
    allowed_paths: list[str],
) -> tuple[WorktreeSession | None, str | None]:
    """Create an isolated detached worktree for a write job."""
    git_root, has_head, reason = detect_git_repo(abs_cwd)
    if not git_root or not has_head:
        return None, reason or "无法启用 Git Worktree"

    orig_cwd = Path(abs_cwd).resolve()
    try:
        rel_subpath = orig_cwd.relative_to(git_root)
    except ValueError:
        return None, "工作目录不在 Git 仓库根目录内"

    ensure_worktree_dirs()
    wt_root = (WORKTREES_DIR / job_id).resolve()
    if wt_root.exists():
        rmtree_force(wt_root)

    # Check whether main working tree has uncommitted changes (informational warning)
    st = _git(git_root, ["status", "--porcelain"], timeout=5.0)
    dirty_main = bool(st.returncode == 0 and st.stdout.strip())

    add = _git(git_root, ["worktree", "add", "--detach", str(wt_root), "HEAD"], timeout=30.0)
    if add.returncode != 0:
        err = add.stderr.decode("utf-8", errors="replace").strip() or add.stdout.decode("utf-8", errors="replace").strip()
        rmtree_force(wt_root)
        return None, f"创建 Git Worktree 失败: {err[:240]}"

    effective_cwd = (wt_root / rel_subpath).resolve()
    if not effective_cwd.is_dir():
        remove_worktree(git_root, wt_root)
        return None, f"HEAD 提交中不存在子目录 {rel_subpath}，无法在 Worktree 中定位工作目录"

    mapped_allowed: list[str] = []
    for ap in allowed_paths:
        ap_path = Path(ap).resolve()
        try:
            rel_ap = ap_path.relative_to(git_root)
            mapped_allowed.append(str((wt_root / rel_ap).resolve()))
        except ValueError:
            mapped_allowed.append(ap)

    return WorktreeSession(
        job_id=job_id,
        git_root=git_root,
        worktree_root=wt_root,
        effective_cwd=effective_cwd,
        rel_subpath=rel_subpath,
        mapped_allowed_paths=mapped_allowed,
        orig_cwd=orig_cwd,
        orig_allowed_paths=list(allowed_paths),
        dirty_main_tree=dirty_main,
    ), None


def remove_worktree(git_root: Path, wt_root: Path) -> None:
    """Force-remove a temporary worktree and prune stale git worktree metadata."""
    try:
        _git(git_root, ["worktree", "remove", "--force", str(wt_root)], timeout=15.0)
    except Exception:
        pass
    if wt_root.exists():
        rmtree_force(wt_root)
    try:
        _git(git_root, ["worktree", "prune"], timeout=10.0)
    except Exception:
        pass


def capture_and_cleanup_worktree(
    session: WorktreeSession,
    keep_patch: bool = True,
) -> dict[str, Any]:
    """Capture complete diff/patch & scope violations from the worktree, then remove it immediately."""
    wt = session.worktree_root
    git_root = session.git_root
    changed_display: list[str] = []
    scope_violations: list[str] = []
    diff_stat = ""
    patch_path: str | None = None
    patch_status = "empty"
    capture_error: str | None = None

    try:
        # Stage all modifications, deletions, and new non-ignored files inside the temporary worktree
        add_res = _git(wt, ["add", "-A"], timeout=15.0)
        if add_res.returncode != 0:
            capture_error = add_res.stderr.decode("utf-8", errors="replace").strip()

        names_res = _git(wt, ["diff", "--cached", "--name-only", "-z", "HEAD"], timeout=10.0)
        changed_rel_from_root = [
            os.fsdecode(part) for part in names_res.stdout.split(b"\0") if part
        ]

        allowed_resolved = [Path(p).resolve() for p in session.orig_allowed_paths]
        for rel in sorted(set(changed_rel_from_root)):
            orig_fp = (git_root / rel).resolve()
            try:
                disp = str(orig_fp.relative_to(session.orig_cwd))
            except ValueError:
                disp = rel
            changed_display.append(disp)
            if allowed_resolved:
                if not any(orig_fp == ap or orig_fp.is_relative_to(ap) for ap in allowed_resolved):
                    scope_violations.append(disp)
            elif not (orig_fp == session.orig_cwd or orig_fp.is_relative_to(session.orig_cwd)):
                scope_violations.append(disp)

        if changed_display:
            stat_res = _git(wt, ["diff", "--cached", "--stat", "HEAD"], timeout=10.0)
            diff_stat = stat_res.stdout.decode("utf-8", errors="replace").strip()

            if keep_patch:
                patch_res = _git(wt, ["diff", "--cached", "--binary", "HEAD"], timeout=20.0)
                if patch_res.returncode == 0 and patch_res.stdout:
                    ensure_worktree_dirs()
                    pfile = PATCHES_DIR / f"{session.job_id}.patch"
                    pfile.write_bytes(patch_res.stdout)
                    patch_path = str(pfile)
                    patch_status = "ready"
                elif patch_res.returncode != 0:
                    capture_error = patch_res.stderr.decode("utf-8", errors="replace").strip()
                    patch_status = "error"
            else:
                patch_status = "discarded"
    except Exception as exc:
        capture_error = str(exc)
        patch_status = "error"
    finally:
        # Always tear down the temporary checkout so `.git/worktrees` stays clean
        remove_worktree(git_root, wt)

    return {
        "git_root": str(git_root),
        "changed_files": changed_display,
        "scope_violations": scope_violations,
        "diff_stat": diff_stat,
        "patch_path": patch_path,
        "patch_status": patch_status,
        "dirty_main_tree": session.dirty_main_tree,
        "capture_error": capture_error,
    }


def apply_saved_patch(git_root: str, patch_path: str) -> tuple[bool, str]:
    """Atomically verify (`git apply --check`) then apply a saved worktree patch (serialized by lock)."""
    pfile = Path(patch_path)
    if not pfile.is_file():
        return False, f"补丁文件不存在: {patch_path}"
    if not Path(git_root).is_dir():
        return False, f"Git 仓库目录不存在: {git_root}"

    ensure_worktree_dirs()
    lock_file = CACHE_DIR / "git_apply.lock"
    with exclusive_file_lock(lock_file):
        chk = _git(git_root, ["apply", "--check", "--whitespace=nowarn", str(pfile)], timeout=15.0)
        if chk.returncode != 0:
            err = chk.stderr.decode("utf-8", errors="replace").strip() or "补丁与主工作区存在冲突"
            return False, f"补丁预检冲突（主工作区未做任何改动）：{err[:400]}"

        app = _git(git_root, ["apply", "--whitespace=nowarn", str(pfile)], timeout=15.0)
        if app.returncode != 0:
            err = app.stderr.decode("utf-8", errors="replace").strip() or "应用补丁失败"
            return False, f"应用补丁失败：{err[:400]}"

        return True, "已成功将隔离写入的改动合入主工作区"


def discard_saved_patch(patch_path: str | None) -> bool:
    if not patch_path:
        return True
    try:
        Path(patch_path).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def prune_stale_worktrees(active_job_ids: set[str], max_age_sec: float = 3600.0) -> int:
    """Clean up leftover worktree folders from crashed runs and very old unreferenced dirs."""
    if not WORKTREES_DIR.is_dir():
        return 0
    cleaned = 0
    now = time.time()
    for entry in list(WORKTREES_DIR.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name in active_job_ids:
            continue
        try:
            age = now - entry.stat().st_mtime
        except OSError:
            age = max_age_sec + 1
        if age < max_age_sec:
            continue
        # Try reading `.git` gitdir pointer to prune from parent repo cleanly
        git_file = entry / ".git"
        parent_repo: Path | None = None
        if git_file.is_file():
            try:
                txt = git_file.read_text(encoding="utf-8", errors="ignore").strip()
                if txt.startswith("gitdir:"):
                    gd = Path(txt.split(":", 1)[1].strip())
                    # .../<repo>/.git/worktrees/<name> -> parents[2] is <repo>
                    if gd.parent.name == "worktrees" and gd.parents[1].name == ".git":
                        parent_repo = gd.parents[2]
            except Exception:
                pass
        if parent_repo and parent_repo.is_dir():
            remove_worktree(parent_repo, entry)
        else:
            rmtree_force(entry)
        cleaned += 1
    return cleaned
