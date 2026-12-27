"""Streamed, checksum-verified tar.gz bundle uploader for the pending backlog.

Why: the rclone remote uses a shared OAuth client that throttles per request, so
hundreds of thousands of tiny per-file uploads take weeks. Packing the backlog into
~2 GiB tar.gz bundles turns 300K+ requests into a few hundred.

Safety model:
  * Members come ONLY from catalog rows with present_local=1 and status IN
    ('pending', 'pending_update', 'error'), so every scanner filter (sensitive paths,
    exclusions, quarantined_secret) is respected automatically.
  * Members are re-stat'ed right before bundling; drifted / missing files stay pending.
  * Bundles are streamed (tar | gzip -1 in Python | rclone rcat); nothing is staged on disk.
  * A bundle is accepted only if Drive's MD5 + size match the streamed bytes and a Drive
    file ID exists, and its index sidecar verifies the same way.
  * Accepted members become status='verified_bundle' (never 'verified'), so reclaim /
    trash logic never treats bundle members as deletable.
  * Strictly additive on Drive: only writes under `_bundles/` in the archive root, never
    overwrites an existing .tar.gz, never deletes / moves anything locally or remotely.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .config import AppConfig, SourceConfig, format_bytes
from .db import CatalogDB, utc_now_iso
from .security import redact_secrets, scan_text_for_secrets

SCHEMA_ID = "teleion.macbook_air.bundle_metadata.v1"
RECEIPT_SCHEMA_ID = "teleion.macbook_air.bundle_receipt.v1"
MANIFEST_SCHEMA_ID = "teleion.macbook_air.bundles_manifest.v1"
BUNDLE_ROOT = "_bundles"
PENDING_STATUSES = ("pending", "pending_update", "error")
DEFAULT_MAX_BUNDLE_BYTES = 2 * 1024**3
DEFAULT_MIN_GROUP_BYTES = 64 * 1024**2
STREAM_CHUNK = 1024 * 1024
LOCAL_DOC_KEEP_MAX_BYTES = 2 * 1024 * 1024
EM_DASH = "\u2014"

SIDECAR_SUFFIXES = (
    ".index.jsonl.gz",
    ".FILELIST.txt",
    ".README.md",
    ".metadata.json",
    ".SHA256SUMS.txt",
    ".MD5SUMS.txt",
)

DOC_NAME_RANK = {
    "readme.md": 0,
    "readme.txt": 0,
    "readme": 0,
    "readme.rst": 0,
    "agents.md": 1,
    "overview.md": 1,
    "summary.md": 2,
    "notes.md": 2,
    "claude.md": 3,
    "index.md": 3,
}

log = logging.getLogger("mac_drive_sync.bundler")


class DocSecretError(RuntimeError):
    """Raised when a generated document still matches secret rules after redaction."""


# --------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------


@dataclass
class Member:
    id: int
    rel_path: str
    local_path: str
    size_bytes: int
    mtime_ns: int
    local_md5: str | None = None
    local_sha256: str | None = None
    extension: str = ""


@dataclass
class BundlePlan:
    source: str
    source_root: Path
    slug: str
    part: int
    date_str: str
    subtrees: list[str]
    members: list[Member]
    group_file_count: int = 0

    @property
    def stem(self) -> str:
        return f"{self.source}__{self.slug}__part{self.part:02d}__{self.date_str}"

    @property
    def name(self) -> str:
        return f"{self.stem}.tar.gz"

    @property
    def total_bytes(self) -> int:
        return sum(m.size_bytes for m in self.members)

    def sidecar_names(self) -> list[str]:
        return [f"{self.stem}{suf}" for suf in SIDECAR_SUFFIXES]


@dataclass
class StreamResult:
    ok: bool
    md5: str = ""
    sha256: str = ""
    compressed_bytes: int = 0
    tar_bytes: int = 0
    elapsed_seconds: float = 0.0
    error: str = ""
    rate_limited: bool = False


@dataclass
class BundleResult:
    plan: BundlePlan
    ok: bool
    reason: str = ""
    record: dict[str, Any] = field(default_factory=dict)
    to_mark: list[Member] = field(default_factory=list)
    rate_limited: bool = False


# --------------------------------------------------------------------------------------
# Uploader abstraction (injectable for tests)
# --------------------------------------------------------------------------------------


class StreamHandle(Protocol):
    def write(self, data: bytes) -> None: ...

    def finish(self) -> tuple[bool, str]: ...

    def abort(self) -> None: ...


class Uploader(Protocol):
    """All remote paths are relative to the archive root (e.g. `_bundles/src/x.tar.gz`)."""

    def ensure_dir(self, remote_rel: str) -> tuple[bool, str]: ...

    def list_dir(self, remote_rel: str) -> dict[str, dict[str, Any]] | None: ...

    def stat(self, remote_rel: str) -> dict[str, Any] | None: ...

    def open_stream(self, remote_rel: str) -> StreamHandle: ...

    def copy_files(self, local_dir: Path, remote_rel_dir: str, names: list[str]) -> tuple[bool, str]: ...


def is_rate_limited(text: str) -> bool:
    low = (text or "").lower()
    return (
        "ratelimitexceeded" in low
        or "rate_limit_exceeded" in low
        or "userratelimitexceeded" in low
        or "quota exceeded" in low
        or "error 403" in low
        or "403 forbidden" in low
    )


def _sanitize_stderr(text: str, limit: int = 600) -> str:
    """Trim rclone stderr for logs; redact anything secret-shaped; drop noisy notices."""
    lines = [
        ln
        for ln in (text or "").splitlines()
        if "shared Google Drive client_id" not in ln and ln.strip()
    ]
    joined = "\n".join(lines)[-limit:]
    red, _ = redact_secrets(joined)
    return red


class _RcatHandle:
    def __init__(self, cmd: list[str]) -> None:
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self._err_chunks: list[bytes] = []
        self._t = threading.Thread(target=self._drain, daemon=True)
        self._t.start()

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._err_chunks.append(line)
            if len(self._err_chunks) > 400:
                del self._err_chunks[:200]

    def _stderr(self) -> str:
        return b"".join(self._err_chunks).decode("utf-8", errors="replace")

    def write(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)

    def finish(self) -> tuple[bool, str]:
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        rc = self.proc.wait()
        self._t.join(timeout=10)
        return rc == 0, _sanitize_stderr(self._stderr()) if rc != 0 else ""

    def abort(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        self._t.join(timeout=5)

    def stderr_text(self) -> str:
        return _sanitize_stderr(self._stderr())


class RcloneUploader:
    """Strictly additive rclone wrapper scoped to the pinned archive root folder ID."""

    def __init__(self, cfg: AppConfig, chunk_size: str = "8M") -> None:
        rc = cfg.rclone
        if not rc.archive_root_folder_id:
            raise ValueError("rclone.archive_root_folder_id is required for bundle uploads")
        self.binary = rc.binary
        self.remote = rc.remote
        self.root_id = rc.archive_root_folder_id
        self.ca_cert = rc.ca_cert
        self.chunk_size = chunk_size
        self.tmp_dir = cfg.state_dir

    def _target(self, remote_rel: str) -> str:
        clean = remote_rel.strip("/")
        if not clean.startswith(BUNDLE_ROOT):
            raise ValueError(f"refusing to touch Drive path outside {BUNDLE_ROOT}/: {clean}")
        return f"{self.remote}:{clean}"

    def _common(self) -> list[str]:
        return [
            "--drive-root-folder-id",
            self.root_id,
            "--ca-cert",
            self.ca_cert,
            "--drive-pacer-min-sleep",
            "100ms",
            "--drive-pacer-burst",
            "100",
            "--timeout",
            "90s",
            "--contimeout",
            "20s",
            "--retries",
            "10",
            "--retries-sleep",
            "5s",
            "--low-level-retries",
            "40",
        ]

    def _run(self, args: list[str], timeout: int = 600) -> tuple[int, str, str]:
        try:
            p = subprocess.run(
                [self.binary, *args], capture_output=True, text=True, timeout=timeout, check=False
            )
            return p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"timeout after {timeout}s"

    def ensure_dir(self, remote_rel: str) -> tuple[bool, str]:
        rc, _, err = self._run(["mkdir", self._target(remote_rel), *self._common()], timeout=300)
        return rc == 0, _sanitize_stderr(err) if rc else ""

    def list_dir(self, remote_rel: str) -> dict[str, dict[str, Any]] | None:
        rc, out, err = self._run(
            ["lsjson", self._target(remote_rel), "--files-only", "--hash", *self._common()],
            timeout=600,
        )
        if rc != 0:
            if "directory not found" in err.lower():
                return {}
            log.warning("lsjson %s failed: %s", remote_rel, _sanitize_stderr(err))
            return None
        try:
            items = json.loads(out or "[]")
        except json.JSONDecodeError:
            return None
        res: dict[str, dict[str, Any]] = {}
        for it in items:
            hashes = it.get("Hashes") or {}
            res[str(it.get("Name") or it.get("Path"))] = {
                "id": str(it.get("ID") or ""),
                "size": int(it.get("Size") or 0),
                "md5": str(hashes.get("md5") or "").lower(),
                "sha256": str(hashes.get("sha256") or "").lower(),
            }
        return res

    def stat(self, remote_rel: str) -> dict[str, Any] | None:
        rc, out, _err = self._run(
            ["lsjson", self._target(remote_rel), "--files-only", "--hash", *self._common()],
            timeout=300,
        )
        if rc != 0 or not out.strip():
            return None
        try:
            items = json.loads(out)
        except json.JSONDecodeError:
            return None
        if not items:
            return None
        it = items[0]
        hashes = it.get("Hashes") or {}
        return {
            "id": str(it.get("ID") or ""),
            "size": int(it.get("Size") or 0),
            "md5": str(hashes.get("md5") or "").lower(),
            "sha256": str(hashes.get("sha256") or "").lower(),
        }

    def open_stream(self, remote_rel: str) -> StreamHandle:
        cmd = [
            self.binary,
            "rcat",
            self._target(remote_rel),
            "--drive-chunk-size",
            self.chunk_size,
            *self._common(),
        ]
        return _RcatHandle(cmd)

    def copy_files(self, local_dir: Path, remote_rel_dir: str, names: list[str]) -> tuple[bool, str]:
        list_path = self.tmp_dir / f".bundle_copy_{os.getpid()}_{threading.get_ident()}.list"
        try:
            list_path.write_text("\n".join(names) + "\n", encoding="utf-8")
            rc, _, err = self._run(
                [
                    "copy",
                    str(local_dir),
                    self._target(remote_rel_dir),
                    "--files-from-raw",
                    str(list_path),
                    "--no-traverse",
                    "--drive-chunk-size",
                    "8M",
                    *self._common(),
                ],
                timeout=1800,
            )
            return rc == 0, _sanitize_stderr(err) if rc else ""
        finally:
            list_path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------------------


def slugify(text: str, max_len: int = 80) -> str:
    s = text.replace("/", "-")
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s)
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"-{2,}", "-", s)
    s = s.strip("-._")
    return (s or "root")[:max_len].rstrip("-._") or "root"


def _top_key(rel_path: str) -> str:
    parts = rel_path.split("/")
    return parts[0] if len(parts) > 1 else "(root files)"


def _second_key(rel_path: str) -> str:
    parts = rel_path.split("/")
    if len(parts) > 2:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) == 2:
        return f"{parts[0]}/*"
    return "(root files)"


def subtree_matches(subtree: str, rel_path: str) -> bool:
    if subtree == "*":
        return True
    if subtree == "(root files)":
        return "/" not in rel_path
    if subtree.endswith("/*"):
        parent = subtree[:-2]
        return rel_path.startswith(parent + "/") and "/" not in rel_path[len(parent) + 1 :]
    return rel_path == subtree or rel_path.startswith(subtree + "/")


def _split_sequential(members: list[Member], max_bytes: int) -> list[list[Member]]:
    chunks: list[list[Member]] = []
    cur: list[Member] = []
    cur_bytes = 0
    for m in members:
        if cur and cur_bytes + m.size_bytes > max_bytes:
            chunks.append(cur)
            cur, cur_bytes = [], 0
        cur.append(m)
        cur_bytes += m.size_bytes
    if cur:
        chunks.append(cur)
    return chunks


def plan_bundles(
    members: list[Member],
    source: str,
    source_root: Path,
    date_str: str,
    max_bytes: int = DEFAULT_MAX_BUNDLE_BYTES,
    min_group_bytes: int = DEFAULT_MIN_GROUP_BYTES,
) -> list[BundlePlan]:
    """Deterministically group members by top-level, then second-level subdirectory.

    * Whole source <= max_bytes -> one bundle (slug 'all').
    * Top-level groups <= max_bytes -> one bundle each (slug = top dir).
    * Top-level groups smaller than min_group_bytes are packed together (slug 'misc').
    * Oversized top-level groups split by second level: oversized second-level groups are
      split sequentially (slug = top-second); smaller ones are packed in order (slug = top).
    Ordering: largest groups by file count first.
    """
    if not members:
        return []
    members = sorted(members, key=lambda m: m.rel_path)
    raw: list[tuple[str, list[str], list[Member], int]] = []  # slug, subtrees, members, group_count

    total = sum(m.size_bytes for m in members)
    if total <= max_bytes:
        raw.append(("all", ["*"], members, len(members)))
    else:
        tops: OrderedDict[str, list[Member]] = OrderedDict()
        for m in members:
            tops.setdefault(_top_key(m.rel_path), []).append(m)
        small_tops: list[tuple[str, list[Member]]] = []
        for top, tmem in tops.items():
            tbytes = sum(m.size_bytes for m in tmem)
            if tbytes < min_group_bytes and len(tops) > 1:
                small_tops.append((top, tmem))
                continue
            if tbytes <= max_bytes:
                raw.append((slugify(top), [top], tmem, len(tmem)))
                continue
            seconds: OrderedDict[str, list[Member]] = OrderedDict()
            for m in tmem:
                seconds.setdefault(_second_key(m.rel_path), []).append(m)
            bin_subs: list[str] = []
            bin_mem: list[Member] = []
            bin_bytes = 0
            for sec, smem in seconds.items():
                sbytes = sum(m.size_bytes for m in smem)
                if sbytes > max_bytes:
                    sec_slug = slugify(sec[:-2] if sec.endswith("/*") else sec)
                    if sec.endswith("/*"):
                        sec_slug = f"{sec_slug}-files"
                    for chunk in _split_sequential(smem, max_bytes):
                        raw.append((sec_slug, [sec], chunk, len(tmem)))
                    continue
                if bin_mem and bin_bytes + sbytes > max_bytes:
                    raw.append((slugify(top), bin_subs, bin_mem, len(tmem)))
                    bin_subs, bin_mem, bin_bytes = [], [], 0
                bin_subs.append(sec)
                bin_mem.extend(smem)
                bin_bytes += sbytes
            if bin_mem:
                raw.append((slugify(top), bin_subs, bin_mem, len(tmem)))
        if small_tops:
            bin_subs = []
            bin_mem = []
            bin_bytes = 0
            for top, tmem in small_tops:
                tbytes = sum(m.size_bytes for m in tmem)
                if bin_mem and bin_bytes + tbytes > max_bytes:
                    raw.append(("misc", bin_subs, bin_mem, len(bin_mem)))
                    bin_subs, bin_mem, bin_bytes = [], [], 0
                bin_subs.append(top)
                bin_mem.extend(tmem)
                bin_bytes += tbytes
            if bin_mem:
                raw.append(("misc", bin_subs, bin_mem, len(bin_mem)))

    counters: Counter[str] = Counter()
    plans: list[BundlePlan] = []
    for slug, subs, mem, gcount in raw:
        counters[slug] += 1
        plans.append(
            BundlePlan(
                source=source,
                source_root=source_root,
                slug=slug,
                part=counters[slug],
                date_str=date_str,
                subtrees=list(subs),
                members=list(mem),
                group_file_count=gcount,
            )
        )
    plans.sort(key=lambda p: (-p.group_file_count, p.slug, p.part))
    return plans


def assign_unique_parts(plans: list[BundlePlan], taken_names: set[str]) -> None:
    """Renumber parts so no plan collides with an existing Drive / ledger name."""
    used = {n.lower() for n in taken_names}
    next_part: Counter[str] = Counter()
    for p in sorted(plans, key=lambda x: (x.source, x.slug, x.part)):
        key = f"{p.source}\x00{p.slug}"
        part = max(next_part[key], 0) + 1
        while True:
            p.part = part
            if p.name.lower() not in used and not any(
                f"{p.stem}{suf}".lower() in used for suf in SIDECAR_SUFFIXES
            ):
                break
            part += 1
        used.add(p.name.lower())
        next_part[key] = part


# --------------------------------------------------------------------------------------
# Member re-stat
# --------------------------------------------------------------------------------------


def restat_members(members: list[Member], source_root: Path | None = None) -> tuple[list[Member], dict[str, int]]:
    kept: list[Member] = []
    skipped: Counter[str] = Counter()
    for m in members:
        if source_root is not None and str(source_root / m.rel_path) != m.local_path:
            skipped["path_mismatch"] += 1
            continue
        try:
            st = os.lstat(m.local_path)
        except FileNotFoundError:
            skipped["missing_local"] += 1
            continue
        except OSError:
            skipped["stat_error"] += 1
            continue
        if not stat.S_ISREG(st.st_mode):
            skipped["not_regular_file"] += 1
            continue
        if int(st.st_size) != m.size_bytes or int(st.st_mtime_ns) != m.mtime_ns:
            skipped["changed_since_scan"] += 1
            continue
        kept.append(m)
    return kept, dict(skipped)


# --------------------------------------------------------------------------------------
# Streaming
# --------------------------------------------------------------------------------------


class _HashingSink:
    def __init__(self, out: StreamHandle) -> None:
        self.out = out
        self.md5 = hashlib.md5()
        self.sha256 = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        b = bytes(data)
        self.md5.update(b)
        self.sha256.update(b)
        self.size += len(b)
        self.out.write(b)
        return len(b)

    def flush(self) -> None:
        return None


def _tar_binary() -> str:
    return "/usr/bin/tar" if Path("/usr/bin/tar").exists() else "tar"


def stream_bundle(
    members: list[Member],
    source_root: Path,
    handle: StreamHandle,
    list_dir: Path,
    list_name: str,
) -> StreamResult:
    """tar (bsdtar) -> gzip level 1 (Python) -> hash -> upload handle. No disk staging."""
    list_path = list_dir / f".bundle_{list_name}.list"
    t0 = time.monotonic()
    tar_err: list[bytes] = []
    tar_proc: subprocess.Popen[bytes] | None = None
    try:
        with list_path.open("wb") as fh:
            for m in members:
                fh.write(m.rel_path.encode("utf-8", errors="surrogateescape") + b"\x00")
        env = dict(os.environ, COPYFILE_DISABLE="1")
        cmd = [
            _tar_binary(),
            "-c",
            "-f",
            "-",
            "-n",
            "--no-xattrs",
            "--no-acls",
            "--no-fflags",
            "--no-mac-metadata",
            "-C",
            str(source_root),
            "--null",
            "-T",
            str(list_path),
        ]
        tar_proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

        def _drain() -> None:
            assert tar_proc is not None and tar_proc.stderr is not None
            for line in tar_proc.stderr:
                if len(tar_err) < 200:
                    tar_err.append(line)

        t_err = threading.Thread(target=_drain, daemon=True)
        t_err.start()
        sink = _HashingSink(handle)
        tar_bytes = 0
        gz = gzip.GzipFile(filename="", fileobj=sink, mode="wb", compresslevel=1, mtime=0)  # type: ignore[arg-type]
        assert tar_proc.stdout is not None
        while True:
            chunk = tar_proc.stdout.read(STREAM_CHUNK)
            if not chunk:
                break
            tar_bytes += len(chunk)
            gz.write(chunk)
        tar_rc = tar_proc.wait()
        t_err.join(timeout=10)
        try:
            tar_proc.stdout.close()
        except OSError:
            pass
        if tar_proc.stderr is not None:
            try:
                tar_proc.stderr.close()
            except OSError:
                pass
        if tar_rc != 0:
            handle.abort()
            msg = b"".join(tar_err).decode("utf-8", errors="replace")[-500:]
            return StreamResult(ok=False, error=f"tar_failed rc={tar_rc}: {redact_secrets(msg)[0]}",
                                elapsed_seconds=time.monotonic() - t0)
        gz.close()
        ok, err = handle.finish()
        elapsed = time.monotonic() - t0
        if not ok:
            return StreamResult(ok=False, error=f"upload_failed: {err}", rate_limited=is_rate_limited(err),
                                elapsed_seconds=elapsed, tar_bytes=tar_bytes)
        return StreamResult(
            ok=True,
            md5=sink.md5.hexdigest(),
            sha256=sink.sha256.hexdigest(),
            compressed_bytes=sink.size,
            tar_bytes=tar_bytes,
            elapsed_seconds=elapsed,
        )
    except (BrokenPipeError, OSError, ValueError) as exc:
        if tar_proc is not None and tar_proc.poll() is None:
            tar_proc.kill()
        err_txt = ""
        if hasattr(handle, "stderr_text"):
            try:
                handle.abort()
                err_txt = handle.stderr_text()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
        else:
            handle.abort()
        return StreamResult(
            ok=False,
            error=f"stream_error: {type(exc).__name__}: {exc} {err_txt}".strip()[:800],
            rate_limited=is_rate_limited(err_txt),
            elapsed_seconds=time.monotonic() - t0,
        )
    finally:
        list_path.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------
# Document generators (pure functions; all text passes sanitize_doc_text)
# --------------------------------------------------------------------------------------


def sanitize_doc_text(text: str) -> tuple[str, dict[str, int]]:
    """Strip em dashes, redact secrets, then fail closed on any residual secret match."""
    text = text.replace(EM_DASH, "-")
    red, counts = redact_secrets(text)
    if scan_text_for_secrets(red):
        cleaned: list[str] = []
        for line in red.splitlines(keepends=True):
            if scan_text_for_secrets(line):
                cleaned.append("[REDACTED_LINE]\n")
                counts["REDACTED_LINE"] = counts.get("REDACTED_LINE", 0) + 1
            else:
                cleaned.append(line)
        red = "".join(cleaned)
        if scan_text_for_secrets(red):
            raise DocSecretError("generated document still matches secret rules after redaction")
    return red, counts


def _merge_counts(dst: dict[str, int], src: dict[str, int]) -> None:
    for k, v in src.items():
        dst[k] = dst.get(k, 0) + int(v)


def ns_to_iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_index_jsonl(members: list[Member]) -> str:
    lines = [
        json.dumps(
            {
                "rel_path": m.rel_path,
                "size": m.size_bytes,
                "mtime_ns": m.mtime_ns,
                "local_md5": m.local_md5,
                "local_sha256": m.local_sha256,
            },
            ensure_ascii=True,
            sort_keys=True,
        )
        for m in members
    ]
    return "\n".join(lines) + ("\n" if lines else "")


def gzip_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=buf, mode="wb", compresslevel=6, mtime=0) as gz:
        gz.write(text.encode("utf-8"))
    return buf.getvalue()


def build_filelist(members: list[Member]) -> str:
    return "".join(f"{m.rel_path}\n" for m in members)


def build_sums(entries: list[tuple[str, str]], style: str) -> str:
    """style='sha256' -> `shasum -c` format (two spaces); style='md5' -> `md5 -r` format."""
    if style == "sha256":
        return "".join(f"{h}  {n}\n" for h, n in entries)
    return "".join(f"{h} {n}\n" for h, n in entries)


def ext_histogram(members: list[Member], limit: int = 40) -> dict[str, dict[str, int]]:
    files: Counter[str] = Counter()
    sizes: Counter[str] = Counter()
    for m in members:
        e = m.extension or (Path(m.rel_path).suffix.lower() or "(none)")
        files[e] += 1
        sizes[e] += m.size_bytes
    top = sorted(files, key=lambda e: (-files[e], e))[:limit]
    return {e: {"files": files[e], "bytes": sizes[e]} for e in top}


def collect_doc_excerpts(members: list[Member], max_docs: int = 3, max_lines: int = 10) -> list[dict[str, Any]]:
    cands: list[tuple[int, int, str, Member]] = []
    for m in members:
        base = Path(m.rel_path).name.lower()
        rank = DOC_NAME_RANK.get(base)
        depth = m.rel_path.count("/")
        if rank is None and base.endswith(".md") and depth <= 2:
            rank = 8
        if rank is None or m.size_bytes <= 0 or m.size_bytes > 2 * 1024 * 1024:
            continue
        cands.append((depth, rank, m.rel_path, m))
    cands.sort(key=lambda c: (c[1] >= 8, c[0], c[1], c[2]))
    out: list[dict[str, Any]] = []
    for _d, _r, rel, m in cands:
        if len(out) >= max_docs:
            break
        try:
            with open(m.local_path, "rb") as fh:
                raw = fh.read(4096)
        except OSError:
            continue
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        lines = [ln.strip()[:200] for ln in text.splitlines() if ln.strip()][:max_lines]
        if lines:
            out.append({"rel_path": rel, "lines": lines})
    return out


def describe_contents(members: list[Member], subtrees: list[str]) -> str:
    hist = ext_histogram(members, limit=6)
    total = max(len(members), 1)
    mix = ", ".join(f"{e} {v['files'] * 100 // total}%" for e, v in hist.items())
    inner: Counter[str] = Counter()
    for m in members:
        parts = m.rel_path.split("/")
        inner["/".join(parts[:2]) if len(parts) > 2 else parts[0] if len(parts) > 1 else "(root files)"] += 1
    top_inner = ", ".join(f"`{k}` ({v} files)" for k, v in inner.most_common(8))
    subs = ", ".join(f"`{s}`" for s in subtrees)
    return (
        f"This bundle archives {len(members):,} backlog files from subtree(s) {subs}. "
        f"Dominant file types by count: {mix or 'n/a'}. "
        f"Largest folders inside (by file count): {top_inner or 'n/a'}."
    )


def build_bundle_metadata(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_id": SCHEMA_ID,
        "host": info["host"],
        "source": info["source"],
        "source_root": info["source_root"],
        "subtrees": info["subtrees"],
        "bundle_name": info["name"],
        "created_utc": info["created_utc"],
        "member_count": info["member_count"],
        "uncompressed_bytes": info["uncompressed_bytes"],
        "tar_stream_bytes": info.get("tar_bytes", 0),
        "compressed_bytes": info["compressed_bytes"],
        "md5": info["md5"],
        "sha256": info["sha256"],
        "drive_file_id": info["drive_file_id"],
        "drive_path": info["drive_path"],
        "compression": "tar (bsdtar, pax) + gzip level 1",
        "extension_histogram": info["extension_histogram"],
        "mtime_min_utc": info["mtime_min_utc"],
        "mtime_max_utc": info["mtime_max_utc"],
        "largest_members": info["largest_members"],
        "index": info["index"],
        "skipped": info["skipped"],
        "not_included_by_status": info["not_included_by_status"],
        "exclusion_policy": (
            "Members are catalog rows with status pending/pending_update/error only. Files matching "
            "sensitive or excluded path rules are never cataloged; files flagged by secret scanning "
            "(quarantined_secret) are never bundled. Counts only; no secret values are recorded."
        ),
        "catalog_status_after_upload": "verified_bundle (never reclaim-eligible)",
    }


def _md_cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def build_bundle_readme(info: dict[str, Any]) -> str:
    name = info["name"]
    stem = info["stem"]
    drive_path = info["drive_path"]
    remote = info.get("remote", "gdrive")
    lines: list[str] = [
        f"# Bundle: {name}",
        "",
        f"Self-describing archive bundle written by mac-drive-sync (`syncctl bundle`) on host "
        f"`{info['host']}`. It packs local backlog files that were too numerous to upload one by one.",
        "",
        "## Summary",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Source | `{info['source']}` (local root `{info['source_root']}`) |",
        f"| Subtree(s) | {_md_cell(', '.join(info['subtrees']))} |",
        f"| Members | {info['member_count']:,} files |",
        f"| Uncompressed | {format_bytes(info['uncompressed_bytes'])} ({info['uncompressed_bytes']:,} bytes) |",
        f"| Compressed | {format_bytes(info['compressed_bytes'])} ({info['compressed_bytes']:,} bytes) |",
        f"| Member mtime range (UTC) | {info['mtime_min_utc']} to {info['mtime_max_utc']} |",
        f"| MD5 | `{info['md5']}` |",
        f"| SHA256 | `{info['sha256']}` |",
        f"| Drive file ID | `{info['drive_file_id']}` |",
        f"| Drive path | `{drive_path}` |",
        f"| Created (UTC) | {info['created_utc']} |",
        "",
        "## What this is",
        "",
        info["description"],
        "",
    ]
    for ex in info.get("excerpts", []):
        lines.append(f"Excerpt from `{_md_cell(ex['rel_path'])}`:")
        lines.append("")
        for ln in ex["lines"]:
            lines.append(f"> {ln}")
        lines.append("")
    lines += ["## File-type mix", "", "| Extension | Files | Bytes |", "| --- | ---: | ---: |"]
    for ext, v in list(info["extension_histogram"].items())[:15]:
        lines.append(f"| `{_md_cell(ext)}` | {v['files']:,} | {format_bytes(v['bytes'])} |")
    lines += ["", "## Largest members", "", "| Path | Size |", "| --- | ---: |"]
    for it in info["largest_members"][:20]:
        lines.append(f"| `{_md_cell(it['rel_path'])}` | {format_bytes(it['size'])} |")
    lines += ["", "## Skipped or not included", ""]
    if info["skipped"]:
        for k, v in sorted(info["skipped"].items()):
            lines.append(f"- {k}: {v} files (left pending in the catalog for the next run)")
    else:
        lines.append("- No planned members were skipped at bundle time.")
    if info["not_included_by_status"]:
        lines.append(
            "- Catalog rows in these subtrees that were not bundled because of their status: "
            + ", ".join(f"{k}={v}" for k, v in sorted(info["not_included_by_status"].items()))
        )
    lines += [
        "- Sensitive or excluded paths (keys, .env, .git, node_modules, caches) are never cataloged or bundled.",
        "- Files flagged by secret scanning (quarantined_secret) are never bundled. No secret values appear here.",
        "",
        "## Companion files in this folder",
        "",
        f"- `{stem}.index.jsonl.gz`: one JSON line per member (rel_path, size, mtime_ns, local_md5, local_sha256).",
        f"- `{stem}.FILELIST.txt`: one rel_path per line for quick browsing.",
        f"- `{stem}.metadata.json`: machine-readable metadata (schema `{SCHEMA_ID}`).",
        f"- `{stem}.SHA256SUMS.txt` and `{stem}.MD5SUMS.txt`: checksums of the bundle and its index.",
        "",
        "## Restore",
        "",
        "```sh",
        f'rclone copy "{remote}:{drive_path}" ./restore_dl --ca-cert /etc/ssl/cert.pem',
        "mkdir -p restore_target",
        f"tar -xzf ./restore_dl/{name} -C restore_target",
        "# restore a single file:",
        f"tar -xzf ./restore_dl/{name} -C restore_target 'path/inside/bundle.ext'",
        "```",
        "",
        "## Search the index",
        "",
        "```sh",
        f"gzcat {stem}.index.jsonl.gz | grep -i 'keyword'",
        f"grep -i 'keyword' {stem}.FILELIST.txt",
        f"tar -tzf {name} | grep -i 'keyword'",
        "```",
        "",
        "## Verify",
        "",
        "```sh",
        f"shasum -a 256 -c {stem}.SHA256SUMS.txt",
        f"md5 -r {name} {stem}.index.jsonl.gz | diff - {stem}.MD5SUMS.txt && echo MD5 OK",
        f'rclone lsjson --hash "{remote}:{drive_path}" --ca-cert /etc/ssl/cert.pem',
        "```",
        "",
        f"Expected MD5 `{info['md5']}`, size {info['compressed_bytes']:,} bytes.",
        "",
    ]
    return "\n".join(lines)


def _human_range(rec: dict[str, Any]) -> str:
    a = str(rec.get("mtime_min_utc", ""))[:10]
    b = str(rec.get("mtime_max_utc", ""))[:10]
    return f"{a} to {b}" if a or b else ""


def build_source_index_csv(records: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    cols = [
        "name", "source", "slug", "part", "subtrees", "member_count", "uncompressed_bytes",
        "compressed_bytes", "mtime_min_utc", "mtime_max_utc", "md5", "sha256", "drive_file_id",
        "drive_path", "created_utc", "index_name", "index_md5",
    ]
    w.writerow(cols)
    for r in records:
        idx = r.get("index") or {}
        w.writerow([
            r.get("name"), r.get("source"), r.get("slug"), r.get("part"), ";".join(r.get("subtrees", [])),
            r.get("member_count"), r.get("uncompressed_bytes"), r.get("compressed_bytes"),
            r.get("mtime_min_utc"), r.get("mtime_max_utc"), r.get("md5"), r.get("sha256"),
            r.get("drive_file_id"), r.get("drive_path"), r.get("created_utc"), idx.get("name"), idx.get("md5"),
        ])
    return buf.getvalue()


_RESTORE_VERIFY_GENERIC = [
    "## Restore",
    "",
    "```sh",
    'rclone copy "gdrive:<drive_path from the table or 00_INDEX.csv>" ./restore_dl --ca-cert /etc/ssl/cert.pem',
    "mkdir -p restore_target && tar -xzf ./restore_dl/<bundle>.tar.gz -C restore_target",
    "```",
    "",
    "## Verify",
    "",
    "```sh",
    "shasum -a 256 -c <stem>.SHA256SUMS.txt",
    "md5 -r <bundle>.tar.gz <stem>.index.jsonl.gz | diff - <stem>.MD5SUMS.txt && echo MD5 OK",
    "```",
    "",
    "Each bundle has companion files: `.README.md`, `.metadata.json`, `.index.jsonl.gz`, `.FILELIST.txt`,",
    "`.SHA256SUMS.txt`, `.MD5SUMS.txt`. Search all members with `gzcat *.index.jsonl.gz | grep -i keyword`.",
    "",
]


def build_source_readme(source: str, source_root: str, host: str, records: list[dict[str, Any]]) -> str:
    tot_m = sum(int(r.get("member_count", 0)) for r in records)
    tot_u = sum(int(r.get("uncompressed_bytes", 0)) for r in records)
    tot_c = sum(int(r.get("compressed_bytes", 0)) for r in records)
    lines = [
        f"# _bundles/{source}",
        "",
        f"Checksum-verified tar.gz bundles of the `{source}` backlog (local root `{source_root}`) from host "
        f"`{host}`, written by mac-drive-sync `syncctl bundle`. Each bundle was streamed (never staged on disk), "
        "accepted only after Drive's MD5 and size matched the streamed bytes, and its members are tracked in the "
        "local catalog as `verified_bundle`.",
        "",
        f"Totals: {len(records)} bundles, {tot_m:,} files, {format_bytes(tot_u)} uncompressed, "
        f"{format_bytes(tot_c)} compressed. Machine-readable list: `00_INDEX.csv`.",
        "",
        "| Bundle | Subtrees | Members | Uncompressed | Compressed | Mtime range | MD5 |",
        "| --- | --- | ---: | ---: | ---: | --- | --- |",
    ]
    for r in records:
        lines.append(
            f"| `{r.get('name')}` | {_md_cell(', '.join(r.get('subtrees', [])))[:160]} | "
            f"{int(r.get('member_count', 0)):,} | {format_bytes(r.get('uncompressed_bytes', 0))} | "
            f"{format_bytes(r.get('compressed_bytes', 0))} | {_human_range(r)} | `{r.get('md5')}` |"
        )
    lines.append("")
    lines += _RESTORE_VERIFY_GENERIC
    return "\n".join(lines)


def build_top_readme(host: str, archive_root: str, records: list[dict[str, Any]]) -> str:
    by_src: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for r in records:
        by_src.setdefault(str(r.get("source")), []).append(r)
    lines = [
        "# _bundles",
        "",
        f"Bulk backlog bundles for host `{host}` under `{archive_root}/_bundles`. Each subfolder is one catalog "
        "source and contains its own `00_README.md` and `00_INDEX.csv`. `00_BUNDLES_MANIFEST.json` here lists "
        "every bundle with checksums and Drive IDs.",
        "",
        "Why bundles: the Drive API client in use throttles per request, so the per-file backlog is packed into "
        "large tar.gz archives. Bundled files are not eligible for any local cleanup or trash workflow.",
        "",
        "| Source | Bundles | Files | Uncompressed | Compressed |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for src, recs in by_src.items():
        lines.append(
            f"| `{src}` | {len(recs)} | {sum(int(r.get('member_count', 0)) for r in recs):,} | "
            f"{format_bytes(sum(int(r.get('uncompressed_bytes', 0)) for r in recs))} | "
            f"{format_bytes(sum(int(r.get('compressed_bytes', 0)) for r in recs))} |"
        )
    lines += [
        "",
        f"Total: {len(records)} bundles, {sum(int(r.get('member_count', 0)) for r in records):,} files.",
        "",
    ]
    lines += _RESTORE_VERIFY_GENERIC
    return "\n".join(lines)


def build_manifest(host: str, archive_root: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    keep = (
        "name", "source", "slug", "part", "subtrees", "created_utc", "member_count", "uncompressed_bytes",
        "compressed_bytes", "md5", "sha256", "drive_file_id", "drive_path", "mtime_min_utc", "mtime_max_utc",
        "index",
    )
    return {
        "schema_id": MANIFEST_SCHEMA_ID,
        "generated_utc": utc_now_iso(),
        "host": host,
        "drive_root": f"{archive_root}/_bundles",
        "totals": {
            "bundles": len(records),
            "files": sum(int(r.get("member_count", 0)) for r in records),
            "uncompressed_bytes": sum(int(r.get("uncompressed_bytes", 0)) for r in records),
            "compressed_bytes": sum(int(r.get("compressed_bytes", 0)) for r in records),
        },
        "bundles": [{k: r.get(k) for k in keep} for r in records],
    }


def build_bundles_report(records_all: list[dict[str, Any]]) -> str:
    ok = [r for r in records_all if r.get("event") == "bundle_verified"]
    bad = [r for r in records_all if r.get("event") != "bundle_verified"]
    tot_m = sum(int(r.get("rows_marked", r.get("member_count", 0))) for r in ok)
    tot_u = sum(int(r.get("uncompressed_bytes", 0)) for r in ok)
    tot_c = sum(int(r.get("compressed_bytes", 0)) for r in ok)
    secs = sum(float(r.get("elapsed_seconds", 0)) for r in ok)
    lines = [
        "# Bundles Report",
        "",
        f"Generated {utc_now_iso()}. Ledger: `BUNDLES_LEDGER.jsonl`.",
        "",
        f"- Verified bundles: {len(ok)}",
        f"- Catalog rows marked verified_bundle: {tot_m:,}",
        f"- Uncompressed: {format_bytes(tot_u)}; compressed: {format_bytes(tot_c)}"
        + (f" (ratio {tot_c / tot_u:.2f})" if tot_u else ""),
        f"- Summed per-bundle stream time: {secs / 3600:.2f} h"
        + (f"; mean per-stream throughput {tot_c / secs / 1e6:.2f} MB/s" if secs else ""),
        f"- Failed or skipped attempts: {len(bad)}",
        "",
        "| Bundle | Members | Uncompressed | Compressed | MB/s | Docs | Drive ID |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for r in ok:
        lines.append(
            f"| `{r.get('name')}` | {int(r.get('rows_marked', 0)):,} | {format_bytes(r.get('uncompressed_bytes', 0))} | "
            f"{format_bytes(r.get('compressed_bytes', 0))} | {r.get('throughput_MBps', '')} | "
            f"{'ok' if (r.get('docs') or {}).get('verified') else 'partial'} | `{r.get('drive_file_id')}` |"
        )
    if bad:
        lines += ["", "## Failed or skipped attempts", "", "| When | Bundle | Reason |", "| --- | --- | --- |"]
        for r in bad[-100:]:
            lines.append(f"| {r.get('created_utc')} | `{r.get('name')}` | {_md_cell(str(r.get('reason', ''))[:200])} |")
    lines.append("")
    text, _ = sanitize_doc_text("\n".join(lines))
    return text


# --------------------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------------------


def _md5_sha256_file(path: Path) -> tuple[str, str, int]:
    h1, h2 = hashlib.md5(), hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            b = fh.read(1024 * 1024)
            if not b:
                break
            h1.update(b)
            h2.update(b)
            size += len(b)
    return h1.hexdigest(), h2.hexdigest(), size


class _Throttle:
    """Bounded concurrency with adaptive back-off on Drive rate limiting."""

    def __init__(self, parallel: int) -> None:
        self.max_allowed = max(1, parallel)
        self.allowed = self.max_allowed
        self.active = 0
        self.backoff_until = 0.0
        self.strikes = 0
        self.cv = threading.Condition()

    def acquire(self) -> None:
        with self.cv:
            while self.active >= self.allowed or time.time() < self.backoff_until:
                self.cv.wait(timeout=5)
            self.active += 1

    def release(self) -> None:
        with self.cv:
            self.active -= 1
            self.cv.notify_all()

    def penalize(self) -> float:
        with self.cv:
            self.strikes += 1
            self.allowed = max(1, self.allowed - 1)
            delay = min(300.0, 30.0 * (2 ** (self.strikes - 1)))
            self.backoff_until = max(self.backoff_until, time.time() + delay)
            self.cv.notify_all()
            return delay

    def reward(self) -> None:
        with self.cv:
            self.strikes = max(0, self.strikes - 1)
            if self.allowed < self.max_allowed:
                self.allowed += 1
            self.cv.notify_all()


class BundleRunner:
    def __init__(
        self,
        cfg: AppConfig,
        db: CatalogDB,
        uploader: Uploader,
        max_bundle_bytes: int = DEFAULT_MAX_BUNDLE_BYTES,
        min_group_bytes: int = DEFAULT_MIN_GROUP_BYTES,
        parallel: int = 2,
        date_str: str | None = None,
        verify_retries: int = 4,
        verify_sleep: float = 5.0,
        printer: Any = print,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.uploader = uploader
        self.max_bundle_bytes = max_bundle_bytes
        self.min_group_bytes = min_group_bytes
        self.parallel = max(1, parallel)
        self.date_str = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.verify_retries = verify_retries
        self.verify_sleep = verify_sleep
        self.printer = printer
        self.docs_root = cfg.state_dir / "bundle_docs"
        self.ledger_path = cfg.reports_dir / "BUNDLES_LEDGER.jsonl"
        self.report_path = cfg.reports_dir / "BUNDLES_REPORT.md"
        self.archive_root = cfg.rclone.archive_root.strip("/")
        self.throttle = _Throttle(self.parallel)
        self._nonpending: dict[str, list[tuple[str, str]]] = {}
        self._print_lock = threading.Lock()

    # ---- helpers ----
    def _say(self, msg: str) -> None:
        with self._print_lock:
            self.printer(f"[{utc_now_iso()}] {msg}")
        log.info(msg)

    def source_by_name(self, name: str) -> SourceConfig:
        for s in self.cfg.sources:
            if s.name == name:
                return s
        raise KeyError(f"unknown source: {name}")

    def load_members(self, source: str) -> list[Member]:
        rows = self.db.get_bundle_candidates(source)
        return [
            Member(
                id=int(r["id"]),
                rel_path=str(r["rel_path"]),
                local_path=str(r["local_path"]),
                size_bytes=int(r["size_bytes"]),
                mtime_ns=int(r["mtime_ns"]),
                local_md5=r["local_md5"],
                local_sha256=r["local_sha256"],
                extension=str(r["extension"] or ""),
            )
            for r in rows
        ]

    def read_ledger(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def verified_records(self) -> list[dict[str, Any]]:
        seen: OrderedDict[str, dict[str, Any]] = OrderedDict()
        for r in self.read_ledger():
            if r.get("event") == "bundle_verified":
                seen[str(r.get("name"))] = r
        return list(seen.values())

    def _append_ledger(self, rec: dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True, ensure_ascii=True) + "\n")

    def _write_doc(self, path: Path, text: str, redactions: dict[str, int]) -> None:
        clean, counts = sanitize_doc_text(text)
        _merge_counts(redactions, counts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(clean, encoding="utf-8")

    def _excluded_counts(self, source: str, subtrees: list[str]) -> dict[str, int]:
        rows = self._nonpending.get(source, [])
        cnt: Counter[str] = Counter()
        for rel, st in rows:
            if any(subtree_matches(s, rel) for s in subtrees):
                cnt[st] += 1
        return dict(cnt)

    def _verify_remote(self, remote_rel: str, md5: str, size: int) -> tuple[dict[str, Any] | None, str]:
        last = "not_found"
        for attempt in range(self.verify_retries):
            info = self.uploader.stat(remote_rel)
            if info:
                if info.get("md5", "").lower() == md5.lower() and int(info.get("size", -1)) == size and info.get("id"):
                    return info, ""
                last = f"mismatch drive_md5={info.get('md5')} drive_size={info.get('size')} id={bool(info.get('id'))}"
                if info.get("md5"):
                    break  # definitive mismatch
            time.sleep(self.verify_sleep * (attempt + 1))
        return None, last

    # ---- planning ----
    def plan(self, sources: list[str]) -> list[BundlePlan]:
        plans: list[BundlePlan] = []
        for name in sources:
            src = self.source_by_name(name)
            members = self.load_members(name)
            plans.extend(
                plan_bundles(
                    members, name, src.local_path, self.date_str, self.max_bundle_bytes, self.min_group_bytes
                )
            )
        return plans

    # ---- per-bundle worker ----
    def _process(self, plan: BundlePlan) -> BundleResult:
        self.throttle.acquire()
        try:
            return self._process_inner(plan)
        except DocSecretError as exc:
            return BundleResult(plan, False, f"doc_secret_gate: {exc}")
        except Exception as exc:  # noqa: BLE001
            log.exception("bundle %s crashed", plan.name)
            return BundleResult(plan, False, f"exception: {type(exc).__name__}: {exc}"[:500])
        finally:
            self.throttle.release()

    def _process_inner(self, plan: BundlePlan) -> BundleResult:
        kept, skipped = restat_members(plan.members, plan.source_root)
        if not kept:
            return BundleResult(plan, False, f"no_members_after_restat {skipped}", record={"skipped": skipped})
        plan.members = kept
        remote_dir = f"{BUNDLE_ROOT}/{plan.source}"
        remote_rel = f"{remote_dir}/{plan.name}"
        if self.uploader.stat(remote_rel) is not None:
            return BundleResult(plan, False, "name_exists_on_drive (refusing to overwrite)")

        uncompressed = sum(m.size_bytes for m in kept)
        self._say(
            f"START {plan.name}: {len(kept):,} files, {format_bytes(uncompressed)} uncompressed"
            + (f", skipped {skipped}" if skipped else "")
        )
        handle = self.uploader.open_stream(remote_rel)
        sres = stream_bundle(kept, plan.source_root, handle, self.cfg.state_dir, plan.stem)
        if not sres.ok:
            return BundleResult(plan, False, sres.error, rate_limited=sres.rate_limited)

        info, why = self._verify_remote(remote_rel, sres.md5, sres.compressed_bytes)
        if info is None:
            return BundleResult(plan, False, f"verify_failed: {why}", record={"md5": sres.md5})

        # Drop members that drifted while streaming (they stay pending; bundle copy may be inconsistent).
        still, drift = restat_members(kept)
        drift_n = sum(drift.values())
        for k, v in drift.items():
            skipped[f"during_upload_{k}"] = skipped.get(f"during_upload_{k}", 0) + v

        created = utc_now_iso()
        docs_dir = self.docs_root / plan.source
        docs_dir.mkdir(parents=True, exist_ok=True)
        redactions: dict[str, int] = {}
        stem = plan.stem

        idx_text, c1 = sanitize_doc_text(build_index_jsonl(kept))
        _merge_counts(redactions, c1)
        idx_path = docs_dir / f"{stem}.index.jsonl.gz"
        idx_path.write_bytes(gzip_bytes(idx_text))
        idx_md5, idx_sha, idx_size = _md5_sha256_file(idx_path)
        self._write_doc(docs_dir / f"{stem}.FILELIST.txt", build_filelist(kept), redactions)

        mt = [m.mtime_ns for m in kept]
        largest = sorted(kept, key=lambda m: (-m.size_bytes, m.rel_path))[:20]
        bundle_info: dict[str, Any] = {
            "host": self.cfg.host_name,
            "source": plan.source,
            "source_root": str(plan.source_root),
            "subtrees": plan.subtrees,
            "name": plan.name,
            "stem": stem,
            "created_utc": created,
            "member_count": len(kept),
            "uncompressed_bytes": uncompressed,
            "tar_bytes": sres.tar_bytes,
            "compressed_bytes": sres.compressed_bytes,
            "md5": sres.md5,
            "sha256": sres.sha256,
            "drive_file_id": info["id"],
            "drive_path": f"{self.archive_root}/{remote_rel}",
            "remote": self.cfg.rclone.remote,
            "extension_histogram": ext_histogram(kept),
            "mtime_min_utc": ns_to_iso(min(mt)),
            "mtime_max_utc": ns_to_iso(max(mt)),
            "largest_members": [{"rel_path": m.rel_path, "size": m.size_bytes} for m in largest],
            "index": {"name": idx_path.name, "md5": idx_md5, "sha256": idx_sha, "size": idx_size},
            "skipped": skipped,
            "not_included_by_status": self._excluded_counts(plan.source, plan.subtrees),
            "description": describe_contents(kept, plan.subtrees),
            "excerpts": collect_doc_excerpts(kept),
        }
        self._write_doc(docs_dir / f"{stem}.README.md", build_bundle_readme(bundle_info), redactions)
        self._write_doc(
            docs_dir / f"{stem}.metadata.json",
            json.dumps(build_bundle_metadata(bundle_info), indent=2, ensure_ascii=True, sort_keys=True) + "\n",
            redactions,
        )
        sums = [(sres.sha256, plan.name), (idx_sha, idx_path.name)]
        md5s = [(sres.md5, plan.name), (idx_md5, idx_path.name)]
        self._write_doc(docs_dir / f"{stem}.SHA256SUMS.txt", build_sums(sums, "sha256"), redactions)
        self._write_doc(docs_dir / f"{stem}.MD5SUMS.txt", build_sums(md5s, "md5"), redactions)

        sidecars = plan.sidecar_names()
        local_hashes = {n: _md5_sha256_file(docs_dir / n) for n in sidecars}
        verified_docs: dict[str, dict[str, Any]] = {}
        last_err = ""
        for attempt in range(3):
            todo = [n for n in sidecars if n not in verified_docs]
            if not todo:
                break
            ok, err = self.uploader.copy_files(docs_dir, remote_dir, todo)
            if not ok:
                last_err = err
                if is_rate_limited(err):
                    self.throttle.penalize()
            listing = self.uploader.list_dir(remote_dir) or {}
            for n in todo:
                rinfo = listing.get(n)
                lmd5, _lsha, lsize = local_hashes[n]
                if rinfo and rinfo.get("id") and rinfo.get("md5") == lmd5 and int(rinfo.get("size", -1)) == lsize:
                    verified_docs[n] = {"md5": lmd5, "drive_file_id": rinfo["id"], "size": lsize}
            if len(verified_docs) < len(sidecars):
                time.sleep(self.verify_sleep * (attempt + 1))

        if idx_path.name not in verified_docs:
            return BundleResult(
                plan,
                False,
                f"index_verify_failed (bundle {plan.name} id={info['id']} uploaded but rows left pending): {last_err}",
                record={"md5": sres.md5, "drive_file_id": info["id"]},
            )

        for n in sidecars:
            p = docs_dir / n
            if n in verified_docs and p.exists() and p.stat().st_size > LOCAL_DOC_KEEP_MAX_BYTES:
                p.unlink()

        mbps = round(sres.compressed_bytes / sres.elapsed_seconds / 1e6, 3) if sres.elapsed_seconds else 0.0
        record = {
            "schema_id": RECEIPT_SCHEMA_ID,
            "event": "bundle_verified",
            "name": plan.name,
            "stem": stem,
            "source": plan.source,
            "source_root": str(plan.source_root),
            "slug": plan.slug,
            "part": plan.part,
            "subtrees": plan.subtrees,
            "created_utc": created,
            "host": self.cfg.host_name,
            "member_count": len(kept),
            "uncompressed_bytes": uncompressed,
            "tar_bytes": sres.tar_bytes,
            "compressed_bytes": sres.compressed_bytes,
            "md5": sres.md5,
            "sha256": sres.sha256,
            "drive_file_id": info["id"],
            "drive_path": bundle_info["drive_path"],
            "index": {**bundle_info["index"], "drive_file_id": verified_docs[idx_path.name]["drive_file_id"]},
            "docs": {"verified": len(verified_docs) == len(sidecars), "files": verified_docs},
            "mtime_min_utc": bundle_info["mtime_min_utc"],
            "mtime_max_utc": bundle_info["mtime_max_utc"],
            "elapsed_seconds": round(sres.elapsed_seconds, 1),
            "throughput_MBps": mbps,
            "skipped": skipped,
            "changed_during_upload": drift_n,
            "redactions": redactions,
        }
        to_mark = still
        return BundleResult(plan, True, "ok", record=record, to_mark=to_mark)

    # ---- folder-level docs ----
    def refresh_folder_docs(self, sources_touched: set[str], upload: bool = True) -> dict[str, Any]:
        recs = self.verified_records()
        red: dict[str, int] = {}
        out: dict[str, Any] = {"uploaded": [], "failed": []}
        for src in sorted(sources_touched):
            srecs = [r for r in recs if r.get("source") == src]
            if not srecs:
                continue
            try:
                sroot = str(self.source_by_name(src).local_path)
            except KeyError:
                sroot = str(srecs[0].get("source_root", ""))
            d = self.docs_root / src
            self._write_doc(d / "00_README.md", build_source_readme(src, sroot, self.cfg.host_name, srecs), red)
            self._write_doc(d / "00_INDEX.csv", build_source_index_csv(srecs), red)
            if upload:
                self._upload_and_verify(d, f"{BUNDLE_ROOT}/{src}", ["00_README.md", "00_INDEX.csv"], out)
        if recs:
            self._write_doc(self.docs_root / "00_README.md", build_top_readme(self.cfg.host_name, self.archive_root, recs), red)
            self._write_doc(
                self.docs_root / "00_BUNDLES_MANIFEST.json",
                json.dumps(build_manifest(self.cfg.host_name, self.archive_root, recs), indent=2, ensure_ascii=True) + "\n",
                red,
            )
            if upload:
                self._upload_and_verify(self.docs_root, BUNDLE_ROOT, ["00_README.md", "00_BUNDLES_MANIFEST.json"], out)
        out["redactions"] = red
        return out

    def _upload_and_verify(self, local_dir: Path, remote_dir: str, names: list[str], out: dict[str, Any]) -> None:
        ok, err = self.uploader.copy_files(local_dir, remote_dir, names)
        listing = self.uploader.list_dir(remote_dir) or {}
        for n in names:
            lmd5, _s, lsize = _md5_sha256_file(local_dir / n)
            r = listing.get(n)
            if r and r.get("id") and r.get("md5") == lmd5 and int(r.get("size", -1)) == lsize:
                out["uploaded"].append(f"{remote_dir}/{n}")
            else:
                out["failed"].append(f"{remote_dir}/{n}")
                self._say(f"WARN folder doc not verified: {remote_dir}/{n} {err}")

    def write_report(self) -> None:
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(build_bundles_report(self.read_ledger()), encoding="utf-8")

    # ---- main entry ----
    def run(self, sources: list[str], dry_run: bool = False, limit: int | None = None) -> dict[str, Any]:
        plans = self.plan(sources)
        summary: dict[str, Any] = {
            "date": self.date_str,
            "sources": sources,
            "planned_bundles": len(plans),
            "planned_files": sum(len(p.members) for p in plans),
            "planned_bytes": sum(p.total_bytes for p in plans),
        }
        if dry_run:
            assign_unique_parts(plans, {str(r.get("name")) for r in self.read_ledger()})
            summary["plans"] = [
                {
                    "name": p.name,
                    "subtrees": p.subtrees[:12],
                    "files": len(p.members),
                    "bytes": p.total_bytes,
                    "human": format_bytes(p.total_bytes),
                }
                for p in (plans[:limit] if limit else plans)
            ]
            summary["status"] = "dry_run"
            return summary

        # Prepare Drive folders serially (avoid duplicate-folder races under parallel rcat).
        ok, err = self.uploader.ensure_dir(BUNDLE_ROOT)
        if not ok:
            return {**summary, "status": "error", "error": f"mkdir {BUNDLE_ROOT} failed: {err}"}
        taken = {str(r.get("name")) for r in self.read_ledger()}
        runnable: list[BundlePlan] = []
        for src in sources:
            ok, err = self.uploader.ensure_dir(f"{BUNDLE_ROOT}/{src}")
            if not ok:
                self._say(f"ERROR mkdir {BUNDLE_ROOT}/{src}: {err}; skipping source")
                continue
            listing = self.uploader.list_dir(f"{BUNDLE_ROOT}/{src}")
            if listing is None:
                self._say(f"ERROR cannot list {BUNDLE_ROOT}/{src}; skipping source (fail closed)")
                continue
            splans = [p for p in plans if p.source == src]
            assign_unique_parts(splans, taken | set(listing.keys()))
            runnable.extend(splans)
            self._nonpending[src] = [
                (str(r["rel_path"]), str(r["status"])) for r in self.db.get_non_bundle_rows(src)
            ]
        if limit:
            runnable = runnable[:limit]

        t0 = time.monotonic()
        results = {"verified": 0, "failed": 0, "rows_marked": 0, "compressed_bytes": 0,
                   "uncompressed_bytes": 0, "failures": []}
        touched: set[str] = set()
        with ThreadPoolExecutor(max_workers=self.parallel) as pool:
            futs = {pool.submit(self._process, p): p for p in runnable}
            for fut in as_completed(futs):
                res = fut.result()
                plan = res.plan
                if res.ok:
                    marked = self.db.mark_verified_bundle(
                        [(m.id, m.size_bytes, m.mtime_ns) for m in res.to_mark],
                        bundle_name=plan.name,
                        drive_file_id=res.record["drive_file_id"],
                        drive_path=res.record["drive_path"],
                        now_utc=utc_now_iso(),
                    )
                    res.record["rows_marked"] = marked
                    self._append_ledger(res.record)
                    self.throttle.reward()
                    results["verified"] += 1
                    results["rows_marked"] += marked
                    results["compressed_bytes"] += int(res.record["compressed_bytes"])
                    results["uncompressed_bytes"] += int(res.record["uncompressed_bytes"])
                    touched.add(plan.source)
                    self._say(
                        f"OK {plan.name}: {marked:,} rows -> verified_bundle, "
                        f"{format_bytes(res.record['compressed_bytes'])} compressed, "
                        f"{res.record['throughput_MBps']} MB/s, id={res.record['drive_file_id']}"
                    )
                    try:
                        fd = self.refresh_folder_docs({plan.source})
                        if fd["failed"]:
                            self._say(f"WARN folder docs failed: {fd['failed']}")
                    except Exception as exc:  # noqa: BLE001
                        self._say(f"WARN folder docs error: {type(exc).__name__}: {exc}")
                else:
                    if res.rate_limited:
                        delay = self.throttle.penalize()
                        self._say(f"RATE LIMIT on {plan.name}: backing off {delay:.0f}s, parallel now {self.throttle.allowed}")
                    rec = {
                        "schema_id": RECEIPT_SCHEMA_ID,
                        "event": "bundle_failed",
                        "name": plan.name,
                        "source": plan.source,
                        "created_utc": utc_now_iso(),
                        "member_count": len(plan.members),
                        "reason": res.reason[:800],
                        **{k: v for k, v in res.record.items() if k in ("md5", "drive_file_id", "skipped")},
                    }
                    self._append_ledger(rec)
                    results["failed"] += 1
                    results["failures"].append({"name": plan.name, "reason": res.reason[:300]})
                    self._say(f"FAIL {plan.name}: {res.reason[:300]} (rows left pending)")
                try:
                    self.write_report()
                except Exception as exc:  # noqa: BLE001
                    self._say(f"WARN report error: {exc}")
        elapsed = time.monotonic() - t0
        results["elapsed_seconds"] = round(elapsed, 1)
        results["wall_throughput_MBps"] = round(results["compressed_bytes"] / elapsed / 1e6, 3) if elapsed else 0
        return {**summary, "status": "ok" if results["failed"] == 0 else "completed_with_errors",
                "attempted_bundles": len(runnable), **results}
