"""Cross-Drive MD5 archive indexer & deduplication engine.

Queries existing canonical Google Drive archive roots in parallel via
`rclone lsjson --recursive --files-only --hash --fast-list`, caches their MD5
and Drive File IDs in SQLite, and marks matching local files as
`verified_existing_drive` so we skip redundant multi-GB re-uploads!
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .config import AppConfig
from .db import CatalogDB
from .rclone_client import RcloneClient


def sync_remote_archive_index(
    db: CatalogDB,
    config: AppConfig,
    rclone_client: RcloneClient | None = None,
    max_workers: int = 4,
) -> dict[str, Any]:
    """Refresh remote_archive_index across all configured remote_dedup_roots."""
    rc = rclone_client or RcloneClient(config.rclone)
    roots = list(config.remote_dedup_roots)
    if not roots:
        return {"roots_queried": 0, "files_indexed": 0, "dedup_matches": {}, "errors": []}

    results_by_root: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []

    def _fetch(root_name: str) -> tuple[str, list[dict[str, Any]], str | None]:
        entries, err = rc.lsjson_remote_root(root_name)
        return root_name, entries, err

    with ThreadPoolExecutor(max_workers=min(max_workers, len(roots))) as pool:
        futs = [pool.submit(_fetch, r) for r in roots]
        for fut in as_completed(futs):
            root_name, entries, err = fut.result()
            if err:
                errors.append(f"{root_name}: {err}")
            else:
                results_by_root[root_name] = entries

    total_indexed = 0
    per_root_counts: dict[str, int] = {}
    for root_name, entries in sorted(results_by_root.items()):
        cnt = db.replace_remote_archive_root(root_name, entries)
        per_root_counts[root_name] = cnt
        total_indexed += cnt

    dedup_matches = db.apply_cross_drive_dedup()
    return {
        "roots_queried": len(roots),
        "roots_succeeded": len(results_by_root),
        "files_indexed": total_indexed,
        "per_root_counts": per_root_counts,
        "dedup_matches": dedup_matches,
        "errors": errors,
    }
