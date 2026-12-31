#!/usr/bin/env python3
"""Automated unit & integration tests for Antigravity SubAgent Hub (Linux, macOS & Windows)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))


class SubAgentHubTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="subagent-hub-test-")
        base = Path(self._tmp.name)
        self.cfg_dir = base / "cfg"
        self.cache_dir = base / "cache"
        os.environ["SUBAGENT_HUB_CONFIG_DIR"] = str(self.cfg_dir)
        os.environ["SUBAGENT_HUB_CACHE_DIR"] = str(self.cache_dir)

        import importlib
        import platform_utils
        import config_store
        import state_store
        import worktree
        import providers
        import manager
        import hub_server

        importlib.reload(platform_utils)
        importlib.reload(config_store)
        importlib.reload(state_store)
        importlib.reload(worktree)
        importlib.reload(providers)
        importlib.reload(manager)
        importlib.reload(hub_server)

        self.config_store = config_store
        self.state_store = state_store
        self.providers = providers
        self.manager = manager
        self.hub_server = hub_server

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_builtin_pi_and_capsule_defaults(self) -> None:
        cfg = self.config_store.read_config()
        self.assertIn("pi_cli", self.providers.get_provider_order(cfg))
        self.assertEqual(cfg["ui"]["language"], "auto")
        self.assertEqual(cfg["capsule"]["linger_sec"], 0)
        self.assertFalse(cfg["capsule"]["show_tokens"])

    def test_custom_provider_crud_and_codex_toml_escaping(self) -> None:
        sample_bin = sys.executable
        sample_cwd = str(self.cfg_dir)
        res = asyncio.run(
            self.hub_server.hub_save_custom_provider(
                name='My "Quoted" Agent',
                binary=sample_bin,
                args_template="--cwd {cwd} {prompt}",
                model_flag="--model",
                default_models="m1, m2",
                accent="#ec4899",
            )
        )
        self.assertTrue(res.structured_content["ok"])
        cid = res.structured_content["provider_id"]
        cfg = self.config_store.read_config()
        cmd, env, err = self.providers.build_subprocess_invocation(
            cid, "m1", "default", "read", "hello world", sample_cwd, cfg
        )
        self.assertIsNone(err)
        self.assertEqual(cmd, [sample_bin, "--model", "m1", "--cwd", sample_cwd, "hello world"])
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)

        del_res = asyncio.run(self.hub_server.hub_delete_custom_provider(cid))
        self.assertTrue(del_res.structured_content["ok"])
        self.assertNotIn(cid, self.config_store.read_config()["custom_providers"])

    def test_terminal_add_agent_cli(self) -> None:
        env = os.environ.copy()
        env["SUBAGENT_HUB_CONFIG_DIR"] = str(self.cfg_dir)
        env["SUBAGENT_HUB_CACHE_DIR"] = str(self.cache_dir)
        env["PYTHONUTF8"] = "1"
        cli = [sys.executable, str(REPO_ROOT / "bin" / "add_agent.py")]

        add = subprocess.run(
            [*cli, sys.executable, "--name", "Term Echo", "--args", "-c {prompt}", "--models", "e1"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=15,
        )
        self.assertEqual(add.returncode, 0, add.stderr)

        lst = subprocess.run(
            [*cli, "--list"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=15,
        )
        self.assertEqual(lst.returncode, 0)
        self.assertIn("custom-term-echo", lst.stdout)

        rem = subprocess.run(
            [*cli, "--remove", "custom-term-echo"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=15,
        )
        self.assertEqual(rem.returncode, 0)

    def test_usage_harvesting_and_secret_redaction(self) -> None:
        acc_q = self.manager._empty_usage()
        self.manager._harvest_event_usage(acc_q, {"type": "result", "total_credits": 0.42, "usage": {"input_tokens": 0}})
        self.assertAlmostEqual(acc_q["credits"], 0.42, places=3)

        acc_cl = self.manager._empty_usage()
        self.manager._harvest_event_usage(
            acc_cl,
            {"type": "result", "total_cost_usd": 0.015, "usage": {"input_tokens": 1000, "output_tokens": 250, "cache_read_input_tokens": 3000}},
        )
        self.assertEqual(acc_cl["total_tokens"], 4250)

        acc_cx = self.manager._empty_usage()
        self.manager._harvest_event_usage(acc_cx, {"type": "turn.completed", "usage": {"input_tokens": 500, "output_tokens": 100}})
        self.manager._harvest_event_usage(acc_cx, {"type": "turn.completed", "usage": {"input_tokens": 300, "output_tokens": 50}})
        self.assertEqual(acc_cx["input_tokens"], 800)
        self.assertEqual(acc_cx["output_tokens"], 150)

        redacted = self.state_store.redact_secrets("Auth failed: Bearer sk-1234567890abcdef123456")
        self.assertNotIn("sk-1234567890abcdef123456", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_persistent_chat_history_and_owner_check(self) -> None:
        job = {
            "job_id": "job-1",
            "conversation_id": "chat-abc",
            "chat_wave": "job-1",
            "wave": "job-1",
            "status": "done",
            "started_at": 100.0,
            "ended_at": 105.0,
            "result_preview": "ok with sk-secret1234567890abcd",
        }
        self.state_store.mutate_state(lambda s: s["jobs"].__setitem__("job-1", job))
        self.state_store.save_chat_history_job(job)

        hfile = self.cfg_dir / "chat_history" / "chat-abc.json"
        self.assertTrue(hfile.is_file())
        saved = json.loads(hfile.read_text(encoding="utf-8"))
        self.assertIn("job-1", saved["jobs"])
        self.assertNotIn("sk-secret1234567890abcd", saved["jobs"]["job-1"]["result_preview"])

        # Cross-chat cancel must be blocked
        denied = json.loads(asyncio.run(self.hub_server.subagent_cancel("job-1", agy_chat_id="chat-other")))
        self.assertFalse(denied["ok"])

    def test_export_import_is_secret_free_and_doctor_sanitized(self) -> None:
        asyncio.run(
            self.hub_server.hub_save_api_profile(
                name="Test OpenAI",
                preset_id="openai",
                protocol="openai",
                base_url="https://api.openai.com/v1",
                api_key="sk-super-secret-value-9999",
            )
        )
        exp = asyncio.run(self.hub_server.hub_export_config())
        raw_json = exp.structured_content["config_json"]
        self.assertNotIn("sk-super-secret-value-9999", raw_json)

        imp = asyncio.run(self.hub_server.hub_import_config(raw_json, merge=True))
        self.assertTrue(imp.structured_content["ok"])

        doc = asyncio.run(self.hub_server.hub_run_doctor())
        self.assertTrue(doc.structured_content["ok"])
        self.assertNotIn(str(Path.home()), doc.structured_content["markdown"])


if __name__ == "__main__":
    unittest.main()
