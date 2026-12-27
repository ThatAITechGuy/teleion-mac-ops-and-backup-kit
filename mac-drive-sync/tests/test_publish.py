"""Tests for gated, per-file heavy Control Plane publishing (engine + rclone_client)."""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mac_drive_sync.config import load_config
from mac_drive_sync.engine import HEAVY_THRESHOLD_BYTES, SyncEngine
from mac_drive_sync.rclone_client import CommandResult, RcloneClient


class FakeHeavyRclone:
    def __init__(self) -> None:
        self.core_calls = 0
        self.uploaded: list[str] = []
        self.fail_names: set[str] = set()
        self.remote: dict[str, dict[str, Any]] = {}
        self.listing_calls = 0
        self.upload_kwargs: list[dict[str, Any]] = []

    def publish_control_plane_core(self, local_reports_dir: Path) -> CommandResult:
        self.core_calls += 1
        return CommandResult(0, "", "", ["rclone", "copy"])

    def lsjson_control_plane_hashes(self) -> tuple[dict[str, dict[str, Any]], str | None]:
        self.listing_calls += 1
        return dict(self.remote), None

    def publish_control_plane_file(self, local_file: Path, timeout: int = 900, chunk_size: str = "64M") -> CommandResult:
        self.upload_kwargs.append({"name": local_file.name, "timeout": timeout, "chunk_size": chunk_size})
        if local_file.name in self.fail_names:
            return CommandResult(124, "", f"rclone timed out after {timeout}s", ["rclone", "copyto"])
        self.uploaded.append(local_file.name)
        data = local_file.read_bytes()
        self.remote[local_file.name] = {"md5": hashlib.md5(data).hexdigest(), "size": len(data), "id": "x"}
        return CommandResult(0, "", "", ["rclone", "copyto"])

    def copy_single_file(self, local_file: Path, remote_file_path: str) -> CommandResult:
        return CommandResult(0, "", "", ["rclone", "copyto"])

    def publish_bronze_pack(self, local_bronze_dir: Path, date_str: str) -> CommandResult:
        return CommandResult(0, "", "", ["rclone", "copy"])

    def lsjson_control_plane_readback(self) -> list[dict[str, Any]]:
        return []


class HeavyPublishTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        cfg = {
            "version": "2.0.0",
            "host_name": "test-mac",
            "state_dir": str(root / "state"),
            "rclone": {
                "binary": "rclone",
                "remote": "gdrive",
                "archive_root": "99_COLD_ARCHIVE_BY_HOST/TestMac",
                "control_plane_root": "00_CONTROL_PLANE/test_mac",
                "control_plane_top": "00_CONTROL_PLANE",
                "versions_subdir": "_versions",
                "ca_cert": "/etc/ssl/cert.pem",
                "control_plane_folder_id": "CPFOLDER",
            },
            "limits": {},
            "sources": [],
        }
        cfg_path = root / "config.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.cfg = load_config(cfg_path)
        self.cfg.ensure_state_dirs()
        reports = self.cfg.reports_dir
        self.big_a = reports / "MANIFEST_LEDGER.jsonl.gz"
        self.big_b = reports / "CATALOG_INDEX.html"
        self.big_a.write_bytes(b"a" * (HEAVY_THRESHOLD_BYTES + 10))
        self.big_b.write_bytes(b"b" * (HEAVY_THRESHOLD_BYTES + 20))
        (reports / "STATUS.json").write_text("{}", encoding="utf-8")
        self.fake = FakeHeavyRclone()
        self.engine = SyncEngine(self.cfg, rclone_client=self.fake)  # type: ignore[arg-type]
        self.log = logging.getLogger("test_publish")
        self.log.addHandler(logging.NullHandler())
        self.log.propagate = False
        self.t0 = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _state(self) -> dict[str, Any]:
        return json.loads(self.engine.heavy_state_path.read_text(encoding="utf-8"))

    def test_first_publish_uploads_each_heavy_file_once_and_records_state(self) -> None:
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0)
        self.assertEqual(notes["status"], "published")
        self.assertEqual(sorted(self.fake.uploaded), sorted([self.big_a.name, self.big_b.name]))
        self.assertNotIn("STATUS.json", self.fake.uploaded)
        self.assertTrue(all(k["timeout"] == 900 and k["chunk_size"] == "64M" for k in self.fake.upload_kwargs))
        st = self._state()
        self.assertEqual(st["last_success_utc"], "2026-12-23T06:00:00Z")
        self.assertEqual(st["files"][self.big_a.name]["md5"], hashlib.md5(self.big_a.read_bytes()).hexdigest())

    def test_unchanged_content_skips_without_any_rclone_calls(self) -> None:
        self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0)
        self.fake.uploaded.clear()
        listing_before = self.fake.listing_calls
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0 + timedelta(days=3))
        self.assertEqual(notes["status"], "skipped_unchanged")
        self.assertEqual(self.fake.uploaded, [])
        self.assertEqual(self.fake.listing_calls, listing_before)

    def test_changed_content_waits_for_24h_window(self) -> None:
        self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0)
        self.big_a.write_bytes(b"c" * (HEAVY_THRESHOLD_BYTES + 10))
        self.fake.uploaded.clear()
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0 + timedelta(hours=5))
        self.assertEqual(notes["status"], "skipped_interval")
        self.assertEqual(notes["changed_files"], [self.big_a.name])
        self.assertEqual(self.fake.uploaded, [])
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0 + timedelta(hours=24, minutes=1))
        self.assertEqual(notes["status"], "published")
        self.assertEqual(self.fake.uploaded, [self.big_a.name])  # only the changed file

    def test_remote_md5_match_skips_upload(self) -> None:
        data = self.big_b.read_bytes()
        self.fake.remote[self.big_b.name] = {"md5": hashlib.md5(data).hexdigest(), "size": len(data), "id": "y"}
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0)
        self.assertEqual(notes["files"][self.big_b.name], "remote_md5_match")
        self.assertEqual(self.fake.uploaded, [self.big_a.name])
        self.assertEqual(notes["status"], "published")

    def test_one_failure_does_not_block_others_and_is_retried_after_window(self) -> None:
        self.fake.fail_names = {self.big_a.name}
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0)
        self.assertEqual(notes["status"], "partial")
        self.assertIn("failed (timeout", notes["files"][self.big_a.name])
        self.assertEqual(self.fake.uploaded, [self.big_b.name])
        st = self._state()
        self.assertNotIn(self.big_a.name, st["files"])
        self.assertNotIn("last_success_utc", st)
        # Within window: deferred. After window: only the failed file is retried.
        self.fake.fail_names = set()
        self.fake.uploaded.clear()
        self.assertEqual(
            self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0 + timedelta(hours=1))["status"],
            "skipped_interval",
        )
        notes = self.engine._publish_heavy_control_plane(logger=self.log, now=self.t0 + timedelta(hours=25))
        self.assertEqual(notes["status"], "published")
        self.assertEqual(self.fake.uploaded, [self.big_a.name])

    def test_fleet_publish_records_heavy_notes_and_core_is_every_run(self) -> None:
        run_stats: dict[str, Any] = {"run_id": "r1", "errors": 0, "notes": {}}
        self.engine._publish_fleet_artifacts(
            date_str="2026-12-23", status_payload={}, run_stats=run_stats, logger=self.log
        )
        self.engine._publish_fleet_artifacts(
            date_str="2026-12-23", status_payload={}, run_stats=run_stats, logger=self.log
        )
        self.assertEqual(self.fake.core_calls, 2)
        self.assertEqual(run_stats["notes"]["control_plane_heavy"]["status"], "skipped_unchanged")
        self.assertTrue(run_stats["notes"]["control_plane_published"])
        self.assertTrue(run_stats["notes"]["control_plane_heavy_published"])
        self.assertEqual(run_stats["errors"], 0)


class RcloneHeavyFlagTests(unittest.TestCase):
    def test_publish_control_plane_file_uses_copyto_single_transfer_64m(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg_path = Path(tmp.name) / "c.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "state_dir": tmp.name,
                    "rclone": {
                        "remote": "gdrive",
                        "archive_root": "A",
                        "control_plane_root": "00_CONTROL_PLANE/x",
                        "control_plane_folder_id": "CPID",
                    },
                    "sources": [],
                }
            ),
            encoding="utf-8",
        )
        client = RcloneClient(load_config(cfg_path).rclone)
        captured: dict[str, Any] = {}

        def fake_run(args: list[str], timeout: int | None = None) -> CommandResult:
            captured["args"] = args
            captured["timeout"] = timeout
            return CommandResult(0, "", "", args)

        client._run = fake_run  # type: ignore[method-assign]
        client.publish_control_plane_file(Path("/tmp/MANIFEST_LEDGER.jsonl.gz"), timeout=900)
        args = captured["args"]
        self.assertEqual(args[0], "copyto")
        self.assertEqual(args[2], "gdrive:MANIFEST_LEDGER.jsonl.gz")
        self.assertEqual(args[args.index("--drive-root-folder-id") + 1], "CPID")
        self.assertEqual(args[args.index("--transfers") + 1], "1")
        self.assertEqual(args[args.index("--drive-chunk-size") + 1], "64M")
        self.assertEqual(captured["timeout"], 900)
        for forbidden in ("delete", "purge", "move", "sync", "moveto", "deletefile"):
            self.assertNotIn(forbidden, args)


if __name__ == "__main__":
    unittest.main()
