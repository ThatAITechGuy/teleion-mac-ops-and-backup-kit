"""Incremental filesystem scanner with change detection, hashing, and secret gating."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from .config import AppConfig, SourceConfig
from .db import CatalogDB, utc_now_iso
from .security import classify_relative_path, is_text_scannable, scan_file_for_secrets

MEDIA_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi", ".mp3", ".wav", ".m4a", ".flac"})
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".svg", ".exr", ".tiff"})
DOC_EXTENSIONS = frozenset({".md", ".txt", ".pdf", ".docx", ".doc", ".rtf", ".csv", ".tsv", ".xlsx", ".html"})
CODE_EXTENSIONS = frozenset({".py", ".js", ".ts", ".jsx", ".tsx", ".sh", ".zsh", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".sql"})
ARCHIVE_EXTENSIONS = frozenset({".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".dmg"})

WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class ScanSummary:
    scanned_files: int = 0
    unchanged_files: int = 0
    new_files: int = 0
    updated_files: int = 0
    hashed_files: int = 0
    hashed_bytes: int = 0
    deferred_hash_files: int = 0
    excluded_files: int = 0
    sensitive_skipped_files: int = 0
    quarantined_secret_files: int = 0
    missing_local_files: int = 0
    permission_denied_sources: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def compute_hashes(path: Path, chunk_size: int = 262144) -> tuple[str, str]:
    """Compute (md5_hex, sha256_hex) in a single streaming pass."""
    h_md5 = hashlib.md5()
    h_sha256 = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h_md5.update(buf)
            h_sha256.update(buf)
    return h_md5.hexdigest(), h_sha256.hexdigest()


def infer_tags(rel_path: str, ext: str, category: str) -> str:
    tags: list[str] = [category]
    low_rel = rel_path.lower()
    if ext in MEDIA_EXTENSIONS:
        tags.append("media")
    elif ext in IMAGE_EXTENSIONS:
        tags.append("image")
    elif ext in DOC_EXTENSIONS:
        tags.append("document")
    elif ext in CODE_EXTENSIONS:
        tags.append("code")
    elif ext in ARCHIVE_EXTENSIONS:
        tags.append("archive")

    if "screenshot" in low_rel:
        tags.append("screenshot")
    if "screen recording" in low_rel:
        tags.append("screen_recording")
    if "readme" in low_rel or "guide" in low_rel:
        tags.append("guide")
    if "skill" in low_rel:
        tags.append("skill")
    if "prompt" in low_rel:
        tags.append("prompt")
    if "knowledge intake" in low_rel or "knowledge" in low_rel:
        tags.append("knowledge")
    if "drive_move" in low_rel:
        tags.append("staging_copy")
    return ",".join(dict.fromkeys(tags))


def extract_safe_summary(path: Path, size: int, ext: str, max_bytes: int) -> str:
    """Extract a short, sanitized preview for non-secret text/markdown/code files."""
    if not is_text_scannable(path, size, max(max_bytes, 65536)):
        return f"{ext.lstrip('.').upper() or 'FILE'} ({size} bytes)"
    try:
        with path.open("rb") as fh:
            raw = fh.read(max_bytes)
    except OSError:
        return ""
    if b"\x00" in raw[:1024]:
        return f"Binary {ext}"
    text = raw.decode("utf-8", errors="replace")
    # Strip RTF control noise roughly if .rtf
    if ext == ".rtf":
        text = re.sub(r"\\[a-zA-Z]+\d* ?", " ", text)
        text = text.replace("{", " ").replace("}", " ")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#!")]
    joined = WHITESPACE_RE.sub(" ", " | ".join(lines[:3])).strip()
    return joined[:220]


def _walk_source_files(
    source: SourceConfig,
    config: AppConfig,
    summary: ScanSummary,
) -> tuple[list[tuple[Path, str, os.stat_result]], bool]:
    """Safely enumerate regular non-symlink files under a SourceConfig.

    Returns (files, had_permission_error). If macOS TCC or OS raises PermissionError
    on the root directory, callers MUST NOT mark previously cataloged files missing.
    """
    root = source.local_path
    results: list[tuple[Path, str, os.stat_result]] = []
    had_perm_err = False
    if not root.exists():
        return results, False

    # Probe root readability explicitly so macOS TCC denials never look like empty dirs
    try:
        os.listdir(root)
    except PermissionError as exc:
        summary.permission_denied_sources.append(f"{source.name}:{root}")
        summary.errors.append(f"TCC/permission denied on {root}: {exc}")
        return results, True
    except OSError as exc:
        summary.errors.append(f"listdir failed on {root}: {exc}")
        return results, True

    if not source.recursive:
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name)
        except PermissionError as exc:
            summary.permission_denied_sources.append(f"{source.name}:{root}")
            summary.errors.append(f"TCC/permission denied on {root}: {exc}")
            return results, True
        except OSError as exc:
            summary.errors.append(f"scandir failed on {root}: {exc}")
            return results, True
        for entry in entries:
            if entry.is_symlink():
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            rel = entry.name
            decision = classify_relative_path(
                rel, config, source.exclude_rel_prefixes, is_dir=False
            )
            if not decision.allowed:
                if decision.classification == "sensitive":
                    summary.sensitive_skipped_files += 1
                else:
                    summary.excluded_files += 1
                continue
            results.append((Path(entry.path), rel, st))
        return results, had_perm_err

    def _on_walk_err(exc: OSError) -> None:
        nonlocal had_perm_err
        if isinstance(exc, PermissionError):
            had_perm_err = True
            summary.permission_denied_sources.append(f"{source.name}:{getattr(exc, 'filename', root)}")
        summary.errors.append(f"walk error under {root}: {exc}")

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_on_walk_err):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir_norm = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")

        # Prune excluded/sensitive/symlinked directories in-place
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            full_d = os.path.join(dirpath, d)
            if os.path.islink(full_d):
                continue
            d_rel = f"{rel_dir_norm}/{d}" if rel_dir_norm else d
            decision = classify_relative_path(
                d_rel, config, source.exclude_rel_prefixes, is_dir=True
            )
            if not decision.allowed:
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            full_f = os.path.join(dirpath, fname)
            if os.path.islink(full_f):
                continue
            f_rel = f"{rel_dir_norm}/{fname}" if rel_dir_norm else fname
            decision = classify_relative_path(
                f_rel, config, source.exclude_rel_prefixes, is_dir=False
            )
            if not decision.allowed:
                if decision.classification == "sensitive":
                    summary.sensitive_skipped_files += 1
                else:
                    summary.excluded_files += 1
                continue
            try:
                st = os.lstat(full_f)
            except OSError as exc:
                summary.errors.append(f"stat failed on {full_f}: {exc}")
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            results.append((Path(full_f), f_rel, st))

    return results, had_perm_err


def scan_sources(
    db: CatalogDB,
    config: AppConfig,
    source_filter: set[str] | None = None,
    hash_budget_bytes: int | None = 4 * 1024 * 1024 * 1024,
    eager_hash_max_file_bytes: int = 50 * 1024 * 1024,
) -> ScanSummary:
    """Incrementally scan configured sources and update catalog.sqlite."""
    summary = ScanSummary()
    now_utc = utc_now_iso()

    for source in config.sources:
        if source_filter and source.name not in source_filter:
            continue
        if not source.local_path.exists():
            continue

        existing = db.get_scan_index_by_source(source.name)
        seen_paths: set[str] = set()
        enumerated, had_perm_err = _walk_source_files(source, config, summary)
        if had_perm_err and not enumerated:
            # TCC denied access to source root (e.g. Desktop/Downloads from LaunchAgent);
            # preserve existing catalog rows instead of marking them missing!
            continue
        dirty_since_commit = 0

        for full_path, rel_path, st in enumerated:
            local_str = str(full_path)
            seen_paths.add(local_str)
            summary.scanned_files += 1

            size_bytes = int(st.st_size)
            mtime_ns = int(st.st_mtime_ns)
            inode = int(st.st_ino)
            nlink = int(st.st_nlink)
            ext = full_path.suffix.lower()
            drive_rel = f"{source.drive_subdir}/{rel_path}".strip("/")

            prev = existing.get(local_str)
            if (
                prev is not None
                and int(prev["size_bytes"]) == size_bytes
                and int(prev["mtime_ns"]) == mtime_ns
            ):
                # Unchanged file: check if it still needs deferred hashing
                if (
                    prev["local_md5"] is None
                    and prev["status"] != "quarantined_secret"
                    and (
                        hash_budget_bytes is None
                        or size_bytes <= eager_hash_max_file_bytes
                        or summary.hashed_bytes + size_bytes <= hash_budget_bytes
                    )
                ):
                    try:
                        md5_hex, sha256_hex = compute_hashes(full_path)
                        db.update_file_hashes(int(prev["id"]), md5_hex, sha256_hex)
                        summary.hashed_files += 1
                        summary.hashed_bytes += size_bytes
                        dirty_since_commit += 1
                    except OSError as exc:
                        summary.errors.append(f"hash failed on {local_str}: {exc}")
                # Avoid rewriting 300K+ unchanged rows on every 30-min cycle unless metadata actually drifted
                if (
                    int(prev["present_local"]) != 1
                    or int(prev["source_priority"]) != source.priority
                    or str(prev["pillar"]) != source.pillar
                    or int(prev["inode"] or 0) != inode
                    or int(prev["nlink"] or 1) != nlink
                ):
                    db.touch_unchanged_file(
                        int(prev["id"]), now_utc, source.priority, source.pillar, inode, nlink
                    )
                    dirty_since_commit += 1
                if dirty_since_commit >= 2000:
                    db.conn.commit()
                    dirty_since_commit = 0
                summary.unchanged_files += 1
                continue

            dirty_since_commit += 1
            if dirty_since_commit >= 2000:
                db.conn.commit()
                dirty_since_commit = 0

            # New or modified file -> secret scan first!
            secret_hits = scan_file_for_secrets(
                full_path, size_bytes, config.limits.secret_scan_max_bytes
            )
            if secret_hits:
                summary.quarantined_secret_files += 1
                db.upsert_file(
                    {
                        "source_name": source.name,
                        "source_priority": source.priority,
                        "category": source.category,
                        "pillar": source.pillar,
                        "local_path": local_str,
                        "rel_path": rel_path,
                        "drive_subdir": source.drive_subdir,
                        "drive_rel_path": drive_rel,
                        "extension": ext,
                        "size_bytes": size_bytes,
                        "mtime_ns": mtime_ns,
                        "inode": inode,
                        "nlink": nlink,
                        "local_md5": None,
                        "local_sha256": None,
                        "status": "quarantined_secret",
                        "status_reason": "secret_pattern_detected",
                        "secret_rules": ",".join(secret_hits),
                        "tags": "quarantined,secret_flagged",
                        "summary": "Quarantined locally: matched secret rules (excluded from upload/index)",
                        "now_utc": now_utc,
                    }
                )
                continue

            # Compute hashes if within eager threshold or remaining hash budget
            md5_hex: str | None = None
            sha256_hex: str | None = None
            should_hash = (
                hash_budget_bytes is None
                or size_bytes <= eager_hash_max_file_bytes
                or summary.hashed_bytes + size_bytes <= hash_budget_bytes
            )
            if should_hash:
                try:
                    md5_hex, sha256_hex = compute_hashes(full_path)
                    summary.hashed_files += 1
                    summary.hashed_bytes += size_bytes
                except OSError as exc:
                    summary.errors.append(f"hash failed on {local_str}: {exc}")
                    continue
            else:
                summary.deferred_hash_files += 1

            # Determine if content actually changed vs only mtime touched
            if prev is None:
                status = "pending"
                reason = "new_file"
                summary.new_files += 1
            elif (
                prev["status"] in ("verified", "verified_existing_drive")
                and md5_hex is not None
                and prev["remote_md5"] == md5_hex
                and int(prev["remote_size"] or -1) == size_bytes
            ):
                # Same content (only mtime changed); retain verified state
                status = str(prev["status"])
                reason = "mtime_changed_same_md5"
                summary.unchanged_files += 1
            elif prev["status"] in ("verified", "verified_existing_drive"):
                status = "pending_update"
                reason = "content_modified"
                summary.updated_files += 1
            elif prev["status"] == "verified_bundle":
                # Older content lives inside a tar.gz bundle; the new content must be uploaded
                # again. Never keep bundle members in any verified state after a change.
                status = "pending"
                reason = "modified_after_bundle"
                summary.updated_files += 1
            else:
                status = "pending"
                reason = "modified_before_verify"
                summary.updated_files += 1

            tags = infer_tags(rel_path, ext, source.category)
            preview = extract_safe_summary(
                full_path, size_bytes, ext, config.limits.summary_excerpt_bytes
            )
            db.upsert_file(
                {
                    "source_name": source.name,
                    "source_priority": source.priority,
                    "category": source.category,
                    "pillar": source.pillar,
                    "local_path": local_str,
                    "rel_path": rel_path,
                    "drive_subdir": source.drive_subdir,
                    "drive_rel_path": drive_rel,
                    "extension": ext,
                    "size_bytes": size_bytes,
                    "mtime_ns": mtime_ns,
                    "inode": inode,
                    "nlink": nlink,
                    "local_md5": md5_hex,
                    "local_sha256": sha256_hex,
                    "status": status,
                    "status_reason": reason,
                    "secret_rules": "",
                    "tags": tags,
                    "summary": preview,
                    "now_utc": now_utc,
                }
            )
            if prev is not None and prev["status"] == "verified_bundle":
                # Drop the bundle pointer so the changed file is never confused with the
                # archived copy (the bundle ledger + index on Drive still record it).
                db.conn.execute(
                    "UPDATE files SET drive_file_id = NULL, existing_drive_path = '' WHERE local_path = ?",
                    (local_str,),
                )

        if not had_perm_err:
            missing = db.mark_missing_for_source(source.name, seen_paths)
            summary.missing_local_files += missing
        db.conn.commit()

    return summary
