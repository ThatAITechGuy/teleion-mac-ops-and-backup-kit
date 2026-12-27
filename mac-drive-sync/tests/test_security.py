"""Unit tests for fail-closed security path filters, secret scanning, and redaction."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mac_drive_sync.config import load_config
from mac_drive_sync.security import (
    classify_relative_path,
    redact_secrets,
    scan_file_for_secrets,
    scan_text_for_secrets,
)


def _make_test_config(tmp: Path) -> Path:
    cfg = {
        "version": "1.0.0",
        "host_name": "test-host",
        "state_dir": str(tmp / "state"),
        "rclone": {
            "binary": "rclone",
            "remote": "gdrive",
            "archive_root": "99_COLD_ARCHIVE_BY_HOST/TestSync",
            "control_plane_root": "00_CONTROL_PLANE/test_sync",
            "versions_subdir": "_versions",
            "ca_cert": "/etc/ssl/cert.pem",
        },
        "global_exclude_dir_names": ["node_modules", "__pycache__", ".venv"],
        "global_exclude_file_patterns": [".DS_Store", "*.pyc", "*-wal", "*-shm"],
        "sensitive_dir_names": ["Private", ".ssh", ".secrets"],
        "sensitive_file_patterns": [".env", ".env.*", "auth.json", "*.pem", "*.key"],
        "sources": [],
    }
    p = tmp / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


class SecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config(_make_test_config(Path(self.tmp.name)))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sensitive_paths_blocked_fail_closed(self) -> None:
        self.assertEqual(classify_relative_path(".env", self.cfg).classification, "sensitive")
        self.assertEqual(classify_relative_path("app/.env.local", self.cfg).classification, "sensitive")
        self.assertEqual(classify_relative_path("auth.json", self.cfg).classification, "sensitive")
        self.assertEqual(classify_relative_path("keys/server.pem", self.cfg).classification, "sensitive")
        self.assertEqual(classify_relative_path("Private/tax.pdf", self.cfg).classification, "sensitive")
        self.assertEqual(classify_relative_path("Private", self.cfg, is_dir=True).classification, "sensitive")

    def test_excluded_bloat_skipped(self) -> None:
        self.assertEqual(classify_relative_path("node_modules/pkg/index.js", self.cfg).classification, "excluded")
        self.assertEqual(classify_relative_path(".git/config", self.cfg).classification, "excluded")
        self.assertEqual(classify_relative_path("dir/.DS_Store", self.cfg).classification, "excluded")
        self.assertEqual(classify_relative_path("db.sqlite-wal", self.cfg).classification, "excluded")
        self.assertEqual(
            classify_relative_path("sub/skip.txt", self.cfg, exclude_rel_prefixes=("sub",)).classification,
            "excluded",
        )

    def test_normal_files_allowed(self) -> None:
        d = classify_relative_path("notes/2026-12-20/plan.md", self.cfg)
        self.assertTrue(d.allowed)
        self.assertEqual(d.classification, "ok")

    def test_secret_detection_and_redaction(self) -> None:
        fake_key = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5"
        fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
        sample = f"token={fake_key}\naws={fake_aws}\nhello world\n"
        rules = scan_text_for_secrets(sample)
        self.assertIn("OPENAI_API_KEY", rules)
        self.assertIn("AWS_ACCESS_KEY_ID", rules)

        redacted, counts = redact_secrets(sample)
        self.assertNotIn(fake_key, redacted)
        self.assertNotIn(fake_aws, redacted)
        self.assertIn("[REDACTED:OPENAI_API_KEY]", redacted)
        self.assertIn("[REDACTED:AWS_ACCESS_KEY_ID]", redacted)
        self.assertEqual(counts["OPENAI_API_KEY"], 1)
        self.assertEqual(counts["AWS_ACCESS_KEY_ID"], 1)

    def test_file_secret_scan_ignores_binary(self) -> None:
        bin_file = Path(self.tmp.name) / "blob.json"
        bin_file.write_bytes(b"\x00\x01\x02" + b"sk-" + b"A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5")
        self.assertEqual(scan_file_for_secrets(bin_file, bin_file.stat().st_size, 1024 * 1024), [])


if __name__ == "__main__":
    unittest.main()
