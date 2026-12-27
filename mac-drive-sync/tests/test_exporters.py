"""Unit tests for extended redacted agent, bookmarks, and env-kit exporters."""

from __future__ import annotations

import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mac_drive_sync.config import load_config
from mac_drive_sync.improver import (
    stage_bookmarks_export,
    stage_env_rebuild_kit,
    stage_redacted_agent_exports,
)


class ExtendedExportersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake_secret = "sk-" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5"

        # 1. Fake Codex memories DB
        self.mem_db = self.root / "memories_1.sqlite"
        con = sqlite3.connect(str(self.mem_db))
        con.execute("CREATE TABLE stage1_outputs (thread_id TEXT, raw_memory TEXT)")
        con.execute("INSERT INTO stage1_outputs VALUES ('t1', ?)", (f"remember key {self.fake_secret}",))
        con.commit()
        con.close()

        # 2. Fake OpenCode live DB with forbidden credential/account tables
        self.oc_db = self.root / "opencode.db"
        con = sqlite3.connect(str(self.oc_db))
        con.execute("CREATE TABLE credential (id TEXT, secret TEXT)")
        con.execute("INSERT INTO credential VALUES ('c1', 'TOP_SECRET_CRED_NEVER_EXPORT')")
        con.execute("CREATE TABLE account (id TEXT, access_token TEXT)")
        con.execute("INSERT INTO account VALUES ('a1', 'TOP_SECRET_ACCOUNT_TOKEN')")
        con.execute("CREATE TABLE control_account (email TEXT, refresh_token TEXT)")
        con.execute("INSERT INTO control_account VALUES ('x@y', 'TOP_SECRET_CONTROL_TOKEN')")
        con.execute("CREATE TABLE project (id TEXT, worktree TEXT, vcs TEXT, name TEXT, time_created INT, time_updated INT)")
        con.execute("INSERT INTO project VALUES ('p1', '/work', 'git', 'demo', 1, 2)")
        con.execute("CREATE TABLE session_v2 (id TEXT, project_id TEXT, title TEXT, directory TEXT, time_created INT, time_updated INT)")
        con.execute("INSERT INTO session_v2 VALUES ('s1', 'p1', 'My session', '/work', 1, 2)")
        con.execute("CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INT, time_created INT, data TEXT)")
        con.execute("INSERT INTO session_message VALUES ('m1', 's1', 'user', 1, 1, ?)", (f"use {self.fake_secret}",))
        con.commit()
        con.close()

        # 3. Fake Gemini brain dir
        self.brain_dir = self.root / "brain"
        conv = self.brain_dir / "conv-123"
        (conv / "scratch").mkdir(parents=True)
        (conv / ".system_generated" / "logs").mkdir(parents=True)
        (conv / "notes.md").write_text(f"# Plan\ntoken={self.fake_secret}\n", encoding="utf-8")
        (conv / "scratch" / "helper.py").write_text("print('hi')\n", encoding="utf-8")
        (conv / ".system_generated" / "logs" / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": f"hello {self.fake_secret}"}) + "\n"
            + json.dumps({"step_index": 1, "type": "GENERIC", "content": "RAW_TOOL_STDOUT_SHOULD_SKIP"}) + "\n"
            + json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "content": "Done!"}) + "\n",
            encoding="utf-8",
        )

        # 4. Fake Skydive Tasks DB (with ciphertext files table)
        self.sky_dir = self.root / "skydive_tasks" / "bucket1"
        self.sky_dir.mkdir(parents=True)
        sky_db = self.sky_dir / "primary.sqlite3"
        con = sqlite3.connect(str(sky_db))
        con.execute("CREATE TABLE files (id TEXT, ciphertext BLOB)")
        con.execute("INSERT INTO files VALUES ('f1', ?)", (b"CIPHERTEXT_NEVER_EXPORT",))
        con.execute("CREATE TABLE tasks (id INT, record BLOB)")
        con.execute("INSERT INTO tasks VALUES (1, ?)", (f'{{"title":"Build app {self.fake_secret}"}}'.encode(),))
        con.execute("CREATE TABLE history_items (id TEXT, kind TEXT, created INT, record BLOB)")
        con.execute("INSERT INTO history_items VALUES ('h1', 'user_text', 100, ?)", (b'{"text":"hello"}',))
        con.execute("INSERT INTO history_items VALUES ('h2', 'command_result', 101, ?)", (b'CMD_OUT_SKIP',))
        con.commit()
        con.close()

        cfg_data = {
            "version": "2.0.0",
            "host_name": "test-mac",
            "state_dir": str(self.root / "state"),
            "rclone": {
                "binary": "rclone",
                "remote": "gdrive",
                "archive_root": "99_COLD_ARCHIVE_BY_HOST/TestMac",
                "control_plane_root": "00_CONTROL_PLANE/test_mac",
                "versions_subdir": "_versions",
                "ca_cert": "/etc/ssl/cert.pem",
            },
            "global_exclude_dir_names": ["node_modules"],
            "global_exclude_file_patterns": [".DS_Store"],
            "sensitive_dir_names": [".ssh", "colab-cli", "gcloud", "tdata"],
            "sensitive_file_patterns": [".env", "auth.json", "antigravity-oauth-token*"],
            "sources": [],
            "agent_export_sources": {
                "codex_memories_db": str(self.mem_db),
                "opencode_live_db": str(self.oc_db),
                "gemini_brain_dir": str(self.brain_dir),
                "skydive_tasks_dir": str(self.root / "skydive_tasks"),
            },
        }
        cfg_path = self.root / "config.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        self.cfg = load_config(cfg_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extended_agent_exports_redact_and_exclude_sensitive_tables(self) -> None:
        receipt = stage_redacted_agent_exports(self.cfg)
        self.assertGreaterEqual(receipt["exported_files"], 7)
        self.assertGreaterEqual(receipt["redactions_by_rule"].get("OPENAI_API_KEY", 0), 4)

        ex = self.cfg.agent_exports_dir
        # Check Codex memories
        mem_txt = (ex / "codex" / "CODEX_MEMORIES.json").read_text(encoding="utf-8")
        self.assertNotIn(self.fake_secret, mem_txt)
        self.assertIn("[REDACTED:OPENAI_API_KEY]", mem_txt)

        # Check OpenCode live (never exports credential/account/control_account)
        inv = json.loads((ex / "opencode" / "OPENCODE_LIVE_INVENTORY.json").read_text(encoding="utf-8"))
        self.assertEqual(inv["tables"]["credential"], "STRICTLY_EXCLUDED_FOR_SECRET_HYGIENE")
        self.assertEqual(inv["tables"]["account"], "STRICTLY_EXCLUDED_FOR_SECRET_HYGIENE")
        self.assertEqual(inv["tables"]["control_account"], "STRICTLY_EXCLUDED_FOR_SECRET_HYGIENE")
        sess = gzip.decompress((ex / "opencode" / "OPENCODE_LIVE_SESSIONS.jsonl.gz").read_bytes()).decode()
        dlg = gzip.decompress((ex / "opencode" / "OPENCODE_LIVE_DIALOGUE_DIGEST.jsonl.gz").read_bytes()).decode()
        for blob in (sess, dlg):
            self.assertNotIn("TOP_SECRET_CRED_NEVER_EXPORT", blob)
            self.assertNotIn("TOP_SECRET_ACCOUNT_TOKEN", blob)
            self.assertNotIn("TOP_SECRET_CONTROL_TOKEN", blob)
            self.assertNotIn(self.fake_secret, blob)
        self.assertIn("My session", sess)
        self.assertIn("[REDACTED:OPENAI_API_KEY]", dlg)

        # Check Gemini brain artifacts & dialogue digest
        note_txt = (ex / "gemini" / "brain_artifacts" / "conv-123" / "notes.md").read_text(encoding="utf-8")
        self.assertNotIn(self.fake_secret, note_txt)
        self.assertTrue((ex / "gemini" / "brain_artifacts" / "conv-123" / "scratch" / "helper.py").exists())
        gdlg = gzip.decompress((ex / "gemini" / "ANTIGRAVITY_DIALOGUE_DIGEST.jsonl.gz").read_bytes()).decode()
        self.assertNotIn(self.fake_secret, gdlg)
        self.assertNotIn("RAW_TOOL_STDOUT_SHOULD_SKIP", gdlg)
        self.assertIn("Done!", gdlg)

        # Check Skydive Tasks
        stasks = gzip.decompress((ex / "skydive" / "SKYDIVE_TASKS.jsonl.gz").read_bytes()).decode()
        shist = gzip.decompress((ex / "skydive" / "SKYDIVE_HISTORY_DIGEST.jsonl.gz").read_bytes()).decode()
        self.assertNotIn(self.fake_secret, stasks)
        self.assertNotIn("CIPHERTEXT_NEVER_EXPORT", stasks + shist)
        self.assertNotIn("CMD_OUT_SKIP", shist)
        self.assertIn("hello", shist)

    def test_bookmarks_and_env_kit_staging_redact_and_block_sensitive(self) -> None:
        bdir = self.root / "browser" / "Default"
        bdir.mkdir(parents=True)
        (bdir / "Bookmarks").write_text(
            json.dumps({"roots": {"bar": [{"url": f"https://example.com/?k={self.fake_secret}"}]}}),
            encoding="utf-8",
        )
        bm = stage_bookmarks_export(self.cfg, browser_roots=(("edge-dev", str(self.root / "browser")),))
        self.assertEqual(bm["exported_files"], 1)
        out_bm = (self.cfg.state_dir / "bookmarks_export" / "edge-dev" / "Default" / "Bookmarks.json").read_text(encoding="utf-8")
        self.assertNotIn(self.fake_secret, out_bm)
        self.assertIn("[REDACTED:OPENAI_API_KEY]", out_bm)

        # Env rebuild kit
        dotfiles = self.root / "dots"
        dotfiles.mkdir()
        (dotfiles / ".zshrc").write_text(f"export PATH=/opt/homebrew/bin:$PATH\n# {self.fake_secret}\n", encoding="utf-8")
        (dotfiles / "auth.json").write_text('{"token":"should_not_copy"}\n', encoding="utf-8")
        ek = stage_env_rebuild_kit(
            self.cfg,
            items=(("shell/.zshrc", str(dotfiles / ".zshrc")), ("bad/auth.json", str(dotfiles / "auth.json"))),
        )
        self.assertEqual(ek["exported_files"], 1)
        out_rc = (self.cfg.state_dir / "env_kit" / "shell" / ".zshrc").read_text(encoding="utf-8")
        self.assertNotIn(self.fake_secret, out_rc)
        self.assertFalse((self.cfg.state_dir / "env_kit" / "bad" / "auth.json").exists())


if __name__ == "__main__":
    unittest.main()
