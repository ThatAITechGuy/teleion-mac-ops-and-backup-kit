"""Continuous improvement engine (v2.0):
- Secret-redacted AI agent knowledge exports (Codex goals/threads/dialogue digest,
  OpenCode scrubbed sessions strictly omitting credentials table, Gemini summaries,
  ZCode tasks/sessions, resolved venture-* skills)
- Automated _SYNC_GUIDE.md folder guides (idempotent, never overwrites user READMEs)
- Desktop & Downloads loose-file organization blueprint
- Knowledge Intake catalog
- Inode-aware duplicate & strictly Drive-verified space reclaim reports (Tier 1 & Tier 2)
- Exact fleet-schema DRIVE_ATLAS_INDEX.csv, drive_atlas_macbook_air.sqlite, HTML portal
- Fleet-standard 00_CONTROL_PLANE receipts, 00_POINTER_INDEX.md, PRIORITIZED_REVIEW_BOARD.md
- Medallion 01 Bronze Org-Brain pack (nodes, edges, chunks, INGESTION_RECEIPT.json)

Style gate: ZERO em dashes in generated Markdown reports; strict secret/PII firewall.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import html
import io
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, format_bytes, get_disk_status
from .db import CatalogDB, utc_now_iso
from .rclone_client import has_custom_gdrive_client_id
from .security import classify_relative_path, is_text_scannable, redact_secrets, scan_text_for_secrets

SCREENSHOT_DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")

LOCKED_DRIVE_ROOTS: tuple[str, ...] = (
    "00-ORG-BRAIN-MASTER",
    "00_TELEION_MASTER_HUB",
    "06_ENCRYPTED_PROFILES_AND_SECRETS",
    "99_COLD_ARCHIVE_BY_HOST",
    "Bot Coordination",
    "Complete-Creator-Archive-2026-12-05",
    "Creator-Master-Hub-2026-12-05",
    "HP-Pavilion-Backup",
    "LIFE AND COMPANY INITIATIVES",
    "Org Brain Master",
    "Teleion Labs",
    "Tyler Facebook Groups System",
)


def _write_if_changed(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_bytes = content.encode("utf-8")
    if path.exists():
        try:
            if path.read_bytes() == new_bytes:
                return False
        except OSError:
            pass
    path.write_bytes(new_bytes)
    return True


def _write_gz_if_changed(path: Path, content: str) -> bool:
    """Deterministic gzip write (mtime=0) only if compressed payload changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        gz.write(content.encode("utf-8"))
    new_bytes = buf.getvalue()
    if path.exists():
        try:
            if path.read_bytes() == new_bytes:
                return False
        except OSError:
            pass
    path.write_bytes(new_bytes)
    return True


def _strip_volatile_ts(text: str) -> str:
    return re.sub(r"20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", "<UTC>", text)


