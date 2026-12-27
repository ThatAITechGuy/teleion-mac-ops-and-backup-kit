"""End-to-end tests for SyncEngine v2.0, cross-Drive MD5 dedup, DRIVE_ATLAS,
Medallion Bronze packs, inode-aware reclaim, and zero-em-dash formatting.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from mac_drive_sync.config import load_config
from mac_drive_sync.db import CatalogDB
from mac_drive_sync.engine import SyncEngine
from mac_drive_sync.rclone_client import CommandResult
from mac_drive_sync.reclaim import apply_trash, preview_trash


class FakeRcloneClient:
    """In-memory mock of RcloneClient simulating Google Drive uploads, dedup roots, & checksums."""

    def __init__(self, archive_root: str) -> None:
        self.archive_root = archive_root.strip("/")
        self.remote_files: dict[str, dict[str, Any]] = {}
        self.existing_drive_roots: dict[str, list[dict[str, Any]]] = {}
        self.control_plane_uploads: int = 0
        self.bronze_uploads: int = 0
        self.guide_uploads: list[str] = []
        self.fail_live_verify_for: set[str] = set()

    def copy_batch(
        self,
        local_root: Path,
        drive_subdir: str,
        rel_paths: list[str],
        date_str: str,
        run_id: str,
    ) -> CommandResult:
        for rp in rel_paths:
            src = local_root / rp
            data = src.read_bytes()
            key = f"{drive_subdir.strip('/')}/{rp}".strip("/")
            self.remote_files[key] = {
                "id": f"gdrive_id_{hashlib.md5(key.encode()).hexdigest()[:10]}",
                "size": len(data),
                "md5": hashlib.md5(data).hexdigest(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "mod_time": "2026-12-20T18:00:00Z",
            }
        return CommandResult(0, "", "", ["rclone", "copy"])

    def check_batch(
        self,
        local_root: Path,
        drive_subdir: str,
        rel_paths: list[str],
    ) -> CommandResult:
        return CommandResult(0, "", "0 differences found", ["rclone", "check"])

    def lsjson_batch(
        self,
        drive_subdir: str,
        rel_paths: list[str],
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rp in rel_paths:
            key = f"{drive_subdir.strip('/')}/{rp}".strip("/")
            if key in self.remote_files:
                out[rp] = dict(self.remote_files[key])
        return out

    def lsjson_remote_root(self, drive_root: str) -> tuple[list[dict[str, Any]], str | None]:
        return list(self.existing_drive_roots.get(drive_root, [])), None

    def lsjson_archive_root(self) -> tuple[list[dict[str, Any]], str | None]:
        out: list[dict[str, Any]] = []
        for path, meta in self.remote_files.items():
            out.append(
                {
                    "path": path,
                    "size": int(meta["size"]),
                    "md5": meta["md5"],
                    "sha256": meta.get("sha256", ""),
                    "id": meta["id"],
                    "mod_time": meta.get("mod_time", ""),
                }
            )
        return out, None

    def copy_single_file(self, local_file: Path, remote_file_path: str) -> CommandResult:
        self.guide_uploads.append(remote_file_path)
        return CommandResult(0, "", "", ["rclone", "copyto"])

    def publish_control_plane(self, local_reports_dir: Path) -> CommandResult:
        self.control_plane_uploads += 1
        return CommandResult(0, "", "", ["rclone", "copy"])

    def publish_bronze_pack(self, local_bronze_dir: Path, date_str: str) -> CommandResult:
        self.bronze_uploads += 1
        return CommandResult(0, "", "", ["rclone", "copy"])

    def lsjson_control_plane_readback(self) -> list[dict[str, Any]]:
        return [{"ID": "cp_1", "IsDir": False, "MimeType": "application/json", "ModTime": "2026-12-20T23:50:00Z", "Name": "STATUS.json", "Path": "STATUS.json", "Size": 1000}]

    def verify_remote_file_live(
        self, drive_rel_path: str, is_full_drive_path: bool = False
    ) -> dict[str, Any] | None:
        key = drive_rel_path.strip("/")
        if key in self.fail_live_verify_for:
            return None
        if is_full_drive_path:
            for items in self.existing_drive_roots.values():
                for it in items:
                    if it["full_drive_path"] == key:
                        return {
                            "id": it["drive_file_id"],
                            "size": it["size_bytes"],
                            "md5": it["md5"],
                            "sha256": it.get("sha256", ""),
                        }
            return None
        return dict(self.remote_files[key]) if key in self.remote_files else None


class EngineAndReclaimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.desktop = self.root / "Desktop"
        self.codex = self.root / "Codex"
        self.fake_trash = self.root / "FakeTrash"
        self.desktop.mkdir()
        self.codex.mkdir()

        cfg_data = {
            "version": "2.0.0",
            "host_name": "test-mac",
            "state_dir": str(self.root / "state"),
            "rclone": {
                "binary": "rclone",
                "remote": "gdrive",
                "archive_root": "99_COLD_ARCHIVE_BY_HOST/TestMac",
                "control_plane_root": "00_CONTROL_PLANE/test_mac",
                "control_plane_top": "00_CONTROL_PLANE",
                "bronze_landing_root": "Teleion Labs/Data Architecture (Medallion)/01 Bronze - Landing Zones (per account)/test-mac",
                "versions_subdir": "_versions",
                "ca_cert": "/etc/ssl/cert.pem",
            },
            "limits": {
                "max_files_per_run": 100,
                "max_bytes_per_run": 50 * 1024 * 1024,
                "max_files_per_batch": 50,
                "max_bytes_per_batch": 50 * 1024 * 1024,
                "reclaim_cold_min_bytes": 10000,
                "reclaim_cold_min_age_days": 1,
                "min_free_disk_gb": 0.01,
            },
            "global_exclude_dir_names": ["node_modules", ".poc-venv", ".tools"],
            "global_exclude_file_patterns": [".DS_Store", "*.log"],
            "sensitive_dir_names": ["Private"],
            "sensitive_file_patterns": [".env"],
            "remote_dedup_roots": ["Wildlight Studio 2026-12-13"],
            "sources": [
                {
                    "name": "desktop",
                    "label": "Desktop",
                    "local_path": str(self.desktop),
                    "drive_subdir": "Desktop",
                    "priority": 10,
                    "category": "desktop_assets",
                    "pillar": "06_PERSONAL_AND_SIDE_PROJECTS",
                    "recursive": True,
                    "exclude_rel_prefixes": [],
                },
                {
                    "name": "codex",
                    "label": "Codex",
                    "local_path": str(self.codex),
                    "drive_subdir": "Documents/Codex",
                    "priority": 20,
                    "category": "codex_archive",
                    "pillar": "03_CREATOR_MEDIA_STUDIOS_AND_ASSETS",
                    "recursive": True,
                    "exclude_rel_prefixes": [],
                },
            ],
            "agent_export_sources": {},
        }
        cfg_path = self.root / "config.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        self.cfg = load_config(cfg_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_full_cycle_cross_drive_dedup_atlas_bronze_and_reclaim(self) -> None:
        shot = self.desktop / "Screenshot 2026-12-20 at 10.00.00\u202fAM.png"
        shot.write_bytes(b"PNGDATA" * 1000)

        payload = b"VIDEOBYTES" * 2000  # 20,000 bytes
        orig_vid = self.codex / "master.mp4"
        dup_vid = self.codex / "staging_copy_master.mp4"
        orig_vid.write_bytes(payload)
        dup_vid.write_bytes(payload)
        old_ts = time.time() - (10 * 86400)
        os.utime(orig_vid, (old_ts, old_ts))
        os.utime(dup_vid, (old_ts, old_ts))

        # Already-on-Drive file (should be skipped by cross-Drive MD5 dedup!)
        already_bytes = b"WILDLIGHT_FILM" * 2000  # 28,000 bytes
        already_local = self.codex / "01-The-Water-List.mp4"
        already_local.write_bytes(already_bytes)
        os.utime(already_local, (old_ts, old_ts))

        fake_rc = FakeRcloneClient(self.cfg.rclone.archive_root)
        fake_rc.existing_drive_roots["Wildlight Studio 2026-12-13"] = [
            {
                "remote_rel_path": "03 - Full films/01-The-Water-List.mp4",
                "full_drive_path": "Wildlight Studio 2026-12-13/03 - Full films/01-The-Water-List.mp4",
                "size_bytes": len(already_bytes),
                "md5": hashlib.md5(already_bytes).hexdigest(),
                "sha256": hashlib.sha256(already_bytes).hexdigest(),
                "drive_file_id": "EXISTING_DRIVE_FILM_ID",
                "mod_time": "2026-12-13T10:00:00Z",
            }
        ]
        engine = SyncEngine(self.cfg, rclone_client=fake_rc)

        # Dry run first -> nothing verified, reclaim must be EMPTY
        dry = engine.run_cycle(mode="full", dry_run=True)
        self.assertEqual(dry["run"]["status"], "ok")
        self.assertEqual(dry["run"]["verified_files"], 0)
        self.assertEqual(preview_trash(self.cfg, tier="all")["count"], 0)

        # Live full cycle with cross-Drive MD5 dedup -> 01-The-Water-List.mp4 skipped (dedup!), 3 others uploaded
        res = engine.run_cycle(mode="full", refresh_drive_dedup=True, dry_run=False)
        self.assertEqual(res["run"]["status"], "ok")
        self.assertEqual(res["run"]["cross_drive_dedup_files"], 1)
        self.assertEqual(res["run"]["verified_files"], 3)
        self.assertEqual(fake_rc.control_plane_uploads, 1)
        self.assertEqual(fake_rc.bronze_uploads, 1)

        # Verify fleet-standard artifacts + zero em dashes in generated Markdown
        for name in (
            "STATUS.json",
            "SYNC_REPORT.md",
            "00_POINTER_INDEX.md",
            "PRIORITIZED_REVIEW_BOARD.md",
            "DRIVE_ATLAS_INDEX.csv",
            "drive_atlas_macbook_air.sqlite",
            "DRIVE_ATLAS_MACBOOK_AIR.html",
            "CATALOG_INDEX.html",
            "VERIFIED_RECLAIM_CANDIDATES.md",
            "VERIFIED_RECLAIM_CANDIDATES.csv",
            "DUPLICATES_REPORT.md",
            "LOOSE_FILES_ORGANIZATION_PLAN.md",
            "KNOWLEDGE_CATALOG.md",
            "MANIFEST_LEDGER.jsonl.gz",
            "IMPROVEMENTS_CHANGELOG.md",
        ):
            p = self.cfg.reports_dir / name
            self.assertTrue(p.exists(), f"Missing {name}")
            if name.endswith(".md"):
                self.assertNotIn("\u2014", p.read_text(encoding="utf-8"), f"Em dash found in {name}")

        # Verify DRIVE_ATLAS sqlite has 4 verified items (3 uploaded + 1 cross-Drive dedup)
        ac = sqlite3.connect(str(self.cfg.reports_dir / "drive_atlas_macbook_air.sqlite"))
        self.assertEqual(ac.execute("SELECT COUNT(*) FROM items").fetchone()[0], 4)
        ac.close()

        # Verify Medallion Bronze pack files
        for bname in (
            "org_brain_entity_nodes.jsonl",
            "org_brain_entity_edges.jsonl",
            "org_brain_chunks.jsonl",
            "INGESTION_RECEIPT.json",
        ):
            self.assertTrue((self.cfg.bronze_dir / bname).exists(), f"Missing bronze {bname}")

        # Unified search finds remote Drive archive item too!
        with CatalogDB(self.cfg.db_path) as db:
            hits = db.search_fts("Water", scope="drive")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["drive_file_id"], "EXISTING_DRIVE_FILM_ID")

        # Tier 1 reclaim preview should show exact distinct-inode duplicate copy
        t1 = preview_trash(self.cfg, tier="tier1")
        self.assertEqual(t1["count"], 1)
        self.assertEqual(t1["items"][0]["local_path"], str(dup_vid))

        # Tier 2 reclaim preview should include cross-Drive matched 01-The-Water-List.mp4!
        t2 = preview_trash(self.cfg, tier="tier2")
        t2_paths = {x["local_path"] for x in t2["items"]}
        self.assertIn(str(already_local), t2_paths)

        # Safely move Tier 2 cross-Drive verified file to FakeTrash after live verification
        applied_t2 = apply_trash(
            self.cfg, tier="tier2", confirm=True, trash_dir=self.fake_trash, rclone_client=fake_rc
        )
        self.assertGreaterEqual(applied_t2["moved_count"], 1)
        self.assertFalse(already_local.exists())

        # Tier 1 safety gate: refuses without --confirm, blocks if live Drive probe fails, works when ok
        with self.assertRaises(RuntimeError):
            apply_trash(self.cfg, tier="tier1", confirm=False, trash_dir=self.fake_trash, rclone_client=fake_rc)

        fake_rc.fail_live_verify_for.add(t1["items"][0]["verified_drive_path"])
        blocked = apply_trash(
            self.cfg, tier="tier1", confirm=True, trash_dir=self.fake_trash, rclone_client=fake_rc
        )
        self.assertEqual(blocked["moved_count"], 0)
        self.assertTrue(dup_vid.exists())

        # After apply_trash changed catalog (4 -> 2 local files), reports rebuild once;
        # a subsequent truly quiet cycle reuses cached heavy reports.
        post_trash = engine.run_cycle(mode="full", dry_run=False)
        self.assertEqual(post_trash["run"]["status"], "ok")
        self.assertFalse(post_trash["run"]["notes"].get("heavy_reports_reused_cache"))

        quiet = engine.run_cycle(mode="full", dry_run=False)
        self.assertEqual(quiet["run"]["status"], "ok")
        self.assertEqual(quiet["run"]["verified_files"], 0)
        self.assertTrue(quiet["run"]["notes"].get("heavy_reports_reused_cache"))

        # Archive reconciliation recovers an already-uploaded file without re-uploading
        pre_uploaded = self.desktop / "already_on_drive.txt"
        pre_data = b"reconcile me safely\n"
        pre_uploaded.write_bytes(pre_data)
        fake_rc.remote_files["Desktop/already_on_drive.txt"] = {
            "id": "PRE_EXISTING_MIRROR_ID",
            "size": len(pre_data),
            "md5": hashlib.md5(pre_data).hexdigest(),
            "sha256": hashlib.sha256(pre_data).hexdigest(),
            "mod_time": "2026-12-21T01:00:00Z",
        }
        rec_run = engine.run_cycle(mode="full", reconcile_archive=True, dry_run=False)
        self.assertEqual(rec_run["run"]["status"], "ok")
        self.assertEqual(rec_run["run"]["notes"]["archive_reconcile"]["reconciled_files"], 1)
        self.assertEqual(rec_run["run"]["uploaded_files"], 0)
        with CatalogDB(self.cfg.db_path) as db:
            r = db.get_files_by_source("desktop")[str(pre_uploaded)]
            self.assertEqual(r["status"], "verified")
            self.assertEqual(r["drive_file_id"], "PRE_EXISTING_MIRROR_ID")


if __name__ == "__main__":
    unittest.main()
