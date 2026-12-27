"""Unit tests for streamed tar.gz bundling, verification gating, doc generators, and catalog states."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Any

from mac_drive_sync.bundler import (
    EM_DASH,
    BundleRunner,
    Member,
    assign_unique_parts,
    build_bundle_metadata,
    build_bundle_readme,
    build_manifest,
    build_source_index_csv,
    build_source_readme,
    build_sums,
    build_top_readme,
    plan_bundles,
    sanitize_doc_text,
    slugify,
    subtree_matches,
)
from mac_drive_sync.config import load_config
from mac_drive_sync.db import CatalogDB
from mac_drive_sync.scanner import scan_sources

FAKE_SECRET = "sk-ant-" + "AbCdEfGhIjKlMnOpQrStUvWxYz1234"


class _FakeStream:
    def __init__(self, up: "FakeUploader", rel: str) -> None:
        self.up = up
        self.rel = rel
        self.buf = io.BytesIO()
        self.aborted = False

    def write(self, data: bytes) -> None:
        self.buf.write(data)

    def finish(self) -> tuple[bool, str]:
        if self.up.fail_stream:
            return False, "googleapi: Error 403: Rate Limit Exceeded, rateLimitExceeded"
        self.up._store(self.rel, self.buf.getvalue())
        return True, ""

    def abort(self) -> None:
        self.aborted = True


class FakeUploader:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.ids: dict[str, str] = {}
        self.dirs: set[str] = set()
        self.corrupt_md5 = False
        self.fail_stream = False
        self.fail_index = False
        self.streams: list[_FakeStream] = []
        self._n = 0

    def _store(self, rel: str, data: bytes) -> None:
        self._n += 1
        self.files[rel] = data
        self.ids[rel] = f"FAKE_ID_{self._n}"

    def _info(self, rel: str) -> dict[str, Any]:
        data = self.files[rel]
        md5 = hashlib.md5(data).hexdigest()
        if self.corrupt_md5 and rel.endswith(".tar.gz"):
            md5 = "0" * 32
        return {"id": self.ids[rel], "size": len(data), "md5": md5, "sha256": ""}

    def ensure_dir(self, remote_rel: str) -> tuple[bool, str]:
        self.dirs.add(remote_rel.strip("/"))
        return True, ""

    def list_dir(self, remote_rel: str) -> dict[str, dict[str, Any]] | None:
        d = remote_rel.strip("/")
        return {
            rel.rsplit("/", 1)[1]: self._info(rel)
            for rel in self.files
            if rel.rsplit("/", 1)[0] == d
        }

    def stat(self, remote_rel: str) -> dict[str, Any] | None:
        return self._info(remote_rel) if remote_rel in self.files else None

    def open_stream(self, remote_rel: str) -> _FakeStream:
        s = _FakeStream(self, remote_rel)
        self.streams.append(s)
        return s

    def copy_files(self, local_dir: Path, remote_rel_dir: str, names: list[str]) -> tuple[bool, str]:
        for n in names:
            if self.fail_index and n.endswith(".index.jsonl.gz"):
                continue
            self._store(f"{remote_rel_dir.strip('/')}/{n}", (local_dir / n).read_bytes())
        return True, ""


class BundlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "projects"
        self.src.mkdir()
        cfg_data = {
            "version": "2.0.0",
            "host_name": "test-mac",
            "state_dir": str(self.root / "state"),
            "rclone": {
                "binary": "rclone",
                "remote": "gdrive",
                "archive_root": "99_COLD_ARCHIVE_BY_HOST/TestMac",
                "archive_root_folder_id": "ROOTID",
                "control_plane_root": "00_CONTROL_PLANE/test_mac",
                "ca_cert": "/etc/ssl/cert.pem",
            },
            "global_exclude_dir_names": ["node_modules"],
            "global_exclude_file_patterns": [".DS_Store"],
            "sensitive_dir_names": ["Private"],
            "sensitive_file_patterns": [".env", "*.key"],
            "sources": [
                {
                    "name": "projects",
                    "local_path": str(self.src),
                    "drive_subdir": "Projects",
                    "priority": 70,
                    "category": "projects",
                }
            ],
        }
        cfg_path = self.root / "config.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        self.cfg = load_config(cfg_path)
        self.cfg.ensure_state_dirs()

        # Tree: alpha (2 files + README), beta/sub (big-ish), root file, secret, sensitive
        (self.src / "alpha").mkdir()
        (self.src / "alpha" / "README.md").write_text(
            f"# Alpha Project {EM_DASH} demo\nAlpha does things.\n", encoding="utf-8"
        )
        (self.src / "alpha" / "a.py").write_text("print('a')\n" * 50, encoding="utf-8")
        (self.src / "beta" / "sub").mkdir(parents=True)
        (self.src / "beta" / "sub" / "data.bin").write_bytes(os.urandom(6000))
        (self.src / "beta" / "sub" / "more.txt").write_text("hello\n" * 400, encoding="utf-8")
        (self.src / "top.md").write_text("root note\n", encoding="utf-8")
        (self.src / "alpha" / "leak.txt").write_text("token=" + FAKE_SECRET + "\n", encoding="utf-8")
        (self.src / "alpha" / ".env").write_text("X=1\n", encoding="utf-8")

        self.db = CatalogDB(self.cfg.db_path)
        scan_sources(self.db, self.cfg)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def _rows(self) -> dict[str, Any]:
        return {r["rel_path"]: r for r in self.db.get_files_by_source("projects").values()}

    def _runner(self, up: FakeUploader, **kw: Any) -> BundleRunner:
        return BundleRunner(
            self.cfg, self.db, up, date_str="2026-12-23", verify_sleep=0.0, printer=lambda _m: None, **kw
        )

    # ---------------------------------------------------------------- planning
    def test_plan_grouping_split_and_deterministic_names(self) -> None:
        def mk(rel: str, size: int) -> Member:
            return Member(0, rel, f"/x/{rel}", size, 1)

        members = [
            mk("big/s1/a", 600), mk("big/s1/b", 600), mk("big/s2/c", 100), mk("big/s3/d", 100),
            mk("big/root.txt", 50), mk("mid/x", 900), mk("t1/y", 10), mk("t2/z", 10), mk("r.txt", 5),
        ]
        plans = plan_bundles(members, "projects", Path("/x"), "2026-12-23", max_bytes=1000, min_group_bytes=64)
        names = [p.name for p in plans]
        self.assertEqual(len(names), len(set(names)))
        for p in plans:
            self.assertTrue(p.total_bytes <= 1000 or len(p.members) == 1)
            self.assertRegex(p.name, r"^projects__[A-Za-z0-9.-]+(_[A-Za-z0-9.-]+)*__part\d{2}__2026-12-23\.tar\.gz$")
        self.assertIn("projects__big-s1__part01__2026-12-23.tar.gz", names)
        self.assertIn("projects__big-s1__part02__2026-12-23.tar.gz", names)
        self.assertIn("projects__mid__part01__2026-12-23.tar.gz", names)
        self.assertIn("projects__misc__part01__2026-12-23.tar.gz", names)
        covered = sorted(m.rel_path for p in plans for m in p.members)
        self.assertEqual(covered, sorted(m.rel_path for m in members))
        # Largest groups (by file count) first
        self.assertTrue(plans[0].slug.startswith("big"))
        # Deterministic
        again = plan_bundles(members, "projects", Path("/x"), "2026-12-23", max_bytes=1000, min_group_bytes=64)
        self.assertEqual(names, [p.name for p in again])
        # Collision avoidance bumps part numbers
        assign_unique_parts(again, {"projects__mid__part01__2026-12-23.tar.gz"})
        self.assertIn("projects__mid__part02__2026-12-23.tar.gz", [p.name for p in again])
        self.assertEqual(slugify("_root"), "root")
        self.assertTrue(subtree_matches("big/*", "big/root.txt"))
        self.assertFalse(subtree_matches("big/*", "big/s1/a"))

    # ---------------------------------------------------------------- end-to-end
    def test_bundle_run_marks_verified_bundle_and_uploads_docs(self) -> None:
        rows = self._rows()
        self.assertEqual(rows["alpha/leak.txt"]["status"], "quarantined_secret")
        self.assertNotIn("alpha/.env", rows)
        up = FakeUploader()
        res = self._runner(up).run(["projects"])
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual(res["verified"], 1)
        name = "projects__all__part01__2026-12-23.tar.gz"
        stem = name[: -len(".tar.gz")]
        blob = up.files[f"_bundles/projects/{name}"]
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
            names = sorted(m.name for m in tf.getmembers() if m.isfile())
            self.assertEqual(names, ["alpha/README.md", "alpha/a.py", "beta/sub/data.bin", "beta/sub/more.txt", "top.md"])
            self.assertEqual(
                tf.extractfile("beta/sub/data.bin").read(),  # type: ignore[union-attr]
                (self.src / "beta" / "sub" / "data.bin").read_bytes(),
            )
        rows = self._rows()
        for rel in names:
            r = rows[rel]
            self.assertEqual(r["status"], "verified_bundle")
            self.assertEqual(r["status_reason"], f"bundle:{name}")
            self.assertEqual(r["drive_file_id"], up.ids[f"_bundles/projects/{name}"])
            self.assertEqual(r["existing_drive_path"], f"99_COLD_ARCHIVE_BY_HOST/TestMac/_bundles/projects/{name}")
            self.assertIsNone(r["remote_md5"])
        self.assertEqual(rows["alpha/leak.txt"]["status"], "quarantined_secret")

        # Sidecars uploaded and self-describing
        for suf in (".index.jsonl.gz", ".FILELIST.txt", ".README.md", ".metadata.json", ".SHA256SUMS.txt", ".MD5SUMS.txt"):
            self.assertIn(f"_bundles/projects/{stem}{suf}", up.files, suf)
        for extra in ("_bundles/projects/00_README.md", "_bundles/projects/00_INDEX.csv",
                      "_bundles/00_README.md", "_bundles/00_BUNDLES_MANIFEST.json"):
            self.assertIn(extra, up.files)
        idx = gzip.decompress(up.files[f"_bundles/projects/{stem}.index.jsonl.gz"]).decode()
        idx_rows = [json.loads(x) for x in idx.splitlines()]
        self.assertEqual(sorted(r["rel_path"] for r in idx_rows), names)
        self.assertTrue(all(r["local_sha256"] for r in idx_rows))
        sha_text = up.files[f"_bundles/projects/{stem}.SHA256SUMS.txt"].decode()
        self.assertIn(f"{hashlib.sha256(blob).hexdigest()}  {name}", sha_text)
        md5_text = up.files[f"_bundles/projects/{stem}.MD5SUMS.txt"].decode()
        self.assertIn(f"{hashlib.md5(blob).hexdigest()} {name}", md5_text)
        meta = json.loads(up.files[f"_bundles/projects/{stem}.metadata.json"])
        self.assertEqual(meta["schema_id"], "teleion.macbook_air.bundle_metadata.v1")
        self.assertEqual(meta["member_count"], 5)
        self.assertEqual(meta["not_included_by_status"].get("quarantined_secret"), 1)
        readme = up.files[f"_bundles/projects/{stem}.README.md"].decode()
        self.assertIn("Alpha Project - demo", readme)
        self.assertIn("tar -xzf", readme)
        for rel, data in up.files.items():
            if rel.endswith((".md", ".txt", ".json", ".csv")):
                text = data.decode("utf-8")
                self.assertNotIn(EM_DASH, text, rel)
                self.assertNotIn(FAKE_SECRET, text, rel)

        # Ledger + report + local docs
        ledger = (self.cfg.reports_dir / "BUNDLES_LEDGER.jsonl").read_text().splitlines()
        rec = json.loads(ledger[-1])
        self.assertEqual(rec["event"], "bundle_verified")
        self.assertEqual(rec["rows_marked"], 5)
        self.assertTrue(rec["docs"]["verified"])
        report = (self.cfg.reports_dir / "BUNDLES_REPORT.md").read_text()
        self.assertIn(name, report)
        self.assertNotIn(EM_DASH, report)
        self.assertTrue((self.cfg.state_dir / "bundle_docs" / "projects" / f"{stem}.README.md").exists())
        self.assertFalse(list(self.cfg.state_dir.glob(".bundle_*.list")))

        # Summary stats expose bundled counts; reclaim never sees bundle members
        stats = self.db.get_summary_stats()
        self.assertEqual(stats["totals"]["bundled_files"], 5)
        self.assertEqual(stats["by_source"][0]["bundled_files"], 5)
        self.assertEqual(stats["totals"]["verified_files"], 0)
        reclaim = self.db.get_verified_reclaim_candidates(cold_min_bytes=0, cold_min_age_days=0)
        self.assertEqual(reclaim["tier2_cold"], [])
        self.assertEqual(reclaim["tier1_duplicates"], [])
        self.assertEqual(self.db.select_transfer_candidates(0, 100, 10**9), [])

        # Second run: nothing pending -> no bundles, never overwrites
        res2 = self._runner(up).run(["projects"])
        self.assertEqual(res2["planned_bundles"], 0)

    def test_restat_skips_changed_files_and_leaves_them_pending(self) -> None:
        changed = self.src / "beta" / "sub" / "more.txt"
        changed.write_text("changed content\n", encoding="utf-8")
        up = FakeUploader()
        res = self._runner(up).run(["projects"])
        self.assertEqual(res["verified"], 1)
        rows = self._rows()
        self.assertEqual(rows["beta/sub/more.txt"]["status"], "pending")
        self.assertEqual(rows["alpha/a.py"]["status"], "verified_bundle")
        rec = json.loads((self.cfg.reports_dir / "BUNDLES_LEDGER.jsonl").read_text().splitlines()[-1])
        self.assertEqual(rec["skipped"].get("changed_since_scan"), 1)

    def test_verification_failure_leaves_rows_pending(self) -> None:
        up = FakeUploader()
        up.corrupt_md5 = True
        res = self._runner(up).run(["projects"])
        self.assertEqual(res["verified"], 0)
        self.assertEqual(res["failed"], 1)
        self.assertTrue(all(r["status"] != "verified_bundle" for r in self._rows().values()))
        rec = json.loads((self.cfg.reports_dir / "BUNDLES_LEDGER.jsonl").read_text().splitlines()[-1])
        self.assertEqual(rec["event"], "bundle_failed")
        self.assertIn("verify_failed", rec["reason"])

    def test_index_upload_failure_leaves_rows_pending(self) -> None:
        up = FakeUploader()
        up.fail_index = True
        res = self._runner(up).run(["projects"])
        self.assertEqual(res["verified"], 0)
        self.assertTrue(all(r["status"] != "verified_bundle" for r in self._rows().values()))

    def test_upload_error_rate_limit_backs_off_and_leaves_pending(self) -> None:
        up = FakeUploader()
        up.fail_stream = True
        runner = self._runner(up)
        res = runner.run(["projects"])
        self.assertEqual(res["failed"], 1)
        self.assertEqual(runner.throttle.strikes, 1)
        self.assertEqual(runner.throttle.allowed, 1)
        self.assertTrue(all(r["status"] != "verified_bundle" for r in self._rows().values()))

    def test_dry_run_uploads_nothing(self) -> None:
        up = FakeUploader()
        res = self._runner(up).run(["projects"], dry_run=True)
        self.assertEqual(res["status"], "dry_run")
        self.assertEqual(res["planned_files"], 5)
        self.assertEqual(up.files, {})

    def test_scanner_sends_modified_bundle_member_back_to_pending(self) -> None:
        up = FakeUploader()
        self._runner(up).run(["projects"])
        target = self.src / "alpha" / "a.py"
        self.assertEqual(self._rows()["alpha/a.py"]["status"], "verified_bundle")
        # Unchanged rescan keeps verified_bundle
        scan_sources(self.db, self.cfg)
        self.assertEqual(self._rows()["alpha/a.py"]["status"], "verified_bundle")
        target.write_text("print('changed')\n", encoding="utf-8")
        st = target.stat()
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        scan_sources(self.db, self.cfg)
        r = self._rows()["alpha/a.py"]
        self.assertEqual(r["status"], "pending")
        self.assertEqual(r["status_reason"], "modified_after_bundle")
        self.assertIsNone(r["drive_file_id"])
        self.assertEqual(r["existing_drive_path"], "")
        # Touch-only (same content, new mtime) also goes back to pending (never stays bundled)
        other = self.src / "top.md"
        st2 = other.stat()
        os.utime(other, ns=(st2.st_atime_ns, st2.st_mtime_ns + 5_000_000_000))
        scan_sources(self.db, self.cfg)
        self.assertEqual(self._rows()["top.md"]["status"], "pending")

    # ---------------------------------------------------------------- doc generators
    def test_doc_generators_sanitize_and_format(self) -> None:
        text, counts = sanitize_doc_text(f"Title {EM_DASH} x\napi_key = {FAKE_SECRET}\n")
        self.assertNotIn(EM_DASH, text)
        self.assertNotIn(FAKE_SECRET, text)
        self.assertTrue(counts)

        self.assertEqual(build_sums([("ab", "f.tar.gz")], "sha256"), "ab  f.tar.gz\n")
        self.assertEqual(build_sums([("cd", "f.tar.gz")], "md5"), "cd f.tar.gz\n")

        info = {
            "host": "h", "source": "s", "source_root": "/r", "subtrees": ["a/b"], "name": "s__a-b__part01__d.tar.gz",
            "stem": "s__a-b__part01__d", "created_utc": "2026-12-23T00:00:00Z", "member_count": 2,
            "uncompressed_bytes": 10, "tar_bytes": 2048, "compressed_bytes": 5, "md5": "m", "sha256": "s",
            "drive_file_id": "ID", "drive_path": "root/_bundles/s/s__a-b__part01__d.tar.gz",
            "extension_histogram": {".md": {"files": 2, "bytes": 10}}, "mtime_min_utc": "2026-01-01T00:00:00Z",
            "mtime_max_utc": "2026-02-01T00:00:00Z", "largest_members": [{"rel_path": "a/b/x.md", "size": 6}],
            "index": {"name": "s__a-b__part01__d.index.jsonl.gz", "md5": "im", "sha256": "is", "size": 3},
            "skipped": {"changed_since_scan": 1}, "not_included_by_status": {"quarantined_secret": 2},
            "description": f"Desc {EM_DASH} here", "excerpts": [{"rel_path": "a/b/README.md", "lines": [f"x {EM_DASH} y", FAKE_SECRET]}],
        }
        readme, _ = sanitize_doc_text(build_bundle_readme(info))
        self.assertIn("## Restore", readme)
        self.assertIn("## Verify", readme)
        self.assertIn("shasum -a 256 -c s__a-b__part01__d.SHA256SUMS.txt", readme)
        self.assertNotIn(EM_DASH, readme)
        self.assertNotIn(FAKE_SECRET, readme)
        meta = build_bundle_metadata(info)
        for key in ("schema_id", "host", "source", "subtrees", "created_utc", "member_count", "uncompressed_bytes",
                    "compressed_bytes", "md5", "sha256", "drive_file_id", "drive_path", "extension_histogram",
                    "mtime_min_utc", "mtime_max_utc", "largest_members", "skipped", "not_included_by_status"):
            self.assertIn(key, meta)
        rec = {**info, "event": "bundle_verified", "slug": "a-b", "part": 1}
        csv_text = build_source_index_csv([rec])
        self.assertTrue(csv_text.startswith("name,source,slug,part,subtrees"))
        src_readme = build_source_readme("s", "/r", "h", [rec])
        self.assertIn("s__a-b__part01__d.tar.gz", src_readme)
        top = build_top_readme("h", "root", [rec])
        self.assertIn("| `s` | 1 |", top)
        man = build_manifest("h", "root", [rec])
        self.assertEqual(man["totals"]["bundles"], 1)
        for t in (csv_text, src_readme, top, json.dumps(man)):
            self.assertNotIn(EM_DASH, t)


if __name__ == "__main__":
    unittest.main()
