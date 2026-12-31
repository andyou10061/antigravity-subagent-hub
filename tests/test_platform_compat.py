#!/usr/bin/env python3
"""Cross-platform & Windows compatibility tests for Antigravity SubAgent Hub."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import platform_utils  # noqa: E402


class PlatformCompatTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="subagent-hub-compat-")
        self.base = Path(self._tmp.name)
        self.cfg_dir = self.base / "cfg"
        self.cache_dir = self.base / "cache"
        os.environ["SUBAGENT_HUB_CONFIG_DIR"] = str(self.cfg_dir)
        os.environ["SUBAGENT_HUB_CACHE_DIR"] = str(self.cache_dir)

    def tearDown(self) -> None:
        platform_utils.rmtree_force(self.base)
        self._tmp.cleanup()

    def test_exclusive_file_lock_serializes_concurrent_writers(self) -> None:
        lock_file = self.base / "counter.lock"
        counter_file = self.base / "counter.txt"
        counter_file.write_text("0", encoding="utf-8")
        errors: list[Exception] = []

        def worker() -> None:
            try:
                for _ in range(15):
                    with platform_utils.exclusive_file_lock(lock_file, timeout_sec=10.0):
                        val = int(counter_file.read_text(encoding="utf-8"))
                        time.sleep(0.002)
                        counter_file.write_text(str(val + 1), encoding="utf-8")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30.0)

        self.assertEqual(errors, [])
        self.assertEqual(int(counter_file.read_text(encoding="utf-8")), 60)

    def test_atomic_replace_overwrites_existing_file(self) -> None:
        dst = self.base / "target.json"
        dst.write_text('{"v":1}', encoding="utf-8")
        src = self.base / "target.json.tmp"
        src.write_text('{"v":2,"zh":"中文测试"}', encoding="utf-8")

        platform_utils.atomic_replace(src, dst)
        self.assertFalse(src.exists())
        self.assertEqual(json.loads(dst.read_text(encoding="utf-8")), {"v": 2, "zh": "中文测试"})

    def test_is_pid_alive_does_not_terminate_process(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **platform_utils.subprocess_group_kwargs(),
        )
        try:
            # Repeated checks must never kill the target process (critical on Windows!)
            for _ in range(5):
                self.assertTrue(platform_utils.is_pid_alive(proc.pid))
                self.assertIsNone(proc.poll())
                time.sleep(0.05)
        finally:
            platform_utils.terminate_process_tree_sync(proc.pid, proc.pid)
            proc.wait(timeout=10)

        # Once exited, is_pid_alive must return False
        self.assertFalse(platform_utils.is_pid_alive(proc.pid))

    def test_terminate_process_tree_kills_grandchild(self) -> None:
        pid_file = self.base / "grandchild.pid"
        parent_script = (
            "import subprocess, sys, time\n"
            f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pid_file)!r}, 'w', encoding='utf-8').write(str(p.pid))\n"
            "time.sleep(60)\n"
        )

        async def _run() -> tuple[int, int, str]:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                parent_script,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                **platform_utils.subprocess_group_kwargs(),
            )
            deadline = time.monotonic() + 10.0
            while not pid_file.is_file() or not pid_file.read_text(encoding="utf-8").strip():
                if time.monotonic() > deadline:
                    raise TimeoutError("Grandchild did not record its PID in time")
                await asyncio.sleep(0.05)
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            self.assertTrue(platform_utils.is_pid_alive(proc.pid))
            self.assertTrue(platform_utils.is_pid_alive(child_pid))

            pgid = proc.pid if platform_utils.IS_WINDOWS else os.getpgid(proc.pid)
            sig = await platform_utils.terminate_process_tree_async(
                pid=proc.pid,
                pgid=pgid,
                proc=proc,
                grace_sec=1.5,
            )
            # Allow brief OS cleanup settle
            for _ in range(20):
                if not platform_utils.is_pid_alive(proc.pid) and not platform_utils.is_pid_alive(child_pid):
                    break
                await asyncio.sleep(0.1)
            return proc.pid, child_pid, sig

        parent_pid, child_pid, sig = asyncio.run(_run())
        self.assertIn(sig, ("SIGTERM", "SIGKILL"))
        self.assertFalse(platform_utils.is_pid_alive(parent_pid), "Parent process still alive")
        self.assertFalse(platform_utils.is_pid_alive(child_pid), "Grandchild process leaked!")

    def test_split_cli_args_preserves_windows_paths(self) -> None:
        args = platform_utils.split_cli_args(
            r'--config "C:\Program Files\Agent\cfg.json" -p {prompt}',
            force_windows=True,
        )
        self.assertEqual(args, ["--config", r"C:\Program Files\Agent\cfg.json", "-p", "{prompt}"])

        posix_args = platform_utils.split_cli_args('--mode json -p "{prompt}"', force_windows=False)
        self.assertEqual(posix_args, ["--mode", "json", "-p", "{prompt}"])

    def test_prepare_exec_command_unwraps_npm_cmd_shim(self) -> None:
        npm_dir = self.base / "npm"
        js_entry = npm_dir / "node_modules" / "demo-cli" / "bin" / "cli.js"
        js_entry.parent.mkdir(parents=True, exist_ok=True)
        js_entry.write_text("console.log('ok');\n", encoding="utf-8")

        # Create a fake local node.exe so test works identically on Linux/macOS/Windows
        fake_node = npm_dir / "node.exe"
        fake_node.write_text("", encoding="utf-8")

        shim = npm_dir / "demo.cmd"
        shim.write_text(
            "@ECHO off\r\n"
            "GOTO start\r\n"
            ":find_dp0\r\n"
            "SET dp0=%~dp0\r\n"
            "EXIT /b\r\n"
            ":start\r\n"
            'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\demo-cli\\bin\\cli.js" %*\r\n',
            encoding="utf-8",
        )

        prepared = platform_utils.prepare_exec_command([str(shim), "-p", "hello"], force_windows=True)
        self.assertEqual(prepared[0], str(fake_node))
        self.assertEqual(Path(prepared[1]).resolve(), js_entry.resolve())
        self.assertEqual(prepared[2:], ["-p", "hello"])

        # Generic non-node .cmd falls back to cmd.exe /d /c
        generic_cmd = npm_dir / "plain.cmd"
        generic_cmd.write_text("@echo off\r\necho hi %*\r\n", encoding="utf-8")
        wrapped = platform_utils.prepare_exec_command([str(generic_cmd), "arg1"], force_windows=True)
        self.assertIn("cmd", os.path.basename(wrapped[0]).lower())
        self.assertEqual(wrapped[1:3], ["/d", "/c"])
        self.assertEqual(wrapped[3:], [str(generic_cmd), "arg1"])

    @unittest.skipUnless(platform_utils.IS_WINDOWS, "Real .cmd execution runs on Windows")
    def test_windows_real_cmd_and_utf8_execution(self) -> None:
        import providers

        importlib.reload(providers)
        cmd_file = self.base / "echo_utf8.cmd"
        cmd_file.write_text(
            "@echo off\r\n"
            f'"{sys.executable}" -c "import sys; print(\'OK:\' + \'|\'.join(sys.argv[1:]))" %*\r\n',
            encoding="utf-8",
        )
        rc, out, err = providers._run_cmd_sync(
            [str(cmd_file), "hello world", "中文参数"],
            timeout=10.0,
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("OK:hello world|中文参数", out)

        # Also verify real Node.js npm-shim unwrapping executes multiline & %TEMP% safely
        if shutil.which("node"):
            npm_dir = self.base / "npm real"
            js_file = npm_dir / "node_modules" / "test-agent" / "cli.js"
            js_file.parent.mkdir(parents=True, exist_ok=True)
            js_file.write_text(
                "console.log(JSON.stringify({args: process.argv.slice(2)}));\n",
                encoding="utf-8",
            )
            shim = npm_dir / "test-agent.cmd"
            shim.write_text(
                "@ECHO off\r\n"
                'node "%~dp0\\node_modules\\test-agent\\cli.js" %*\r\n',
                encoding="utf-8",
            )
            rc2, out2, err2 = providers._run_cmd_sync(
                [str(shim), "-p", "line1\n%TEMP% & echo safe 中文"],
                timeout=10.0,
            )
            self.assertEqual(rc2, 0, err2)
            parsed = json.loads(out2)
            self.assertEqual(parsed["args"], ["-p", "line1\n%TEMP% & echo safe 中文"])

    def test_rmtree_force_deletes_readonly_files(self) -> None:
        ro_dir = self.base / "ro_tree" / "nested"
        ro_dir.mkdir(parents=True, exist_ok=True)
        ro_file = ro_dir / "pack.idx"
        ro_file.write_text("readonly", encoding="utf-8")
        os.chmod(ro_file, stat.S_IREAD)

        platform_utils.rmtree_force(self.base / "ro_tree")
        self.assertFalse((self.base / "ro_tree").exists())

    def test_hooks_run_under_python_dash_S_with_utf8(self) -> None:
        env = os.environ.copy()
        env["SUBAGENT_HUB_CONFIG_DIR"] = str(self.cfg_dir)
        env["SUBAGENT_HUB_CACHE_DIR"] = str(self.cache_dir)
        env["PYTHONUTF8"] = "1"
        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Write a config with one enabled worker + a running job with our own PID
        (self.cfg_dir / "config.json").write_text(
            json.dumps({
                "policy": {"delegation_mode": "proactive", "max_concurrent": 4, "default_workers": 2},
                "profiles": {
                    "demo-worker": {
                        "id": "demo-worker",
                        "provider": "codex",
                        "model": "gpt-5",
                        "model_display": "GPT-5",
                        "enabled": True,
                        "user_rule": "中文只读审查",
                    }
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        proj = self.base / "my-proj"
        proj.mkdir()
        (self.cache_dir / "state.json").write_text(
            json.dumps({
                "jobs": {
                    "job-live": {
                        "job_id": "job-live",
                        "conversation_id": "conv-123",
                        "status": "running",
                        "cwd": str(proj),
                        "pid": os.getpid(),
                        "started_at": time.time(),
                    }
                }
            }),
            encoding="utf-8",
        )

        # 1. PreInvocation hook with -S
        pre_payload = {
            "conversationId": "conv-123",
            "invocationNum": 0,
            "lastUserInput": "帮我审计代码库",
            "workspacePaths": [str(proj)],
        }
        r1 = subprocess.run(
            [sys.executable, "-S", str(REPO_ROOT / "hooks" / "pre_invocation_hook.py")],
            input=json.dumps(pre_payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=10,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)
        out1 = json.loads(r1.stdout)
        msg = out1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("demo-worker", msg)
        self.assertIn("job-live", msg)
        self.assertIn("中文只读审查", msg)

        # 2. PreToolUse associate_chat hook with -S
        assoc_payload = {
            "conversationId": "conv-123",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "subagent-hub_hub",
                    "ToolName": "subagent_run",
                    "Arguments": {"profile": "demo-worker", "task": "中文任务"},
                },
            },
        }
        r2 = subprocess.run(
            [sys.executable, "-S", str(REPO_ROOT / "hooks" / "associate_chat.py")],
            input=json.dumps(assoc_payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=10,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        out2 = json.loads(r2.stdout)
        self.assertEqual(out2["overwrite"]["Arguments"]["agy_chat_id"], "conv-123")

    @unittest.skipUnless(shutil.which("git"), "git is required for worktree end-to-end test")
    def test_worktree_create_capture_and_apply_patch(self) -> None:
        import state_store
        import worktree

        importlib.reload(state_store)
        importlib.reload(worktree)

        repo = self.base / "demo_repo"
        repo.mkdir()
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, env=git_env)
        (repo / "hello.txt").write_text("line1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, env=git_env)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True, env=git_env)

        sess, err = worktree.create_worktree("wt-job-1", str(repo), [str(repo)])
        self.assertIsNone(err)
        assert sess is not None
        (sess.effective_cwd / "hello.txt").write_text("line1\nline2-中文\n", encoding="utf-8")
        (sess.effective_cwd / "added.txt").write_text("new file\n", encoding="utf-8")

        cap = worktree.capture_and_cleanup_worktree(sess, keep_patch=True)
        self.assertEqual(cap["patch_status"], "ready", cap)
        self.assertFalse(sess.worktree_root.exists(), "Temporary worktree should be cleaned up")
        self.assertIn("hello.txt", cap["changed_files"])
        self.assertIn("added.txt", cap["changed_files"])
        self.assertEqual(cap["scope_violations"], [])

        ok, msg = worktree.apply_saved_patch(cap["git_root"], cap["patch_path"])
        self.assertTrue(ok, msg)
        self.assertIn("line2-中文", (repo / "hello.txt").read_text(encoding="utf-8"))
        self.assertTrue((repo / "added.txt").is_file())

    def test_doctor_secrets_and_terminal_add_cmd_platform_aware(self) -> None:
        import config_store
        import hub_server

        importlib.reload(config_store)
        importlib.reload(hub_server)

        config_store.set_provider_secret("codex", "sk-test-secret-value-123456")
        ui_state = hub_server._build_hub_ui_state()
        if platform_utils.IS_WINDOWS:
            self.assertIn("subagent-hub-add.cmd", ui_state["terminal_add_cmd"])
        else:
            self.assertIn("subagent-hub-add", ui_state["terminal_add_cmd"])
            self.assertNotIn(".cmd", ui_state["terminal_add_cmd"])

        doc = asyncio.run(hub_server.hub_run_doctor())
        self.assertTrue(doc.structured_content["ok"])
        sec_chk = next(c for c in doc.structured_content["checks"] if c["name"] == "Config & Secrets Storage")
        self.assertEqual(sec_chk["status"], "ok", sec_chk)


if __name__ == "__main__":
    unittest.main()
