"""Command-line interface (`syncctl` v2.0) for mac-drive-sync."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .config import format_bytes, get_disk_status, load_config
from .db import CatalogDB
from .drive_dedup import sync_remote_archive_index
from .engine import SyncEngine
from .rclone_client import RcloneClient
from .reclaim import apply_trash, preview_trash

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def _parse_bytes(val: str) -> int:
    s = val.strip().upper()
    multipliers = {
        "B": 1,
        "K": 1024,
        "KB": 1024,
        "KIB": 1024,
        "M": 1024**2,
        "MB": 1024**2,
        "MIB": 1024**2,
        "G": 1024**3,
        "GB": 1024**3,
        "GIB": 1024**3,
    }
    for suffix in sorted(multipliers, key=len, reverse=True):
        if s.endswith(suffix):
            return int(float(s[: -len(suffix)].strip()) * multipliers[suffix])
    return int(s)


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    disk = get_disk_status()
    paused = cfg.pause_path.exists()
    print(f"Host: {cfg.host_name} (v{cfg.version}) | Paused: {paused}")
    print(
        f"SSD:  {disk['used_gb']} / {disk['total_gb']} GiB used "
        f"({disk['free_gb']} GiB free, {disk['percent_used']}% full)"
    )
    print(f"Drive Archive: {cfg.rclone.archive_remote_path()}")
    print(f"Control Plane: {cfg.rclone.control_plane_remote_path()}")
    if not cfg.db_path.exists():
        print("Catalog DB not initialized yet. Run: ./syncctl run")
        return 0
    with CatalogDB(cfg.db_path) as db:
        summary = db.get_summary_stats()
        totals = summary["totals"]
        rstats = db.get_remote_archive_stats()
        print(
            f"Catalog: {totals.get('verified_files', 0):,} / {totals.get('total_files', 0):,} files verified "
            f"({format_bytes(totals.get('verified_bytes', 0))} / {format_bytes(totals.get('total_bytes', 0))})"
        )
        print(
            f"Cross-Drive Dedup: {totals.get('dedup_existing_files', 0):,} local files "
            f"({format_bytes(totals.get('dedup_existing_bytes', 0))}) matched against "
            f"{rstats['total_files']:,} remote Drive archive files"
        )
        print(
            f"Bundled (tar.gz on Drive, never reclaim-eligible): {totals.get('bundled_files', 0) or 0:,} files "
            f"({format_bytes(totals.get('bundled_bytes', 0))})"
        )
        print("\nBy Source:")
        for s in summary["by_source"]:
            print(
                f"  [P{s['priority']:>2}] {s['source_name']:<26} "
                f"{s['verified_files']:>6}/{s['total_files']:<6} verified  "
                f"{format_bytes(s['verified_bytes']):>10} / {format_bytes(s['total_bytes']):<10} "
                f"(dedup={s.get('dedup_existing_files', 0)}, bundled={s.get('bundled_files', 0) or 0}, "
                f"pending={s['pending_files']}, "
                f"secret={s['quarantined_files']}, err={s['error_files']})"
            )
        runs = db.get_recent_runs(limit=5)
        if runs:
            print("\nRecent Runs:")
            for r in runs:
                print(
                    f"  {r['run_id']}  mode={r['mode']:<8} status={r['status']:<21} "
                    f"scanned={r['scanned_files']} verified={r['verified_files']} "
                    f"({format_bytes(r['verified_bytes'])}) err={r['errors']}"
                )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    engine = SyncEngine(cfg)
    sources = set(args.sources) if args.sources else None
    max_bytes = _parse_bytes(args.max_bytes) if args.max_bytes else None
    hash_budget = (
        None
        if args.full_hash
        else (_parse_bytes(args.hash_budget) if args.hash_budget else 4 * 1024**3)
    )
    res = engine.run_cycle(
        mode=args.mode,
        source_filter=sources,
        max_files=args.max_files,
        max_bytes=max_bytes,
        hash_budget_bytes=hash_budget,
        refresh_drive_dedup=args.sync_drive_index,
        reconcile_archive=args.reconcile_archive,
        verify_with_rclone_check=args.strict_rclone_check,
        dry_run=args.dry_run,
        publish_control_plane=not args.no_control_plane,
        ignore_pause=args.ignore_pause,
    )
    if args.json:
        print(json.dumps(res, indent=2, default=str))
    else:
        run_info = res.get("run", res)
        print(json.dumps(run_info, indent=2, default=str))
    return 0 if res.get("run", res).get("status") in {"ok", "paused", "locked"} else 1


def cmd_sync_drive_index(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    cfg.ensure_state_dirs()
    with CatalogDB(cfg.db_path) as db:
        res = sync_remote_archive_index(db, cfg, max_workers=args.workers)
    print(json.dumps(res, indent=2))
    return 0 if not res["errors"] else 1


def cmd_reconcile(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    engine = SyncEngine(cfg)
    lock_fh = engine._acquire_lock()
    if lock_fh is None:
        print(json.dumps({"status": "locked", "reason": "Another mac-drive-sync run is in progress"}, indent=2))
        return 1
    try:
        rc = RcloneClient(cfg.rclone)
        entries, err = rc.lsjson_archive_root()
        if err:
            print(json.dumps({"status": "error", "error": err}, indent=2))
            return 1
        with CatalogDB(cfg.db_path) as db:
            stale = db.reconcile_interrupted_runs()
            rec = db.reconcile_archive_entries(entries)
        out = {
            "status": "ok",
            "reconciled_interrupted_runs": stale,
            **rec,
            "reconciled_human": format_bytes(rec["reconciled_bytes"]),
        }
        print(json.dumps(out, indent=2))
        return 0
    finally:
        import fcntl
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fh.close()


def cmd_compact(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    engine = SyncEngine(cfg)
    lock_fh = engine._acquire_lock()
    if lock_fh is None:
        print(json.dumps({"status": "locked", "reason": "Another mac-drive-sync run is in progress"}, indent=2))
        return 1
    try:
        with CatalogDB(cfg.db_path) as db:
            stale = db.reconcile_interrupted_runs()
            res = db.compact()
        out = {
            "status": "ok",
            "reconciled_interrupted_runs": stale,
            "before_db": format_bytes(res["before_db_bytes"]),
            "before_wal": format_bytes(res["before_wal_bytes"]),
            "after_db": format_bytes(res["after_db_bytes"]),
            "after_wal": format_bytes(res["after_wal_bytes"]),
            "saved": format_bytes(res["saved_bytes"]),
            **res,
        }
        print(json.dumps(out, indent=2))
        return 0
    finally:
        import fcntl
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fh.close()


def cmd_prioritize(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not cfg.db_path.exists():
        print("Catalog DB not initialized yet.", file=sys.stderr)
        return 1
    with CatalogDB(cfg.db_path) as db:
        summary = db.get_summary_stats()
        reclaim = db.get_verified_reclaim_candidates(
            cold_min_bytes=cfg.limits.reclaim_cold_min_bytes,
            cold_min_age_days=cfg.limits.reclaim_cold_min_age_days,
        )
        next_batch = db.select_transfer_candidates(
            small_threshold_bytes=cfg.limits.small_file_priority_threshold_bytes,
            max_files=args.limit,
            max_bytes=cfg.limits.max_bytes_per_run,
        )
    print("=== Priority Queue Summary ===")
    for s in summary["by_source"]:
        if s["pending_files"] > 0 or s["error_files"] > 0:
            print(
                f"  P{s['priority']:>2} {s['source_name']:<26} pending={s['pending_files']:>6} "
                f"({format_bytes(s['pending_bytes']):>10})  pillar={s['pillar']}"
            )
    print(
        f"\n=== Drive-Verified Reclaim Ready (Zero Auto-Delete) ===\n"
        f"  Tier 1 (Verified Distinct-Inode Duplicates): {len(reclaim['tier1_duplicates'])} files "
        f"({format_bytes(reclaim['tier1_bytes'])})\n"
        f"  Tier 2 (Verified Cold & Cross-Drive Matches): {len(reclaim['tier2_cold'])} paths "
        f"({format_bytes(reclaim['tier2_bytes'])} unique SSD)\n"
        f"  Total Verified Reclaimable: {format_bytes(reclaim['total_reclaimable_bytes'])}"
    )
    print(f"\n=== Next {len(next_batch)} Queued Files ===")
    for row in next_batch[: args.limit]:
        print(
            f"  [P{row['source_priority']:>2}] {row['source_name']:<24} "
            f"{format_bytes(row['size_bytes']):>10}  {row['rel_path']}"
        )
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    board = cfg.reports_dir / "PRIORITIZED_REVIEW_BOARD.md"
    if board.exists():
        print(board.read_text(encoding="utf-8"))
        return 0
    return cmd_prioritize(args)


def cmd_search(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not cfg.db_path.exists():
        print("Catalog DB does not exist yet.", file=sys.stderr)
        return 1
    with CatalogDB(cfg.db_path) as db:
        hits = db.search_fts(" ".join(args.query), limit=args.limit, scope=args.scope)
    if args.json:
        print(json.dumps(hits, indent=2))
        return 0
    if not hits:
        print("No matching files found.")
        return 0
    for h in hits:
        link = (
            f"https://drive.google.com/file/d/{h['drive_file_id']}/view"
            if h["drive_file_id"]
            else "(not yet uploaded)"
        )
        print(
            f"[{h['scope']}:{h['status']}] {h['source_name']} :: {h['rel_path']} "
            f"({format_bytes(h['size_bytes'])})"
        )
        print(f"    Drive: {link}")
        if h["summary"]:
            print(f"    Note:  {h['summary'][:140]}")
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    cfg.ensure_state_dirs()
    cfg.pause_path.write_text("paused by user\n", encoding="utf-8")
    print(f"Paused continuous sync ({cfg.pause_path}).")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if cfg.pause_path.exists():
        cfg.pause_path.unlink()
    print("Resumed continuous sync.")
    return 0


def cmd_trash_preview(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    res = preview_trash(cfg, tier=args.tier, limit=args.limit)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Verified Reclaim Preview ({res['tier']}): {res['count']} files, {res['total_human']}")
    for item in res["items"]:
        print(
            f"  {format_bytes(item['size_bytes']):>10}  [nlink={item.get('nlink', 1)}]  "
            f"{item['local_path']}  -> Drive ID {item['drive_file_id']}"
        )
    if res["count"] > 0:
        print("\nTo safely move these verified files to ~/.Trash (re-checking Drive MD5 live):")
        print(f"  ./syncctl trash-apply --tier {args.tier} --limit {args.limit} --confirm")
    return 0


def cmd_trash_apply(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    res = apply_trash(cfg, tier=args.tier, limit=args.limit, confirm=args.confirm)
    print(json.dumps(res, indent=2))
    return 0


def cmd_daemon_status(args: argparse.Namespace) -> int:
    plist = Path.home() / "Library/LaunchAgents/com.taylor.mac-drive-sync.plist"
    print(f"LaunchAgent plist: {plist} (exists={plist.exists()})")
    proc = subprocess.run(
        ["launchctl", "list", "com.taylor.mac-drive-sync"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        print(proc.stdout.strip())
    else:
        print("LaunchAgent not currently loaded.")
    return 0


def cmd_bundle(args: argparse.Namespace) -> int:
    import logging

    from .bundler import BundleRunner, RcloneUploader

    cfg = load_config(args.config)
    cfg.ensure_state_dirs()
    if not cfg.db_path.exists():
        print("Catalog DB not initialized yet.", file=sys.stderr)
        return 1
    known = {s.name for s in cfg.sources}
    sources = list(dict.fromkeys(args.sources or []))
    unknown = [s for s in sources if s not in known]
    if not sources or unknown:
        print(f"Specify --source (known: {', '.join(sorted(known))}); unknown: {unknown}", file=sys.stderr)
        return 2
    log_path = cfg.logs_dir / f"bundle_{datetime_stamp()}.log"
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
    )

    def _printer(msg: str) -> None:
        print(msg, flush=True)

    with CatalogDB(cfg.db_path) as db:
        uploader = None if args.dry_run else RcloneUploader(cfg, chunk_size=args.chunk_size)
        runner = BundleRunner(
            cfg,
            db,
            uploader,  # type: ignore[arg-type]
            max_bundle_bytes=_parse_bytes(args.max_bundle_bytes),
            min_group_bytes=_parse_bytes(args.min_group_bytes),
            parallel=args.parallel,
            printer=_printer,
        )
        res = runner.run(sources, dry_run=args.dry_run, limit=args.limit)
    if args.dry_run and not args.json:
        print(
            f"Dry run: {res['planned_bundles']} bundles, {res['planned_files']:,} files, "
            f"{format_bytes(res['planned_bytes'])} uncompressed"
        )
        for p in res.get("plans", []):
            print(f"  {p['human']:>10}  {p['files']:>7,} files  {p['name']}  [{', '.join(p['subtrees'])}]")
    else:
        print(json.dumps(res, indent=2, default=str))
    return 0 if res.get("status") in {"ok", "dry_run"} else 1


def datetime_stamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="syncctl", description="MacBook Air continuous improvement & Drive sync CLI (v2.0)"
    )
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="Path to config.json")
    sub = p.add_subparsers(dest="command", required=True)

    sp_status = sub.add_parser("status", help="Show disk, catalog, dedup, coverage, and recent runs")
    sp_status.set_defaults(func=cmd_status)

    sp_run = sub.add_parser("run", help="Run a scan/dedup/improve/transfer/verify cycle")
    sp_run.add_argument("--mode", choices=["full", "scan", "improve", "transfer"], default="full")
    sp_run.add_argument("--source", dest="sources", action="append", help="Limit to specific source bucket(s)")
    sp_run.add_argument("--max-files", type=int, default=None, help="Override max files transferred")
    sp_run.add_argument("--max-bytes", type=str, default=None, help="Override max bytes transferred (e.g. 200M, 1G)")
    sp_run.add_argument("--hash-budget", type=str, default=None, help="Override scan hash budget (e.g. 8G)")
    sp_run.add_argument("--full-hash", action="store_true", help="Hash all large files immediately during scan")
    sp_run.add_argument("--sync-drive-index", action="store_true", help="Refresh cross-Drive MD5 index before uploading")
    sp_run.add_argument("--reconcile-archive", action="store_true", help="Reconcile files already uploaded in Drive archive mirror")
    sp_run.add_argument("--strict-rclone-check", action="store_true", help="Run extra rclone check pass in addition to lsjson MD5+size+ID verification")
    sp_run.add_argument("--dry-run", action="store_true", help="Scan and improve without uploading")
    sp_run.add_argument("--no-control-plane", action="store_true", help="Skip Control Plane & Bronze publication")
    sp_run.add_argument("--ignore-pause", action="store_true", help="Run once even if PAUSE file exists")
    sp_run.add_argument("--json", action="store_true", help="Output full JSON result")
    sp_run.set_defaults(func=cmd_run)

    sp_idx = sub.add_parser("sync-drive-index", help="Refresh cached Google Drive MD5 archive index & run cross-dedup")
    sp_idx.add_argument("--workers", type=int, default=4)
    sp_idx.set_defaults(func=cmd_sync_drive_index)

    sp_rec = sub.add_parser("reconcile", help="Reconcile already-uploaded Drive mirror files against local catalog.sqlite")
    sp_rec.set_defaults(func=cmd_reconcile)

    sp_cmp = sub.add_parser("compact", help="Optimize FTS5, checkpoint WAL, and VACUUM catalog.sqlite to reclaim disk space")
    sp_cmp.set_defaults(func=cmd_compact)

    sp_pri = sub.add_parser("prioritize", help="Display prioritized transfer queue & Drive-verified reclaim totals")
    sp_pri.add_argument("--limit", type=int, default=25)
    sp_pri.set_defaults(func=cmd_prioritize)

    sp_rev = sub.add_parser("review", help="Print the Master Prioritization, Review & SSD Rescue Board")
    sp_rev.add_argument("--limit", type=int, default=25)
    sp_rev.set_defaults(func=cmd_review)

    sp_search = sub.add_parser("search", help="Unified FTS5 search across local & indexed Google Drive archives")
    sp_search.add_argument("query", nargs="+", help="Search terms")
    sp_search.add_argument("--scope", choices=["all", "local", "drive"], default="all")
    sp_search.add_argument("--limit", type=int, default=25)
    sp_search.add_argument("--json", action="store_true")
    sp_search.set_defaults(func=cmd_search)

    sp_pause = sub.add_parser("pause", help="Pause scheduled continuous sync runs")
    sp_pause.set_defaults(func=cmd_pause)

    sp_resume = sub.add_parser("resume", help="Resume scheduled continuous sync runs")
    sp_resume.set_defaults(func=cmd_resume)

    sp_tp = sub.add_parser("trash-preview", help="Preview strictly Drive-verified space reclaim candidates")
    sp_tp.add_argument("--tier", choices=["tier1", "tier2", "all"], default="tier1")
    sp_tp.add_argument("--limit", type=int, default=50)
    sp_tp.add_argument("--json", action="store_true")
    sp_tp.set_defaults(func=cmd_trash_preview)

    sp_ta = sub.add_parser("trash-apply", help="Live-verify MD5 against Drive and move approved candidates to ~/.Trash")
    sp_ta.add_argument("--tier", choices=["tier1", "tier2", "all"], default="tier1")
    sp_ta.add_argument("--limit", type=int, default=50)
    sp_ta.add_argument("--confirm", action="store_true", required=True)
    sp_ta.set_defaults(func=cmd_trash_apply)

    sp_ds = sub.add_parser("daemon-status", help="Inspect macOS LaunchAgent status")
    sp_ds.set_defaults(func=cmd_daemon_status)

    sp_b = sub.add_parser(
        "bundle",
        help="Stream pending backlog into checksum-verified tar.gz bundles on Drive (_bundles/)",
    )
    sp_b.add_argument("--source", dest="sources", action="append", help="Source bucket(s) to bundle (repeatable, in order)")
    sp_b.add_argument("--max-bundle-bytes", default="2G", help="Max uncompressed bytes per bundle (default 2G)")
    sp_b.add_argument("--min-group-bytes", default="64M", help="Top-level groups smaller than this are packed into 'misc' bundles")
    sp_b.add_argument("--parallel", type=int, default=2, help="Concurrent bundle streams (default 2)")
    sp_b.add_argument("--chunk-size", default="8M", help="Drive resumable upload chunk size (default 8M)")
    sp_b.add_argument("--limit", type=int, default=None, help="Only process the first N planned bundles")
    sp_b.add_argument("--dry-run", action="store_true", help="Plan bundles without uploading")
    sp_b.add_argument("--json", action="store_true")
    sp_b.set_defaults(func=cmd_bundle)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
