"""SQLite WAL catalog (v2.0) with FTS5 search, cross-Drive MD5 deduplication,
inode-aware duplicate & verified-reclaim queries, and run/improvement logs.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name TEXT NOT NULL,
    source_priority INTEGER NOT NULL DEFAULT 50,
    category TEXT NOT NULL DEFAULT 'general',
    pillar TEXT NOT NULL DEFAULT '99_COLD_ARCHIVES_AND_HOST_BACKUPS',
    local_path TEXT NOT NULL UNIQUE,
    rel_path TEXT NOT NULL,
    drive_subdir TEXT NOT NULL,
    drive_rel_path TEXT NOT NULL,
    existing_drive_path TEXT NOT NULL DEFAULT '',
    extension TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    inode INTEGER NOT NULL DEFAULT 0,
    nlink INTEGER NOT NULL DEFAULT 1,
    local_md5 TEXT,
    local_sha256 TEXT,
    remote_md5 TEXT,
    remote_sha256 TEXT,
    remote_size INTEGER,
    drive_file_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    status_reason TEXT NOT NULL DEFAULT '',
    secret_rules TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    version_count INTEGER NOT NULL DEFAULT 0,
    first_seen_utc TEXT NOT NULL,
    last_seen_utc TEXT NOT NULL,
    last_uploaded_utc TEXT,
    last_verified_utc TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    present_local INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_files_source_status
    ON files(source_name, status, present_local);
CREATE INDEX IF NOT EXISTS idx_files_status_prio
    ON files(status, present_local, source_priority, size_bytes);
CREATE INDEX IF NOT EXISTS idx_files_transfer_queue
    ON files(present_local, source_priority, status, size_bytes, rel_path);
CREATE INDEX IF NOT EXISTS idx_files_md5
    ON files(local_md5) WHERE local_md5 IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_files_dedup_cover
    ON files(local_md5, size_bytes, present_local, status)
    WHERE local_md5 IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_files_summary_cover
    ON files(present_local, source_name, status, size_bytes, source_priority, category, pillar);
CREATE INDEX IF NOT EXISTS idx_files_source_mtime
    ON files(source_name, present_local, status, mtime_ns DESC);
CREATE INDEX IF NOT EXISTS idx_files_drive_rel
    ON files(drive_rel_path);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    rel_path,
    source_name,
    category,
    extension,
    tags,
    summary,
    content='files',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS files_ai AFTER INSERT ON files BEGIN
    INSERT INTO files_fts(rowid, rel_path, source_name, category, extension, tags, summary)
    VALUES (new.id, new.rel_path, new.source_name, new.category, new.extension, new.tags, new.summary);
END;

CREATE TRIGGER IF NOT EXISTS files_ad AFTER DELETE ON files BEGIN
    INSERT INTO files_fts(files_fts, rowid, rel_path, source_name, category, extension, tags, summary)
    VALUES ('delete', old.id, old.rel_path, old.source_name, old.category, old.extension, old.tags, old.summary);
END;

CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF rel_path, source_name, category, extension, tags, summary ON files BEGIN
    INSERT INTO files_fts(files_fts, rowid, rel_path, source_name, category, extension, tags, summary)
    VALUES ('delete', old.id, old.rel_path, old.source_name, old.category, old.extension, old.tags, old.summary);
    INSERT INTO files_fts(rowid, rel_path, source_name, category, extension, tags, summary)
    VALUES (new.id, new.rel_path, new.source_name, new.category, new.extension, new.tags, new.summary);
END;

CREATE TABLE IF NOT EXISTS remote_archive_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drive_root TEXT NOT NULL,
    remote_rel_path TEXT NOT NULL,
    full_drive_path TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    md5 TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    drive_file_id TEXT NOT NULL,
    mod_time TEXT NOT NULL DEFAULT '',
    indexed_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_remote_md5_size
    ON remote_archive_index(md5, size_bytes);
CREATE INDEX IF NOT EXISTS idx_remote_root
    ON remote_archive_index(drive_root);

CREATE VIRTUAL TABLE IF NOT EXISTS remote_archive_fts USING fts5(
    drive_root,
    remote_rel_path,
    full_drive_path,
    content='remote_archive_index',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS remote_ai AFTER INSERT ON remote_archive_index BEGIN
    INSERT INTO remote_archive_fts(rowid, drive_root, remote_rel_path, full_drive_path)
    VALUES (new.id, new.drive_root, new.remote_rel_path, new.full_drive_path);
END;

CREATE TRIGGER IF NOT EXISTS remote_ad AFTER DELETE ON remote_archive_index BEGIN
    INSERT INTO remote_archive_fts(remote_archive_fts, rowid, drive_root, remote_rel_path, full_drive_path)
    VALUES ('delete', old.id, old.drive_root, old.remote_rel_path, old.full_drive_path);
END;

CREATE TRIGGER IF NOT EXISTS remote_au AFTER UPDATE OF drive_root, remote_rel_path, full_drive_path ON remote_archive_index BEGIN
    INSERT INTO remote_archive_fts(remote_archive_fts, rowid, drive_root, remote_rel_path, full_drive_path)
    VALUES ('delete', old.id, old.drive_root, old.remote_rel_path, old.full_drive_path);
    INSERT INTO remote_archive_fts(rowid, drive_root, remote_rel_path, full_drive_path)
    VALUES (new.id, new.drive_root, new.remote_rel_path, new.full_drive_path);
END;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_utc TEXT NOT NULL,
    finished_utc TEXT,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    scanned_files INTEGER NOT NULL DEFAULT 0,
    new_or_updated_files INTEGER NOT NULL DEFAULT 0,
    uploaded_files INTEGER NOT NULL DEFAULT 0,
    uploaded_bytes INTEGER NOT NULL DEFAULT 0,
    verified_files INTEGER NOT NULL DEFAULT 0,
    verified_bytes INTEGER NOT NULL DEFAULT 0,
    quarantined_secrets INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    notes_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS improvements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""

MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("pillar", "TEXT NOT NULL DEFAULT '99_COLD_ARCHIVES_AND_HOST_BACKUPS'"),
    ("existing_drive_path", "TEXT NOT NULL DEFAULT ''"),
    ("inode", "INTEGER NOT NULL DEFAULT 0"),
    ("nlink", "INTEGER NOT NULL DEFAULT 1"),
)


class CatalogDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA cache_size = -32768")
        self.conn.execute("PRAGMA temp_store = MEMORY")
        self.conn.executescript(SCHEMA_SQL)
        self._migrate_columns()
        self._migrate_triggers()
        self.conn.commit()

    def _migrate_columns(self) -> None:
        existing_cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(files)").fetchall()
        }
        for col_name, col_def in MIGRATION_COLUMNS:
            if col_name not in existing_cols:
                self.conn.execute(f"ALTER TABLE files ADD COLUMN {col_name} {col_def}")

    def _migrate_triggers(self) -> None:
        """Upgrade legacy unscoped AFTER UPDATE triggers to column-scoped UPDATE OF triggers.

        Prevents non-FTS updates (e.g. last_seen_utc, status, hashes) from rewriting FTS5
        for hundreds of thousands of unchanged rows.
        """
        trig_sql = {
            r["name"]: str(r["sql"] or "")
            for r in self.conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN ('files_au', 'remote_au')"
            ).fetchall()
        }
        if "UPDATE OF" not in trig_sql.get("files_au", "").upper():
            self.conn.executescript(
                """
                DROP TRIGGER IF EXISTS files_au;
                CREATE TRIGGER files_au AFTER UPDATE OF rel_path, source_name, category, extension, tags, summary ON files BEGIN
                    INSERT INTO files_fts(files_fts, rowid, rel_path, source_name, category, extension, tags, summary)
                    VALUES ('delete', old.id, old.rel_path, old.source_name, old.category, old.extension, old.tags, old.summary);
                    INSERT INTO files_fts(rowid, rel_path, source_name, category, extension, tags, summary)
                    VALUES (new.id, new.rel_path, new.source_name, new.category, new.extension, new.tags, new.summary);
                END;
                """
            )
        if "UPDATE OF" not in trig_sql.get("remote_au", "").upper():
            self.conn.executescript(
                """
                DROP TRIGGER IF EXISTS remote_au;
                CREATE TRIGGER remote_au AFTER UPDATE OF drive_root, remote_rel_path, full_drive_path ON remote_archive_index BEGIN
                    INSERT INTO remote_archive_fts(remote_archive_fts, rowid, drive_root, remote_rel_path, full_drive_path)
                    VALUES ('delete', old.id, old.drive_root, old.remote_rel_path, old.full_drive_path);
                    INSERT INTO remote_archive_fts(rowid, drive_root, remote_rel_path, full_drive_path)
                    VALUES (new.id, new.drive_root, new.remote_rel_path, new.full_drive_path);
                END;
                """
            )

    def compact(self) -> dict[str, Any]:
        """Optimize FTS5 indexes, checkpoint WAL, and VACUUM SQLite to reclaim disk bloat."""
        before_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        wal_path = Path(f"{self.db_path}-wal")
        before_wal = wal_path.stat().st_size if wal_path.exists() else 0
        self.conn.execute("INSERT INTO files_fts(files_fts) VALUES('optimize')")
        self.conn.execute("INSERT INTO remote_archive_fts(remote_archive_fts) VALUES('optimize')")
        self.conn.commit()
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.execute("PRAGMA optimize")
        self.conn.commit()
        after_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        after_wal = wal_path.stat().st_size if wal_path.exists() else 0
        return {
            "before_db_bytes": before_bytes,
            "before_wal_bytes": before_wal,
            "after_db_bytes": after_bytes,
            "after_wal_bytes": after_wal,
            "saved_bytes": max((before_bytes + before_wal) - (after_bytes + after_wal), 0),
        }

    def reconcile_interrupted_runs(self, exclude_run_id: str | None = None) -> int:
        """Mark stale 'running' runs left by abrupt shutdowns/reboots as 'interrupted'."""
        now_utc = utc_now_iso()
        if exclude_run_id:
            cur = self.conn.execute(
                "UPDATE runs SET status = 'interrupted', finished_utc = COALESCE(finished_utc, ?) "
                "WHERE status = 'running' AND run_id != ?",
                (now_utc, exclude_run_id),
            )
        else:
            cur = self.conn.execute(
                "UPDATE runs SET status = 'interrupted', finished_utc = COALESCE(finished_utc, ?) "
                "WHERE status = 'running'",
                (now_utc,),
            )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def get_catalog_fingerprint(self) -> dict[str, Any]:
        """Fast aggregate fingerprint of catalog state for incremental report caching."""
        row = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_files,
                COALESCE(SUM(size_bytes), 0) AS total_bytes,
                SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN 1 ELSE 0 END) AS verified_files,
                COALESCE(SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN size_bytes ELSE 0 END), 0) AS verified_bytes,
                SUM(CASE WHEN status = 'verified_existing_drive' THEN 1 ELSE 0 END) AS dedup_files,
                SUM(CASE WHEN status IN ('pending', 'pending_update', 'uploaded_unverified') THEN 1 ELSE 0 END) AS pending_files,
                SUM(CASE WHEN status = 'quarantined_secret' THEN 1 ELSE 0 END) AS quarantined_files,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_files,
                SUM(CASE WHEN status = 'verified_bundle' THEN 1 ELSE 0 END) AS bundled_files,
                COALESCE(SUM(version_count), 0) AS total_versions,
                COALESCE(MAX(mtime_ns), 0) AS max_mtime_ns,
                COALESCE(MAX(last_verified_utc), '') AS max_last_verified_utc
            FROM files
            WHERE present_local = 1
            """
        ).fetchone()
        remote_cnt = self.conn.execute("SELECT COUNT(*) FROM remote_archive_index").fetchone()[0]
        fp = dict(row) if row else {}
        fp["remote_archive_count"] = int(remote_cnt or 0)
        return fp

    def reconcile_archive_entries(self, remote_entries: list[dict[str, Any]]) -> dict[str, int]:
        """Reconcile files already present in the host's Drive archive root against catalog.sqlite.

        Only promotes non-verified, non-quarantined local files whose exact drive_rel_path,
        byte size, and MD5 match the live Drive listing and have a valid Drive File ID.
        """
        if not remote_entries:
            return {"remote_entries": 0, "reconciled_files": 0, "reconciled_bytes": 0}
        by_path = {
            str(it.get("path", "")).strip("/"): it
            for it in remote_entries
            if it.get("path") and it.get("id") and it.get("md5")
        }
        if not by_path:
            return {"remote_entries": len(remote_entries), "reconciled_files": 0, "reconciled_bytes": 0}

        now_utc = utc_now_iso()
        reconciled_files = 0
        reconciled_bytes = 0
        paths = list(by_path.keys())
        for i in range(0, len(paths), 400):
            chunk = paths[i : i + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT id, drive_rel_path, size_bytes, local_md5, status
                FROM files
                WHERE present_local = 1
                  AND drive_rel_path IN ({placeholders})
                  AND status IN ('pending', 'pending_update', 'uploaded_unverified', 'error')
                  AND local_md5 IS NOT NULL
                """,
                chunk,
            ).fetchall()
            for r in rows:
                rm = by_path.get(str(r["drive_rel_path"]).strip("/"))
                if (
                    rm
                    and str(rm["md5"]).lower() == str(r["local_md5"]).lower()
                    and int(rm["size"]) == int(r["size_bytes"])
                ):
                    self.conn.execute(
                        """
                        UPDATE files
                        SET remote_md5 = ?,
                            remote_sha256 = ?,
                            remote_size = ?,
                            drive_file_id = ?,
                            status = 'verified',
                            status_reason = 'reconciled_existing_archive_mirror',
                            last_uploaded_utc = COALESCE(last_uploaded_utc, ?),
                            last_verified_utc = ?,
                            last_error = '',
                            version_count = CASE WHEN version_count = 0 THEN 1 ELSE version_count END
                        WHERE id = ?
                        """,
                        (
                            str(rm["md5"]).lower(),
                            str(rm.get("sha256") or "").lower(),
                            int(rm["size"]),
                            str(rm["id"]),
                            now_utc,
                            now_utc,
                            int(r["id"]),
                        ),
                    )
                    reconciled_files += 1
                    reconciled_bytes += int(r["size_bytes"])
        self.conn.commit()
        return {
            "remote_entries": len(remote_entries),
            "reconciled_files": reconciled_files,
            "reconciled_bytes": reconciled_bytes,
        }

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> CatalogDB:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def start_run(self, run_id: str, mode: str) -> None:
        self.conn.execute(
            "INSERT INTO runs (run_id, started_utc, mode, status) VALUES (?, ?, ?, 'running')",
            (run_id, utc_now_iso(), mode),
        )
        self.conn.commit()

    def finish_run(self, run_id: str, status: str, stats: dict[str, Any]) -> None:
        self.conn.execute(
            """
            UPDATE runs
            SET finished_utc = ?,
                status = ?,
                scanned_files = ?,
                new_or_updated_files = ?,
                uploaded_files = ?,
                uploaded_bytes = ?,
                verified_files = ?,
                verified_bytes = ?,
                quarantined_secrets = ?,
                errors = ?,
                notes_json = ?
            WHERE run_id = ?
            """,
            (
                utc_now_iso(),
                status,
                int(stats.get("scanned_files", 0)),
                int(stats.get("new_or_updated_files", 0)),
                int(stats.get("uploaded_files", 0)),
                int(stats.get("uploaded_bytes", 0)),
                int(stats.get("verified_files", 0)),
                int(stats.get("verified_bytes", 0)),
                int(stats.get("quarantined_secrets", 0)),
                int(stats.get("errors", 0)),
                json.dumps(stats.get("notes", {}), sort_keys=True),
                run_id,
            ),
        )
        self.conn.commit()

    def record_improvement(self, run_id: str, kind: str, target: str, detail: str) -> None:
        self.conn.execute(
            """
            INSERT INTO improvements (run_id, created_utc, kind, target, detail)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, utc_now_iso(), kind, target, detail),
        )

    def get_files_by_source(self, source_name: str) -> dict[str, sqlite3.Row]:
        cur = self.conn.execute("SELECT * FROM files WHERE source_name = ?", (source_name,))
        return {row["local_path"]: row for row in cur.fetchall()}

    def get_scan_index_by_source(self, source_name: str) -> dict[str, sqlite3.Row]:
        """Lightweight column projection for fast incremental scans across 300K+ rows."""
        cur = self.conn.execute(
            """
            SELECT id, local_path, size_bytes, mtime_ns, inode, nlink,
                   local_md5, remote_md5, remote_size, status,
                   present_local, source_priority, pillar
            FROM files
            WHERE source_name = ?
            """,
            (source_name,),
        )
        return {row["local_path"]: row for row in cur.fetchall()}

    def upsert_file(self, record: dict[str, Any]) -> None:
        rec = dict(record)
        rec.setdefault("pillar", "99_COLD_ARCHIVES_AND_HOST_BACKUPS")
        rec.setdefault("inode", 0)
        rec.setdefault("nlink", 1)
        self.conn.execute(
            """
            INSERT INTO files (
                source_name, source_priority, category, pillar, local_path, rel_path,
                drive_subdir, drive_rel_path, extension, size_bytes, mtime_ns,
                inode, nlink, local_md5, local_sha256, status, status_reason,
                secret_rules, tags, summary, first_seen_utc, last_seen_utc, present_local
            ) VALUES (
                :source_name, :source_priority, :category, :pillar, :local_path, :rel_path,
                :drive_subdir, :drive_rel_path, :extension, :size_bytes, :mtime_ns,
                :inode, :nlink, :local_md5, :local_sha256, :status, :status_reason,
                :secret_rules, :tags, :summary, :now_utc, :now_utc, 1
            )
            ON CONFLICT(local_path) DO UPDATE SET
                source_name = excluded.source_name,
                source_priority = excluded.source_priority,
                category = excluded.category,
                pillar = excluded.pillar,
                rel_path = excluded.rel_path,
                drive_subdir = excluded.drive_subdir,
                drive_rel_path = excluded.drive_rel_path,
                extension = excluded.extension,
                size_bytes = excluded.size_bytes,
                mtime_ns = excluded.mtime_ns,
                inode = excluded.inode,
                nlink = excluded.nlink,
                local_md5 = COALESCE(excluded.local_md5, files.local_md5),
                local_sha256 = COALESCE(excluded.local_sha256, files.local_sha256),
                status = excluded.status,
                status_reason = excluded.status_reason,
                secret_rules = excluded.secret_rules,
                tags = excluded.tags,
                summary = excluded.summary,
                last_seen_utc = excluded.last_seen_utc,
                present_local = 1
            """,
            rec,
        )

    def touch_unchanged_file(
        self,
        file_id: int,
        now_utc: str,
        source_priority: int,
        pillar: str,
        inode: int = 0,
        nlink: int = 1,
    ) -> None:
        self.conn.execute(
            """
            UPDATE files
            SET last_seen_utc = ?, present_local = 1, source_priority = ?,
                pillar = ?, inode = ?, nlink = ?
            WHERE id = ?
            """,
            (now_utc, source_priority, pillar, inode, nlink, file_id),
        )

    def update_file_hashes(
        self,
        file_id: int,
        md5_hex: str,
        sha256_hex: str,
        status: str | None = None,
    ) -> None:
        if status is not None:
            self.conn.execute(
                "UPDATE files SET local_md5 = ?, local_sha256 = ?, status = ? WHERE id = ?",
                (md5_hex, sha256_hex, status, file_id),
            )
        else:
            self.conn.execute(
                "UPDATE files SET local_md5 = ?, local_sha256 = ? WHERE id = ?",
                (md5_hex, sha256_hex, file_id),
            )

    def mark_missing_for_source(self, source_name: str, seen_paths: set[str]) -> int:
        cur = self.conn.execute(
            "SELECT id, local_path FROM files WHERE source_name = ? AND present_local = 1",
            (source_name,),
        )
        missing_ids = [row["id"] for row in cur.fetchall() if row["local_path"] not in seen_paths]
        if not missing_ids:
            return 0
        for chunk_start in range(0, len(missing_ids), 500):
            chunk = missing_ids[chunk_start : chunk_start + 500]
            placeholders = ",".join("?" for _ in chunk)
            self.conn.execute(
                f"UPDATE files SET present_local = 0 WHERE id IN ({placeholders})",
                chunk,
            )
        return len(missing_ids)

    def replace_remote_archive_root(self, drive_root: str, items: list[dict[str, Any]]) -> int:
        """Replace cached Drive entries for one remote_dedup_root."""
        now_utc = utc_now_iso()
        self.conn.execute("DELETE FROM remote_archive_index WHERE drive_root = ?", (drive_root,))
        rows = [
            (
                drive_root,
                it["remote_rel_path"],
                it["full_drive_path"],
                int(it["size_bytes"]),
                it["md5"].lower(),
                it.get("sha256", "").lower(),
                it["drive_file_id"],
                it.get("mod_time", ""),
                now_utc,
            )
            for it in items
            if it.get("md5") and it.get("drive_file_id")
        ]
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO remote_archive_index (
                drive_root, remote_rel_path, full_drive_path, size_bytes,
                md5, sha256, drive_file_id, mod_time, indexed_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()
        return len(rows)

    def apply_cross_drive_dedup(self, min_size_bytes: int = 1024) -> dict[str, int]:
        """Match pending local files against cached remote_archive_index by exact (MD5, size).

        Promotes exact matches to `verified_existing_drive`, skipping redundant uploads!
        """
        now_utc = utc_now_iso()
        cur = self.conn.execute(
            """
            SELECT f.id, f.size_bytes, f.inode, f.local_md5,
                   r.full_drive_path, r.drive_file_id, r.md5 AS r_md5, r.sha256 AS r_sha256
            FROM (
                SELECT md5, size_bytes,
                       MIN(full_drive_path) AS full_drive_path,
                       MIN(drive_file_id) AS drive_file_id,
                       MAX(sha256) AS sha256
                FROM remote_archive_index
                WHERE size_bytes >= ?
                GROUP BY md5, size_bytes
            ) r
            CROSS JOIN files f
               ON f.local_md5 = r.md5 AND f.size_bytes = r.size_bytes
            WHERE f.present_local = 1
              AND f.status IN ('pending', 'pending_update', 'error')
            """,
            (min_size_bytes,),
        )
        matches = cur.fetchall()
        matched_files = 0
        matched_logical_bytes = 0
        seen_inodes: set[int] = set()
        matched_unique_bytes = 0

        for m in matches:
            self.conn.execute(
                """
                UPDATE files
                SET status = 'verified_existing_drive',
                    status_reason = 'matched_existing_drive_archive',
                    remote_md5 = ?,
                    remote_sha256 = ?,
                    remote_size = ?,
                    drive_file_id = ?,
                    existing_drive_path = ?,
                    last_verified_utc = ?,
                    last_error = ''
                WHERE id = ?
                """,
                (
                    m["r_md5"],
                    m["r_sha256"] or "",
                    int(m["size_bytes"]),
                    m["drive_file_id"],
                    m["full_drive_path"],
                    now_utc,
                    int(m["id"]),
                ),
            )
            matched_files += 1
            sz = int(m["size_bytes"])
            matched_logical_bytes += sz
            ino = int(m["inode"] or 0)
            if ino == 0 or ino not in seen_inodes:
                if ino != 0:
                    seen_inodes.add(ino)
                matched_unique_bytes += sz
        self.conn.commit()
        return {
            "matched_files": matched_files,
            "matched_logical_bytes": matched_logical_bytes,
            "matched_unique_ssd_bytes": matched_unique_bytes,
        }

    def get_remote_archive_stats(self) -> dict[str, Any]:
        rows = self.conn.execute(
            """
            SELECT drive_root, COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes
            FROM remote_archive_index
            GROUP BY drive_root
            ORDER BY bytes DESC
            """
        ).fetchall()
        return {
            "roots_indexed": len(rows),
            "total_files": sum(int(r["files"]) for r in rows),
            "total_bytes": sum(int(r["bytes"]) for r in rows),
            "by_root": [dict(r) for r in rows],
        }

    def mark_verified(
        self,
        file_id: int,
        remote_md5: str,
        remote_sha256: str,
        remote_size: int,
        drive_file_id: str,
        now_utc: str,
        increment_version: bool = True,
    ) -> None:
        inc = 1 if increment_version else 0
        self.conn.execute(
            """
            UPDATE files
            SET remote_md5 = ?,
                remote_sha256 = ?,
                remote_size = ?,
                drive_file_id = ?,
                status = 'verified',
                status_reason = 'checksum_verified',
                last_uploaded_utc = COALESCE(last_uploaded_utc, ?),
                last_verified_utc = ?,
                last_error = '',
                version_count = version_count + ?
            WHERE id = ?
            """,
            (
                remote_md5,
                remote_sha256,
                remote_size,
                drive_file_id,
                now_utc,
                now_utc,
                inc,
                file_id,
            ),
        )

    def mark_uploaded_unverified(self, file_id: int, now_utc: str, reason: str) -> None:
        self.conn.execute(
            """
            UPDATE files
            SET status = 'uploaded_unverified',
                status_reason = ?,
                last_uploaded_utc = ?,
                last_error = ?
            WHERE id = ?
            """,
            (reason, now_utc, reason, file_id),
        )

    def mark_error(self, file_id: int, error_msg: str) -> None:
        self.conn.execute(
            """
            UPDATE files
            SET status = 'error',
                status_reason = 'transfer_error',
                last_error = ?
            WHERE id = ?
            """,
            (error_msg[:1000], file_id),
        )

    def mark_trashed_local(self, file_id: int, trash_path: str) -> None:
        self.conn.execute(
            "UPDATE files SET present_local = 0, status_reason = ? WHERE id = ?",
            (f"moved_to_trash:{trash_path}", file_id),
        )

    def select_transfer_candidates(
        self,
        small_threshold_bytes: int,
        max_files: int,
        max_bytes: int,
        source_filter: set[str] | None = None,
    ) -> list[sqlite3.Row]:
        status_tuple = ("pending_update", "pending", "uploaded_unverified", "error")
        base_where = "WHERE present_local = 1 AND status IN ('pending', 'pending_update', 'uploaded_unverified', 'error')"
        filter_params: list[Any] = []
        if source_filter:
            placeholders = ",".join("?" for _ in source_filter)
            base_where += f" AND source_name IN ({placeholders})"
            filter_params.extend(sorted(source_filter))

        # Fetch distinct priority tiers first (fast index scan over at most ~25 buckets)
        # so we never sort 300K+ low-priority rows when high-priority buckets fill the batch.
        priorities = [
            int(r[0])
            for r in self.conn.execute(
                f"SELECT DISTINCT source_priority FROM files {base_where} ORDER BY source_priority ASC",
                filter_params,
            ).fetchall()
        ]
        if not priorities:
            return []

        pool_target = max_files * 5
        rows: list[sqlite3.Row] = []
        for prio in priorities:
            remaining = pool_target - len(rows)
            if remaining <= 0:
                break
            tier_rows: list[sqlite3.Row] = []
            # Query small files first then large files within each status tier using idx_files_transfer_queue
            for st in status_tuple:
                if len(tier_rows) >= remaining:
                    break
                st_rem = remaining - len(tier_rows)
                st_where = "WHERE present_local = 1 AND source_priority = ? AND status = ?"
                st_params: list[Any] = [prio, st]
                if source_filter:
                    placeholders = ",".join("?" for _ in source_filter)
                    st_where += f" AND source_name IN ({placeholders})"
                    st_params.extend(sorted(source_filter))
                small_rows = self.conn.execute(
                    f"""
                    SELECT *
                    FROM files
                    {st_where} AND size_bytes <= ?
                    ORDER BY size_bytes ASC, rel_path ASC
                    LIMIT ?
                    """,
                    [*st_params, small_threshold_bytes, st_rem],
                ).fetchall()
                tier_rows.extend(small_rows)
                if len(tier_rows) < remaining:
                    large_rows = self.conn.execute(
                        f"""
                        SELECT *
                        FROM files
                        {st_where} AND size_bytes > ?
                        ORDER BY size_bytes ASC, rel_path ASC
                        LIMIT ?
                        """,
                        [*st_params, small_threshold_bytes, remaining - len(tier_rows)],
                    ).fetchall()
                    tier_rows.extend(large_rows)
            rows.extend(tier_rows)

        if not rows:
            return []

        # Only probe verified MD5s for the small candidate pool instead of scanning the whole DB
        cand_md5s = sorted({str(r["local_md5"]) for r in rows if r["local_md5"]})
        verified_md5s: set[str] = set()
        for i in range(0, len(cand_md5s), 400):
            chunk = cand_md5s[i : i + 400]
            placeholders = ",".join("?" for _ in chunk)
            for r in self.conn.execute(
                f"SELECT DISTINCT local_md5 FROM files WHERE local_md5 IN ({placeholders}) AND status IN ('verified', 'verified_existing_drive')",
                chunk,
            ).fetchall():
                verified_md5s.add(str(r[0]))

        unique_rows = [r for r in rows if not r["local_md5"] or r["local_md5"] not in verified_md5s]
        dup_rows = [r for r in rows if r["local_md5"] and r["local_md5"] in verified_md5s]
        ordered = unique_rows + dup_rows

        selected: list[sqlite3.Row] = []
        total_bytes = 0
        for row in ordered:
            if len(selected) >= max_files:
                break
            fsize = int(row["size_bytes"])
            if selected and total_bytes + fsize > max_bytes:
                continue
            selected.append(row)
            total_bytes += fsize
            if total_bytes >= max_bytes:
                break
        return selected

    # ---- Bulk tar.gz bundle support (see bundler.py) ----

    def get_bundle_candidates(self, source_name: str) -> list[sqlite3.Row]:
        """Rows eligible for bundling: present locally and still pending / pending_update / error.

        quarantined_secret, verified*, and uploaded_unverified rows are never returned.
        """
        return self.conn.execute(
            """
            SELECT id, rel_path, local_path, size_bytes, mtime_ns, local_md5, local_sha256, extension
            FROM files
            WHERE source_name = ?
              AND present_local = 1
              AND status IN ('pending', 'pending_update', 'error')
            ORDER BY rel_path ASC
            """,
            (source_name,),
        ).fetchall()

    def get_non_bundle_rows(self, source_name: str) -> list[sqlite3.Row]:
        """Present rows NOT eligible for bundling (for per-bundle 'not included' counts)."""
        return self.conn.execute(
            """
            SELECT rel_path, status
            FROM files
            WHERE source_name = ?
              AND present_local = 1
              AND status NOT IN ('pending', 'pending_update', 'error')
            """,
            (source_name,),
        ).fetchall()

    def mark_verified_bundle(
        self,
        members: list[tuple[int, int, int]],
        bundle_name: str,
        drive_file_id: str,
        drive_path: str,
        now_utc: str,
    ) -> int:
        """Mark bundle members (id, size_bytes, mtime_ns) as 'verified_bundle'.

        Only rows still pending with unchanged size/mtime are updated. remote_md5 is
        deliberately left untouched and status is NOT 'verified', so reclaim/trash logic
        never treats bundle members as deletable.
        """
        params = [
            (f"bundle:{bundle_name}", drive_file_id, drive_path, now_utc, now_utc, int(i), int(sz), int(mt))
            for i, sz, mt in members
        ]
        marked = 0
        for start in range(0, len(params), 1000):
            cur = self.conn.executemany(
                """
                UPDATE files
                SET status = 'verified_bundle',
                    status_reason = ?,
                    drive_file_id = ?,
                    existing_drive_path = ?,
                    last_uploaded_utc = ?,
                    last_verified_utc = ?,
                    last_error = ''
                WHERE id = ?
                  AND size_bytes = ?
                  AND mtime_ns = ?
                  AND present_local = 1
                  AND status IN ('pending', 'pending_update', 'error')
                """,
                params[start : start + 1000],
            )
            marked += int(cur.rowcount or 0)
        self.conn.commit()
        return marked

    def get_summary_stats(self) -> dict[str, Any]:
        by_status: dict[str, dict[str, int]] = {}
        for row in self.conn.execute(
            """
            SELECT status, COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total_bytes
            FROM files
            WHERE present_local = 1
            GROUP BY status
            """
        ):
            by_status[row["status"]] = {
                "files": int(row["cnt"]),
                "bytes": int(row["total_bytes"]),
            }

        by_source: list[dict[str, Any]] = []
        for row in self.conn.execute(
            """
            SELECT
                source_name,
                MIN(source_priority) AS priority,
                category,
                pillar,
                COUNT(*) AS total_files,
                COALESCE(SUM(size_bytes), 0) AS total_bytes,
                SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN 1 ELSE 0 END) AS verified_files,
                COALESCE(SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN size_bytes ELSE 0 END), 0) AS verified_bytes,
                SUM(CASE WHEN status = 'verified_existing_drive' THEN 1 ELSE 0 END) AS dedup_existing_files,
                COALESCE(SUM(CASE WHEN status = 'verified_existing_drive' THEN size_bytes ELSE 0 END), 0) AS dedup_existing_bytes,
                SUM(CASE WHEN status IN ('pending', 'pending_update', 'uploaded_unverified') THEN 1 ELSE 0 END) AS pending_files,
                COALESCE(SUM(CASE WHEN status IN ('pending', 'pending_update', 'uploaded_unverified') THEN size_bytes ELSE 0 END), 0) AS pending_bytes,
                SUM(CASE WHEN status = 'quarantined_secret' THEN 1 ELSE 0 END) AS quarantined_files,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_files,
                SUM(CASE WHEN status = 'verified_bundle' THEN 1 ELSE 0 END) AS bundled_files,
                COALESCE(SUM(CASE WHEN status = 'verified_bundle' THEN size_bytes ELSE 0 END), 0) AS bundled_bytes
            FROM files
            WHERE present_local = 1
            GROUP BY source_name, category, pillar
            ORDER BY priority ASC, source_name ASC
            """
        ):
            by_source.append(dict(row))

        totals = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_files,
                COALESCE(SUM(size_bytes), 0) AS total_bytes,
                SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN 1 ELSE 0 END) AS verified_files,
                COALESCE(SUM(CASE WHEN status IN ('verified', 'verified_existing_drive') THEN size_bytes ELSE 0 END), 0) AS verified_bytes,
                SUM(CASE WHEN status = 'verified_existing_drive' THEN 1 ELSE 0 END) AS dedup_existing_files,
                COALESCE(SUM(CASE WHEN status = 'verified_existing_drive' THEN size_bytes ELSE 0 END), 0) AS dedup_existing_bytes,
                SUM(CASE WHEN status = 'verified_bundle' THEN 1 ELSE 0 END) AS bundled_files,
                COALESCE(SUM(CASE WHEN status = 'verified_bundle' THEN size_bytes ELSE 0 END), 0) AS bundled_bytes,
                SUM(CASE WHEN local_md5 IS NOT NULL THEN 1 ELSE 0 END) AS hashed_files
            FROM files
            WHERE present_local = 1
            """
        ).fetchone()

        return {
            "totals": dict(totals) if totals else {},
            "by_status": by_status,
            "by_source": by_source,
        }

    def get_duplicate_clusters(
        self, min_size_bytes: int = 1024, limit_clusters: int = 500
    ) -> list[dict[str, Any]]:
        """Return top exact MD5 duplicate groups with inode-aware real SSD vs hardlink split.

        Uses bounded top-N aggregation + single batched member fetch (O(1) queries
        instead of N+1 scans across 300K+ rows).
        """
        cur = self.conn.execute(
            """
            SELECT local_md5, COUNT(*) AS cnt, MAX(size_bytes) AS size_bytes
            FROM files
            WHERE present_local = 1
              AND local_md5 IS NOT NULL
              AND size_bytes >= ?
              AND status != 'quarantined_secret'
            GROUP BY local_md5
            HAVING COUNT(*) > 1
            ORDER BY (COUNT(*) - 1) * MAX(size_bytes) DESC
            LIMIT ?
            """,
            (min_size_bytes, limit_clusters),
        )
        groups = cur.fetchall()
        if not groups:
            return []

        md5s = [g["local_md5"] for g in groups]
        members_by_md5: dict[str, list[dict[str, Any]]] = {m: [] for m in md5s}
        for i in range(0, len(md5s), 400):
            chunk = md5s[i : i + 400]
            placeholders = ",".join("?" for _ in chunk)
            mcur = self.conn.execute(
                f"""
                SELECT id, source_name, source_priority, local_path, rel_path,
                       drive_rel_path, existing_drive_path, size_bytes, mtime_ns,
                       inode, nlink, local_md5, local_sha256, remote_md5,
                       drive_file_id, status, last_verified_utc
                FROM files
                WHERE present_local = 1 AND local_md5 IN ({placeholders})
                ORDER BY
                    CASE WHEN status IN ('verified', 'verified_existing_drive') THEN 0 ELSE 1 END ASC,
                    source_priority ASC,
                    LENGTH(local_path) ASC,
                    local_path ASC
                """,
                chunk,
            )
            for row in mcur.fetchall():
                members_by_md5[row["local_md5"]].append(dict(row))

        clusters: list[dict[str, Any]] = []
        for grp in groups:
            members = members_by_md5.get(grp["local_md5"], [])
            if len(members) > 1:
                unit_size = int(grp["size_bytes"])
                inodes = {int(m["inode"]) for m in members if int(m["inode"] or 0) != 0}
                distinct_inodes = len(inodes) if inodes else len(members)
                real_ssd_waste = unit_size * max(distinct_inodes - 1, 0)
                logical_waste = unit_size * (len(members) - 1)
                hardlink_overhead = max(logical_waste - real_ssd_waste, 0)
                clusters.append(
                    {
                        "md5": grp["local_md5"],
                        "size_bytes": unit_size,
                        "count": len(members),
                        "distinct_inodes": distinct_inodes,
                        "reclaimable_bytes": real_ssd_waste,
                        "logical_waste_bytes": logical_waste,
                        "hardlink_overhead_bytes": hardlink_overhead,
                        "is_hardlink_only": distinct_inodes == 1,
                        "canonical": members[0],
                        "duplicates": members[1:],
                    }
                )
        clusters.sort(key=lambda c: (c["reclaimable_bytes"], c["logical_waste_bytes"]), reverse=True)
        return clusters

    def get_verified_reclaim_candidates(
        self,
        cold_min_bytes: int,
        cold_min_age_days: int,
        clusters: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Strictly return ONLY locally present files with verified Drive checksum + File ID.

        Includes both newly uploaded (`verified`) and cross-Drive matched (`verified_existing_drive`).
        Tier 1: Exact distinct-inode local duplicates where a copy is strictly Drive-verified.
        Tier 2: Verified large cold files (>= cold_min_bytes & older than age cutoff, OR already
                verified in an existing canonical Drive archive >= cold_min_bytes).
        """
        now_ns = int(datetime.now(timezone.utc).timestamp() * 1e9)
        age_cutoff_ns = now_ns - int(cold_min_age_days * 86400 * 1e9)

        clusters = clusters if clusters is not None else self.get_duplicate_clusters(min_size_bytes=4096)
        tier1: list[dict[str, Any]] = []
        tier1_paths: set[str] = set()
        for cl in clusters:
            if cl["is_hardlink_only"]:
                # Removing one hardlink frees 0 bytes; handle hardlinked groups in Tier 2
                continue
            verified_members = [
                m
                for m in [cl["canonical"], *cl["duplicates"]]
                if m["status"] in ("verified", "verified_existing_drive")
                and m["drive_file_id"]
                and m["remote_md5"]
                and m["remote_md5"] == m["local_md5"]
            ]
            if not verified_members:
                continue
            anchor = verified_members[0]
            keep_path = cl["canonical"]["local_path"]
            keep_inode = int(cl["canonical"]["inode"] or 0)
            for m in [cl["canonical"], *cl["duplicates"]]:
                if m["local_path"] == keep_path:
                    continue
                if keep_inode != 0 and int(m["inode"] or 0) == keep_inode:
                    continue
                tier1_paths.add(m["local_path"])
                vpath = (
                    (m["existing_drive_path"] or m["drive_rel_path"])
                    if m["status"] in ("verified", "verified_existing_drive") and m["drive_file_id"]
                    else (anchor["existing_drive_path"] or anchor["drive_rel_path"])
                )
                is_external_drive = bool(
                    m["existing_drive_path"]
                    if m["status"] in ("verified", "verified_existing_drive") and m["drive_file_id"]
                    else anchor["existing_drive_path"]
                )
                tier1.append(
                    {
                        "tier": "tier1_verified_duplicate",
                        "file_id": m["id"],
                        "local_path": m["local_path"],
                        "source_name": m["source_name"],
                        "size_bytes": int(m["size_bytes"]),
                        "inode": int(m["inode"] or 0),
                        "nlink": int(m["nlink"] or 1),
                        "local_md5": m["local_md5"],
                        "local_sha256": m["local_sha256"] or "",
                        "verified_drive_path": vpath,
                        "is_full_drive_path": is_external_drive,
                        "drive_file_id": m["drive_file_id"] or anchor["drive_file_id"],
                        "last_verified_utc": m["last_verified_utc"] or anchor["last_verified_utc"],
                        "canonical_local_copy": keep_path,
                    }
                )

        cur = self.conn.execute(
            """
            SELECT id, source_name, local_path, rel_path, drive_rel_path,
                   existing_drive_path, size_bytes, mtime_ns, inode, nlink,
                   local_md5, local_sha256, remote_md5, remote_size,
                   drive_file_id, status, last_verified_utc
            FROM files
            WHERE present_local = 1
              AND status IN ('verified', 'verified_existing_drive')
              AND drive_file_id IS NOT NULL
              AND drive_file_id != ''
              AND local_md5 IS NOT NULL
              AND remote_md5 = local_md5
              AND remote_size = size_bytes
              AND size_bytes >= ?
              AND (mtime_ns <= ? OR status = 'verified_existing_drive')
              AND source_name NOT IN ('mac_drive_sync_self', 'agent_knowledge_exports', 'git_rescue_bundles')
            ORDER BY size_bytes DESC
            """,
            (cold_min_bytes, age_cutoff_ns),
        )
        tier2: list[dict[str, Any]] = []
        seen_t2_inodes: set[int] = set()
        t2_unique_bytes = 0
        for r in cur.fetchall():
            if r["local_path"] in tier1_paths:
                continue
            ino = int(r["inode"] or 0)
            sz = int(r["size_bytes"])
            if ino == 0 or ino not in seen_t2_inodes:
                if ino != 0:
                    seen_t2_inodes.add(ino)
                t2_unique_bytes += sz
            use_existing = r["status"] == "verified_existing_drive" and bool(r["existing_drive_path"])
            tier2.append(
                {
                    "tier": "tier2_verified_cold_archive",
                    "file_id": r["id"],
                    "local_path": r["local_path"],
                    "source_name": r["source_name"],
                    "size_bytes": sz,
                    "inode": ino,
                    "nlink": int(r["nlink"] or 1),
                    "local_md5": r["local_md5"],
                    "local_sha256": r["local_sha256"] or "",
                    "verified_drive_path": r["existing_drive_path"] if use_existing else r["drive_rel_path"],
                    "is_full_drive_path": use_existing,
                    "drive_file_id": r["drive_file_id"],
                    "last_verified_utc": r["last_verified_utc"],
                    "canonical_local_copy": "",
                }
            )

        t1_bytes = sum(x["size_bytes"] for x in tier1)
        return {
            "tier1_duplicates": tier1,
            "tier1_bytes": t1_bytes,
            "tier2_cold": tier2,
            "tier2_bytes": t2_unique_bytes,
            "tier2_logical_bytes": sum(x["size_bytes"] for x in tier2),
            "total_reclaimable_bytes": t1_bytes + t2_unique_bytes,
        }

    def search_fts(self, query: str, limit: int = 30, scope: str = "all") -> list[dict[str, Any]]:
        safe_q = query.strip()
        if not safe_q:
            return []
        results: list[dict[str, Any]] = []

        if scope in ("local", "all"):
            try:
                cur = self.conn.execute(
                    """
                    SELECT 'local' AS scope, f.source_name, f.rel_path,
                           COALESCE(NULLIF(f.existing_drive_path, ''), f.drive_rel_path) AS drive_rel_path,
                           f.size_bytes, f.status, f.drive_file_id, f.tags, f.summary, f.local_path
                    FROM files_fts
                    JOIN files f ON f.id = files_fts.rowid
                    WHERE files_fts MATCH ? AND f.present_local = 1 AND f.status != 'quarantined_secret'
                    ORDER BY bm25(files_fts), f.source_priority ASC
                    LIMIT ?
                    """,
                    (safe_q, limit),
                )
                results.extend(dict(r) for r in cur.fetchall())
            except sqlite3.OperationalError:
                like_q = f"%{safe_q}%"
                cur = self.conn.execute(
                    """
                    SELECT 'local' AS scope, source_name, rel_path,
                           COALESCE(NULLIF(existing_drive_path, ''), drive_rel_path) AS drive_rel_path,
                           size_bytes, status, drive_file_id, tags, summary, local_path
                    FROM files
                    WHERE present_local = 1 AND status != 'quarantined_secret'
                      AND (rel_path LIKE ? OR tags LIKE ? OR summary LIKE ? OR source_name LIKE ?)
                    ORDER BY source_priority ASC, size_bytes DESC
                    LIMIT ?
                    """,
                    (like_q, like_q, like_q, like_q, limit),
                )
                results.extend(dict(r) for r in cur.fetchall())

        if scope in ("drive", "all") and len(results) < limit:
            rem = limit - len(results)
            try:
                cur = self.conn.execute(
                    """
                    SELECT 'drive_archive' AS scope, r.drive_root AS source_name,
                           r.remote_rel_path AS rel_path, r.full_drive_path AS drive_rel_path,
                           r.size_bytes, 'remote_archive' AS status, r.drive_file_id,
                           'google_drive' AS tags, r.drive_root AS summary, '' AS local_path
                    FROM remote_archive_fts
                    JOIN remote_archive_index r ON r.id = remote_archive_fts.rowid
                    WHERE remote_archive_fts MATCH ?
                    ORDER BY bm25(remote_archive_fts), r.size_bytes DESC
                    LIMIT ?
                    """,
                    (safe_q, rem),
                )
                results.extend(dict(r) for r in cur.fetchall())
            except sqlite3.OperationalError:
                like_q = f"%{safe_q}%"
                cur = self.conn.execute(
                    """
                    SELECT 'drive_archive' AS scope, drive_root AS source_name,
                           remote_rel_path AS rel_path, full_drive_path AS drive_rel_path,
                           size_bytes, 'remote_archive' AS status, drive_file_id,
                           'google_drive' AS tags, drive_root AS summary, '' AS local_path
                    FROM remote_archive_index
                    WHERE full_drive_path LIKE ?
                    ORDER BY size_bytes DESC
                    LIMIT ?
                    """,
                    (like_q, rem),
                )
                results.extend(dict(r) for r in cur.fetchall())

        return results

    def get_recent_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        cur = self.conn.execute("SELECT * FROM runs ORDER BY started_utc DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]

    def get_recent_improvements(self, limit: int = 40) -> list[dict[str, Any]]:
        cur = self.conn.execute("SELECT * FROM improvements ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]
