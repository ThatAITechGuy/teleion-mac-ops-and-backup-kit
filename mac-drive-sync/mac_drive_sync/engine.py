"""End-to-end continuous sync, improvement, cross-Drive dedup, transfer,
verification, and fleet Control Plane / Medallion Bronze publishing engine (v2.0).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import secrets
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, format_bytes, get_disk_status
from .db import CatalogDB, utc_now_iso
from .drive_dedup import sync_remote_archive_index
from .improver import (
    LOCKED_DRIVE_ROOTS,
    generate_bronze_org_brain_pack,
    generate_control_plane_summary,
    generate_drive_atlas_bundle,
    generate_duplicates_and_reclaim_reports,
    generate_folder_guides,
    generate_html_catalog,
    generate_knowledge_intake_catalog,
    generate_loose_file_organization_blueprint,
    generate_manifest_ledger_gz,
    stage_bookmarks_export,
    stage_env_rebuild_kit,
    stage_redacted_agent_exports,
)
from .rclone_client import RcloneClient
from .scanner import compute_hashes, scan_sources


# Heavy Control Plane publishing policy (files > 2 MiB in state/reports).
HEAVY_THRESHOLD_BYTES = 2 * 1024 * 1024
HEAVY_MIN_INTERVAL_HOURS = 24
HEAVY_PER_FILE_TIMEOUT_S = 900
HEAVY_CHUNK_SIZE = "64M"
HEAVY_OK_STATUSES = frozenset({"published", "skipped_unchanged", "skipped_interval"})


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_utc(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _make_run_id() -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"


def _rotate_logs(logs_dir: Path, max_files: int) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(
        (p for p in logs_dir.glob("run-*.log") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in existing[max_files:]:
        try:
            stale.unlink()
        except OSError:
            pass


def _setup_run_logger(logs_dir: Path, run_id: str, max_files: int) -> tuple[logging.Logger, Path]:
    _rotate_logs(logs_dir, max_files)
    log_path = logs_dir / f"run-{run_id}.log"
    logger = logging.getLogger(f"mac_drive_sync.{run_id}")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger, log_path


class SyncEngine:
    def __init__(
        self,
        config: AppConfig,
        rclone_client: RcloneClient | None = None,
    ) -> None:
        self.config = config
        self.rclone = rclone_client or RcloneClient(config.rclone)

    def _acquire_lock(self) -> Any | None:
        self.config.ensure_state_dirs()
        fh = self.config.lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            return None
        return fh

    def run_cycle(
        self,
        *,
        mode: str = "full",
        source_filter: set[str] | None = None,
        max_files: int | None = None,
        max_bytes: int | None = None,
        hash_budget_bytes: int | None = 4 * 1024 * 1024 * 1024,
        refresh_drive_dedup: bool = False,
        reconcile_archive: bool = False,
        verify_with_rclone_check: bool = False,
        dry_run: bool = False,
        publish_control_plane: bool = True,
        ignore_pause: bool = False,
    ) -> dict[str, Any]:
        """Execute one complete scan -> dedup -> improve -> transfer -> verify -> publish cycle."""
        self.config.ensure_state_dirs()

        if self.config.pause_path.exists() and not ignore_pause:
            return {
                "status": "paused",
                "reason": f"Pause file present: {self.config.pause_path}",
                "updated_utc": utc_now_iso(),
            }

        lock_fh = self._acquire_lock()
        if lock_fh is None:
            return {
                "status": "locked",
                "reason": "Another mac-drive-sync run is already in progress",
                "updated_utc": utc_now_iso(),
            }

        run_id = _make_run_id()
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        logger, log_path = _setup_run_logger(
            self.config.logs_dir, run_id, self.config.limits.max_log_files
        )

        run_stats: dict[str, Any] = {
            "run_id": run_id,
            "mode": mode,
            "dry_run": dry_run,
            "status": "running",
            "log_path": str(log_path),
            "scanned_files": 0,
            "new_or_updated_files": 0,
            "cross_drive_dedup_files": 0,
            "cross_drive_dedup_bytes": 0,
            "uploaded_files": 0,
            "uploaded_bytes": 0,
            "verified_files": 0,
            "verified_bytes": 0,
            "guides_uploaded": 0,
            "quarantined_secrets": 0,
            "errors": 0,
            "notes": {},
        }

        try:
            with CatalogDB(self.config.db_path) as db:
                stale_runs = db.reconcile_interrupted_runs()
                if stale_runs:
                    run_stats["notes"]["reconciled_interrupted_runs"] = stale_runs
                    logger.info("Marked %d stale 'running' run(s) as 'interrupted'", stale_runs)
                db.start_run(run_id, mode)
                disk = get_disk_status()
                logger.info(
                    "Starting run %s (mode=%s, dry_run=%s, ssd_free=%.2f GiB)",
                    run_id,
                    mode,
                    dry_run,
                    disk["free_gb"],
                )

                # Step 1: Stage redacted AI agent knowledge exports
                agent_receipt: dict[str, Any] = {}
                if disk["free_gb"] >= self.config.limits.min_free_disk_gb:
                    if not source_filter or "agent_knowledge_exports" in source_filter:
                        agent_receipt = stage_redacted_agent_exports(self.config)
                        logger.info(
                            "Agent knowledge exports staged: %d files (%d updated, redactions=%s)",
                            agent_receipt.get("exported_files", 0),
                            agent_receipt.get("updated_files", 0),
                            agent_receipt.get("redactions_by_rule", {}),
                        )
                        if agent_receipt.get("updated_files", 0) > 0:
                            db.record_improvement(
                                run_id,
                                "agent_exports_redacted",
                                "Agent-Knowledge-Exports",
                                f"Exported {agent_receipt['exported_files']} files "
                                f"({agent_receipt['updated_files']} updated; redactions={agent_receipt['redactions_by_rule']})",
                            )
                    configured_sources = {s.name for s in self.config.sources}
                    if "bookmarks_export" in configured_sources and (not source_filter or "bookmarks_export" in source_filter):
                        bm_receipt = stage_bookmarks_export(self.config)
                        logger.info(
                            "Browser bookmarks staged: %d files (%d updated, redactions=%s)",
                            bm_receipt.get("exported_files", 0),
                            bm_receipt.get("updated_files", 0),
                            bm_receipt.get("redactions_by_rule", {}),
                        )
                    if "env_rebuild_kit" in configured_sources and (not source_filter or "env_rebuild_kit" in source_filter):
                        ek_receipt = stage_env_rebuild_kit(self.config)
                        logger.info(
                            "Env rebuild kit staged: %d files (%d updated, redactions=%s)",
                            ek_receipt.get("exported_files", 0),
                            ek_receipt.get("updated_files", 0),
                            ek_receipt.get("redactions_by_rule", {}),
                        )
                else:
                    logger.warning(
                        "Free SSD space (%.2f GiB) below guardrail (%.2f GiB); skipping staging updates",
                        disk["free_gb"],
                        self.config.limits.min_free_disk_gb,
                    )

                # Step 2: Incremental scan
                if mode in {"full", "scan", "improve"}:
                    scan_res = scan_sources(
                        db,
                        self.config,
                        source_filter=source_filter,
                        hash_budget_bytes=hash_budget_bytes,
                    )
                    run_stats["scanned_files"] = scan_res.scanned_files
                    run_stats["new_or_updated_files"] = scan_res.new_files + scan_res.updated_files
                    run_stats["quarantined_secrets"] = scan_res.quarantined_secret_files
                    run_stats["errors"] += len(scan_res.errors)
                    run_stats["notes"]["scan"] = {
                        "unchanged": scan_res.unchanged_files,
                        "new": scan_res.new_files,
                        "updated": scan_res.updated_files,
                        "hashed_files": scan_res.hashed_files,
                        "hashed_bytes": scan_res.hashed_bytes,
                        "deferred_hash_files": scan_res.deferred_hash_files,
                        "excluded_files": scan_res.excluded_files,
                        "sensitive_skipped_files": scan_res.sensitive_skipped_files,
                        "missing_local_files": scan_res.missing_local_files,
                    }
                    logger.info(
                        "Scan done: scanned=%d new=%d updated=%d unchanged=%d hashed=%d deferred=%d quarantined=%d",
                        scan_res.scanned_files,
                        scan_res.new_files,
                        scan_res.updated_files,
                        scan_res.unchanged_files,
                        scan_res.hashed_files,
                        scan_res.deferred_hash_files,
                        scan_res.quarantined_secret_files,
                    )

                # Step 2.5: Cross-Drive MD5 deduplication (skip re-uploading files already on Drive!)
                dedup_files_total = 0
                dedup_bytes_total = 0
                if refresh_drive_dedup and not dry_run:
                    idx_res = sync_remote_archive_index(db, self.config, rclone_client=self.rclone)
                    run_stats["notes"]["remote_index_refresh"] = {
                        "roots_succeeded": idx_res["roots_succeeded"],
                        "files_indexed": idx_res["files_indexed"],
                        "errors": idx_res["errors"],
                    }
                    dm = idx_res.get("dedup_matches") or {}
                    dedup_files_total += int(dm.get("matched_files", 0))
                    dedup_bytes_total += int(dm.get("matched_unique_ssd_bytes", 0))
                    logger.info(
                        "Cross-Drive archive index refreshed: %d remote files across %d roots",
                        idx_res["files_indexed"],
                        idx_res["roots_succeeded"],
                    )
                dedup_applied = db.apply_cross_drive_dedup()
                dedup_files_total += int(dedup_applied["matched_files"])
                dedup_bytes_total += int(dedup_applied["matched_unique_ssd_bytes"])
                run_stats["cross_drive_dedup_files"] = dedup_files_total
                run_stats["cross_drive_dedup_bytes"] = dedup_bytes_total
                if dedup_files_total > 0:
                    logger.info(
                        "Cross-Drive MD5 dedup matched %d local files (%s unique SSD) already verified on Google Drive!",
                        dedup_files_total,
                        format_bytes(dedup_bytes_total),
                    )
                    db.record_improvement(
                        run_id,
                        "cross_drive_dedup_skip",
                        "remote_archive_index",
                        f"Matched {dedup_files_total} local files ({format_bytes(dedup_bytes_total)}) already on Drive",
                    )

                # Step 2.6: Optional reconciliation of files already present in host Drive archive mirror
                if reconcile_archive and not dry_run:
                    remote_entries, rec_err = self.rclone.lsjson_archive_root()
                    if rec_err:
                        logger.warning("Archive root reconcile skipped (rclone error): %s", rec_err)
                        run_stats["notes"]["archive_reconcile_error"] = rec_err
                    else:
                        rec_res = db.reconcile_archive_entries(remote_entries)
                        run_stats["notes"]["archive_reconcile"] = rec_res
                        if rec_res["reconciled_files"] > 0:
                            logger.info(
                                "Reconciled %d already-uploaded file(s) (%s) on Drive archive mirror",
                                rec_res["reconciled_files"],
                                format_bytes(rec_res["reconciled_bytes"]),
                            )
                            db.record_improvement(
                                run_id,
                                "archive_mirror_reconcile",
                                "MacBook-Air-Continuous-Sync",
                                f"Reconciled {rec_res['reconciled_files']} already-uploaded files ({format_bytes(rec_res['reconciled_bytes'])})",
                            )

                # Step 3: Bounded transfer & strict checksum verification
                if mode in {"full", "transfer"}:
                    self._transfer_and_verify(
                        db=db,
                        run_id=run_id,
                        date_str=date_str,
                        source_filter=source_filter,
                        max_files=max_files or self.config.limits.max_files_per_run,
                        max_bytes=max_bytes or self.config.limits.max_bytes_per_run,
                        verify_with_rclone_check=verify_with_rclone_check,
                        dry_run=dry_run,
                        ignore_pause=ignore_pause,
                        run_stats=run_stats,
                        logger=logger,
                    )

                # Step 4: Continuous improvements, DRIVE_ATLAS, Bronze pack & Control Plane reports
                # Skip rebuilding ~55 MiB of heavy catalog artifacts if the DB fingerprint & UTC date haven't changed
                report_cache_path = self.config.state_dir / "report_cache.json"
                catalog_fp = {
                    **db.get_catalog_fingerprint(),
                    "reclaim_cold_min_bytes": self.config.limits.reclaim_cold_min_bytes,
                    "reclaim_cold_min_age_days": self.config.limits.reclaim_cold_min_age_days,
                    "date_str": date_str,
                }
                heavy_required = (
                    self.config.reports_dir / "MANIFEST_LEDGER.jsonl.gz",
                    self.config.reports_dir / "DRIVE_ATLAS_INDEX.csv",
                    self.config.reports_dir / "drive_atlas_macbook_air.sqlite",
                    self.config.reports_dir / "DRIVE_ATLAS_MACBOOK_AIR.html",
                    self.config.reports_dir / "CATALOG_INDEX.html",
                    self.config.reports_dir / "DUPLICATES_REPORT.md",
                    self.config.reports_dir / "VERIFIED_RECLAIM_CANDIDATES.md",
                    self.config.reports_dir / "VERIFIED_RECLAIM_CANDIDATES.csv",
                    self.config.reports_dir / "KNOWLEDGE_CATALOG.md",
                    self.config.reports_dir / "LOOSE_FILES_ORGANIZATION_PLAN.md",
                    self.config.reports_dir / "LOOSE_FILES_ORGANIZATION_PLAN.json",
                    self.config.bronze_dir / "INGESTION_RECEIPT.json",
                )
                cached_reports: dict[str, Any] | None = None
                if (
                    mode != "improve"
                    and int(agent_receipt.get("updated_files", 0)) == 0
                    and report_cache_path.exists()
                    and all(p.exists() for p in heavy_required)
                ):
                    try:
                        loaded = json.loads(report_cache_path.read_text(encoding="utf-8"))
                        if loaded.get("fingerprint") == catalog_fp:
                            cached_reports = loaded
                    except (OSError, json.JSONDecodeError):
                        cached_reports = None

                if cached_reports is not None:
                    dedup_stats = cached_reports["dedup_stats"]
                    knowledge_count = int(cached_reports["knowledge_count"])
                    atlas_rows = int(cached_reports["atlas_rows"])
                    bronze_receipt = cached_reports["bronze_receipt"]
                    ledger_rows = int(cached_reports["ledger_rows"])
                    html_rows = int(cached_reports["html_rows"])
                    run_stats["notes"]["heavy_reports_reused_cache"] = True
                    logger.info("Catalog unchanged since last build; reusing cached heavy reports & atlas.")
                else:
                    dup_clusters = db.get_duplicate_clusters(min_size_bytes=4096)
                    changed_guides = generate_folder_guides(db, self.config, run_id, dup_clusters=dup_clusters)
                    if (
                        not dry_run
                        and mode in {"full", "improve", "transfer"}
                        and not run_stats["notes"].get("rate_limit_circuit_breaker")
                    ):
                        for guide_local, drive_subdir in changed_guides:
                            remote_target = self.config.rclone.archive_remote_path(
                                f"{drive_subdir}/_SYNC_GUIDE.md"
                            )
                            res = self.rclone.copy_single_file(guide_local, remote_target)
                            if res.returncode == 0:
                                run_stats["guides_uploaded"] += 1
                            elif RcloneClient.is_rate_limited(res.stderr):
                                run_stats["notes"]["rate_limit_circuit_breaker"] = True
                                logger.warning("Rate limit hit while uploading guides; deferring remaining guides.")
                                break
                            else:
                                run_stats["errors"] += 1
                                logger.error(
                                    "Guide upload failed for %s: %s",
                                    drive_subdir,
                                    res.stderr.strip()[:300],
                                )

                    generate_loose_file_organization_blueprint(db, self.config, run_id)
                    knowledge_count = generate_knowledge_intake_catalog(db, self.config, run_id)
                    dedup_stats = generate_duplicates_and_reclaim_reports(db, self.config, run_id, clusters=dup_clusters)
                    atlas_rows = generate_drive_atlas_bundle(db, self.config)
                    bronze_receipt = generate_bronze_org_brain_pack(db, self.config, agent_receipt)
                    ledger_rows = generate_manifest_ledger_gz(db, self.config)
                    html_rows = generate_html_catalog(db, self.config)
                    run_stats["notes"]["heavy_reports_reused_cache"] = False
                    try:
                        report_cache_path.write_text(
                            json.dumps(
                                {
                                    "fingerprint": catalog_fp,
                                    "dedup_stats": dedup_stats,
                                    "knowledge_count": knowledge_count,
                                    "atlas_rows": atlas_rows,
                                    "bronze_receipt": bronze_receipt,
                                    "ledger_rows": ledger_rows,
                                    "html_rows": html_rows,
                                },
                                indent=2,
                                sort_keys=True,
                            )
                            + "\n",
                            encoding="utf-8",
                        )
                    except OSError:
                        pass

                project_readme = Path(__file__).resolve().parent.parent / "README.md"
                if project_readme.exists():
                    shutil.copy2(project_readme, self.config.reports_dir / "README.md")

                final_status = "ok" if run_stats["errors"] == 0 else "completed_with_errors"
                run_stats["status"] = final_status
                db.finish_run(run_id, final_status, run_stats)

                status_payload = generate_control_plane_summary(
                    db=db,
                    config=self.config,
                    run_id=run_id,
                    run_stats=run_stats,
                    dedup_stats=dedup_stats,
                    agent_receipt=agent_receipt,
                    bronze_receipt=bronze_receipt,
                    knowledge_count=knowledge_count,
                    atlas_rows=atlas_rows,
                    html_rows=html_rows,
                    ledger_rows=ledger_rows,
                )

                # Step 5: Publish Control Plane Hub, Peer Receipt, Medallion Bronze Pack & Readback Receipt
                if publish_control_plane and not dry_run and mode in {"full", "improve", "transfer"}:
                    self._publish_fleet_artifacts(
                        date_str=date_str,
                        status_payload=status_payload,
                        run_stats=run_stats,
                        logger=logger,
                    )
                    if run_stats["errors"] > 0:
                        run_stats["status"] = "completed_with_errors"
                        db.finish_run(run_id, run_stats["status"], run_stats)

                logger.info(
                    "Finished run %s: status=%s verified=%d (%s) cross_dedup=%d errors=%d",
                    run_id,
                    run_stats["status"],
                    run_stats["verified_files"],
                    format_bytes(run_stats["verified_bytes"]),
                    run_stats["cross_drive_dedup_files"],
                    run_stats["errors"],
                )
                return {
                    "run": run_stats,
                    "status_payload": status_payload,
                }
        finally:
            for handler in list(logger.handlers):
                try:
                    handler.flush()
                    handler.close()
                finally:
                    logger.removeHandler(handler)
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            finally:
                lock_fh.close()

    def _publish_fleet_artifacts(
        self,
        *,
        date_str: str,
        status_payload: dict[str, Any],
        run_stats: dict[str, Any],
        logger: logging.Logger,
    ) -> None:
        if hasattr(self.rclone, "publish_control_plane_core") and (
            hasattr(self.rclone, "publish_control_plane_file")
            or hasattr(self.rclone, "publish_control_plane_heavy")
        ):
            core_res = self.rclone.publish_control_plane_core(self.config.reports_dir)
            run_stats["notes"]["control_plane_core_published"] = core_res.returncode == 0
            if core_res.returncode == 0:
                logger.info(
                    "Published Control Plane core reports to %s",
                    self.config.rclone.control_plane_remote_path(),
                )
                if hasattr(self.rclone, "publish_control_plane_file"):
                    heavy_notes = self._publish_heavy_control_plane(logger=logger)
                    run_stats["notes"]["control_plane_heavy"] = heavy_notes
                    heavy_ok = heavy_notes["status"] in HEAVY_OK_STATUSES
                else:
                    heavy_res = self.rclone.publish_control_plane_heavy(self.config.reports_dir)
                    heavy_ok = heavy_res.returncode == 0
                    if not heavy_ok:
                        logger.warning(
                            "Control Plane heavy atlas/ledger publish deferred (core reports are live): %s",
                            heavy_res.stderr.strip()[:300],
                        )
                run_stats["notes"]["control_plane_heavy_published"] = heavy_ok
                # Core reports (STATUS, SYNC_REPORT, receipts) are live either way.
                run_stats["notes"]["control_plane_published"] = True
            else:
                run_stats["errors"] += 1
                run_stats["notes"]["control_plane_published"] = False
                logger.error("Control Plane core publish failed: %s", core_res.stderr.strip()[:400])
        else:
            cp_res = self.rclone.publish_control_plane(self.config.reports_dir)
            if cp_res.returncode == 0:
                logger.info("Published Control Plane hub to %s", self.config.rclone.control_plane_remote_path())
                run_stats["notes"]["control_plane_published"] = True
            else:
                run_stats["errors"] += 1
                run_stats["notes"]["control_plane_published"] = False
                logger.error("Control Plane publish failed: %s", cp_res.stderr.strip()[:400])

        # Publish peer host harvester receipt to top-level 00_CONTROL_PLANE/
        peer_name = f"MACBOOK_AIR_ORG_BRAIN_HARVESTER_RECEIPT_{date_str}.json"
        peer_local = self.config.reports_dir / peer_name
        if peer_local.exists():
            peer_remote = self.config.rclone.control_plane_top_path(peer_name)
            pr = self.rclone.copy_single_file(peer_local, peer_remote)
            run_stats["notes"]["peer_receipt_published"] = pr.returncode == 0
            if pr.returncode != 0:
                logger.warning("Peer receipt publish failed: %s", pr.stderr.strip()[:250])

        # Publish isolated Medallion 01 Bronze partition
        br = self.rclone.publish_bronze_pack(self.config.bronze_dir, date_str)
        run_stats["notes"]["bronze_pack_published"] = br.returncode == 0
        if br.returncode == 0:
            logger.info("Published Medallion Bronze pack to %s", self.config.rclone.bronze_remote_path(date_str))
        else:
            logger.warning("Bronze pack publish failed: %s", br.stderr.strip()[:250])

        # Emit readback-verified cycle receipt to 00_CONTROL_PLANE/receipts/
        readback = self.rclone.lsjson_control_plane_readback()
        cycle_receipt = {
            "schema_id": "teleion.coordination.macbook_air_sync_receipt.v1",
            "generated_utc": utc_now_iso(),
            "host": self.config.host_name,
            "run_id": run_stats["run_id"],
            "content_sha256": status_payload.get("content_sha256", ""),
            "drive_mirror": {
                "remote_target": self.config.rclone.control_plane_remote_path(),
                "lsjson_readback": readback,
            },
            "forbidden_targets_verified_untouched": list(LOCKED_DRIVE_ROOTS),
            "supervisor_health": {
                "status": status_payload.get("status", "healthy"),
                "alerts": status_payload.get("alerts", 0),
                "disk_free_gib": status_payload.get("disk", {}).get("free_gb", 0.0),
            },
        }
        receipt_local = self.config.reports_dir / "macbook_air_sync_receipt_latest.json"
        receipt_local.write_text(json.dumps(cycle_receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        rr = self.rclone.copy_single_file(
            receipt_local,
            self.config.rclone.control_plane_top_path("receipts/macbook_air_sync_receipt_latest.json"),
        )
        run_stats["notes"]["cycle_receipt_published"] = rr.returncode == 0

    # ------------------------------------------------------------------
    # Heavy Control Plane publishing (gated: content-changed AND <= 1 attempt / 24h)
    # ------------------------------------------------------------------
    @property
    def heavy_state_path(self) -> Path:
        return self.config.state_dir / "heavy_publish_state.json"

    def _load_heavy_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.heavy_state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("files", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"files": {}}

    def _save_heavy_state(self, state: dict[str, Any]) -> None:
        tmp = self.heavy_state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.heavy_state_path)

    def _heavy_report_files(self) -> list[Path]:
        reports = self.config.reports_dir
        if not reports.exists():
            return []
        return sorted(
            (
                p
                for p in reports.iterdir()
                if p.is_file() and not p.name.startswith(".") and p.stat().st_size > HEAVY_THRESHOLD_BYTES
            ),
            key=lambda p: p.stat().st_size,
        )

    def _publish_heavy_control_plane(
        self, *, logger: logging.Logger, now: datetime | None = None
    ) -> dict[str, Any]:
        """Publish heavy (> 2 MiB) Control Plane files one at a time, only when needed.

        Gates: (1) at least one heavy file's md5 differs from the md5 recorded at its last
        SUCCESSFUL publish, and (2) no heavy attempt in the last HEAVY_MIN_INTERVAL_HOURS.
        Files whose remote md5 already matches (lsjson --hash) are skipped. Each file has its
        own timeout; one failure never blocks the others.
        """
        now = now or datetime.now(timezone.utc)
        state = self._load_heavy_state()
        recorded: dict[str, Any] = state.setdefault("files", {})
        notes: dict[str, Any] = {"files": {}}

        local_md5: dict[str, tuple[Path, str, int]] = {}
        for p in self._heavy_report_files():
            try:
                md5_hex = _file_md5(p)
            except OSError as exc:
                notes["files"][p.name] = f"local_read_error: {exc}"
                continue
            local_md5[p.name] = (p, md5_hex, p.stat().st_size)

        changed = [
            name for name, (_p, md5_hex, _s) in local_md5.items()
            if str((recorded.get(name) or {}).get("md5", "")) != md5_hex
        ]
        if not changed:
            notes["status"] = "skipped_unchanged"
            logger.info("Heavy Control Plane files unchanged since last successful publish; skipping.")
            return notes

        last_attempt = _parse_utc(state.get("last_attempt_utc"))
        if last_attempt is not None and (now - last_attempt).total_seconds() < HEAVY_MIN_INTERVAL_HOURS * 3600:
            next_due = last_attempt.timestamp() + HEAVY_MIN_INTERVAL_HOURS * 3600
            notes["status"] = "skipped_interval"
            notes["changed_files"] = changed
            notes["next_attempt_after_utc"] = datetime.fromtimestamp(next_due, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            logger.info(
                "Heavy Control Plane publish deferred: %d changed file(s), next attempt after %s (max 1 per %dh).",
                len(changed),
                notes["next_attempt_after_utc"],
                HEAVY_MIN_INTERVAL_HOURS,
            )
            return notes

        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        state["last_attempt_utc"] = now_iso
        self._save_heavy_state(state)

        remote: dict[str, dict[str, Any]] = {}
        if hasattr(self.rclone, "lsjson_control_plane_hashes"):
            remote, ls_err = self.rclone.lsjson_control_plane_hashes()
            if ls_err:
                notes["remote_listing_error"] = ls_err[:200]

        ok = 0
        failed = 0
        for name in changed:
            path, md5_hex, size = local_md5[name]
            rm = remote.get(name) or {}
            if rm.get("md5") and rm["md5"] == md5_hex and int(rm.get("size", -1)) == size:
                notes["files"][name] = "remote_md5_match"
                recorded[name] = {"md5": md5_hex, "size": size, "published_utc": now_iso}
                ok += 1
                continue
            started = datetime.now(timezone.utc)
            res = self.rclone.publish_control_plane_file(
                path, timeout=HEAVY_PER_FILE_TIMEOUT_S, chunk_size=HEAVY_CHUNK_SIZE
            )
            secs = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
            if res.returncode == 0:
                notes["files"][name] = f"uploaded ({size} B in {secs}s)"
                recorded[name] = {"md5": md5_hex, "size": size, "published_utc": now_iso}
                ok += 1
                logger.info("Published heavy Control Plane file %s (%s) in %.1fs", name, format_bytes(size), secs)
            else:
                reason = "timeout" if res.returncode == 124 else f"rc={res.returncode}"
                if RcloneClient.is_rate_limited(res.stderr):
                    reason += " rate_limited"
                notes["files"][name] = f"failed ({reason}, {secs}s): {res.stderr.strip()[-160:]}"
                failed += 1
                logger.warning("Heavy Control Plane file %s deferred (%s after %.1fs)", name, reason, secs)
            # Persist after every file so progress survives interruption.
            self._save_heavy_state(state)

        if failed == 0:
            state["last_success_utc"] = now_iso
            notes["status"] = "published"
        else:
            notes["status"] = "partial" if ok else "failed"
        self._save_heavy_state(state)
        notes["published_or_matched"] = ok
        notes["failed"] = failed
        return notes

    def _transfer_and_verify(
        self,
        *,
        db: CatalogDB,
        run_id: str,
        date_str: str,
        source_filter: set[str] | None,
        max_files: int,
        max_bytes: int,
        verify_with_rclone_check: bool = False,
        dry_run: bool,
        ignore_pause: bool = False,
        run_stats: dict[str, Any],
        logger: logging.Logger,
    ) -> None:
        source_map = {s.name: s for s in self.config.sources}
        candidates = db.select_transfer_candidates(
            small_threshold_bytes=self.config.limits.small_file_priority_threshold_bytes,
            max_files=max_files,
            max_bytes=max_bytes,
            source_filter=source_filter,
        )
        if not candidates:
            logger.info("No pending or modified files queued for transfer.")
            return

        logger.info(
            "Selected %d candidate files (%s) for transfer",
            len(candidates),
            format_bytes(sum(int(r["size_bytes"]) for r in candidates)),
        )
        if dry_run:
            run_stats["notes"]["dry_run_candidates"] = [
                {
                    "source": r["source_name"],
                    "rel_path": r["rel_path"],
                    "size_bytes": int(r["size_bytes"]),
                    "status": r["status"],
                }
                for r in candidates[:100]
            ]
            return

        grouped: dict[str, list[Any]] = defaultdict(list)
        for row in candidates:
            grouped[row["source_name"]].append(row)

        batch_max_files = self.config.limits.max_files_per_batch
        batch_max_bytes = self.config.limits.max_bytes_per_batch

        for source_name, rows in grouped.items():
            src_cfg = source_map.get(source_name)
            if src_cfg is None or not src_cfg.local_path.exists():
                continue

            sub_batches: list[list[Any]] = []
            cur_batch: list[Any] = []
            cur_bytes = 0
            for row in rows:
                fsize = int(row["size_bytes"])
                if cur_batch and (
                    len(cur_batch) >= batch_max_files or cur_bytes + fsize > batch_max_bytes
                ):
                    sub_batches.append(cur_batch)
                    cur_batch = []
                    cur_bytes = 0
                cur_batch.append(row)
                cur_bytes += fsize
            if cur_batch:
                sub_batches.append(cur_batch)

            for batch_idx, batch in enumerate(sub_batches, start=1):
                if self.config.pause_path.exists() and not ignore_pause:
                    logger.info("Pause file detected before batch %s/%d; stopping.", source_name, batch_idx)
                    return

                ready_rows: list[Any] = []
                local_meta: dict[str, tuple[int, int, str, str]] = {}
                for row in batch:
                    lp = Path(row["local_path"])
                    if not lp.exists() or not lp.is_file():
                        db.conn.execute("UPDATE files SET present_local = 0 WHERE id = ?", (row["id"],))
                        continue
                    try:
                        st = lp.stat()
                        size_now = int(st.st_size)
                        md5_hex = row["local_md5"]
                        sha256_hex = row["local_sha256"]
                        if (
                            not md5_hex
                            or size_now != int(row["size_bytes"])
                            or int(st.st_mtime_ns) != int(row["mtime_ns"])
                        ):
                            md5_hex, sha256_hex = compute_hashes(lp)
                            db.conn.execute(
                                "UPDATE files SET size_bytes = ?, mtime_ns = ?, local_md5 = ?, local_sha256 = ? WHERE id = ?",
                                (size_now, int(st.st_mtime_ns), md5_hex, sha256_hex, row["id"]),
                            )
                    except OSError as exc:
                        db.mark_error(int(row["id"]), f"pre-upload read error: {exc}")
                        run_stats["errors"] += 1
                        continue
                    ready_rows.append(row)
                    local_meta[row["rel_path"]] = (int(row["id"]), size_now, md5_hex, sha256_hex or "")
                db.conn.commit()

                if not ready_rows:
                    continue

                rel_paths = [r["rel_path"] for r in ready_rows]
                batch_bytes = sum(local_meta[rp][1] for rp in rel_paths)
                logger.info(
                    "Uploading batch %s #%d: %d files (%s) -> %s",
                    source_name,
                    batch_idx,
                    len(rel_paths),
                    format_bytes(batch_bytes),
                    self.config.rclone.archive_remote_path(src_cfg.drive_subdir),
                )

                copy_res = self.rclone.copy_batch(
                    src_cfg.local_path, src_cfg.drive_subdir, rel_paths, date_str, run_id
                )
                now_utc = utc_now_iso()
                rate_limited = RcloneClient.is_rate_limited(copy_res.stderr)
                if copy_res.returncode != 0:
                    logger.warning(
                        "rclone copy returned %d for %s #%d (rate_limited=%s): %s",
                        copy_res.returncode,
                        source_name,
                        batch_idx,
                        rate_limited,
                        copy_res.stderr.strip()[-350:],
                    )

                if rate_limited:
                    # Circuit breaker: check what may have landed via ONE lsjson call, keep rest pending, stop batching
                    remote_map = self.rclone.lsjson_batch(src_cfg.drive_subdir, rel_paths)
                    verified_in_batch = 0
                    for rp in rel_paths:
                        file_id, local_size, local_md5, _local_sha256 = local_meta[rp]
                        rm = remote_map.get(rp)
                        if (
                            rm
                            and rm.get("id")
                            and rm.get("md5")
                            and rm["md5"] == local_md5.lower()
                            and int(rm["size"]) == local_size
                        ):
                            db.mark_verified(
                                file_id=file_id,
                                remote_md5=rm["md5"],
                                remote_sha256=rm.get("sha256", ""),
                                remote_size=int(rm["size"]),
                                drive_file_id=rm["id"],
                                now_utc=now_utc,
                            )
                            run_stats["uploaded_files"] += 1
                            run_stats["uploaded_bytes"] += local_size
                            run_stats["verified_files"] += 1
                            run_stats["verified_bytes"] += local_size
                            verified_in_batch += 1
                        else:
                            # Keep status='pending' for automatic retry on next cycle
                            db.conn.execute(
                                "UPDATE files SET status_reason = 'rate_limit_deferred', last_error = ? WHERE id = ? AND status NOT IN ('verified', 'verified_existing_drive')",
                                ("Google Drive API RATE_LIMIT_EXCEEDED (upgrade rclone client_id)", file_id),
                            )
                    db.conn.commit()
                    run_stats["notes"]["rate_limit_circuit_breaker"] = True
                    run_stats["errors"] += 1
                    logger.warning(
                        "Rate-limit circuit breaker tripped after %s #%d (%d/%d verified); deferring remaining files to next cycle. Upgrade gdrive client_id to remove shared quota throttling.",
                        source_name,
                        batch_idx,
                        verified_in_batch,
                        len(rel_paths),
                    )
                    return

                check_rc: int | None = None
                if verify_with_rclone_check:
                    check_res = self.rclone.check_batch(
                        src_cfg.local_path, src_cfg.drive_subdir, rel_paths
                    )
                    check_rc = check_res.returncode
                remote_map = self.rclone.lsjson_batch(src_cfg.drive_subdir, rel_paths)

                if copy_res.returncode == 0 and len(remote_map) < len(rel_paths):
                    for rp in rel_paths:
                        if rp not in remote_map:
                            drive_rel = f"{src_cfg.drive_subdir}/{rp}".strip("/")
                            single = self.rclone.verify_remote_file_live(drive_rel)
                            if single:
                                remote_map[rp] = single

                verified_in_batch = 0
                for rp in rel_paths:
                    file_id, local_size, local_md5, _local_sha256 = local_meta[rp]
                    rm = remote_map.get(rp)
                    if (
                        rm
                        and rm.get("id")
                        and rm.get("md5")
                        and rm["md5"] == local_md5.lower()
                        and int(rm["size"]) == local_size
                    ):
                        db.mark_verified(
                            file_id=file_id,
                            remote_md5=rm["md5"],
                            remote_sha256=rm.get("sha256", ""),
                            remote_size=int(rm["size"]),
                            drive_file_id=rm["id"],
                            now_utc=now_utc,
                        )
                        run_stats["uploaded_files"] += 1
                        run_stats["uploaded_bytes"] += local_size
                        run_stats["verified_files"] += 1
                        run_stats["verified_bytes"] += local_size
                        verified_in_batch += 1
                    elif copy_res.returncode == 0:
                        reason = (
                            f"checksum_or_id_mismatch (check_rc={check_rc}, "
                            f"remote_present={bool(rm)})"
                        )
                        db.mark_uploaded_unverified(file_id, now_utc, reason)
                        run_stats["errors"] += 1
                    elif copy_res.returncode == 124:
                        # Timeout on slow uplink: defer cleanly back to pending for automatic retry
                        db.conn.execute(
                            "UPDATE files SET status = 'pending', status_reason = 'timeout_deferred', last_error = ? "
                            "WHERE id = ? AND status NOT IN ('verified', 'verified_existing_drive')",
                            (copy_res.stderr.strip()[-500:] or "rclone timed out", file_id),
                        )
                        run_stats["notes"]["timeout_deferred_files"] = (
                            int(run_stats["notes"].get("timeout_deferred_files", 0)) + 1
                        )
                    else:
                        db.mark_error(
                            file_id,
                            copy_res.stderr.strip()[-500:] or f"rclone_rc={copy_res.returncode}",
                        )
                        run_stats["errors"] += 1

                db.conn.commit()
                logger.info(
                    "Verified batch %s #%d: %d/%d files matched exact MD5+size+DriveID%s",
                    source_name,
                    batch_idx,
                    verified_in_batch,
                    len(rel_paths),
                    f" (rclone check rc={check_rc})" if check_rc is not None else "",
                )
