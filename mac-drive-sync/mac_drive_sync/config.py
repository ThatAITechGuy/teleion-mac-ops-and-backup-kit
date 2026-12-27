"""Configuration loading, validation, and disk health utilities (v2.0)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SourceConfig:
    name: str
    label: str
    local_path: Path
    drive_subdir: str
    priority: int
    category: str
    pillar: str = "99_COLD_ARCHIVES_AND_HOST_BACKUPS"
    recursive: bool = True
    exclude_rel_prefixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class RcloneConfig:
    binary: str
    remote: str
    archive_root: str
    control_plane_root: str
    control_plane_top: str
    bronze_landing_root: str
    versions_subdir: str
    ca_cert: str
    archive_root_folder_id: str = ""
    control_plane_folder_id: str = ""
    transfers: int = 2
    checkers: int = 4
    tpslimit: int = 2
    tpslimit_burst: int = 4
    drive_chunk_size: str = "32M"
    retries: int = 5
    low_level_retries: int = 20
    timeout_seconds: int = 900

    def archive_remote_path(self, subdir: str = "") -> str:
        base = f"{self.remote}:{self.archive_root.strip('/')}"
        clean = subdir.strip("/")
        return f"{base}/{clean}" if clean else base

    def control_plane_remote_path(self, subdir: str = "") -> str:
        base = f"{self.remote}:{self.control_plane_root.strip('/')}"
        clean = subdir.strip("/")
        return f"{base}/{clean}" if clean else base

    def control_plane_top_path(self, subdir: str = "") -> str:
        base = f"{self.remote}:{self.control_plane_top.strip('/')}"
        clean = subdir.strip("/")
        return f"{base}/{clean}" if clean else base

    def bronze_remote_path(self, subdir: str = "") -> str:
        base = f"{self.remote}:{self.bronze_landing_root.strip('/')}"
        clean = subdir.strip("/")
        return f"{base}/{clean}" if clean else base

    def backup_dir_remote_path(self, date_str: str, run_id: str, subdir: str = "") -> str:
        base = f"{self.remote}:{self.archive_root.strip('/')}/{self.versions_subdir.strip('/')}/{date_str}/{run_id}"
        clean = subdir.strip("/")
        return f"{base}/{clean}" if clean else base


@dataclass(frozen=True)
class LimitsConfig:
    max_files_per_run: int = 150
    max_bytes_per_run: int = 350 * 1024 * 1024
    max_files_per_batch: int = 25
    max_bytes_per_batch: int = 100 * 1024 * 1024
    small_file_priority_threshold_bytes: int = 25 * 1024 * 1024
    min_free_disk_gb: float = 3.0
    max_log_files: int = 25
    reclaim_cold_min_bytes: int = 25 * 1024 * 1024
    reclaim_cold_min_age_days: int = 5
    secret_scan_max_bytes: int = 2 * 1024 * 1024
    summary_excerpt_bytes: int = 4096


@dataclass(frozen=True)
class AppConfig:
    version: str
    host_name: str
    state_dir: Path
    rclone: RcloneConfig
    limits: LimitsConfig
    global_exclude_dir_names: frozenset[str]
    global_exclude_file_patterns: tuple[str, ...]
    sensitive_dir_names: frozenset[str]
    sensitive_file_patterns: tuple[str, ...]
    sources: tuple[SourceConfig, ...]
    remote_dedup_roots: tuple[str, ...] = ()
    agent_export_sources: dict[str, Any] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.state_dir / "catalog.sqlite"

    @property
    def status_path(self) -> Path:
        return self.state_dir / "STATUS.json"

    @property
    def pause_path(self) -> Path:
        return self.state_dir / "PAUSE"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / "sync.lock"

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"

    @property
    def reports_dir(self) -> Path:
        return self.state_dir / "reports"

    @property
    def bronze_dir(self) -> Path:
        return self.state_dir / "bronze_pack"

    @property
    def staging_guides_dir(self) -> Path:
        return self.state_dir / "staging_guides"

    @property
    def agent_exports_dir(self) -> Path:
        return self.state_dir / "agent_exports"

    @property
    def git_rescue_bundles_dir(self) -> Path:
        return self.state_dir / "git_rescue_bundles"

    def ensure_state_dirs(self) -> None:
        for d in (
            self.state_dir,
            self.logs_dir,
            self.reports_dir,
            self.bronze_dir,
            self.staging_guides_dir,
            self.agent_exports_dir,
            self.git_rescue_bundles_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


def load_config(config_path: str | Path) -> AppConfig:
    path = Path(config_path).expanduser().resolve()
    raw = json.loads(path.read_text(encoding="utf-8"))

    rc_raw = raw["rclone"]
    cp_root = rc_raw["control_plane_root"].strip("/")
    cp_top = rc_raw.get("control_plane_top", cp_root.split("/")[0] if "/" in cp_root else cp_root)
    rclone = RcloneConfig(
        binary=rc_raw.get("binary", "rclone"),
        remote=rc_raw["remote"],
        archive_root=rc_raw["archive_root"],
        control_plane_root=cp_root,
        control_plane_top=cp_top,
        bronze_landing_root=rc_raw.get(
            "bronze_landing_root",
            "Teleion Labs/Data Architecture (Medallion)/01 Bronze - Landing Zones (per account)/macbook-air-sync",
        ),
        versions_subdir=rc_raw.get("versions_subdir", "_versions"),
        ca_cert=rc_raw.get("ca_cert", "/etc/ssl/cert.pem"),
        archive_root_folder_id=str(rc_raw.get("archive_root_folder_id", "")),
        control_plane_folder_id=str(rc_raw.get("control_plane_folder_id", "")),
        transfers=int(rc_raw.get("transfers", 2)),
        checkers=int(rc_raw.get("checkers", 4)),
        tpslimit=int(rc_raw.get("tpslimit", 2)),
        tpslimit_burst=int(rc_raw.get("tpslimit_burst", 4)),
        drive_chunk_size=str(rc_raw.get("drive_chunk_size", "32M")),
        retries=int(rc_raw.get("retries", 5)),
        low_level_retries=int(rc_raw.get("low_level_retries", 20)),
        timeout_seconds=int(rc_raw.get("timeout_seconds", 900)),
    )

    lim_raw = raw.get("limits", {})
    limits = LimitsConfig(
        max_files_per_run=int(lim_raw.get("max_files_per_run", 150)),
        max_bytes_per_run=int(lim_raw.get("max_bytes_per_run", 350 * 1024 * 1024)),
        max_files_per_batch=int(lim_raw.get("max_files_per_batch", 25)),
        max_bytes_per_batch=int(lim_raw.get("max_bytes_per_batch", 100 * 1024 * 1024)),
        small_file_priority_threshold_bytes=int(
            lim_raw.get("small_file_priority_threshold_bytes", 25 * 1024 * 1024)
        ),
        min_free_disk_gb=float(lim_raw.get("min_free_disk_gb", 3.0)),
        max_log_files=int(lim_raw.get("max_log_files", 25)),
        reclaim_cold_min_bytes=int(lim_raw.get("reclaim_cold_min_bytes", 25 * 1024 * 1024)),
        reclaim_cold_min_age_days=int(lim_raw.get("reclaim_cold_min_age_days", 5)),
        secret_scan_max_bytes=int(lim_raw.get("secret_scan_max_bytes", 2 * 1024 * 1024)),
        summary_excerpt_bytes=int(lim_raw.get("summary_excerpt_bytes", 4096)),
    )

    sources = tuple(
        sorted(
            (
                SourceConfig(
                    name=s["name"],
                    label=s.get("label", s["name"]),
                    local_path=Path(os.path.expanduser(s["local_path"])),
                    drive_subdir=s["drive_subdir"].strip("/"),
                    priority=int(s.get("priority", 50)),
                    category=s.get("category", "general"),
                    pillar=s.get("pillar", "99_COLD_ARCHIVES_AND_HOST_BACKUPS"),
                    recursive=bool(s.get("recursive", True)),
                    exclude_rel_prefixes=tuple(
                        p.strip("/") for p in s.get("exclude_rel_prefixes", [])
                    ),
                )
                for s in raw["sources"]
            ),
            key=lambda s: (s.priority, s.name),
        )
    )

    return AppConfig(
        version=str(raw.get("version", "2.0.0")),
        host_name=str(raw.get("host_name", "localhost")),
        state_dir=Path(os.path.expanduser(raw["state_dir"])),
        rclone=rclone,
        limits=limits,
        global_exclude_dir_names=frozenset(raw.get("global_exclude_dir_names", [])),
        global_exclude_file_patterns=tuple(raw.get("global_exclude_file_patterns", [])),
        sensitive_dir_names=frozenset(raw.get("sensitive_dir_names", [])),
        sensitive_file_patterns=tuple(raw.get("sensitive_file_patterns", [])),
        sources=sources,
        remote_dedup_roots=tuple(raw.get("remote_dedup_roots", [])),
        agent_export_sources=dict(raw.get("agent_export_sources", {})),
    )


def get_disk_status(path: str | Path = "/Users/taylor") -> dict[str, Any]:
    target = Path(path)
    if not target.exists():
        target = Path("/")
    usage = shutil.disk_usage(target)
    gb = 1024**3
    pct_used = round((usage.used / usage.total) * 100.0, 2) if usage.total else 0.0
    return {
        "mount_probe": str(target),
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "total_gb": round(usage.total / gb, 2),
        "used_gb": round(usage.used / gb, 2),
        "free_gb": round(usage.free / gb, 2),
        "percent_used": pct_used,
    }


def format_bytes(num_bytes: int | float | None) -> str:
    if num_bytes is None:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(value) < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TiB"
