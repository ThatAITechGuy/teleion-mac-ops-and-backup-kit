#!/usr/bin/env python3
"""Incremental, zero-LLM Tier 1 local Org Brain indexer for ~/.teleion-local-brain/.

Reads strictly local/private operational metadata (recovery archive manifests,
master social/video inventory, and recent ~/projects/ documentation) and emits
Intel-compatible JSONL shelves readable by intel_local.py.

Privacy guarantee:
- Pure standard-library Python. Zero network calls. Zero LLM calls.
- Output stays strictly inside ~/.teleion-local-brain/ (never submitted publicly).
- Skips restricted vaults, credential directories, and secret files.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOME = Path.home()
DEFAULT_SHELF = HOME / ".teleion-local-brain"
ARCHIVE_ROOT = HOME / "Session-Recovery-Archive-2026-12-27"
MANIFESTS_DIR = ARCHIVE_ROOT / "06_MANIFESTS"
MASTER_INVENTORY = ARCHIVE_ROOT / "05_COPIED_KEY_ARTIFACTS" / "agy_d1ef0306" / "social_video_content_master_inventory.md"
PROJECTS_DIR = HOME / "projects"
PUBLISH_NOTES = PROJECTS_DIR / "teleion-generation" / "atlas" / "week" / "publish" / "NOTES.md"
NIGHT_RELAY_CREDITS = HOME / "Movies" / "Night Relay" / "Hour Editions" / "Credits.html"

STATE_FILE_NAME = ".indexer_state.json"
MAX_TEXT_CHARS = 3500

FORBIDDEN_PATH_PARTS = {
    ".config",
    ".ssh",
    ".gnupg",
    "Private",
    "06_ENCRYPTED_PROFILES_AND_SECRETS",
    "08_RESTRICTED_VAULT_DO_NOT_INDEX",
    "private_documents_vault",
}

DOMAIN_TAGS = {
    "CAT-SOC": ("facebook", "youtube", "bluesky", "pinterest", "tiktok", "muse", "social", "group", "persona", "postiz"),
    "CAT-VID": ("video", "mp4", "film", "ffmpeg", "cinema", "phonk", "shorts", "reels", "hour edition", "parallax", "nightline"),
    "CAT-3DG": ("blender", "three.js", "godot", "shader", "3d", "metal", "mujoco", "mesh", "gaussian", "voxel"),
    "CAT-CNT": ("beehiiv", "newsletter", "prompt", "script", "caption", "hook", "story atlas", "ofw"),
    "CAT-IMG": ("tensorart", "image", "cover", "thumbnail", "brand kit", "nano banana"),
    "CAT-AUD": ("tts", "kokoro", "elevenlabs", "deepgram", "lufs", "audio", "ace-step", "music"),
    "CAT-QA": ("grading desk", "ypp", "monetization", "policy", "compliance", "audit", "qa", "verification"),
    "CAT-INF": ("rclone", "gdrive", "s3", "sync", "backup", "colab", "disk", "intel.teleionlabs.com", "mcp"),
}


def file_sig(path: Path) -> list[int] | None:
    try:
        st = path.stat()
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def stable_id(prefix: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"priv-{prefix}-{digest}"


def atomic_write_jsonl(dest: Path, records: list[dict[str, Any]]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.replace(dest)


def atomic_write_json(dest: Path, data: Any) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(dest)


def detect_domain_labels(text: str) -> list[str]:
    low = text.lower()
    out = [tag for tag, kws in DOMAIN_TAGS.items() if any(kw in low for kw in kws)]
    return out[:6]


def clean_whitespace(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    s = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(s) > limit:
        s = s[: limit - 3].rstrip() + "..."
    return s


def today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def index_sessions(src: Path) -> list[dict[str, Any]]:
    data = json.loads(src.read_text(encoding="utf-8"))
    bits: list[dict[str, Any]] = []
    for row in data:
        code = row.get("code", "UNKNOWN")
        name = row.get("name", "")
        platform = row.get("platform", "")
        status = row.get("last_turn_status", "")
        err = (row.get("last_turn_error") or "")[:240]
        tokens = row.get("tokens_used", 0)
        text_parts = [
            f"Session {code} ({platform}, id={row.get('id')}) titled '{name}'.",
            f"Window: {row.get('window')}. Created: {row.get('created_at')}. Updated: {row.get('updated_at')}.",
            f"Status: {status}. Turns: {row.get('total_turns')}, prompts (24h/total): {row.get('user_prompts_24h')}/{row.get('user_prompts_total')}, tool calls: {row.get('tool_calls_captured')}, subagents: {row.get('subagents_24h')}.",
            f"Tokens used: {tokens:,}. Rollout size: {row.get('rollout_size_mb')} MB. Output archive: {row.get('output_dir')}.",
        ]
        if err:
            text_parts.append(f"Last error snippet: {err}")
        full_text = " ".join(text_parts)
        labels = sorted(set(["recovery-archive", platform, code.lower(), status.lower()] + detect_domain_labels(full_text + " " + str(row.get("output_dir", "")))))[:12]
        bits.append({
            "id": stable_id("sess", code),
            "title": f"Session {code}: {name}"[:140],
            "short": f"{platform.upper()} session {code} ({status}, {row.get('tool_calls_captured')} tool calls, {tokens:,} tok)"[:140],
            "text": clean_whitespace(full_text),
            "kind": "session",
            "topic": "recovery-sessions",
            "level": 95,
            "at": today_iso(),
            "labels": labels,
            "other_names": [code, str(row.get("id", ""))[:12], name],
            "asked_as": [
                f"what happened in {code}",
                f"status of {code} {name}",
                f"where is the archive for {code}",
            ],
            "attributes": {
                "visibility": "private-local-only",
                "code": code,
                "platform": platform,
                "session_id": row.get("id"),
                "last_turn_status": status,
                "tokens_used": tokens,
                "rollout_size_mb": row.get("rollout_size_mb"),
                "output_dir": row.get("output_dir"),
            },
        })
    return bits


def index_work_items(src: Path) -> list[dict[str, Any]]:
    data = json.loads(src.read_text(encoding="utf-8"))
    bits: list[dict[str, Any]] = []

    alerts = data.get("system_alerts", {})
    if alerts:
        bits.append({
            "id": stable_id("alert", "system_alerts_20261227"),
            "title": "System Alerts Snapshot (2026-12-27): Disk, Codex Quota, rclone gdrive, Colab",
            "short": f"Disk {alerts.get('disk_free_gib')} GiB free ({alerts.get('disk_capacity_pct')}%), Codex quota until Jan 2, Colab {alerts.get('colab_compute_units_available')} CU",
            "text": clean_whitespace(
                f"Recovery snapshot generated {data.get('generated_at_est')}. "
                f"Disk free: {alerts.get('disk_free_gib')} GiB ({alerts.get('disk_capacity_pct')}% full) on {alerts.get('ram_gb')} GB RAM Mac. "
                f"Codex quota: {alerts.get('codex_quota_status')}. "
                f"rclone gdrive blocker: {alerts.get('rclone_gdrive_blocker')}. "
                f"Google Colab available: {alerts.get('colab_compute_units_available')} compute units across {', '.join(alerts.get('colab_eligible_accelerators', []))}."
            ),
            "kind": "alert",
            "topic": "system-health",
            "level": 95,
            "at": today_iso(),
            "labels": ["system-alerts", "disk-space", "rclone", "colab", "codex-quota", "CAT-INF"],
            "asked_as": [
                "how much disk space is left",
                "when does codex quota reset",
                "how many colab compute units do we have",
                "why is rclone gdrive failing",
            ],
            "attributes": {"visibility": "private-local-only", **alerts},
        })

    for win in data.get("hidden_completed_deliverables", []):
        wid = win.get("id", "WIN")
        title = win.get("title", "")
        text = (
            f"Hidden completed deliverable {wid} from {win.get('session')} ({win.get('workstream')}): {title}. "
            f"Completed at {win.get('completed_at_est')}. Path: {win.get('path')}."
        )
        if "size_mb" in win:
            text += f" Size: {win['size_mb']} MB."
        if "file_count" in win:
            text += f" File count: {win['file_count']}."
        bits.append({
            "id": stable_id("win", wid),
            "title": f"{wid} ({win.get('workstream')}): {title}"[:140],
            "short": f"Completed {win.get('completed_at_est')} by {win.get('session')} at {win.get('path')}"[:140],
            "text": clean_whitespace(text),
            "kind": "deliverable",
            "topic": f"workstream-{str(win.get('workstream', '')).lower()}",
            "level": 95,
            "at": today_iso(),
            "labels": sorted(set(["completed-win", str(win.get("workstream", "")).lower(), str(win.get("session", "")).lower()] + detect_domain_labels(text)))[:12],
            "asked_as": [f"what did {win.get('session')} finish", f"where is {title[:60]}"],
            "attributes": {"visibility": "private-local-only", **win},
        })

    for wi in data.get("work_items", []):
        wid = wi.get("id", "WI")
        ws = wi.get("workstream", "")
        title = wi.get("title", "")
        paths = wi.get("paths", [])
        sessions = wi.get("sessions", [])
        text = (
            f"Work item {wid} ({ws}, Priority {wi.get('priority')}, Status: {wi.get('status')}, Deadline: {wi.get('deadline')}). "
            f"Title: {title}. Source sessions: {', '.join(sessions)}. "
            f"Next action: {wi.get('next_action')}. "
            f"Owned paths: {', '.join(paths)}."
        )
        labels = sorted(set([wid.lower(), ws.lower(), str(wi.get("priority", "")).lower(), str(wi.get("status", "")).lower()] + detect_domain_labels(text)))[:12]
        bits.append({
            "id": stable_id("wi", wid),
            "title": f"{wid} [{wi.get('priority')}/{ws}]: {title}"[:140],
            "short": f"{wi.get('status')} | due {wi.get('deadline')} | {wi.get('next_action', '')}"[:140],
            "text": clean_whitespace(text),
            "kind": "work_item",
            "topic": f"workstream-{ws.lower()}",
            "level": 95,
            "at": today_iso(),
            "other_names": [wid, ws, *sessions],
            "labels": labels,
            "asked_as": [
                f"what is next for {ws}",
                f"status of {wid}",
                f"what is blocking {title[:55]}",
            ],
            "attributes": {
                "visibility": "private-local-only",
                "work_item_id": wid,
                "workstream": ws,
                "priority": wi.get("priority"),
                "status": wi.get("status"),
                "deadline": wi.get("deadline"),
                "sessions": sessions,
                "paths": paths,
            },
        })
    return bits


def index_deliverables(src: Path) -> list[dict[str, Any]]:
    data = json.loads(src.read_text(encoding="utf-8"))
    bits: list[dict[str, Any]] = []
    for ws in data.get("workspaces", []):
        p = ws.get("path", "")
        name = Path(p).name or p
        size_mb = round((ws.get("size_bytes") or 0) / (1024 * 1024), 2)
        fc = ws.get("file_count")
        mtime = ws.get("latest_mtime") or ws.get("mtime") or ""
        text = (
            f"On-disk {ws.get('kind', 'path')} deliverable at {p}. "
            f"Exists: {ws.get('exists')}. Size: {size_mb} MB"
            + (f", file count: {fc:,}" if fc is not None else "")
            + f". Latest mtime: {mtime}."
        )
        bits.append({
            "id": stable_id("disk", p),
            "title": f"Workspace Deliverable: {name}"[:140],
            "short": f"{size_mb} MB ({ws.get('kind')}) at {p}"[:140],
            "text": clean_whitespace(text),
            "kind": "workspace",
            "topic": "on-disk-deliverables",
            "level": 90,
            "at": today_iso(),
            "labels": sorted(set(["on-disk", str(ws.get("kind", "")), name.lower()] + detect_domain_labels(text)))[:12],
            "other_names": [name, p],
            "asked_as": [f"where is {name} on disk", f"how big is {name}"],
            "attributes": {
                "visibility": "private-local-only",
                "path": p,
                "size_bytes": ws.get("size_bytes"),
                "size_mb": size_mb,
                "file_count": fc,
                "latest_mtime": mtime,
            },
        })

    buckets: dict[str, list[dict[str, Any]]] = {}
    for art in data.get("copied_compact_artifacts", []):
        buckets.setdefault(art.get("bucket", "misc"), []).append(art)
    for bucket, items in sorted(buckets.items()):
        names = [Path(x["source"]).name for x in items]
        total_kb = round(sum(x.get("size", 0) for x in items) / 1024, 1)
        lines = [f"- {Path(x['source']).name} ({x.get('size', 0):,} B) -> {x.get('copied_to')}" for x in items]
        text = f"Recovery archive artifact bucket '{bucket}' ({len(items)} files, {total_kb} KB total):\n" + "\n".join(lines)
        bits.append({
            "id": stable_id("bucket", bucket),
            "title": f"Archived Key Artifacts Bucket: {bucket}"[:140],
            "short": f"{len(items)} preserved files ({total_kb} KB): {', '.join(names[:4])}"[:140],
            "text": clean_whitespace(text),
            "kind": "artifact_bucket",
            "topic": "recovery-artifacts",
            "level": 90,
            "at": today_iso(),
            "labels": sorted(set(["artifact-bucket", bucket.lower()] + detect_domain_labels(text)))[:12],
            "other_names": [bucket, *names[:6]],
            "asked_as": [f"where are copied artifacts for {bucket}", f"find files in {bucket}"],
            "attributes": {
                "visibility": "private-local-only",
                "bucket": bucket,
                "file_count": len(items),
                "total_kb": total_kb,
            },
        })
    return bits


def index_master_inventory(src: Path) -> list[dict[str, Any]]:
    raw = src.read_text(encoding="utf-8", errors="replace")
    # Split on level-2 or level-3 markdown headings while preserving hierarchy
    lines = raw.splitlines()
    sections: list[tuple[str, str, list[str]]] = []
    current_h2 = "Overview"
    current_title = "Master Social, Video & Content Inventory — Executive Overview"
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if len(body) >= 80:
            sections.append((current_h2, current_title, buf.copy()))

    for line in lines:
        if line.startswith("## "):
            flush()
            current_h2 = line[3:].strip()
            current_title = current_h2
            buf = [line]
        elif line.startswith("### "):
            flush()
            sub = line[4:].strip()
            current_title = f"{current_h2} — {sub}"
            buf = [line]
        else:
            buf.append(line)
    flush()

    bits: list[dict[str, Any]] = []
    for idx, (h2, title, chunk_lines) in enumerate(sections, 1):
        body = clean_whitespace("\n".join(chunk_lines), limit=MAX_TEXT_CHARS)
        labels = sorted(set(["master-inventory", "agy-01"] + detect_domain_labels(title + " " + body)))[:12]
        # Build targeted asked_as queries from headings and domain anchors
        asked = [
            f"what does the master inventory say about {title.lower()[:70]}",
        ]
        low = (title + " " + body).lower()
        if "youtube" in low:
            asked.extend(["youtube ypp feb 2027 deadline", "legacy youtube channels subscribers", "grading desk unapproved posts"])
        if "facebook" in low:
            asked.extend(["how many facebook groups do we have", "tyler jackey jena facebook persona status"])
        if "beehiiv" in low or "newsletter" in low:
            asked.extend(["luxeprompting beehiiv open rate", "ofwjobs newsletter status"])
        if "credit" in low or "minimax" in low or "tech stack" in low:
            asked.extend(["startup compute credits total", "minimax commercial license blocker"])
        if "tensorart" in low or "prompt vault" in low:
            asked.extend(["tensorart owned image count", "chatgpt prompt vault 16"])
        if "bottleneck" in low or "roadmap" in low:
            asked.extend(["top operational bottlenecks", "recommended roadmap priorities"])

        bits.append({
            "id": stable_id("inv", f"{idx}:{title}"),
            "title": f"Master Inventory: {title}"[:140],
            "short": f"Section {idx} of social_video_content_master_inventory.md ({h2})"[:140],
            "text": body,
            "kind": "inventory",
            "topic": "social-video-ecosystem",
            "level": 92,
            "at": "2026-12-25",
            "labels": labels,
            "asked_as": list(dict.fromkeys(asked))[:10],
            "attributes": {
                "visibility": "private-local-only",
                "source_file": str(src),
                "section_index": idx,
                "section_h2": h2,
            },
        })
    return bits


def strip_html(raw: str) -> str:
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def discover_project_docs() -> list[Path]:
    docs: list[Path] = []
    if PROJECTS_DIR.exists():
        for child in sorted(PROJECTS_DIR.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if any(part in FORBIDDEN_PATH_PARTS for part in child.parts):
                continue
            for fname in ("README.md", "RUNBOOK.md", "Guide.md", "RECIPE_BOOK.md", "YOUTUBE_FEB2027_UNBLOCK_PLAYBOOK.md", "live_gap_audit_20261227.md"):
                cand = child / fname
                if cand.is_file():
                    docs.append(cand)
    for extra in (PUBLISH_NOTES, NIGHT_RELAY_CREDITS):
        if extra.is_file():
            docs.append(extra)
    return docs


def index_project_docs(docs: list[Path]) -> list[dict[str, Any]]:
    bits: list[dict[str, Any]] = []
    for p in docs:
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
            st = p.stat()
        except OSError:
            continue
        is_html = p.suffix.lower() == ".html"
        content = strip_html(raw) if is_html else raw
        # Extract first markdown H1 or fallback to project/file name
        h1 = ""
        if not is_html:
            m = re.search(r"^#\s+(.+)$", raw, flags=re.M)
            if m:
                h1 = m.group(1).strip()
        proj_name = p.parent.name
        if p == PUBLISH_NOTES:
            proj_name = "teleion-generation/publish"
        elif p == NIGHT_RELAY_CREDITS:
            proj_name = "Night Relay/Hour Editions"
        title = f"Project Doc ({proj_name}): {h1 or p.name}"[:140]
        headings = re.findall(r"^##+\s+(.+)$", raw, flags=re.M)[:8] if not is_html else []
        mtime_str = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
        summary_body = f"Path: {p}\nModified: {mtime_str} ({st.st_size:,} bytes).\n"
        if headings:
            summary_body += "Sections: " + " | ".join(headings) + "\n\n"
        summary_body += clean_whitespace(content, limit=2600)
        labels = sorted(set(["project-doc", proj_name.lower().replace(" ", "-"), p.stem.lower()] + detect_domain_labels(title + " " + summary_body)))[:12]
        bits.append({
            "id": stable_id("proj", str(p)),
            "title": title,
            "short": f"{proj_name}/{p.name} ({st.st_size:,} B, updated {mtime_str})"[:140],
            "text": clean_whitespace(summary_body, limit=MAX_TEXT_CHARS),
            "kind": "documentation",
            "topic": "local-projects",
            "level": 88,
            "at": mtime_str,
            "labels": labels,
            "other_names": [proj_name, p.name, h1] if h1 else [proj_name, p.name],
            "asked_as": [
                f"what is in {proj_name}",
                f"how does {proj_name} work",
                f"read {p.name} for {proj_name}",
            ],
            "attributes": {
                "visibility": "private-local-only",
                "path": str(p),
                "project": proj_name,
                "size_bytes": st.st_size,
                "modified": mtime_str,
            },
        })
    return bits


def run_indexer(shelf_dir: Path, force: bool = False) -> dict[str, Any]:
    shelf_dir.mkdir(parents=True, exist_ok=True)
    state_path = shelf_dir / STATE_FILE_NAME
    state: dict[str, Any] = {}
    if state_path.exists() and not force:
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except ValueError:
            state = {}

    shards = [
        ("01_sessions_inventory.jsonl", [MANIFESTS_DIR / "sessions_inventory.json"], lambda ps: index_sessions(ps[0])),
        ("02_work_items_and_wins.jsonl", [MANIFESTS_DIR / "all_work_items.json"], lambda ps: index_work_items(ps[0])),
        ("03_on_disk_deliverables.jsonl", [MANIFESTS_DIR / "on_disk_deliverables.json"], lambda ps: index_deliverables(ps[0])),
        ("04_social_video_master_inventory.jsonl", [MASTER_INVENTORY], lambda ps: index_master_inventory(ps[0])),
        ("05_local_projects_readmes.jsonl", discover_project_docs(), index_project_docs),
    ]

    summary: dict[str, Any] = {
        "indexed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "shelf_dir": str(shelf_dir),
        "rebuilt_shards": [],
        "skipped_unchanged_shards": [],
        "shard_counts": {},
        "missing_sources": [],
    }

    for out_name, src_paths, builder in shards:
        existing = [p for p in src_paths if p.exists()]
        missing = [str(p) for p in src_paths if not p.exists()]
        summary["missing_sources"].extend(missing)
        if not existing:
            continue
        sig_map = {str(p): file_sig(p) for p in existing}
        out_path = shelf_dir / out_name
        prev_sig = state.get("shards", {}).get(out_name, {}).get("sources")
        if not force and out_path.exists() and prev_sig == sig_map:
            prev_count = state["shards"][out_name].get("bits", 0)
            summary["skipped_unchanged_shards"].append(out_name)
            summary["shard_counts"][out_name] = prev_count
            continue

        bits = builder(existing)
        atomic_write_jsonl(out_path, bits)
        state.setdefault("shards", {})[out_name] = {
            "sources": sig_map,
            "bits": len(bits),
            "updated_at_utc": summary["indexed_at_utc"],
        }
        summary["rebuilt_shards"].append(out_name)
        summary["shard_counts"][out_name] = len(bits)

    state["last_run_utc"] = summary["indexed_at_utc"]
    atomic_write_json(state_path, state)
    summary["total_bits"] = sum(summary["shard_counts"].values())
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Incremental zero-LLM local indexer for ~/.teleion-local-brain/")
    parser.add_argument("--shelf", type=Path, default=DEFAULT_SHELF, help="Target private shelf directory")
    parser.add_argument("--force", action="store_true", help="Rebuild all JSONL shards regardless of mtime/size")
    args = parser.parse_args(argv)
    summary = run_indexer(args.shelf.expanduser(), force=args.force)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