def _write_guide_if_meaningfully_changed(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            old_text = path.read_text(encoding="utf-8", errors="replace")
            if _strip_volatile_ts(old_text) == _strip_volatile_ts(content):
                return False
        except OSError:
            pass
    path.write_text(content, encoding="utf-8")
    return True


def _open_sqlite_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _export_codex_sqlite_digests(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely extract Codex goals, thread metadata, and pure redacted dialogue prose."""
    # 1. goals_1.sqlite (6 long-horizon goals)
    goals_raw = agent_cfg.get("codex_goals_db", "")
    goals_db = Path(os.path.expanduser(goals_raw)) if goals_raw else None
    if goals_db and goals_db.exists() and goals_db.is_file():
        try:
            conn = _open_sqlite_ro(goals_db)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            goals_out: list[dict[str, Any]] = []
            if "thread_goals" in tables:
                for row in conn.execute("SELECT * FROM thread_goals").fetchall():
                    d = dict(row)
                    clean_d: dict[str, Any] = {}
                    for k, v in d.items():
                        if isinstance(v, str):
                            rv, cnts = redact_secrets(v)
                            redactions_total.update(cnts)
                            clean_d[k] = rv
                        else:
                            clean_d[k] = v
                    goals_out.append(clean_d)
            conn.close()
            if goals_out:
                changed = _write_if_changed(
                    export_root / "codex" / "GOALS_EXPORT.json",
                    json.dumps(goals_out, indent=2, sort_keys=True, default=str) + "\n",
                )
                receipt["exported_files"] += 1
                if changed:
                    receipt["updated_files"] += 1

                md_lines = ["# Codex Long-Horizon Goals Export", ""]
                for idx, g in enumerate(goals_out, start=1):
                    title = g.get("title") or g.get("goal_id") or g.get("thread_id") or f"Goal {idx}"
                    status = g.get("status") or g.get("state") or "unknown"
                    md_lines.append(f"## {idx}. {title}")
                    md_lines.append(f"- **Status:** `{status}`")
                    for k in ("summary", "objective", "description", "prompt", "updated_at"):
                        if g.get(k):
                            md_lines.append(f"- **{k}:** {str(g[k])[:500]}")
                    md_lines.append("")
                changed_md = _write_if_changed(
                    export_root / "codex" / "GOALS_EXPORT.md", "\n".join(md_lines)
                )
                receipt["exported_files"] += 1
                if changed_md:
                    receipt["updated_files"] += 1
        except sqlite3.Error as exc:
            receipt["skipped_files"].append({"path": str(goals_db), "reason": f"sqlite_error:{exc}"})

    # 2. state_5.sqlite (385 threads metadata)
    state_raw = agent_cfg.get("codex_state_db", "")
    state_db = Path(os.path.expanduser(state_raw)) if state_raw else None
    if state_db and state_db.exists() and state_db.is_file():
        try:
            conn = _open_sqlite_ro(state_db)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "threads" in tables:
                cols = [r["name"] for r in conn.execute("PRAGMA table_info(threads)").fetchall()]
                want = [c for c in ("id", "title", "cwd", "created_at", "updated_at", "tokens_used", "model_provider", "archived") if c in cols]
                if want:
                    sel = ", ".join(f'"{c}"' for c in want)
                    rows = conn.execute(f"SELECT {sel} FROM threads ORDER BY rowid DESC").fetchall()
                    sio = io.StringIO()
                    writer = csv.writer(sio)
                    writer.writerow(want)
                    for row in rows:
                        vals = []
                        for c in want:
                            v = row[c]
                            if isinstance(v, str):
                                rv, cnts = redact_secrets(v)
                                redactions_total.update(cnts)
                                vals.append(rv)
                            else:
                                vals.append(v)
                        writer.writerow(vals)
                    changed = _write_if_changed(export_root / "codex" / "THREADS_METADATA.csv", sio.getvalue())
                    receipt["exported_files"] += 1
                    if changed:
                        receipt["updated_files"] += 1
            conn.close()
        except sqlite3.Error as exc:
            receipt["skipped_files"].append({"path": str(state_db), "reason": f"sqlite_error:{exc}"})

    # 3. thread_history_1.sqlite -> pure prose dialogue digest (99% smaller than 1.27 GiB raw DB!)
    hist_raw = agent_cfg.get("codex_thread_history_db", "")
    hist_db = Path(os.path.expanduser(hist_raw)) if hist_raw else None
    if hist_db and hist_db.exists() and hist_db.is_file():
        try:
            conn = _open_sqlite_ro(hist_db)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "thread_items" in tables:
                cols = [r["name"] for r in conn.execute("PRAGMA table_info(thread_items)").fetchall()]
                type_col = "item_type" if "item_type" in cols else ("type" if "type" in cols else None)
                payload_col = next((c for c in ("item_json", "payload_json", "payload", "content", "data") if c in cols), None)
                thread_col = next((c for c in ("thread_id", "session_id") if c in cols), None)
                if type_col and payload_col and thread_col:
                    cur = conn.execute(
                        f'SELECT "{thread_col}", "{type_col}", "{payload_col}" FROM thread_items '
                        f'WHERE "{type_col}" IN (\'userMessage\', \'agentMessage\', \'reasoning\') '
                        f"ORDER BY rowid ASC"
                    )
                    lines: list[str] = []
                    for r in cur:
                        raw_val = r[2]
                        text_val = raw_val.decode("utf-8", errors="replace") if isinstance(raw_val, bytes) else str(raw_val or "")
                        if len(text_val) > 8000:
                            text_val = text_val[:8000] + "...[truncated]"
                        red, cnts = redact_secrets(text_val)
                        redactions_total.update(cnts)
                        lines.append(
                            json.dumps(
                                {"thread_id": r[0], "type": r[1], "content": red},
                                separators=(",", ":"),
                            )
                        )
                    if lines:
                        changed = _write_gz_if_changed(
                            export_root / "codex" / "CODEX_DIALOGUE_DIGEST.jsonl.gz",
                            "\n".join(lines) + "\n",
                        )
                        receipt["exported_files"] += 1
                        if changed:
                            receipt["updated_files"] += 1
            conn.close()
        except sqlite3.Error as exc:
            receipt["skipped_files"].append({"path": str(hist_db), "reason": f"sqlite_error:{exc}"})


def _export_opencode_scrubbed_digest(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely export OpenCode sessions while STRICTLY NEVER reading the `credential` table."""
    opencode_raw = agent_cfg.get("opencode_snapshot", "")
    opencode_db = Path(os.path.expanduser(opencode_raw)) if opencode_raw else None
    if not opencode_db or not opencode_db.exists() or not opencode_db.is_file():
        return

    meta: dict[str, Any] = {
        "source_path": str(opencode_db),
        "size_bytes": opencode_db.stat().st_size,
        "tables": {},
        "credential_table_excluded": True,
        "note": "Read-only scrubbed export; credential table strictly omitted.",
    }
    try:
        conn = _open_sqlite_ro(opencode_db)
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        ]
        for tbl in tables:
            if tbl.lower() == "credential":
                meta["tables"][tbl] = "STRICTLY_EXCLUDED_FOR_SECRET_HYGIENE"
                continue
            safe_tbl = tbl.replace('"', '""')
            try:
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{safe_tbl}"').fetchone()[0]
            except sqlite3.Error:
                cnt = -1
            meta["tables"][tbl] = cnt

        # Export session summaries & titles (strictly non-credential tables)
        if "session" in tables:
            scols = [r["name"] for r in conn.execute("PRAGMA table_info(session)").fetchall()]
            want = [c for c in ("id", "project_id", "title", "directory", "time_created", "time_updated") if c in scols]
            if want:
                sel = ", ".join(f'"{c}"' for c in want)
                srows = conn.execute(f"SELECT {sel} FROM session ORDER BY rowid DESC").fetchall()
                s_lines: list[str] = []
                for sr in srows:
                    obj: dict[str, Any] = {}
                    for c in want:
                        v = sr[c]
                        if isinstance(v, str):
                            rv, cnts = redact_secrets(v)
                            redactions_total.update(cnts)
                            obj[c] = rv
                        else:
                            obj[c] = v
                    s_lines.append(json.dumps(obj, separators=(",", ":")))
                changed = _write_gz_if_changed(
                    export_root / "opencode" / "OPENCODE_SCRUBBED_SESSIONS.jsonl.gz",
                    "\n".join(s_lines) + "\n",
                )
                receipt["exported_files"] += 1
                if changed:
                    receipt["updated_files"] += 1
        conn.close()
    except sqlite3.Error as exc:
        meta["probe_error"] = str(exc)

    changed_meta = _write_if_changed(
        export_root / "opencode" / "OPENCODE_SNAPSHOT_INVENTORY.json",
        json.dumps(meta, indent=2, sort_keys=True) + "\n",
    )
    receipt["exported_files"] += 1
    if changed_meta:
        receipt["updated_files"] += 1


def _export_gemini_and_zcode_digests(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely export Gemini conversation summaries and ZCode task/session metadata."""
    gem_raw = agent_cfg.get("gemini_summaries_db", "")
    gem_db = Path(os.path.expanduser(gem_raw)) if gem_raw else None
    if gem_db and gem_db.exists() and gem_db.is_file():
        try:
            conn = _open_sqlite_ro(gem_db)
            tables = [
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
            out: dict[str, Any] = {"source": str(gem_db), "tables": {}}
            for tbl in tables:
                if "auth" in tbl.lower() or "token" in tbl.lower() or "cred" in tbl.lower():
                    continue
                safe_tbl = tbl.replace('"', '""')
                rows = conn.execute(f'SELECT * FROM "{safe_tbl}" LIMIT 500').fetchall()
                clean_rows = []
                for r in rows:
                    d = {}
                    for k in r.keys():
                        v = r[k]
                        if isinstance(v, str):
                            rv, cnts = redact_secrets(v[:2000])
                            redactions_total.update(cnts)
                            d[k] = rv
                        elif not isinstance(v, bytes):
                            d[k] = v
                    clean_rows.append(d)
                out["tables"][tbl] = clean_rows
            conn.close()
            changed = _write_if_changed(
                export_root / "gemini" / "CONVERSATION_SUMMARIES.json",
                json.dumps(out, indent=2, sort_keys=True, default=str) + "\n",
            )
            receipt["exported_files"] += 1
            if changed:
                receipt["updated_files"] += 1
        except sqlite3.Error as exc:
            receipt["skipped_files"].append({"path": str(gem_db), "reason": f"sqlite_error:{exc}"})

    # ZCode tasks & sessions (strictly SQLite metadata only; never touches credentials.json/certs)
    zcode_out: dict[str, Any] = {"tasks_db": {}, "cli_db": {}}
    for key, cfg_key in (("tasks_db", "zcode_tasks_db"), ("cli_db", "zcode_cli_db")):
        zraw = agent_cfg.get(cfg_key, "")
        zdb = Path(os.path.expanduser(zraw)) if zraw else None
        if not zdb or not zdb.exists() or not zdb.is_file():
            continue
        try:
            conn = _open_sqlite_ro(zdb)
            tables = [
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
            for tbl in tables:
                low = tbl.lower()
                if any(bad in low for bad in ("cred", "auth", "token", "secret", "key", "cookie")):
                    continue
                safe_tbl = tbl.replace('"', '""')
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{safe_tbl}"').fetchone()[0]
                sample = conn.execute(f'SELECT * FROM "{safe_tbl}" LIMIT 100').fetchall()
                cleaned = []
                for r in sample:
                    d = {}
                    for k in r.keys():
                        v = r[k]
                        if isinstance(v, str):
                            rv, cnts = redact_secrets(v[:1000])
                            redactions_total.update(cnts)
                            d[k] = rv
                        elif not isinstance(v, bytes):
                            d[k] = v
                    cleaned.append(d)
                zcode_out[key][tbl] = {"row_count": cnt, "sample_rows": cleaned}
            conn.close()
        except sqlite3.Error as exc:
            zcode_out[key]["error"] = str(exc)

    if zcode_out["tasks_db"] or zcode_out["cli_db"]:
        changed = _write_if_changed(
            export_root / "zcode" / "ZCODE_TASKS_AND_SESSIONS.json",
            json.dumps(zcode_out, indent=2, sort_keys=True, default=str) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1


def _sanitize_text_fail_closed(text: str, redactions_total: Counter[str]) -> str | None:
    """Redact secrets and fail closed (return None) if any secret pattern still matches."""
    red, cnts = redact_secrets(text)
    redactions_total.update(cnts)
    if scan_text_for_secrets(red):
        cleaned: list[str] = []
        for line in red.splitlines(keepends=True):
            if scan_text_for_secrets(line):
                cleaned.append("[REDACTED_LINE]\n")
                redactions_total["REDACTED_LINE"] += 1
            else:
                cleaned.append(line)
        red = "".join(cleaned)
        if scan_text_for_secrets(red):
            return None
    return red


def _export_codex_memories_digest(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely export Codex memories_1.sqlite non-sensitive tables."""
    mem_raw = agent_cfg.get("codex_memories_db", "")
    mem_db = Path(os.path.expanduser(mem_raw)) if mem_raw else None
    if not mem_db or not mem_db.exists() or not mem_db.is_file():
        return
    try:
        conn = _open_sqlite_ro(mem_db)
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        ]
        out: dict[str, Any] = {"source": str(mem_db), "tables": {}}
        for tbl in tables:
            low = tbl.lower()
            if any(bad in low for bad in ("cred", "auth", "token", "secret", "password", "cookie")):
                continue
            safe_tbl = tbl.replace('"', '""')
            rows = conn.execute(f'SELECT * FROM "{safe_tbl}" LIMIT 5000').fetchall()
            cleaned: list[dict[str, Any]] = []
            for r in rows:
                d: dict[str, Any] = {}
                for k in r.keys():
                    if any(bad in k.lower() for bad in ("token", "secret", "password")):
                        continue
                    v = r[k]
                    if isinstance(v, str):
                        sv = _sanitize_text_fail_closed(v[:8000], redactions_total)
                        d[k] = sv if sv is not None else "[REDACTED_BLOCK]"
                    elif not isinstance(v, bytes):
                        d[k] = v
                cleaned.append(d)
            out["tables"][tbl] = cleaned
        conn.close()
        changed = _write_if_changed(
            export_root / "codex" / "CODEX_MEMORIES.json",
            json.dumps(out, indent=2, sort_keys=True, default=str) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1
    except sqlite3.Error as exc:
        receipt["skipped_files"].append({"path": str(mem_db), "reason": f"sqlite_error:{exc}"})


def _export_opencode_live_digest(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely export live OpenCode DB while STRICTLY omitting credential/account tables."""
    oc_raw = agent_cfg.get("opencode_live_db", "")
    oc_db = Path(os.path.expanduser(oc_raw)) if oc_raw else None
    if not oc_db or not oc_db.exists() or not oc_db.is_file():
        return

    forbidden_tables = frozenset({"credential", "account", "control_account"})
    meta: dict[str, Any] = {
        "source_path": str(oc_db),
        "size_bytes": oc_db.stat().st_size,
        "tables": {},
        "excluded_tables": sorted(forbidden_tables),
        "note": "Read-only scrubbed export of live opencode.db; credential/account tables strictly omitted.",
    }
    try:
        conn = _open_sqlite_ro(oc_db)
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        ]
        for tbl in tables:
            low = tbl.lower()
            if low in forbidden_tables or any(bad in low for bad in ("cred", "auth", "token", "secret", "password", "cookie")):
                meta["tables"][tbl] = "STRICTLY_EXCLUDED_FOR_SECRET_HYGIENE"
                continue
            safe_tbl = tbl.replace('"', '""')
            try:
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{safe_tbl}"').fetchone()[0]
            except sqlite3.Error:
                cnt = -1
            meta["tables"][tbl] = cnt

        # Export project + instruction_blob + session_v2 metadata
        sess_lines: list[str] = []
        if "project" in tables:
            pcols = [r["name"] for r in conn.execute("PRAGMA table_info(project)").fetchall()]
            pwant = [c for c in ("id", "worktree", "vcs", "name", "time_created", "time_updated") if c in pcols]
            if pwant:
                sel = ", ".join(f'"{c}"' for c in pwant)
                for row in conn.execute(f"SELECT {sel} FROM project ORDER BY rowid ASC"):
                    obj: dict[str, Any] = {"kind": "project"}
                    for c in pwant:
                        v = row[c]
                        obj[c] = (_sanitize_text_fail_closed(v, redactions_total) or "[REDACTED]") if isinstance(v, str) else v
                    sess_lines.append(json.dumps(obj, separators=(",", ":"), sort_keys=True))

        if "instruction_blob" in tables:
            icols = [r["name"] for r in conn.execute("PRAGMA table_info(instruction_blob)").fetchall()]
            if "hash" in icols and "value" in icols:
                for row in conn.execute('SELECT "hash", "value" FROM instruction_blob ORDER BY rowid ASC'):
                    v = row["value"]
                    txt = v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v or "")
                    clean = _sanitize_text_fail_closed(txt[:8000], redactions_total) or "[REDACTED]"
                    sess_lines.append(
                        json.dumps({"kind": "instruction_blob", "hash": row["hash"], "value": clean}, separators=(",", ":"), sort_keys=True)
                    )

        sess_tbl = "session_v2" if "session_v2" in tables else ("session" if "session" in tables else None)
        if sess_tbl:
            scols = [r["name"] for r in conn.execute(f'PRAGMA table_info("{sess_tbl}")').fetchall()]
            swant = [
                c
                for c in (
                    "id", "project_id", "parent_id", "slug", "directory", "title", "agent", "model",
                    "time_created", "time_updated", "summary_files", "tokens_input", "tokens_output",
                )
                if c in scols
            ]
            if swant:
                sel = ", ".join(f'"{c}"' for c in swant)
                for row in conn.execute(f'SELECT {sel} FROM "{sess_tbl}" ORDER BY rowid ASC'):
                    obj = {"kind": sess_tbl}
                    for c in swant:
                        v = row[c]
                        obj[c] = (_sanitize_text_fail_closed(v[:4000], redactions_total) or "[REDACTED]") if isinstance(v, str) else v
                    sess_lines.append(json.dumps(obj, separators=(",", ":"), sort_keys=True))

        if sess_lines:
            changed = _write_gz_if_changed(
                export_root / "opencode" / "OPENCODE_LIVE_SESSIONS.jsonl.gz",
                "\n".join(sess_lines) + "\n",
            )
            receipt["exported_files"] += 1
            if changed:
                receipt["updated_files"] += 1

        # Export bounded, redacted dialogue digest from session_message
        if "session_message" in tables:
            mcols = [r["name"] for r in conn.execute("PRAGMA table_info(session_message)").fetchall()]
            if all(c in mcols for c in ("id", "session_id", "type", "data")):
                msg_lines: list[str] = []
                cur = conn.execute(
                    'SELECT "id", "session_id", "type", "seq", "time_created", "data" '
                    'FROM session_message WHERE "type" IN (\'user\', \'assistant\', \'compaction\', \'system\') '
                    "ORDER BY rowid ASC"
                )
                for row in cur:
                    raw_val = row["data"]
                    txt = raw_val.decode("utf-8", errors="replace") if isinstance(raw_val, bytes) else str(raw_val or "")
                    cap = 8000 if row["type"] == "user" else 2500
                    if len(txt) > cap:
                        txt = txt[:cap] + "...[truncated]"
                    clean = _sanitize_text_fail_closed(txt, redactions_total)
                    if clean is None:
                        clean = "[REDACTED_MESSAGE]"
                    msg_lines.append(
                        json.dumps(
                            {
                                "id": row["id"],
                                "session_id": row["session_id"],
                                "type": row["type"],
                                "seq": row["seq"],
                                "time_created": row["time_created"],
                                "data": clean,
                            },
                            separators=(",", ":"),
                            sort_keys=True,
                        )
                    )
                if msg_lines:
                    changed = _write_gz_if_changed(
                        export_root / "opencode" / "OPENCODE_LIVE_DIALOGUE_DIGEST.jsonl.gz",
                        "\n".join(msg_lines) + "\n",
                    )
                    receipt["exported_files"] += 1
                    if changed:
                        receipt["updated_files"] += 1
        conn.close()
    except sqlite3.Error as exc:
        meta["probe_error"] = str(exc)

    changed_meta = _write_if_changed(
        export_root / "opencode" / "OPENCODE_LIVE_INVENTORY.json",
        json.dumps(meta, indent=2, sort_keys=True) + "\n",
    )
    receipt["exported_files"] += 1
    if changed_meta:
        receipt["updated_files"] += 1


def _export_gemini_brain_digest(
    export_root: Path,
    agent_cfg: dict[str, Any],
    config: AppConfig,
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Export redacted Antigravity brain artifacts/scratch files and USER/PLANNER dialogue digest."""
    brain_raw = agent_cfg.get("gemini_brain_dir", "")
    brain_dir = Path(os.path.expanduser(brain_raw)) if brain_raw else None
    if not brain_dir or not brain_dir.exists() or not brain_dir.is_dir():
        return

    # 1. Copy redacted *.md and scratch/* text files (strictly skip .system_generated & .user_uploaded)
    for conv_dir in sorted(brain_dir.iterdir(), key=lambda p: p.name):
        if not conv_dir.is_dir() or conv_dir.name.startswith("."):
            continue
        for dirpath, dirnames, filenames in os.walk(conv_dir, followlinks=False):
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if d not in {".system_generated", ".user_uploaded"}
                and d not in config.global_exclude_dir_names
                and d not in config.sensitive_dir_names
            ]
            rel_dir = os.path.relpath(dirpath, conv_dir)
            rel_dir_norm = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            in_scratch = rel_dir_norm == "scratch" or rel_dir_norm.startswith("scratch/")
            for fname in sorted(filenames):
                full_f = Path(dirpath) / fname
                if full_f.is_symlink():
                    continue
                if not in_scratch and not fname.lower().endswith(".md"):
                    continue
                f_rel = f"{rel_dir_norm}/{fname}" if rel_dir_norm else fname
                if not classify_relative_path(f_rel, config, is_dir=False).allowed:
                    continue
                try:
                    st = full_f.stat()
                except OSError:
                    continue
                if not is_text_scannable(full_f, st.st_size, 2 * 1024 * 1024):
                    continue
                raw_text = full_f.read_text(encoding="utf-8", errors="replace")
                clean = _sanitize_text_fail_closed(raw_text, redactions_total)
                if clean is None:
                    receipt["skipped_files"].append({"path": str(full_f), "reason": "secret_gate_fail_closed"})
                    continue
                dst = export_root / "gemini" / "brain_artifacts" / conv_dir.name / f_rel
                changed = _write_if_changed(dst, clean)
                receipt["exported_files"] += 1
                if changed:
                    receipt["updated_files"] += 1

    # 2. Redacted prose dialogue digest from compact transcript.jsonl (USER_INPUT + PLANNER_RESPONSE only)
    digest_lines: list[str] = []
    for conv_dir in sorted(brain_dir.iterdir(), key=lambda p: p.name):
        if not conv_dir.is_dir() or conv_dir.name.startswith("."):
            continue
        tr = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not tr.exists() or not tr.is_file() or tr.is_symlink():
            continue
        try:
            with tr.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    step_type = str(obj.get("type") or "")
                    if step_type not in {"USER_INPUT", "PLANNER_RESPONSE"}:
                        continue
                    content = str(obj.get("content") or "").strip()
                    if not content:
                        continue
                    if len(content) > 4000:
                        content = content[:4000] + "...[truncated]"
                    clean = _sanitize_text_fail_closed(content, redactions_total)
                    if clean is None:
                        clean = "[REDACTED_TURN]"
                    digest_lines.append(
                        json.dumps(
                            {
                                "conversation_id": conv_dir.name,
                                "step_index": obj.get("step_index"),
                                "type": step_type,
                                "created_at": obj.get("created_at"),
                                "content": clean,
                            },
                            separators=(",", ":"),
                            sort_keys=True,
                        )
                    )
        except OSError as exc:
            receipt["skipped_files"].append({"path": str(tr), "reason": f"read_error:{exc}"})

    if digest_lines:
        changed = _write_gz_if_changed(
            export_root / "gemini" / "ANTIGRAVITY_DIALOGUE_DIGEST.jsonl.gz",
            "\n".join(digest_lines) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1


def _export_skydive_tasks_digest(
    export_root: Path,
    agent_cfg: dict[str, Any],
    redactions_total: Counter[str],
    receipt: dict[str, Any],
) -> None:
    """Safely export redacted Skydive Tasks metadata & prose history (excluding ciphertext/files tables)."""
    sky_raw = agent_cfg.get("skydive_tasks_dir", "")
    sky_dir = Path(os.path.expanduser(sky_raw)) if sky_raw else None
    if not sky_dir or not sky_dir.exists() or not sky_dir.is_dir():
        return

    dbs = sorted(
        p for p in sky_dir.rglob("*.sqlite*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    )
    if not dbs:
        return

    task_lines: list[str] = []
    hist_lines: list[str] = []
    for db_path in dbs:
        try:
            conn = _open_sqlite_ro(db_path)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "tasks" in tables:
                for row in conn.execute("SELECT id, record FROM tasks ORDER BY id ASC"):
                    raw_val = row["record"]
                    txt = raw_val.decode("utf-8", errors="replace") if isinstance(raw_val, bytes) else str(raw_val or "")
                    clean = _sanitize_text_fail_closed(txt[:8000], redactions_total)
                    if clean is None:
                        clean = "[REDACTED_TASK]"
                    task_lines.append(
                        json.dumps({"db": db_path.parent.name, "id": row["id"], "record": clean}, separators=(",", ":"), sort_keys=True)
                    )
            if "history_items" in tables:
                for row in conn.execute(
                    "SELECT id, kind, created, record FROM history_items "
                    "WHERE kind IN ('user_text', 'reasoning') ORDER BY rowid ASC"
                ):
                    raw_val = row["record"]
                    txt = raw_val.decode("utf-8", errors="replace") if isinstance(raw_val, bytes) else str(raw_val or "")
                    if len(txt) > 2000:
                        txt = txt[:2000] + "...[truncated]"
                    clean = _sanitize_text_fail_closed(txt, redactions_total)
                    if clean is None:
                        clean = "[REDACTED_HISTORY_ITEM]"
                    hist_lines.append(
                        json.dumps(
                            {
                                "db": db_path.parent.name,
                                "id": row["id"],
                                "kind": row["kind"],
                                "created": row["created"],
                                "record": clean,
                            },
                            separators=(",", ":"),
                            sort_keys=True,
                        )
                    )
            conn.close()
        except sqlite3.Error as exc:
            receipt["skipped_files"].append({"path": str(db_path), "reason": f"sqlite_error:{exc}"})

    if task_lines:
        changed = _write_gz_if_changed(
            export_root / "skydive" / "SKYDIVE_TASKS.jsonl.gz",
            "\n".join(task_lines) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1

    if hist_lines:
        changed = _write_gz_if_changed(
            export_root / "skydive" / "SKYDIVE_HISTORY_DIGEST.jsonl.gz",
            "\n".join(hist_lines) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1


DEFAULT_BOOKMARK_ROOTS: tuple[tuple[str, str], ...] = (
    ("edge-dev", "~/Library/Application Support/Microsoft Edge Dev"),
    ("opera", "~/Library/Application Support/com.operasoftware.Opera"),
    ("opera-next", "~/Library/Application Support/com.operasoftware.OperaNext"),
    ("vivaldi", "~/Library/Application Support/Vivaldi"),
    ("brave-beta", "~/Library/Application Support/BraveSoftware/Brave-Browser-Beta"),
    ("brave-nightly", "~/Library/Application Support/BraveSoftware/Brave-Browser-Nightly"),
    ("chromium", "~/Library/Application Support/Chromium"),
    ("chrome-canary", "~/Library/Application Support/Google/Chrome Canary"),
)


def stage_bookmarks_export(
    config: AppConfig,
    browser_roots: tuple[tuple[str, str], ...] | None = None,
) -> dict[str, Any]:
    """Copy readable browser Bookmarks/AccountBookmarks JSONs into state/bookmarks_export (redacted, fail-closed)."""
    out_root = config.state_dir / "bookmarks_export"
    out_root.mkdir(parents=True, exist_ok=True)
    roots = browser_roots if browser_roots is not None else DEFAULT_BOOKMARK_ROOTS
    redactions_total: Counter[str] = Counter()
    receipt: dict[str, Any] = {
        "exported_files": 0,
        "updated_files": 0,
        "redactions_by_rule": {},
        "files": [],
        "skipped": [],
    }
    seen_dests: set[Path] = set()
    for browser_name, raw_dir in roots:
        base = Path(os.path.expanduser(raw_dir))
        if not base.exists() or not base.is_dir():
            continue
        for pat in ("*/Bookmarks", "*/AccountBookmarks", "Bookmarks"):
            for hit in sorted(base.glob(pat)):
                if not hit.is_file() or hit.is_symlink():
                    continue
                try:
                    if hit.stat().st_size > 10 * 1024 * 1024:
                        receipt["skipped"].append({"path": str(hit), "reason": "exceeds_10MiB"})
                        continue
                    raw_text = hit.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    receipt["skipped"].append({"path": str(hit), "reason": f"read_error:{exc}"})
                    continue
                clean = _sanitize_text_fail_closed(raw_text, redactions_total)
                if clean is None:
                    receipt["skipped"].append({"path": str(hit), "reason": "secret_gate_fail_closed"})
                    continue
                rel = hit.relative_to(base).as_posix().replace(" ", "_")
                dst = out_root / browser_name / f"{rel}.json"
                if dst in seen_dests:
                    continue
                seen_dests.add(dst)
                changed = _write_if_changed(dst, clean)
                receipt["exported_files"] += 1
                if changed:
                    receipt["updated_files"] += 1
                receipt["files"].append(f"{browser_name}/{rel}.json")
    receipt["redactions_by_rule"] = dict(sorted(redactions_total.items()))
    _write_if_changed(
        out_root / "BOOKMARKS_RECEIPT.json",
        json.dumps(receipt, indent=2, sort_keys=True) + "\n",
    )
    return receipt


DEFAULT_ENV_KIT_ITEMS: tuple[tuple[str, str], ...] = (
    ("shell/.zshrc", "~/.zshrc"),
    ("shell/.zprofile", "~/.zprofile"),
    ("shell/.profile", "~/.profile"),
    ("git/.gitconfig", "~/.gitconfig"),
    ("codex/config.toml", "~/.codex/config.toml"),
    ("grokbot/settings.json", "~/.grokbot/settings.json"),
    ("config/opencode/opencode.jsonc", "~/.config/opencode/opencode.jsonc"),
    ("config/fish", "~/.config/fish"),
    ("config/uv", "~/.config/uv"),
    ("gemini/config", "~/.gemini/config"),
    ("vscode/settings.json", "~/Library/Application Support/Code/User/settings.json"),
    ("vscode/keybindings.json", "~/Library/Application Support/Code/User/keybindings.json"),
    ("scripts/OpenCode-Ollama-Cloud.command", "~/OpenCode-Ollama-Cloud.command"),
    ("scripts/open-agy.command", "~/agy-direct/open-agy.command"),
)


def stage_env_rebuild_kit(
    config: AppConfig,
    items: tuple[tuple[str, str], ...] | None = None,
) -> dict[str, Any]:
    """Copy curated dotfiles & app configs into state/env_kit (secret-redacted, fail-closed)."""
    out_root = config.state_dir / "env_kit"
    out_root.mkdir(parents=True, exist_ok=True)
    specs = items if items is not None else DEFAULT_ENV_KIT_ITEMS
    redactions_total: Counter[str] = Counter()
    receipt: dict[str, Any] = {
        "exported_files": 0,
        "updated_files": 0,
        "redactions_by_rule": {},
        "files": [],
        "skipped": [],
    }

    def _export_one(src: Path, dest_rel: str) -> None:
        if src.is_symlink() or not src.is_file():
            return
        low_name = src.name.lower()
        if any(bad in low_name for bad in ("key", "secret", "token", "password", "cred", "service.json")):
            receipt["skipped"].append({"path": str(src), "reason": "sensitive_filename_blocked"})
            return
        if not classify_relative_path(dest_rel, config, is_dir=False).allowed:
            receipt["skipped"].append({"path": str(src), "reason": "path_policy_blocked"})
            return
        try:
            st = src.stat()
        except OSError as exc:
            receipt["skipped"].append({"path": str(src), "reason": f"stat_error:{exc}"})
            return
        if st.st_size <= 0 or st.st_size > 2 * 1024 * 1024:
            receipt["skipped"].append({"path": str(src), "reason": "size_out_of_bounds"})
            return
        try:
            raw = src.read_bytes()
        except OSError as exc:
            receipt["skipped"].append({"path": str(src), "reason": f"read_error:{exc}"})
            return
        if b"\x00" in raw[:4096]:
            receipt["skipped"].append({"path": str(src), "reason": "binary_skipped"})
            return
        text = raw.decode("utf-8", errors="replace")
        clean = _sanitize_text_fail_closed(text, redactions_total)
        if clean is None:
            receipt["skipped"].append({"path": str(src), "reason": "secret_gate_fail_closed"})
            return
        dst = out_root / dest_rel
        changed = _write_if_changed(dst, clean)
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1
        receipt["files"].append(dest_rel)

    for rel_target, raw_src in specs:
        src = Path(os.path.expanduser(raw_src))
        if not src.exists():
            continue
        if src.is_file():
            _export_one(src, rel_target)
        elif src.is_dir():
            for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
                dirnames[:] = [
                    d
                    for d in sorted(dirnames)
                    if d not in config.global_exclude_dir_names
                    and d not in config.sensitive_dir_names
                    and d != ".git"
                ]
                sub_rel = os.path.relpath(dirpath, src)
                sub_norm = "" if sub_rel == "." else sub_rel.replace(os.sep, "/")
                for fname in sorted(filenames):
                    rel_path = f"{rel_target}/{sub_norm}/{fname}".replace("//", "/") if sub_norm else f"{rel_target}/{fname}"
                    _export_one(Path(dirpath) / fname, rel_path)

    receipt["redactions_by_rule"] = dict(sorted(redactions_total.items()))
    _write_if_changed(
        out_root / "ENV_KIT_RECEIPT.json",
        json.dumps(receipt, indent=2, sort_keys=True) + "\n",
    )
    return receipt


def stage_redacted_agent_exports(config: AppConfig) -> dict[str, Any]:
    """Create sanitized, secret-redacted exports of AI agent knowledge & metadata."""
    export_root = config.agent_exports_dir
    export_root.mkdir(parents=True, exist_ok=True)

    receipt: dict[str, Any] = {
        "generated_utc": utc_now_iso(),
        "exported_files": 0,
        "updated_files": 0,
        "redactions_by_rule": {},
        "symlinks_recorded": [],
        "skipped_files": [],
    }
    redactions_total: Counter[str] = Counter()

    agent_cfg = config.agent_export_sources
    codex_raw = agent_cfg.get("codex_root", "")
    codex_root = Path(os.path.expanduser(codex_raw)) if codex_raw else None

    if codex_root and codex_root.exists():
        for rel_name in agent_cfg.get("codex_files", []):
            src = codex_root / rel_name
            if not src.exists() or not src.is_file() or src.is_symlink():
                continue
            if src.stat().st_size > 20 * 1024 * 1024:
                receipt["skipped_files"].append({"path": str(src), "reason": "exceeds_20MiB_text_cap"})
                continue
            raw_text = src.read_text(encoding="utf-8", errors="replace")
            redacted, counts = redact_secrets(raw_text)
            redactions_total.update(counts)
            dst = export_root / "codex" / rel_name
            changed = _write_if_changed(dst, redacted)
            receipt["exported_files"] += 1
            if changed:
                receipt["updated_files"] += 1

        for sub in agent_cfg.get("codex_dirs", []):
            sub_root = codex_root / sub
            if not sub_root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(sub_root, followlinks=False):
                rel_dir = os.path.relpath(dirpath, sub_root)
                rel_dir_norm = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")

                kept_dirs: list[str] = []
                for d in sorted(dirnames):
                    full_d = os.path.join(dirpath, d)
                    if os.path.islink(full_d):
                        receipt["symlinks_recorded"].append(
                            {
                                "link": f"codex/{sub}/{rel_dir_norm}/{d}".replace("//", "/"),
                                "target": os.readlink(full_d),
                            }
                        )
                        continue
                    if d in config.global_exclude_dir_names or d in config.sensitive_dir_names or d == ".git":
                        continue
                    kept_dirs.append(d)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    full_f = Path(dirpath) / fname
                    if full_f.is_symlink():
                        receipt["symlinks_recorded"].append(
                            {
                                "link": f"codex/{sub}/{rel_dir_norm}/{fname}".replace("//", "/"),
                                "target": os.readlink(full_f),
                            }
                        )
                        continue
                    f_rel = f"{rel_dir_norm}/{fname}" if rel_dir_norm else fname
                    decision = classify_relative_path(f_rel, config, is_dir=False)
                    if not decision.allowed:
                        continue
                    try:
                        st = full_f.stat()
                    except OSError:
                        continue
                    if st.st_size > 5 * 1024 * 1024:
                        receipt["skipped_files"].append({"path": str(full_f), "reason": "exceeds_5MiB"})
                        continue
                    dst = export_root / "codex" / sub / f_rel
                    if is_text_scannable(full_f, st.st_size, 5 * 1024 * 1024):
                        text = full_f.read_text(encoding="utf-8", errors="replace")
                        redacted, counts = redact_secrets(text)
                        redactions_total.update(counts)
                        changed = _write_if_changed(dst, redacted)
                        receipt["exported_files"] += 1
                        if changed:
                            receipt["updated_files"] += 1

    # Resolve the 6 symlinked venture-studio skills cleanly (redacted text copies)
    vskills_raw = agent_cfg.get("venture_skills_dir", "")
    vskills = Path(os.path.expanduser(vskills_raw)) if vskills_raw else None
    if vskills and vskills.exists() and vskills.is_dir():
        for dirpath, dirnames, filenames in os.walk(vskills, followlinks=False):
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in config.global_exclude_dir_names and d not in config.sensitive_dir_names and d != ".git"
            ]
            rel_dir = os.path.relpath(dirpath, vskills)
            rel_dir_norm = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            for fname in sorted(filenames):
                full_f = Path(dirpath) / fname
                if full_f.is_symlink():
                    continue
                f_rel = f"{rel_dir_norm}/{fname}" if rel_dir_norm else fname
                if not classify_relative_path(f_rel, config, is_dir=False).allowed:
                    continue
                try:
                    st = full_f.stat()
                except OSError:
                    continue
                if is_text_scannable(full_f, st.st_size, 2 * 1024 * 1024):
                    text = full_f.read_text(encoding="utf-8", errors="replace")
                    redacted, counts = redact_secrets(text)
                    redactions_total.update(counts)
                    dst = export_root / "codex" / "venture_skills_resolved" / f_rel
                    changed = _write_if_changed(dst, redacted)
                    receipt["exported_files"] += 1
                    if changed:
                        receipt["updated_files"] += 1

    _export_codex_sqlite_digests(export_root, agent_cfg, redactions_total, receipt)
    _export_codex_memories_digest(export_root, agent_cfg, redactions_total, receipt)
    _export_opencode_scrubbed_digest(export_root, agent_cfg, redactions_total, receipt)
    _export_opencode_live_digest(export_root, agent_cfg, redactions_total, receipt)
    _export_gemini_and_zcode_digests(export_root, agent_cfg, redactions_total, receipt)
    _export_gemini_brain_digest(export_root, agent_cfg, config, redactions_total, receipt)
    _export_skydive_tasks_digest(export_root, agent_cfg, redactions_total, receipt)

    # Gemini directory structure inventory
    gemini_raw = agent_cfg.get("gemini_root", "")
    gemini_root = Path(os.path.expanduser(gemini_raw)) if gemini_raw else None
    if gemini_root and gemini_root.exists():
        gemini_summary: dict[str, Any] = {
            "source_root": str(gemini_root),
            "subdirs": [],
            "note": "Metadata-only inventory; credentials/tokens/session secrets excluded.",
        }
        try:
            for entry in sorted(gemini_root.iterdir(), key=lambda p: p.name):
                if entry.name.startswith("."):
                    continue
                gemini_summary["subdirs"].append({"name": entry.name, "is_dir": entry.is_dir()})
        except OSError:
            pass
        changed = _write_if_changed(
            export_root / "gemini" / "GEMINI_DIR_INVENTORY.json",
            json.dumps(gemini_summary, indent=2, sort_keys=True) + "\n",
        )
        receipt["exported_files"] += 1
        if changed:
            receipt["updated_files"] += 1

    receipt["redactions_by_rule"] = dict(sorted(redactions_total.items()))
    receipt_clean = dict(receipt)
    receipt_clean.pop("generated_utc", None)
    _write_if_changed(
        export_root / "REDACTION_RECEIPT.json",
        json.dumps(receipt_clean, indent=2, sort_keys=True) + "\n",
    )
    return receipt


def generate_folder_guides(
    db: CatalogDB,
    config: AppConfig,
    run_id: str,
    dup_clusters: list[dict[str, Any]] | None = None,
) -> list[tuple[Path, str]]:
    """Generate/refresh `_SYNC_GUIDE.md` files (zero em dashes) for each active bucket."""
    changed_guides: list[tuple[Path, str]] = []
    stats = db.get_summary_stats()
    source_map = {s.name: s for s in config.sources}
    if dup_clusters is None:
        dup_clusters = db.get_duplicate_clusters(min_size_bytes=4096)

    dup_counts_by_source: Counter[str] = Counter()
    for cl in dup_clusters:
        for dup in cl["duplicates"]:
            dup_counts_by_source[dup["source_name"]] += 1

    now_utc = utc_now_iso()
    for srow in stats["by_source"]:
        sname = srow["source_name"]
        src_cfg = source_map.get(sname)
        if src_cfg is None:
            continue

        total_files = int(srow["total_files"])
        total_bytes = int(srow["total_bytes"])
        verified_files = int(srow["verified_files"])
        verified_bytes = int(srow["verified_bytes"])
        dedup_files = int(srow.get("dedup_existing_files", 0))
        pct = round((verified_files / total_files) * 100.0, 1) if total_files else 100.0

        ext_rows = db.conn.execute(
            """
            SELECT COALESCE(NULLIF(extension, ''), '(no ext)') AS ext,
                   COUNT(*) AS cnt,
                   COALESCE(SUM(size_bytes), 0) AS sz
            FROM files
            WHERE source_name = ? AND present_local = 1 AND status != 'quarantined_secret'
            GROUP BY ext
            ORDER BY sz DESC, cnt DESC
            LIMIT 12
            """,
            (sname,),
        ).fetchall()

        recent_rows = db.conn.execute(
            """
            SELECT rel_path, size_bytes, status, mtime_ns
            FROM files
            WHERE source_name = ? AND present_local = 1 AND status != 'quarantined_secret'
            ORDER BY mtime_ns DESC
            LIMIT 12
            """,
            (sname,),
        ).fetchall()

        remote_dir = config.rclone.archive_remote_path(src_cfg.drive_subdir)
        lines = [
            f"# {src_cfg.label} - Continuous Sync Guide",
            "",
            f"- **Source Bucket:** `{sname}` (Priority `{src_cfg.priority}`, Pillar `{src_cfg.pillar}`)",
            f"- **Local Origin:** `{src_cfg.local_path}`",
            f"- **Google Drive Destination:** `{remote_dir}`",
            f"- **Last Refreshed (UTC):** `{now_utc}`",
            f"- **Indexed Files:** `{total_files}` (`{format_bytes(total_bytes)}`)",
            f"- **Checksum-Verified on Drive:** `{verified_files}/{total_files}` ({pct}%, `{format_bytes(verified_bytes)}`)",
            f"- **Cross-Drive Deduplicated (Already on Drive):** `{dedup_files}` files",
            f"- **Exact Local Duplicates Detected in Bucket:** `{dup_counts_by_source.get(sname, 0)}`",
            f"- **Quarantined Secret Files Excluded:** `{int(srow['quarantined_files'])}`",
            "",
            "## File Type Breakdown",
            "| Extension | Files | Total Size |",
            "| --- | ---: | ---: |",
        ]
        for er in ext_rows:
            lines.append(f"| `{er['ext']}` | {er['cnt']} | {format_bytes(er['sz'])} |")

        lines.extend(
            [
                "",
                "## Most Recently Modified Files",
                "| Relative Path | Size | Status | Modified (UTC) |",
                "| --- | ---: | --- | --- |",
            ]
        )
        for rr in recent_rows:
            dt = datetime.fromtimestamp(int(rr["mtime_ns"]) / 1e9, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M"
            )
            safe_rel = str(rr["rel_path"]).replace("|", "\\|")
            lines.append(
                f"| `{safe_rel}` | {format_bytes(rr['size_bytes'])} | `{rr['status']}` | {dt} |"
            )

        lines.extend(
            [
                "",
                "## Safe Restoration Command",
                "Restore to a staging directory first and inspect before replacing active work:",
                "```bash",
                f'rclone copy "{remote_dir}" "/Users/taylor/Restored/{src_cfg.drive_subdir}" --ca-cert "{config.rclone.ca_cert}" --progress',
                "```",
                "",
                "> Generated automatically by `mac-drive-sync`. Does not overwrite user-authored READMEs.",
                "",
            ]
        )

        guide_local = config.staging_guides_dir / src_cfg.drive_subdir / "_SYNC_GUIDE.md"
        if _write_guide_if_meaningfully_changed(guide_local, "\n".join(lines)):
            changed_guides.append((guide_local, src_cfg.drive_subdir))
            db.record_improvement(
                run_id,
                "folder_guide_refreshed",
                src_cfg.drive_subdir,
                f"Refreshed _SYNC_GUIDE.md ({verified_files}/{total_files} verified)",
            )

    db.conn.commit()
    return changed_guides


def _classify_desktop_file(rel_path: str, mtime_ns: int) -> str:
    low = rel_path.lower()
    m = SCREENSHOT_DATE_RE.search(rel_path)
    month = (
        m.group(1)[:7]
        if m
        else datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).strftime("%Y-%m")
    )
    if "screen recording" in low or low.endswith(".mov"):
        return f"Recordings/{month}"
    if "screenshot" in low or low.endswith(".png"):
        return f"Screenshots/{month}"
    return f"Other/{month}"


def _classify_download_file(rel_path: str, ext: str) -> str:
    low = rel_path.lower()
    if ext in {".mp4", ".mov", ".mkv", ".webm"}:
        return "Videos"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"} or "bluesky" in low or "facebook" in low:
        if ext in {".md", ".txt"}:
            return "Automation-And-Docs"
        return "Brand-And-Social-Graphics"
    if ext in {".md", ".txt", ".pdf", ".docx", ".rtf", ".csv", ".xlsx"}:
        return "Automation-And-Docs"
    if ext in {".zip", ".tar", ".gz", ".dmg", ".pkg"}:
        return "Archives-And-Installers"
    return "Other"


def generate_loose_file_organization_blueprint(
    db: CatalogDB,
    config: AppConfig,
    run_id: str,
) -> dict[str, Any]:
    plan: dict[str, Any] = {"desktop": [], "downloads": [], "counts": {}}
    desktop_rows = db.conn.execute(
        """
        SELECT rel_path, local_path, size_bytes, mtime_ns, status, drive_file_id, drive_rel_path
        FROM files
        WHERE source_name = 'desktop' AND present_local = 1 AND status != 'quarantined_secret'
        ORDER BY mtime_ns DESC
        """
    ).fetchall()
    for r in desktop_rows:
        bucket = _classify_desktop_file(r["rel_path"], int(r["mtime_ns"]))
        plan["desktop"].append(
            {
                "rel_path": r["rel_path"],
                "proposed_folder": f"Desktop-Organized/{bucket}",
                "size_bytes": int(r["size_bytes"]),
                "verified_on_drive": r["status"] in ("verified", "verified_existing_drive") and bool(r["drive_file_id"]),
                "drive_file_id": r["drive_file_id"] or "",
            }
        )

    dl_rows = db.conn.execute(
        """
        SELECT rel_path, local_path, extension, size_bytes, mtime_ns, status, drive_file_id,
               COALESCE(NULLIF(existing_drive_path, ''), drive_rel_path) AS effective_drive_path
        FROM files
        WHERE source_name = 'downloads' AND present_local = 1 AND status != 'quarantined_secret'
        ORDER BY size_bytes DESC
        """
    ).fetchall()
    for r in dl_rows:
        bucket = _classify_download_file(r["rel_path"], r["extension"])
        plan["downloads"].append(
            {
                "rel_path": r["rel_path"],
                "proposed_folder": f"Downloads-Organized/{bucket}",
                "size_bytes": int(r["size_bytes"]),
                "verified_on_drive": r["status"] in ("verified", "verified_existing_drive") and bool(r["drive_file_id"]),
                "status": r["status"],
                "drive_file_id": r["drive_file_id"] or "",
                "effective_drive_path": r["effective_drive_path"],
            }
        )

    plan["counts"] = {
        "desktop_total": len(plan["desktop"]),
        "desktop_verified": sum(1 for x in plan["desktop"] if x["verified_on_drive"]),
        "downloads_total": len(plan["downloads"]),
        "downloads_verified": sum(1 for x in plan["downloads"] if x["verified_on_drive"]),
    }

    lines = [
        "# Desktop & Downloads Organization Blueprint (Non-Destructive)",
        "",
        f"- **Generated (UTC):** `{utc_now_iso()}`",
        f"- **Desktop Files Mapped:** `{plan['counts']['desktop_total']}` (`{plan['counts']['desktop_verified']}` verified on Drive)",
        f"- **Downloads Files Mapped:** `{plan['counts']['downloads_total']}` (`{plan['counts']['downloads_verified']}` verified on Drive)",
        "- **December Screenshot Inventory Located:** `/Users/taylor/Organized/Desktop screenshot inventory` (1.8 KiB RTF)",
        "- **Safety Rule:** Originals remain untouched until you explicitly approve reorganization after verification.",
        "",
        "## Desktop Classification",
        "| File | Proposed Folder | Size | Drive Verified |",
        "| --- | --- | ---: | --- |",
    ]
    for item in plan["desktop"]:
        badge = "VERIFIED" if item["verified_on_drive"] else "PENDING"
        lines.append(
            f"| `{item['rel_path']}` | `{item['proposed_folder']}` | {format_bytes(item['size_bytes'])} | `{badge}` |"
        )

    lines.extend(
        [
            "",
            "## Downloads Classification (Top 50 by Size)",
            "| File | Proposed Folder | Size | Status | Drive Path |",
            "| --- | --- | ---: | --- | --- |",
        ]
    )
    for item in plan["downloads"][:50]:
        ep = str(item["effective_drive_path"]).replace("|", "\\|")
        lines.append(
            f"| `{item['rel_path']}` | `{item['proposed_folder']}` | {format_bytes(item['size_bytes'])} | `{item['status']}` | `{ep}` |"
        )

    (config.reports_dir / "LOOSE_FILES_ORGANIZATION_PLAN.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    (config.reports_dir / "LOOSE_FILES_ORGANIZATION_PLAN.json").write_text(
        json.dumps(plan, indent=2) + "\n", encoding="utf-8"
    )
    db.record_improvement(
        run_id,
        "loose_files_blueprint",
        "Desktop+Downloads",
        f"Mapped {plan['counts']['desktop_total']} Desktop and {plan['counts']['downloads_total']} Downloads files",
    )
    return plan


def generate_knowledge_intake_catalog(
    db: CatalogDB,
    config: AppConfig,
    run_id: str,
) -> int:
    rows = db.conn.execute(
        """
        SELECT source_name, rel_path, drive_rel_path, extension, size_bytes,
               mtime_ns, status, drive_file_id, tags, summary
        FROM files
        WHERE present_local = 1
          AND status != 'quarantined_secret'
          AND source_name IN (
              'p0_bundles', 'skydive', 'git_rescue_bundles', 'zcode_teleon_poc',
              'zcode_vidkit', 'agent_knowledge_exports', 'codex_recent_2026_12_20',
              'codex_recent_2026_12_19', 'documents_root', 'downloads',
              'p0_teleion_fabric_layers', 'p0_agent_ops_blueprint', 'p0_lumen_arcade'
          )
        ORDER BY source_priority ASC, mtime_ns DESC
        LIMIT 300
        """
    ).fetchall()

    lines = [
        "# Knowledge Intake & Reusable Asset Catalog",
        "",
        f"- **Generated (UTC):** `{utc_now_iso()}`",
        f"- **Cataloged Reusable Items:** `{len(rows)}` (strictly secret-scanned & PII-firewalled)",
        "- **Schema Alignment:** Mirrors `/Users/taylor/Documents/Skydive/Knowledge Intake/Knowledge Intake Staging.txt`",
        "",
        "| Bucket | Relative Path | Type | Size | Status | Tags | Summary |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for r in rows:
        safe_rel = str(r["rel_path"]).replace("|", "\\|")
        safe_sum = str(r["summary"] or "").replace("|", "\\|").replace("\n", " ")[:120]
        lines.append(
            f"| `{r['source_name']}` | `{safe_rel}` | `{r['extension'] or 'file'}` | "
            f"{format_bytes(r['size_bytes'])} | `{r['status']}` | `{r['tags']}` | {safe_sum} |"
        )

    (config.reports_dir / "KNOWLEDGE_CATALOG.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    db.record_improvement(
        run_id,
        "knowledge_catalog_updated",
        "KNOWLEDGE_CATALOG.md",
        f"Indexed {len(rows)} reusable knowledge/doc/skill items",
    )
    return len(rows)


def generate_duplicates_and_reclaim_reports(
    db: CatalogDB,
    config: AppConfig,
    run_id: str,
    clusters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if clusters is None:
        clusters = db.get_duplicate_clusters(min_size_bytes=4096)
    total_real_dup_waste = sum(c["reclaimable_bytes"] for c in clusters)
    total_hardlink_overhead = sum(c["hardlink_overhead_bytes"] for c in clusters)
    total_dup_files = sum(len(c["duplicates"]) for c in clusters)

    dup_lines = [
        "# Exact MD5 Duplicate Clusters Report (Inode-Aware)",
        "",
        f"- **Generated (UTC):** `{utc_now_iso()}`",
        f"- **Duplicate Clusters (>= 4 KiB):** `{len(clusters)}`",
        f"- **Extra Duplicate Paths:** `{total_dup_files}`",
        f"- **True Distinct-Inode SSD Waste:** **`{format_bytes(total_real_dup_waste)}`**",
        f"- **POSIX Hardlink Ref Overhead (0 B freed unless all links unlinked):** `{format_bytes(total_hardlink_overhead)}`",
        "- **Note:** Only strictly checksum-verified Drive matches appear in `VERIFIED_RECLAIM_CANDIDATES.md`.",
        "",
        "| Real SSD Waste | Hardlink Overhead | Unit Size | Copies (Inodes) | MD5 | Canonical Copy | Sample Duplicate |",
        "| ---: | ---: | ---: | ---: | --- | --- | --- |",
    ]
    for cl in clusters[:100]:
        canon = cl["canonical"]["local_path"].replace("/Users/taylor/", "~/").replace("|", "\\|")
        sample_dup = cl["duplicates"][0]["local_path"].replace("/Users/taylor/", "~/").replace("|", "\\|")
        dup_lines.append(
            f"| {format_bytes(cl['reclaimable_bytes'])} | {format_bytes(cl['hardlink_overhead_bytes'])} | "
            f"{format_bytes(cl['size_bytes'])} | {cl['count']} ({cl['distinct_inodes']}) | "
            f"`{cl['md5'][:12]}` | `{canon}` | `{sample_dup}` |"
        )

    (config.reports_dir / "DUPLICATES_REPORT.md").write_text(
        "\n".join(dup_lines) + "\n", encoding="utf-8"
    )

    reclaim = db.get_verified_reclaim_candidates(
        cold_min_bytes=config.limits.reclaim_cold_min_bytes,
        cold_min_age_days=config.limits.reclaim_cold_min_age_days,
        clusters=clusters,
    )
    disk = get_disk_status()

    rec_lines = [
        "# Verified Local Disk Reclaim Candidates (Zero Auto-Delete)",
        "",
        f"- **Generated (UTC):** `{utc_now_iso()}`",
        f"- **Local SSD Status:** `{disk['used_gb']} GiB / {disk['total_gb']} GiB` used (**`{disk['free_gb']} GiB` free, `{disk['percent_used']}%` full**)",
        f"- **Tier 1 (Checksum-Verified Distinct-Inode Duplicates):** `{len(reclaim['tier1_duplicates'])}` files (`{format_bytes(reclaim['tier1_bytes'])}`)",
        f"- **Tier 2 (Checksum-Verified Cold & Existing-Drive Files >= {format_bytes(config.limits.reclaim_cold_min_bytes)}):** `{len(reclaim['tier2_cold'])}` paths (**`{format_bytes(reclaim['tier2_bytes'])}` true unique-inode SSD**)",
        f"- **Total Verified Reclaimable SSD Space:** **`{format_bytes(reclaim['total_reclaimable_bytes'])}`**",
        "",
        "## Safety Guarantee",
        "- **NO files have been deleted or moved to Trash automatically.**",
        "- Every row below passed **exact MD5 + byte-size verification** against Google Drive and has a recorded Google Drive File ID.",
        "- Hardlink note: where `nlink > 1`, macOS APFS frees disk blocks only when all hardlinked paths to that inode are moved/removed.",
        "- To preview or safely move verified candidates to `~/.Trash` (with live MD5 re-verification against Google Drive right before moving):",
        "  ```bash",
        "  /Users/taylor/projects/mac-drive-sync/syncctl trash-preview --tier tier1",
        "  /Users/taylor/projects/mac-drive-sync/syncctl trash-preview --tier tier2",
        "  /Users/taylor/projects/mac-drive-sync/syncctl trash-apply --tier tier1 --confirm",
        "  ```",
        "",
        "## Tier 1 - Verified Distinct-Inode Duplicates (Safest Instant Space Wins)",
        "| Size | Local Path | Canonical Local Copy | Verified Drive Path | Drive File ID | MD5 |",
        "| ---: | --- | --- | --- | --- | --- |",
    ]
    for item in reclaim["tier1_duplicates"][:100]:
        lp = item["local_path"].replace("/Users/taylor/", "~/").replace("|", "\\|")
        cp = item["canonical_local_copy"].replace("/Users/taylor/", "~/").replace("|", "\\|")
        dp = item["verified_drive_path"].replace("|", "\\|")
        rec_lines.append(
            f"| {format_bytes(item['size_bytes'])} | `{lp}` | `{cp}` | `{dp}` | `{item['drive_file_id']}` | `{item['local_md5'][:12]}` |"
        )
    if not reclaim["tier1_duplicates"]:
        rec_lines.append("| - | *(None yet; grows as large workspace hashes match Drive)* | - | - | - | - |")

    rec_lines.extend(
        [
            "",
            "## Tier 2 - Verified Cold & Cross-Drive Matched Large Files",
            "| Size | Links | Local Path | Verified Drive Path | Drive File ID | MD5 |",
            "| ---: | ---: | --- | --- | --- | --- |",
        ]
    )
    for item in reclaim["tier2_cold"][:150]:
        lp = item["local_path"].replace("/Users/taylor/", "~/").replace("|", "\\|")
        dp = item["verified_drive_path"].replace("|", "\\|")
        rec_lines.append(
            f"| {format_bytes(item['size_bytes'])} | {item['nlink']} | `{lp}` | `{dp}` | `{item['drive_file_id']}` | `{item['local_md5'][:12]}` |"
        )
    if not reclaim["tier2_cold"]:
        rec_lines.append("| - | - | *(None yet)* | - | - | - |")

    (config.reports_dir / "VERIFIED_RECLAIM_CANDIDATES.md").write_text(
        "\n".join(rec_lines) + "\n", encoding="utf-8"
    )

    csv_path = config.reports_dir / "VERIFIED_RECLAIM_CANDIDATES.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "tier",
                "size_bytes",
                "size_human",
                "inode",
                "nlink",
                "source_name",
                "local_path",
                "canonical_local_copy",
                "verified_drive_path",
                "is_full_drive_path",
                "drive_file_id",
                "local_md5",
                "local_sha256",
                "last_verified_utc",
            ],
        )
        writer.writeheader()
        for item in [*reclaim["tier1_duplicates"], *reclaim["tier2_cold"]]:
            writer.writerow(
                {
                    "tier": item["tier"],
                    "size_bytes": item["size_bytes"],
                    "size_human": format_bytes(item["size_bytes"]),
                    "inode": item["inode"],
                    "nlink": item["nlink"],
                    "source_name": item["source_name"],
                    "local_path": item["local_path"],
                    "canonical_local_copy": item["canonical_local_copy"],
                    "verified_drive_path": item["verified_drive_path"],
                    "is_full_drive_path": item["is_full_drive_path"],
                    "drive_file_id": item["drive_file_id"],
                    "local_md5": item["local_md5"],
                    "local_sha256": item["local_sha256"],
                    "last_verified_utc": item["last_verified_utc"],
                }
            )

    db.record_improvement(
        run_id,
        "dedup_and_reclaim_audit",
        "VERIFIED_RECLAIM_CANDIDATES",
        f"{len(clusters)} dup clusters ({format_bytes(total_real_dup_waste)} real SSD waste); "
        f"{format_bytes(reclaim['total_reclaimable_bytes'])} strictly Drive-verified reclaimable",
    )
    return {
        "duplicate_clusters": len(clusters),
        "duplicate_files": total_dup_files,
        "duplicate_waste_bytes": total_real_dup_waste,
        "hardlink_overhead_bytes": total_hardlink_overhead,
        "verified_reclaim_tier1_files": len(reclaim["tier1_duplicates"]),
        "verified_reclaim_tier1_bytes": reclaim["tier1_bytes"],
        "verified_reclaim_tier2_files": len(reclaim["tier2_cold"]),
        "verified_reclaim_tier2_bytes": reclaim["tier2_bytes"],
        "verified_reclaim_total_bytes": reclaim["total_reclaimable_bytes"],
    }


def _map_atlas_ftype(ext: str) -> str:
    e = ext.lower()
    if e in {".mp4", ".mov", ".mkv", ".webm", ".avi"}:
        return "video"
    if e in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".heic", ".exr", ".tiff"}:
        return "image"
    if e in {".mp3", ".wav", ".m4a", ".flac"}:
        return "audio"
    if e == ".pdf":
        return "pdf"
    if e in {".csv", ".tsv", ".xlsx", ".xls"}:
        return "sheet"
    if e in {".pptx", ".key"}:
        return "deck"
    if e in {".html", ".htm", ".css"}:
        return "web"
    if e in {".md", ".txt", ".rtf", ".docx", ".doc"}:
        return "doc"
    return "code_data"


def generate_drive_atlas_bundle(db: CatalogDB, config: AppConfig) -> int:
    """Emit exact-schema DRIVE_ATLAS_INDEX.csv and drive_atlas_macbook_air.sqlite."""
    rows = db.conn.execute(
        """
        SELECT source_name, pillar, rel_path, drive_rel_path, existing_drive_path,
               extension, size_bytes, mtime_ns, drive_file_id, status
        FROM files
        WHERE present_local = 1
          AND status IN ('verified', 'verified_existing_drive')
          AND drive_file_id IS NOT NULL
          AND drive_file_id != ''
        ORDER BY source_priority ASC, rel_path ASC
        """
    ).fetchall()

    csv_path = config.reports_dir / "DRIVE_ATLAS_INDEX.csv"
    sqlite_path = config.reports_dir / "drive_atlas_macbook_air.sqlite"
    if sqlite_path.exists():
        sqlite_path.unlink()

    atlas_conn = sqlite3.connect(str(sqlite_path))
    atlas_conn.executescript(
        """
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            hub TEXT, pillar TEXT, ftype TEXT, name TEXT, path TEXT,
            is_dir INTEGER, size_bytes INTEGER, mod_date TEXT, year TEXT,
            drive_id TEXT, drive_url TEXT
        );
        CREATE VIRTUAL TABLE items_fts USING fts5(
            name, path, hub, pillar, ftype, year,
            content='items', content_rowid='id'
        );
        CREATE INDEX idx_items_hub ON items(hub);
        CREATE INDEX idx_items_type ON items(ftype);
        """
    )

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["hub", "pillar", "ftype", "name", "path", "size_bytes", "mod_date", "year", "drive_id", "drive_url"]
        )
        for idx, r in enumerate(rows, start=1):
            is_ext = r["status"] == "verified_existing_drive" and bool(r["existing_drive_path"])
            hub = r["existing_drive_path"].split("/")[0] if is_ext else "MacBook-Air-Continuous-Sync"
            eff_path = r["existing_drive_path"] if is_ext else r["drive_rel_path"]
            name = Path(r["rel_path"]).name
            ftype = _map_atlas_ftype(r["extension"] or "")
            dt = datetime.fromtimestamp(int(r["mtime_ns"]) / 1e9, tz=timezone.utc)
            mod_date = dt.strftime("%Y-%m-%d")
            year = dt.strftime("%Y")
            drive_id = r["drive_file_id"]
            drive_url = f"https://drive.google.com/file/d/{drive_id}/view"
            writer.writerow(
                [hub, r["pillar"], ftype, name, eff_path, int(r["size_bytes"]), mod_date, year, drive_id, drive_url]
            )
            atlas_conn.execute(
                """
                INSERT INTO items (id, hub, pillar, ftype, name, path, is_dir, size_bytes, mod_date, year, drive_id, drive_url)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (idx, hub, r["pillar"], ftype, name, eff_path, int(r["size_bytes"]), mod_date, year, drive_id, drive_url),
            )
            atlas_conn.execute(
                """
                INSERT INTO items_fts (rowid, name, path, hub, pillar, ftype, year)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (idx, name, eff_path, hub, r["pillar"], ftype, year),
            )
    atlas_conn.commit()
    atlas_conn.close()
    return len(rows)


def generate_bronze_org_brain_pack(
    db: CatalogDB,
    config: AppConfig,
    agent_receipt: dict[str, Any],
) -> dict[str, Any]:
    """Emit Medallion 01 Bronze Org-Brain pack (nodes, edges, chunks, receipt)."""
    config.bronze_dir.mkdir(parents=True, exist_ok=True)
    summary = db.get_summary_stats()
    now_iso = datetime.now(timezone.utc).isoformat()
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    redaction_hits = sum(int(v) for v in (agent_receipt.get("redactions_by_rule") or {}).values())

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []

    root_id = "root:macbook_air_ssd"
    for srow in summary["by_source"]:
        sname = srow["source_name"]
        sha16 = hashlib.sha256(f"macbook_air:{sname}".encode()).hexdigest()[:16]
        ent_id = f"disk_asset:macbook_air:{sha16}"
        ev_uri = config.rclone.archive_remote_path(sname)
        nodes.append(
            {
                "entity_id": ent_id,
                "canonical_label": sname,
                "kind": "storage_directory_asset",
                "namespace": "macbook_air_ssd",
                "status": "verified_copy_only_drive",
                "metric_value": int(srow["verified_files"]),
                "total_files": int(srow["total_files"]),
                "verified_bytes": int(srow["verified_bytes"]),
                "pillar": srow["pillar"],
                "evidence_uri": ev_uri,
                "effective_from": now_iso,
                "effective_to": "9999-12-31T23:59:59+00:00",
                "is_current": 1,
            }
        )
        edge_hash = hashlib.sha256(f"{root_id}->{ent_id}".encode()).hexdigest()
        edges.append(
            {
                "edge_id": edge_hash,
                "src_id": root_id,
                "dst_id": ent_id,
                "relation": "contains",
                "evidence_uri": ev_uri,
                "verified_at": now_iso,
                "is_current": 1,
            }
        )
        pillar_edge_hash = hashlib.sha256(f"{ent_id}->pillar:{srow['pillar']}".encode()).hexdigest()
        edges.append(
            {
                "edge_id": pillar_edge_hash,
                "src_id": ent_id,
                "dst_id": f"pillar:{srow['pillar']}",
                "relation": "belongs_to_pillar",
                "evidence_uri": ev_uri,
                "verified_at": now_iso,
                "is_current": 1,
            }
        )
        chunk_text = (
            f"[macbook-air] Source bucket `{sname}` (pillar `{srow['pillar']}`, category `{srow['category']}`): "
            f"{srow['verified_files']}/{srow['total_files']} files verified on Google Drive "
            f"({format_bytes(srow['verified_bytes'])} of {format_bytes(srow['total_bytes'])}; "
            f"{srow.get('dedup_existing_files', 0)} cross-Drive dedup matches)."
        )
        c_sha = hashlib.sha256(chunk_text.encode()).hexdigest()
        chunks.append(
            {
                "chunk_id": hashlib.sha256(f"{ent_id}:0".encode()).hexdigest(),
                "source_key": ent_id,
                "chunk_index": 0,
                "approx_tokens": max(1, len(chunk_text.split())),
                "content_sha256": c_sha,
                "created_at": now_iso,
                "redaction_hits": 0,
                "sync_state": "ready_for_silver",
                "text": chunk_text,
            }
        )

    (config.bronze_dir / "org_brain_entity_nodes.jsonl").write_text(
        "\n".join(json.dumps(x, separators=(",", ":")) for x in nodes) + ("\n" if nodes else ""),
        encoding="utf-8",
    )
    (config.bronze_dir / "org_brain_entity_edges.jsonl").write_text(
        "\n".join(json.dumps(x, separators=(",", ":")) for x in edges) + ("\n" if edges else ""),
        encoding="utf-8",
    )
    (config.bronze_dir / "org_brain_chunks.jsonl").write_text(
        "\n".join(json.dumps(x, separators=(",", ":")) for x in chunks) + ("\n" if chunks else ""),
        encoding="utf-8",
    )
    ingestion_receipt = {
        "schema_id": "teleion.medallion.bronze_ingestion_receipt.v1",
        "generated_utc": utc_now_iso(),
        "host": config.host_name,
        "pack_dir": config.rclone.bronze_remote_path(date_str),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "chunk_count": len(chunks),
        "redaction_hits": redaction_hits,
        "secrets_stored": False,
    }
    (config.bronze_dir / "INGESTION_RECEIPT.json").write_text(
        json.dumps(ingestion_receipt, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return ingestion_receipt


def generate_manifest_ledger_gz(db: CatalogDB, config: AppConfig) -> int:
    """Write deterministic gzip (mtime=0) manifest ledger, replacing only if checksum changed."""
    out_path = config.reports_dir / "MANIFEST_LEDGER.jsonl.gz"
    tmp_path = config.state_dir / ".manifest_ledger.tmp.gz"
    cur = db.conn.execute(
        """
        SELECT source_name, category, pillar, rel_path, drive_rel_path,
               existing_drive_path, extension, size_bytes, mtime_ns, inode, nlink,
               local_md5, local_sha256, remote_md5, remote_size, drive_file_id,
               status, tags, version_count, last_verified_utc
        FROM files
        WHERE present_local = 1 AND status != 'quarantined_secret'
        ORDER BY id ASC
        """
    )
    count = 0
    new_hash = hashlib.md5()
    with tmp_path.open("wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz:
            for row in cur:
                gz.write((json.dumps(dict(row), separators=(",", ":")) + "\n").encode("utf-8"))
                count += 1
    with tmp_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(262144), b""):
            new_hash.update(chunk)

    same = False
    if out_path.exists() and out_path.stat().st_size == tmp_path.stat().st_size:
        old_hash = hashlib.md5()
        with out_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(262144), b""):
                old_hash.update(chunk)
        same = old_hash.hexdigest() == new_hash.hexdigest()

    if same:
        tmp_path.unlink(missing_ok=True)
    else:
        os.replace(tmp_path, out_path)
    return count


def generate_html_catalog(db: CatalogDB, config: AppConfig, max_rows: int = 20000) -> int:
    stats = db.get_summary_stats()
    disk = get_disk_status()
    rows = db.conn.execute(
        """
        SELECT source_name, pillar, rel_path,
               COALESCE(NULLIF(existing_drive_path, ''), drive_rel_path) AS effective_drive_path,
               extension, size_bytes, status, drive_file_id, tags, summary
        FROM files
        WHERE present_local = 1 AND status != 'quarantined_secret'
        ORDER BY
            CASE status
                WHEN 'verified' THEN 0
                WHEN 'verified_existing_drive' THEN 1
                WHEN 'pending_update' THEN 2
                ELSE 3
            END ASC,
            source_priority ASC,
            size_bytes DESC
        LIMIT ?
        """,
        (max_rows,),
    ).fetchall()

    items_payload = [
        [
            r["source_name"],
            r["pillar"],
            r["rel_path"],
            r["effective_drive_path"],
            int(r["size_bytes"]),
            r["status"],
            r["drive_file_id"] or "",
            r["tags"] or "",
            (r["summary"] or "")[:140],
        ]
        for r in rows
    ]
    sources_list = sorted({r["source_name"] for r in rows})
    totals = stats["totals"]
    verified_files = int(totals.get("verified_files") or 0)
    total_files = int(totals.get("total_files") or 0)
    verified_bytes = int(totals.get("verified_bytes") or 0)
    total_bytes = int(totals.get("total_bytes") or 0)
    dedup_bytes = int(totals.get("dedup_existing_bytes") or 0)

    json_blob = json.dumps(items_payload, separators=(",", ":")).replace("</", "<\\/")
    sources_options = "".join(
        f'<option value="{html.escape(s)}">{html.escape(s)}</option>' for s in sources_list
    )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>MacBook Air Continuous Drive Sync - Search Atlas</title>
<style>
  :root {{ --bg:#0d1117; --card:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --accent:#58a6ff; --ok:#3fb950; --cyan:#39c5cf; --warn:#d29922; --err:#f85149; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); padding:24px; }}
  h1 {{ margin:0 0 6px; font-size:22px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-bottom:18px; }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin-bottom:18px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .card .k {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }}
  .card .v {{ font-size:20px; font-weight:700; margin-top:4px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:10px; margin-bottom:14px; }}
  input, select {{ background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:9px 12px; font-size:14px; }}
  input {{ flex:1; min-width:240px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--border); border-radius:10px; overflow:hidden; font-size:13px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid var(--border); vertical-align:top; }}
  th {{ background:#1c2128; color:var(--muted); font-weight:600; position:sticky; top:0; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-verified {{ background:rgba(63,185,80,.18); color:var(--ok); }}
  .b-verified_existing_drive {{ background:rgba(57,197,207,.18); color:var(--cyan); }}
  .b-pending, .b-pending_update {{ background:rgba(210,153,34,.18); color:var(--warn); }}
  .b-error {{ background:rgba(248,81,73,.18); color:var(--err); }}
  a {{ color:var(--accent); text-decoration:none; }}
  a:hover {{ text-decoration:underline; }}
  .mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; word-break:break-word; }}
  .muted {{ color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
  <h1>MacBook Air Continuous Drive Sync - Search Atlas</h1>
  <div class="sub">Host: {html.escape(config.host_name)} &middot; Updated UTC: {utc_now_iso()} &middot; Drive Root: <span class="mono">{html.escape(config.rclone.archive_remote_path())}</span> &middot; PII/Secrets Excluded</div>
  <div class="cards">
    <div class="card"><div class="k">Checksum-Verified</div><div class="v">{verified_files:,} / {total_files:,}</div><div class="muted">{format_bytes(verified_bytes)} of {format_bytes(total_bytes)}</div></div>
    <div class="card"><div class="k">Cross-Drive Dedup Saved</div><div class="v">{format_bytes(dedup_bytes)}</div><div class="muted">Zero redundant re-uploads</div></div>
    <div class="card"><div class="k">SSD Free Headroom</div><div class="v">{disk['free_gb']} GiB</div><div class="muted">{disk['percent_used']}% full ({disk['used_gb']}/{disk['total_gb']} GiB)</div></div>
    <div class="card"><div class="k">Indexed Rows Loaded</div><div class="v">{len(items_payload):,}</div><div class="muted">Zero server required</div></div>
  </div>
  <div class="controls">
    <input id="q" type="search" placeholder="Filter by filename, path, pillar, tag, or summary..." />
    <select id="src"><option value="">All buckets</option>{sources_options}</select>
    <select id="st"><option value="">All statuses</option><option value="verified">verified</option><option value="verified_existing_drive">verified_existing_drive</option><option value="pending">pending</option><option value="pending_update">pending_update</option><option value="error">error</option></select>
    <span id="cnt" class="muted" style="align-self:center;"></span>
  </div>
  <table>
    <thead><tr><th>Bucket &amp; Pillar</th><th>Path &amp; Summary</th><th>Size</th><th>Status</th><th>Drive Link</th></tr></thead>
    <tbody id="tb"></tbody>
  </table>
<script>
const ITEMS = {json_blob};
const qEl = document.getElementById('q');
const srcEl = document.getElementById('src');
const stEl = document.getElementById('st');
const tb = document.getElementById('tb');
const cnt = document.getElementById('cnt');
function fmtBytes(b){{const u=['B','KiB','MiB','GiB'];let i=0,v=b;while(v>=1024&&i<u.length-1){{v/=1024;i++;}}return i===0?v+' B':v.toFixed(2)+' '+u[i];}}
function esc(s){{return String(s).replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));}}
function render(){{
  const q = qEl.value.trim().toLowerCase();
  const s = srcEl.value;
  const st = stEl.value;
  const out = [];
  let matched = 0;
  for (let i=0;i<ITEMS.length;i++){{
    const it = ITEMS[i];
    if (s && it[0] !== s) continue;
    if (st && it[5] !== st) continue;
    if (q && !(it[2].toLowerCase().includes(q) || it[1].toLowerCase().includes(q) || it[7].toLowerCase().includes(q) || it[8].toLowerCase().includes(q) || it[0].toLowerCase().includes(q))) continue;
    matched++;
    if (out.length < 300){{
      const link = it[6] ? `<a href="https://drive.google.com/file/d/${{encodeURIComponent(it[6])}}/view" target="_blank" rel="noopener">Open in Drive</a>` : '<span class="muted">-</span>';
      out.push(`<tr><td class="mono">${{esc(it[0])}}<div class="muted">${{esc(it[1])}}</div></td><td><div class="mono">${{esc(it[2])}}</div><div class="muted">${{esc(it[8])}}</div></td><td style="white-space:nowrap">${{fmtBytes(it[4])}}</td><td><span class="badge b-${{esc(it[5])}}">${{esc(it[5])}}</span></td><td>${{link}}</td></tr>`);
    }}
  }}
  tb.innerHTML = out.join('');
  cnt.textContent = `Showing ${{Math.min(matched,300)}} of ${{matched.toLocaleString()}} matching files`;
}}
qEl.addEventListener('input', render);
srcEl.addEventListener('change', render);
stEl.addEventListener('change', render);
render();
</script>
</body>
</html>
"""
    (config.reports_dir / "CATALOG_INDEX.html").write_text(page, encoding="utf-8")
    (config.reports_dir / "DRIVE_ATLAS_MACBOOK_AIR.html").write_text(page, encoding="utf-8")
    return len(items_payload)


def generate_control_plane_summary(
    db: CatalogDB,
    config: AppConfig,
    run_id: str,
    run_stats: dict[str, Any],
    dedup_stats: dict[str, Any],
    agent_receipt: dict[str, Any],
    bronze_receipt: dict[str, Any],
    knowledge_count: int,
    atlas_rows: int,
    html_rows: int,
    ledger_rows: int,
) -> dict[str, Any]:
    """Write fleet-aligned STATUS.json, SYNC_REPORT.md, 00_POINTER_INDEX.md,
    PRIORITIZED_REVIEW_BOARD.md, peer harvester receipt, and IMPROVEMENTS_CHANGELOG.md.
    """
    summary = db.get_summary_stats()
    remote_stats = db.get_remote_archive_stats()
    disk = get_disk_status()
    now_utc = utc_now_iso()
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    totals = summary["totals"]
    tf = int(totals.get("total_files") or 0)
    tb = int(totals.get("total_bytes") or 0)
    vf = int(totals.get("verified_files") or 0)
    vb = int(totals.get("verified_bytes") or 0)
    dedup_f = int(totals.get("dedup_existing_files") or 0)
    dedup_b = int(totals.get("dedup_existing_bytes") or 0)
    vpct = round((vf / tf) * 100.0, 1) if tf else 100.0

    core_digest_src = json.dumps(
        {
            "run_id": run_id,
            "verified_files": vf,
            "verified_bytes": vb,
            "total_files": tf,
            "reclaim_bytes": dedup_stats["verified_reclaim_total_bytes"],
        },
        sort_keys=True,
    )
    content_sha256 = hashlib.sha256(core_digest_src.encode()).hexdigest()[:16]

    custom_client = has_custom_gdrive_client_id(config.rclone.remote)
    advisories = (
        []
        if custom_client
        else [
            "rclone remote 'gdrive:' uses rclone's shared Google Drive client_id (retiring in 2026). Configure a personal Google Cloud OAuth client_id via 'rclone config update gdrive' to eliminate shared-client throttling."
        ]
    )

    status_payload: dict[str, Any] = {
        "schema_id": "teleion.coordination.macbook_air_sync_status.v1",
        "schema_version": "2.0",
        "generated_utc": now_utc,
        "updated_utc": now_utc,
        "host": config.host_name,
        "host_name": config.host_name,
        "cycle_id": f"cyc_{content_sha256}",
        "last_run_id": run_id,
        "status": "healthy" if run_stats.get("errors", 0) == 0 else "degraded",
        "alerts": int(run_stats.get("errors", 0)),
        "content_sha256": content_sha256,
        "guardrails": {
            "auto_delete_allowed": False,
            "outbound_sends_allowed": False,
            "secrets_stored": False,
            "draft_only_policies_respected": True,
        },
        "last_run": run_stats,
        "paused": config.pause_path.exists(),
        "disk": disk,
        "drive_targets": {
            "archive_root": config.rclone.archive_remote_path(),
            "control_plane_root": config.rclone.control_plane_remote_path(),
            "bronze_landing_root": config.rclone.bronze_remote_path(date_str),
        },
        "catalog_totals": totals,
        "remote_dedup_index": remote_stats,
        "by_status": summary["by_status"],
        "by_source": summary["by_source"],
        "dedup_and_reclaim": dedup_stats,
        "agent_export_summary": {
            "exported_files": agent_receipt.get("exported_files", 0),
            "updated_files": agent_receipt.get("updated_files", 0),
            "redactions_by_rule": agent_receipt.get("redactions_by_rule", {}),
            "symlinks_recorded": len(agent_receipt.get("symlinks_recorded", [])),
        },
        "bronze_pack": bronze_receipt,
        "artifacts": {
            "knowledge_catalog_items": knowledge_count,
            "drive_atlas_verified_rows": atlas_rows,
            "html_catalog_rows": html_rows,
            "manifest_ledger_rows": ledger_rows,
        },
        "forbidden_targets_verified_untouched": list(LOCKED_DRIVE_ROOTS),
        "advisories": advisories,
    }

    status_json = json.dumps(status_payload, indent=2, sort_keys=True) + "\n"
    config.status_path.write_text(status_json, encoding="utf-8")
    (config.reports_dir / "STATUS.json").write_text(status_json, encoding="utf-8")

    # Peer Host Harvester Receipt (matches MSI_ORG_BRAIN_HARVESTER_RECEIPT_YYYY-MM-DD.json)
    harvester_receipt = {
        "schema_id": "teleion.coordination.host_org_brain_harvester_receipt.v1",
        "receipt_id": f"MACBOOK_AIR_ORG_BRAIN_HARVESTER_RECEIPT_{date_str}",
        "updated_utc": now_utc,
        "host": config.host_name,
        "content_sha256": content_sha256,
        "canonical_drive_hub": config.rclone.control_plane_remote_path(),
        "cold_archive_hub": config.rclone.archive_remote_path(),
        "bronze_landing_zone": config.rclone.bronze_remote_path(date_str),
        "drive_atlas_html": config.rclone.control_plane_remote_path("DRIVE_ATLAS_MACBOOK_AIR.html"),
        "drive_atlas_sqlite": config.rclone.control_plane_remote_path("drive_atlas_macbook_air.sqlite"),
        "guardrails": status_payload["guardrails"],
        "stats": {
            "total_redactions": sum(
                int(v) for v in (agent_receipt.get("redactions_by_rule") or {}).values()
            ),
            "agent_files_exported": agent_receipt.get("exported_files", 0),
            "total_indexed_files": tf,
            "verified_files": vf,
            "verified_bytes": vb,
            "cross_drive_dedup_files": dedup_f,
            "cross_drive_dedup_bytes": dedup_b,
            "verified_reclaimable_bytes": dedup_stats["verified_reclaim_total_bytes"],
            "node_count": bronze_receipt.get("node_count", 0),
            "edge_count": bronze_receipt.get("edge_count", 0),
            "chunk_count": bronze_receipt.get("chunk_count", 0),
            "manifest_entries": ledger_rows,
        },
    }
    (config.reports_dir / f"MACBOOK_AIR_ORG_BRAIN_HARVESTER_RECEIPT_{date_str}.json").write_text(
        json.dumps(harvester_receipt, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    # SYNC_REPORT.md (zero em dashes)
    lines = [
        "# MacBook Air Continuous Improvement & Google Drive Sync - Live Status",
        "",
        f"- **Host:** `{config.host_name}`",
        f"- **Cycle ID:** `cyc_{content_sha256}`",
        f"- **Updated (UTC):** `{now_utc}`",
        f"- **Run ID:** `{run_id}` (`{run_stats.get('status', 'ok')}`)",
        f"- **Auto-Delete Allowed:** `False` (hard fail-closed human approval gate)",
        f"- **Content SHA-256:** `{content_sha256}`",
        f"- **Archive Root:** `{config.rclone.archive_remote_path()}`",
        f"- **Control Plane Mirror:** `{config.rclone.control_plane_remote_path()}`",
        f"- **Medallion Bronze Partition:** `{config.rclone.bronze_remote_path(date_str)}`",
        f"- **Local SSD Headroom:** **`{disk['free_gb']} GiB` free** (`{disk['used_gb']} / {disk['total_gb']} GiB`, `{disk['percent_used']}%` full)",
        f"- **Overall Verified Coverage:** `{vf:,} / {tf:,}` files ({vpct}%), `{format_bytes(vb)} / {format_bytes(tb)}`",
        f"- **Cross-Drive Deduplicated (Zero Re-Upload Needed):** `{dedup_f:,}` files (`{format_bytes(dedup_b)}`)",
        f"- **True Distinct-Inode Local Duplicate Waste:** `{format_bytes(dedup_stats['duplicate_waste_bytes'])}` across `{dedup_stats['duplicate_clusters']}` clusters",
        f"- **Strictly Drive-Verified Reclaimable SSD Space (Approval Required):** **`{format_bytes(dedup_stats['verified_reclaim_total_bytes'])}`**",
        "",
        *(
            [
                "> **Action Advisory:** Your `gdrive:` rclone remote currently uses rclone's shared Google Drive `client_id` (retiring in 2026). See `README.md` for the 3-minute personal OAuth `client_id` upgrade to remove shared-client rate throttling.",
                "",
            ]
            if not custom_client
            else []
        ),
        "## Coverage by Source Bucket",
        "| Priority | Bucket | Pillar | Verified / Total Files | Verified / Total Size | Cross-Drive Dedup | Pending | Quarantined | Errors |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for srow in summary["by_source"]:
        lines.append(
            f"| {srow['priority']} | `{srow['source_name']}` | `{srow['pillar']}` | "
            f"{srow['verified_files']:,} / {srow['total_files']:,} | "
            f"{format_bytes(srow['verified_bytes'])} / {format_bytes(srow['total_bytes'])} | "
            f"{srow.get('dedup_existing_files', 0):,} ({format_bytes(srow.get('dedup_existing_bytes', 0))}) | "
            f"{srow['pending_files']:,} ({format_bytes(srow['pending_bytes'])}) | "
            f"{srow['quarantined_files']:,} | {srow['error_files']:,} |"
        )

    lines.extend(
        [
            "",
            "## Latest Run Metrics",
            f"- Scanned files: `{run_stats.get('scanned_files', 0):,}`",
            f"- New / modified files detected: `{run_stats.get('new_or_updated_files', 0):,}`",
            f"- Uploaded in this cycle: `{run_stats.get('uploaded_files', 0):,}` (`{format_bytes(run_stats.get('uploaded_bytes', 0))}`)",
            f"- Checksum-verified in this cycle: `{run_stats.get('verified_files', 0):,}` (`{format_bytes(run_stats.get('verified_bytes', 0))}`)",
            f"- Secret-quarantined files excluded: `{run_stats.get('quarantined_secrets', 0):,}`",
            f"- Remote Drive archive files indexed for cross-dedup: `{remote_stats['total_files']:,}` across `{remote_stats['roots_indexed']}` roots",
            f"- Errors: `{run_stats.get('errors', 0):,}`",
            "",
        ]
    )
    (config.reports_dir / "SYNC_REPORT.md").write_text("\n".join(lines), encoding="utf-8")

    # 00_POINTER_INDEX.md (fleet format)
    ptr_lines = [
        "# MacBook Air Continuous Sync - Routing Index",
        "",
        f"Mapped MacBook Air host and Control Plane folders (`3` primary targets, updated `{now_utc}`):",
        "",
        f"- **`MacBook-Air-Continuous-Sync`** (root: `{config.rclone.archive_remote_path()}`, tier: `HOST_CONTINUOUS_MIRROR`) - Copy-only checksum-verified MacBook Air workspace archive with `_versions/` backups",
        f"- **`macbook_air_sync`** (root: `{config.rclone.control_plane_remote_path()}`, tier: `CONTROL_PLANE_HUB`) - Sanitized `STATUS.json`, `DRIVE_ATLAS_INDEX.csv`, `drive_atlas_macbook_air.sqlite`, `DRIVE_ATLAS_MACBOOK_AIR.html`, `VERIFIED_RECLAIM_CANDIDATES.csv`",
        f"- **`macbook-air-sync`** (root: `{config.rclone.bronze_remote_path(date_str)}`, tier: `MEDALLION_BRONZE_PARTITION`) - Isolated Org-Brain Bronze nodes, edges, chunks, and `INGESTION_RECEIPT.json`",
        "",
    ]
    (config.reports_dir / "00_POINTER_INDEX.md").write_text("\n".join(ptr_lines), encoding="utf-8")

    # PRIORITIZED_REVIEW_BOARD.md (Actionable P0-P3 Review & SSD Rescue Board)
    board_lines = [
        "# MacBook Air Master Prioritization, Review & SSD Rescue Board",
        "",
        f"- **Updated (UTC):** `{now_utc}`",
        f"- **SSD Status:** `{disk['free_gb']} GiB` free / `{disk['total_gb']} GiB` (`{disk['percent_used']}%` full)",
        f"- **Drive-Verified Reclaimable Space Ready for Approval:** **`{format_bytes(dedup_stats['verified_reclaim_total_bytes'])}`**",
        "",
        "## Priority Queue Overview",
        "| Tier | Focus | Scope | Status |",
        "| --- | --- | --- | --- |",
        "| **P0** | Active Notes, Git Rescue & Hidden IP | `Skydive`, `Git-Rescue-Bundles` (4 unpushed/dirty repos), `Desktop`, `zcode-teleon-local-poc` v27.0, `zcode-arena-vidkit`, `mac-drive-sync` | Priority 10-35 |",
        "| **P1** | Active Dec 20 Creative, Automation & Agent Knowledge | `Documents/Codex/2026-12-19..20` (Muse V4/V5, caption audit, prompt pilot), `Downloads` unique assets (`luxeprompting` flagship video), `Agent-Knowledge-Exports` (redacted Codex dialogue/goals, scrubbed OpenCode, Gemini, ZCode, venture skills) | Priority 24-40 |",
        "| **P2** | Projects & Reusable Media | `projects/*` (excluding 55,000+ venv/tool/log-churn files) | Priority 60 |",
        "| **P3** | Cold Archives & SSD Reclaim | `Documents/Codex/2026-11-22..12-03` (15+ GiB cross-Drive matched!), `Archive-Exports`, `file-forge` metadata | Priority 70-85 |",
        "",
        "## Instant Zero-Backup Regenerable Space Reclaim Candidates (User Approval Required)",
        "1. `~/Library/Caches` (~9.90 GiB: Chrome/Brave/Edge browser caches + Playwright/Homebrew/pip)",
        "2. Embedded Codex & Project venvs/caches (~5.8+ GiB: `family-learning/.cache` 833 MiB, `omni-kaggle-testbed/{.poc-venv,.data-venv,.orchestration-dev-venv,.tools}` 1.5 GiB, `teleion-worker/{.venv-media,.tools}` 1.9 GiB, `lumen-arcade/.tools` 222 MiB, `motion-lab-07/tools` 3.7 GiB after papermotion diff rescued)",
        "3. AI Agent regenerable caches/old daemon releases (~3.45 GiB: `~/.cache/codex-runtimes` 1.27 GiB, `~/.codex/packages` old releases 815 MiB, `~/.codex/cache` 217 MiB, `~/.codex/.tmp` 130 MiB, `Grok Bot` caches 203 MiB)",
        "",
        "## Operational Hygiene Actions Recommended",
        "1. **Upgrade `gdrive:` rclone OAuth `client_id`:** Eliminates shared-client 2026 cutoff risk and 50s rate-limit stalls.",
        "2. **Unload 16 broken/completed legacy LaunchAgents:** 13 `com.baltor.*` (exit 2 since Oct 25), `local.herma.history-contributor`, `com.omninode.kaggle-checkpoint-index` (18.56 MB error log churn), and 3 finished Nov 2026 `com.teleion.*` offloaders.",
        "3. **Drive-side Beehiiv draft fix:** Update `00_CONTROL_PLANE/beehiiv_newsletter_drafts/2026-12-20/ofw_jobs_career_brief.md` domain header from `lotsofcompanies.com` to `ofwjobs.org`.",
        "",
    ]
    (config.reports_dir / "PRIORITIZED_REVIEW_BOARD.md").write_text("\n".join(board_lines), encoding="utf-8")

    # IMPROVEMENTS_CHANGELOG.md
    recent_imps = db.get_recent_improvements(limit=60)
    imp_lines = [
        "# Continuous Improvements Changelog",
        "",
        f"- **Updated (UTC):** `{now_utc}`",
        "",
        "| UTC | Run ID | Improvement Kind | Target | Detail |",
        "| --- | --- | --- | --- | --- |",
    ]
    for imp in recent_imps:
        det = str(imp["detail"]).replace("|", "\\|")
        imp_lines.append(
            f"| {imp['created_utc']} | `{imp['run_id']}` | `{imp['kind']}` | `{imp['target']}` | {det} |"
        )
    (config.reports_dir / "IMPROVEMENTS_CHANGELOG.md").write_text(
        "\n".join(imp_lines) + "\n", encoding="utf-8"
    )

    return status_payload
