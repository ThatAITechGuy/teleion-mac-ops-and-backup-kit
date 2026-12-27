"""Hardened rclone wrapper (v2.0) with TLS CA bundle, versioned backups,
checksum verification (`rclone check`), Google Drive ID/hash capture (`lsjson`),
cross-Drive dedup indexing, Control Plane + Peer Receipt + Bronze publication.

Strictly additive: never issues delete, purge, move, or destructive sync commands.
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import RcloneConfig


def has_custom_gdrive_client_id(remote_name: str = "gdrive", config_path: Path | None = None) -> bool:
    """Return True if rclone's remote section defines a personal OAuth client_id (never exposes secrets)."""
    cfg_file = config_path or Path(os.path.expanduser("~/.config/rclone/rclone.conf"))
    if not cfg_file.exists() or not cfg_file.is_file():
        return False
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(cfg_file, encoding="utf-8")
    except (OSError, configparser.Error):
        return False
    if remote_name not in parser:
        return False
    return bool(str(parser[remote_name].get("client_id", "")).strip())


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    cmd: list[str]


class RcloneClient:
    def __init__(self, cfg: RcloneConfig) -> None:
        self.cfg = cfg

    def _base_flags(self) -> list[str]:
        return [
            "--ca-cert",
            self.cfg.ca_cert,
            "--transfers",
            str(self.cfg.transfers),
            "--checkers",
            str(self.cfg.checkers),
            "--tpslimit",
            str(self.cfg.tpslimit),
            "--tpslimit-burst",
            str(self.cfg.tpslimit_burst),
            "--drive-chunk-size",
            self.cfg.drive_chunk_size,
            "--drive-pacer-min-sleep",
            "100ms",
            "--drive-pacer-burst",
            "100",
            "--timeout",
            "90s",
            "--contimeout",
            "20s",
            "--retries",
            str(self.cfg.retries),
            "--retries-sleep",
            "5s",
            "--low-level-retries",
            str(self.cfg.low_level_retries),
        ]

    @staticmethod
    def is_rate_limited(stderr: str) -> bool:
        low = stderr.lower()
        return (
            "rate_limit_exceeded" in low
            or "ratelimitexceeded" in low
            or "userratelimitexceeded" in low
            or "quota exceeded" in low
        )

    def _run(self, args: list[str], timeout: int | None = None) -> CommandResult:
        cmd = [self.cfg.binary, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout or self.cfg.timeout_seconds,
                check=False,
            )
            return CommandResult(
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                cmd=cmd,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                returncode=124,
                stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                stderr=f"rclone timed out after {timeout or self.cfg.timeout_seconds}s",
                cmd=cmd,
            )

    def _archive_target_and_flags(self, subdir: str = "") -> tuple[str, list[str]]:
        """Use pinned archive_root_folder_id when available to skip 2+ Drive folder lookups."""
        clean = subdir.strip("/")
        if self.cfg.archive_root_folder_id:
            target = f"{self.cfg.remote}:{clean}" if clean else f"{self.cfg.remote}:"
            return target, ["--drive-root-folder-id", self.cfg.archive_root_folder_id]
        return self.cfg.archive_remote_path(clean), []

    def copy_batch(
        self,
        local_root: Path,
        drive_subdir: str,
        rel_paths: list[str],
        date_str: str,
        run_id: str,
    ) -> CommandResult:
        dest, root_flags = self._archive_target_and_flags(drive_subdir)
        if self.cfg.archive_root_folder_id:
            backup_dir = f"{self.cfg.remote}:{self.cfg.versions_subdir.strip('/')}/{date_str}/{run_id}/{drive_subdir.strip('/')}"
        else:
            backup_dir = self.cfg.backup_dir_remote_path(date_str, run_id, drive_subdir)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".txt", delete=True
        ) as tf:
            tf.write("\n".join(rel_paths) + "\n")
            tf.flush()
            args = [
                "copy",
                str(local_root),
                dest,
                "--files-from-raw",
                tf.name,
                "--backup-dir",
                backup_dir,
                "--no-traverse",
                *root_flags,
                *self._base_flags(),
            ]
            return self._run(args)

    def check_batch(
        self,
        local_root: Path,
        drive_subdir: str,
        rel_paths: list[str],
    ) -> CommandResult:
        dest, root_flags = self._archive_target_and_flags(drive_subdir)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".txt", delete=True
        ) as tf:
            tf.write("\n".join(rel_paths) + "\n")
            tf.flush()
            args = [
                "check",
                str(local_root),
                dest,
                "--files-from-raw",
                tf.name,
                "--one-way",
                "--no-traverse",
                *root_flags,
                *self._base_flags(),
            ]
            return self._run(args, timeout=300)

    def lsjson_batch(
        self,
        drive_subdir: str,
        rel_paths: list[str],
    ) -> dict[str, dict[str, Any]]:
        dest, root_flags = self._archive_target_and_flags(drive_subdir)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".txt", delete=True
        ) as tf:
            tf.write("\n".join(rel_paths) + "\n")
            tf.flush()
            args = [
                "lsjson",
                dest,
                "--recursive",
                "--files-only",
                "--hash",
                "--no-traverse",
                "--files-from-raw",
                tf.name,
                *root_flags,
                "--ca-cert",
                self.cfg.ca_cert,
                "--tpslimit",
                str(self.cfg.tpslimit),
                "--retries",
                str(self.cfg.retries),
                "--low-level-retries",
                str(self.cfg.low_level_retries),
            ]
            res = self._run(args, timeout=300)
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        try:
            entries = json.loads(res.stdout)
        except json.JSONDecodeError:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for item in entries:
            rel = str(item.get("Path", "")).strip("/")
            hashes = item.get("Hashes") or {}
            out[rel] = {
                "id": str(item.get("ID") or ""),
                "size": int(item.get("Size") or 0),
                "md5": str(hashes.get("md5") or "").lower(),
                "sha256": str(hashes.get("sha256") or "").lower(),
                "mod_time": str(item.get("ModTime") or ""),
            }
        return out

    def lsjson_remote_root(self, drive_root: str) -> tuple[list[dict[str, Any]], str | None]:
        """Recursively list all files + MD5 + Drive IDs under an existing Drive root."""
        clean_root = drive_root.strip("/")
        remote_target = f"{self.cfg.remote}:{clean_root}"
        args = [
            "lsjson",
            remote_target,
            "--recursive",
            "--files-only",
            "--hash",
            "--fast-list",
            "--ca-cert",
            self.cfg.ca_cert,
            "--retries",
            "2",
        ]
        res = self._run(args, timeout=180)
        if res.returncode != 0:
            return [], res.stderr.strip()[-300:] or f"rc={res.returncode}"
        if not res.stdout.strip():
            return [], None
        try:
            raw_items = json.loads(res.stdout)
        except json.JSONDecodeError as exc:
            return [], f"json_error:{exc}"
        out: list[dict[str, Any]] = []
        for it in raw_items:
            hashes = it.get("Hashes") or {}
            md5 = str(hashes.get("md5") or "").lower()
            fid = str(it.get("ID") or "")
            rel = str(it.get("Path") or "").strip("/")
            if not md5 or not fid or not rel:
                continue
            out.append(
                {
                    "remote_rel_path": rel,
                    "full_drive_path": f"{clean_root}/{rel}",
                    "size_bytes": int(it.get("Size") or 0),
                    "md5": md5,
                    "sha256": str(hashes.get("sha256") or "").lower(),
                    "drive_file_id": fid,
                    "mod_time": str(it.get("ModTime") or ""),
                }
            )
        return out, None

    def lsjson_archive_root(self) -> tuple[list[dict[str, Any]], str | None]:
        """Recursively list all files + MD5 + Drive IDs under the host's continuous archive root."""
        target, root_flags = self._archive_target_and_flags("")
        args = [
            "lsjson",
            target,
            "--recursive",
            "--files-only",
            "--hash",
            "--fast-list",
            *root_flags,
            "--ca-cert",
            self.cfg.ca_cert,
            "--retries",
            "3",
            "--low-level-retries",
            str(self.cfg.low_level_retries),
        ]
        res = self._run(args, timeout=240)
        if res.returncode != 0:
            return [], res.stderr.strip()[-300:] or f"rc={res.returncode}"
        if not res.stdout.strip():
            return [], None
        try:
            raw_items = json.loads(res.stdout)
        except json.JSONDecodeError as exc:
            return [], f"json_error:{exc}"
        out: list[dict[str, Any]] = []
        for it in raw_items:
            hashes = it.get("Hashes") or {}
            md5 = str(hashes.get("md5") or "").lower()
            fid = str(it.get("ID") or "")
            rel = str(it.get("Path") or "").strip("/")
            if not md5 or not fid or not rel:
                continue
            out.append(
                {
                    "path": rel,
                    "size": int(it.get("Size") or 0),
                    "md5": md5,
                    "sha256": str(hashes.get("sha256") or "").lower(),
                    "id": fid,
                    "mod_time": str(it.get("ModTime") or ""),
                }
            )
        return out, None

    def copy_single_file(self, local_file: Path, remote_file_path: str) -> CommandResult:
        args = [
            "copyto",
            str(local_file),
            remote_file_path,
            *self._base_flags(),
        ]
        return self._run(args, timeout=300)

    def _control_plane_target_and_flags(self) -> tuple[str, list[str]]:
        if self.cfg.control_plane_folder_id:
            return f"{self.cfg.remote}:", ["--drive-root-folder-id", self.cfg.control_plane_folder_id]
        return self.cfg.control_plane_remote_path(), []

    def publish_control_plane_core(self, local_reports_dir: Path) -> CommandResult:
        """Fast publish of lightweight Control Plane reports (<= 2 MiB) so status is always fresh."""
        dest, root_flags = self._control_plane_target_and_flags()
        args = [
            "copy",
            str(local_reports_dir),
            dest,
            "--max-size",
            "2M",
            "--checksum",
            *root_flags,
            *self._base_flags(),
        ]
        return self._run(args, timeout=300)

    def _flags_with_overrides(self, overrides: dict[str, str]) -> list[str]:
        """Return _base_flags() with the values of selected `--flag value` pairs replaced."""
        flags = list(self._base_flags())
        for idx, token in enumerate(flags[:-1]):
            if token in overrides:
                flags[idx + 1] = overrides[token]
        return flags

    def lsjson_control_plane_hashes(self) -> tuple[dict[str, dict[str, Any]], str | None]:
        """List files directly in the Control Plane folder with MD5 (one API listing).

        Returns ({name: {"md5", "size", "id"}}, error_or_None).
        """
        dest, root_flags = self._control_plane_target_and_flags()
        args = [
            "lsjson",
            dest,
            "--files-only",
            "--hash",
            *root_flags,
            "--ca-cert",
            self.cfg.ca_cert,
            "--tpslimit",
            str(self.cfg.tpslimit),
            "--retries",
            "3",
            "--low-level-retries",
            str(self.cfg.low_level_retries),
        ]
        res = self._run(args, timeout=180)
        if res.returncode != 0:
            return {}, res.stderr.strip()[-300:] or f"rc={res.returncode}"
        if not res.stdout.strip():
            return {}, None
        try:
            entries = json.loads(res.stdout)
        except json.JSONDecodeError as exc:
            return {}, f"json_error:{exc}"
        out: dict[str, dict[str, Any]] = {}
        for it in entries:
            name = str(it.get("Name") or it.get("Path") or "").strip("/")
            if not name:
                continue
            hashes = it.get("Hashes") or {}
            out[name] = {
                "md5": str(hashes.get("md5") or "").lower(),
                "size": int(it.get("Size") or 0),
                "id": str(it.get("ID") or ""),
            }
        return out, None

    def publish_control_plane_file(
        self, local_file: Path, timeout: int = 900, chunk_size: str = "64M"
    ) -> CommandResult:
        """Upload ONE heavy Control Plane file with `copyto`, transfers 1, large chunks, bounded timeout.

        A 64M chunk means files under 64 MiB go up as a single resumable chunk, which minimises
        the number of Drive API transactions (the scarce resource under the shared OAuth client).
        """
        dest, root_flags = self._control_plane_target_and_flags()
        remote_file = f"{dest}{local_file.name}" if dest.endswith(":") else f"{dest}/{local_file.name}"
        args = [
            "copyto",
            str(local_file),
            remote_file,
            "--checksum",
            *root_flags,
            *self._flags_with_overrides(
                {"--transfers": "1", "--drive-chunk-size": chunk_size, "--retries": "2"}
            ),
        ]
        return self._run(args, timeout=timeout)

    def publish_control_plane_heavy(self, local_reports_dir: Path) -> CommandResult:
        """Legacy bulk publish of heavy Control Plane atlases/ledgers (> 2 MiB).

        The engine now uses lsjson_control_plane_hashes + publish_control_plane_file (gated,
        per-file, md5-skipping); this is kept for manual/CLI use.
        """
        dest, root_flags = self._control_plane_target_and_flags()
        base_single = [
            flag
            for flag in self._base_flags()
        ]
        # Override --transfers to 1 so slow uplinks don't split bandwidth across multiple huge files
        for idx, token in enumerate(base_single):
            if token == "--transfers" and idx + 1 < len(base_single):
                base_single[idx + 1] = "1"
                break
        args = [
            "copy",
            str(local_reports_dir),
            dest,
            "--min-size",
            "2M",
            "--checksum",
            *root_flags,
            *base_single,
        ]
        return self._run(args, timeout=max(self.cfg.timeout_seconds, 1800))

    def publish_control_plane(self, local_reports_dir: Path) -> CommandResult:
        """Two-phase Control Plane publish: lightweight core reports first, then heavy atlases."""
        core_res = self.publish_control_plane_core(local_reports_dir)
        if core_res.returncode != 0:
            return core_res
        return self.publish_control_plane_heavy(local_reports_dir)

    def publish_bronze_pack(self, local_bronze_dir: Path, date_str: str) -> CommandResult:
        dest = self.cfg.bronze_remote_path(date_str)
        args = [
            "copy",
            str(local_bronze_dir),
            dest,
            "--checksum",
            *self._base_flags(),
        ]
        return self._run(args, timeout=300)

    def lsjson_control_plane_readback(self) -> list[dict[str, Any]]:
        if self.cfg.control_plane_folder_id:
            args = [
                "lsjson",
                f"{self.cfg.remote}:",
                "--drive-root-folder-id",
                self.cfg.control_plane_folder_id,
                "--files-only",
                "--ca-cert",
                self.cfg.ca_cert,
                "--retries",
                "3",
                "--low-level-retries",
                str(self.cfg.low_level_retries),
            ]
        else:
            dest = self.cfg.control_plane_remote_path()
            args = [
                "lsjson",
                dest,
                "--files-only",
                "--ca-cert",
                self.cfg.ca_cert,
                "--retries",
                "3",
                "--low-level-retries",
                str(self.cfg.low_level_retries),
            ]
        res = self._run(args, timeout=120)
        if res.returncode != 0 or not res.stdout.strip():
            return []
        try:
            entries = json.loads(res.stdout)
        except json.JSONDecodeError:
            return []
        return [
            {
                "ID": str(it.get("ID") or ""),
                "IsDir": bool(it.get("IsDir", False)),
                "MimeType": str(it.get("MimeType") or ""),
                "ModTime": str(it.get("ModTime") or ""),
                "Name": str(it.get("Name") or ""),
                "Path": str(it.get("Path") or ""),
                "Size": int(it.get("Size") or 0),
            }
            for it in entries
        ]

    def verify_remote_file_live(
        self, drive_rel_path: str, is_full_drive_path: bool = False
    ) -> dict[str, Any] | None:
        """Live probe of one exact remote file on Google Drive (for pre-Trash safety gate)."""
        extra_flags: list[str] = []
        if is_full_drive_path:
            remote_full = f"{self.cfg.remote}:{drive_rel_path.strip('/')}"
        else:
            remote_full, extra_flags = self._archive_target_and_flags(drive_rel_path)
        args = [
            "lsjson",
            remote_full,
            "--files-only",
            "--hash",
            *extra_flags,
            "--ca-cert",
            self.cfg.ca_cert,
            "--retries",
            "3",
            "--low-level-retries",
            str(self.cfg.low_level_retries),
        ]
        res = self._run(args, timeout=120)
        if res.returncode != 0 or not res.stdout.strip():
            return None
        try:
            entries = json.loads(res.stdout)
        except json.JSONDecodeError:
            return None
        if not entries:
            return None
        item = entries[0]
        hashes = item.get("Hashes") or {}
        return {
            "id": str(item.get("ID") or ""),
            "size": int(item.get("Size") or 0),
            "md5": str(hashes.get("md5") or "").lower(),
            "sha256": str(hashes.get("sha256") or "").lower(),
        }
