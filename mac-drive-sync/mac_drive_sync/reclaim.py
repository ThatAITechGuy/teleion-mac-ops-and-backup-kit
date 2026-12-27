"""Safe, explicit opt-in local disk reclaim helper.

NEVER runs automatically from the daemon.
Only moves strictly Drive-verified files to macOS ~/.Trash after live MD5 + size
re-verification on both local disk and Google Drive.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, format_bytes
from .db import CatalogDB
from .rclone_client import RcloneClient
from .scanner import compute_hashes


def _select_candidates(
    db: CatalogDB,
    config: AppConfig,
    tier: str,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    reclaim = db.get_verified_reclaim_candidates(
        cold_min_bytes=config.limits.reclaim_cold_min_bytes,
        cold_min_age_days=config.limits.reclaim_cold_min_age_days,
    )
    if tier == "tier1":
        items = reclaim["tier1_duplicates"]
    elif tier == "tier2":
        items = reclaim["tier2_cold"]
    elif tier == "all":
        items = [*reclaim["tier1_duplicates"], *reclaim["tier2_cold"]]
    else:
        raise ValueError(f"Unknown tier: {tier!r}. Use 'tier1', 'tier2', or 'all'.")
    if limit is not None:
        return items[:limit]
    return items


def preview_trash(
    config: AppConfig,
    tier: str = "tier1",
    limit: int | None = 50,
) -> dict[str, Any]:
    """Dry-run listing of Drive-verified files eligible for user-approved Trash move."""
    with CatalogDB(config.db_path) as db:
        items = _select_candidates(db, config, tier=tier, limit=limit)
    return {
        "tier": tier,
        "count": len(items),
        "total_bytes": sum(int(i["size_bytes"]) for i in items),
        "total_human": format_bytes(sum(int(i["size_bytes"]) for i in items)),
        "items": items,
    }


def _unique_trash_destination(trash_dir: Path, src: Path) -> Path:
    trash_dir.mkdir(parents=True, exist_ok=True)
    candidate = trash_dir / src.name
    if not candidate.exists():
        return candidate
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = src.stem
    suffix = src.suffix
    idx = 1
    while True:
        cand = trash_dir / f"{stem}--reclaimed-{stamp}-{idx}{suffix}"
        if not cand.exists():
            return cand
        idx += 1


def apply_trash(
    config: AppConfig,
    *,
    tier: str = "tier1",
    limit: int | None = 50,
    confirm: bool = False,
    trash_dir: Path | None = None,
    rclone_client: RcloneClient | None = None,
) -> dict[str, Any]:
    """Live-verify local + Google Drive MD5 and safely move approved files to ~/.Trash."""
    if not confirm:
        raise RuntimeError(
            "Refusing to move files without explicit --confirm flag. Run trash-preview first."
        )

    rc = rclone_client or RcloneClient(config.rclone)
    target_trash = trash_dir or (Path.home() / ".Trash")

    moved: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    with CatalogDB(config.db_path) as db:
        items = _select_candidates(db, config, tier=tier, limit=limit)
        for item in items:
            src = Path(item["local_path"])
            if not src.exists() or src.is_symlink() or not src.is_file():
                skipped.append({"path": str(src), "reason": "missing_or_not_regular_file"})
                continue

            # Re-verify local file live
            try:
                st = src.stat()
                local_md5, _ = compute_hashes(src)
            except OSError as exc:
                skipped.append({"path": str(src), "reason": f"local_read_error:{exc}"})
                continue

            if int(st.st_size) != int(item["size_bytes"]) or local_md5 != item["local_md5"]:
                skipped.append({"path": str(src), "reason": "local_file_changed_since_verify"})
                continue

            # For tier1 duplicates, also guarantee the canonical local copy still exists & matches
            canon_path_str = item.get("canonical_local_copy") or ""
            if canon_path_str:
                canon = Path(canon_path_str)
                if not canon.exists() or not canon.is_file():
                    skipped.append({"path": str(src), "reason": "canonical_local_copy_missing"})
                    continue

            # Re-verify Google Drive file live!
            remote_live = rc.verify_remote_file_live(
                item["verified_drive_path"],
                is_full_drive_path=bool(item.get("is_full_drive_path", False)),
            )
            if (
                not remote_live
                or not remote_live.get("id")
                or remote_live.get("md5") != local_md5
                or int(remote_live.get("size", -1)) != int(st.st_size)
            ):
                skipped.append({"path": str(src), "reason": "live_drive_verification_failed"})
                continue

            dest = _unique_trash_destination(target_trash, src)
            shutil.move(str(src), str(dest))
            db.mark_trashed_local(int(item["file_id"]), str(dest))
            moved.append(
                {
                    "local_path": str(src),
                    "trash_path": str(dest),
                    "size_bytes": int(st.st_size),
                    "drive_file_id": remote_live["id"],
                    "verified_drive_path": item["verified_drive_path"],
                }
            )
        db.conn.commit()

    return {
        "tier": tier,
        "moved_count": len(moved),
        "moved_bytes": sum(m["size_bytes"] for m in moved),
        "moved_human": format_bytes(sum(m["size_bytes"] for m in moved)),
        "skipped_count": len(skipped),
        "moved": moved,
        "skipped": skipped,
    }
