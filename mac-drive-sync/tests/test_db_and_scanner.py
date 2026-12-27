"""Unit tests for SQLite catalog, incremental scanning, change detection, and FTS5 search."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from mac_drive_sync.config import load_config
from mac_drive_sync.db import CatalogDB, utc_now_iso
from mac_drive_sync.scanner import scan_sources


class ScannerAndDBTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src_dir = self.root / "workspace"
        self.src_dir.mkdir()

        cfg_data = {
            "version": "1.0.0",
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
            "global_exclude_dir_names": ["node_modules", "__pycache__"],
            "global_exclude_file_patterns": [".DS_Store"],
            "sensitive_dir_names": ["Private"],
            "sensitive_file_patterns": [".env", "*.key"],
            "sources": [
                {
                    "name": "ws",
                    "label": "Test Workspace",
                    "local_path": str(self.src_dir),
                    "drive_subdir": "Workspace",
                    "priority": 10,
                    "category": "active_knowledge",
                    "recursive": True,
                    "exclude_rel_prefixes": [],
                }
            ],
        }
        cfg_path = self.root / "config.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        self.cfg = load_config(cfg_path)
        self.cfg.ensure_state_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_scan_quarantines_secrets_detects_updates_and_searches_fts(self) -> None:
        doc = self.src_dir / "notes.md"
        doc.write_text("# Mission Plan\nBuild continuous Google Drive pipeline.\n", encoding="utf-8")

        secret_doc = self.src_dir / "leaked.txt"
        secret_doc.write_text("key=" + "sk-ant-" + "AbCdEfGhIjKlMnOpQrStUvWxYz1234\n", encoding="utf-8")

        env_file = self.src_dir / ".env"
        env_file.write_text("SECRET=123\n", encoding="utf-8")

        # Duplicate file
        dup_dir = self.src_dir / "copy"
        dup_dir.mkdir()
        big_payload = "x" * 5000
        (self.src_dir / "orig.txt").write_text(big_payload, encoding="utf-8")
        (dup_dir / "dup.txt").write_text(big_payload, encoding="utf-8")

        with CatalogDB(self.cfg.db_path) as db:
            s1 = scan_sources(db, self.cfg)
            self.assertEqual(s1.new_files, 3)  # notes.md, orig.txt, dup.txt
            self.assertEqual(s1.quarantined_secret_files, 1)  # leaked.txt
            self.assertEqual(s1.sensitive_skipped_files, 1)  # .env

            # FTS search finds notes.md
            hits = db.search_fts("continuous")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["rel_path"], "notes.md")

            # Duplicate cluster detected
            dups = db.get_duplicate_clusters(min_size_bytes=1024)
            self.assertEqual(len(dups), 1)
            self.assertEqual(dups[0]["reclaimable_bytes"], 5000)

            # Mark notes.md as verified
            row = db.get_files_by_source("ws")[str(doc)]
            db.mark_verified(
                file_id=int(row["id"]),
                remote_md5=row["local_md5"],
                remote_sha256=row["local_sha256"],
                remote_size=int(row["size_bytes"]),
                drive_file_id="DRIVE_ID_1",
                now_utc=utc_now_iso(),
            )
            db.conn.commit()

            # Touch mtime without changing content -> stays verified
            os.utime(doc, (doc.stat().st_atime + 10, doc.stat().st_mtime + 10))
            s2 = scan_sources(db, self.cfg)
            self.assertEqual(s2.updated_files, 0)
            row2 = db.get_files_by_source("ws")[str(doc)]
            self.assertEqual(row2["status"], "verified")

            # Modify content -> transitions to pending_update
            doc.write_text("# Mission Plan v2\nUpdated continuous sync details.\n", encoding="utf-8")
            s3 = scan_sources(db, self.cfg)
            self.assertEqual(s3.updated_files, 1)
            row3 = db.get_files_by_source("ws")[str(doc)]
            self.assertEqual(row3["status"], "pending_update")

            # Remove dup.txt -> marked missing_local
            (dup_dir / "dup.txt").unlink()
            s4 = scan_sources(db, self.cfg)
            self.assertEqual(s4.missing_local_files, 1)

            # Simulate macOS TCC PermissionError on source root -> existing rows MUST NOT be marked missing!
            orig_mode = self.src_dir.stat().st_mode
            try:
                os.chmod(self.src_dir, 0o000)
                s5 = scan_sources(db, self.cfg)
                self.assertEqual(len(s5.permission_denied_sources), 1)
                self.assertEqual(s5.missing_local_files, 0)
                rows_after = db.get_files_by_source("ws")
                self.assertEqual(int(rows_after[str(doc)]["present_local"]), 1)
            finally:
                os.chmod(self.src_dir, orig_mode)

            # Verify unchanged scan does not rewrite unchanged rows & compact preserves FTS search
            before_seen = db.get_files_by_source("ws")[str(doc)]["last_seen_utc"]
            s6 = scan_sources(db, self.cfg)
            self.assertEqual(s6.new_files, 0)
            self.assertEqual(s6.updated_files, 0)
            after_seen = db.get_files_by_source("ws")[str(doc)]["last_seen_utc"]
            self.assertEqual(before_seen, after_seen)

            # Verify files_au trigger is column-scoped (UPDATE OF ...)
            trig_sql = db.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='files_au'"
            ).fetchone()[0]
            self.assertIn("UPDATE OF", trig_sql.upper())

            # Verify compact & reconcile_interrupted_runs
            db.start_run("stale-run-1", "full")
            self.assertEqual(db.reconcile_interrupted_runs(), 1)
            st = db.conn.execute("SELECT status FROM runs WHERE run_id='stale-run-1'").fetchone()[0]
            self.assertEqual(st, "interrupted")

            cmp_res = db.compact()
            self.assertGreater(cmp_res["after_db_bytes"], 0)
            self.assertEqual(len(db.search_fts("continuous")), 1)


if __name__ == "__main__":
    unittest.main()
