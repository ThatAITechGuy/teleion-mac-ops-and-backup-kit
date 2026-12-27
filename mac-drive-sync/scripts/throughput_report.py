#!/opt/homebrew/bin/python3
"""Read-only throughput report for mac-drive-sync.

Prints, for the last N runs: duration, files/bytes verified, MB/s, files/hour,
plus per-batch upload+verify durations parsed from state/logs/run-<id>.log.
Also writes the same report to state/reports/THROUGHPUT_REPORT.md.

The catalog is opened strictly read-only (`file:...?mode=ro`), so this is safe to
run while the daemon or a bulk upload is active.

Usage:
  scripts/throughput_report.py [--runs N] [--state-dir PATH] [--no-write]
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STATE = Path(__file__).resolve().parent.parent / "state"

LOG_TS = r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+"
RE_START = re.compile(LOG_TS + r" \[INFO\] Starting run ")
RE_UPLOAD = re.compile(LOG_TS + r" \[INFO\] Uploading batch (\S+) #(\d+): (\d+) files \(([^)]*)\)")
RE_VERIFIED = re.compile(LOG_TS + r" \[INFO\] Verified batch (\S+) #(\d+): (\d+)/(\d+) files")
RE_BREAKER = re.compile(LOG_TS + r" \[WARNING\] Rate-limit circuit breaker tripped after (\S+) #(\d+)")
RE_CORE = re.compile(LOG_TS + r" \[INFO\] Published Control Plane core")
RE_HEAVY_TIMEOUT = re.compile(LOG_TS + r" \[WARNING\] Control Plane heavy .*timed out")
RE_FINISHED = re.compile(LOG_TS + r" \[INFO\] Finished run ")
RE_ANY_TS = re.compile(r"^" + LOG_TS)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _local_ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def fmt_bytes(n: float) -> str:
    v = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(v) < 1024 or unit == "TiB":
            return f"{int(v)} B" if unit == "B" else f"{v:.2f} {unit}"
        v /= 1024
    return f"{v:.2f} TiB"


def fmt_dur(secs: float | None) -> str:
    if secs is None:
        return "n/a"
    secs = int(secs)
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def parse_log(log_path: Path) -> dict:
    """Extract phase timings and per-batch durations from one run log."""
    out: dict = {"batches": [], "log_secs": None, "core_publish_at": None, "heavy_timeout": False}
    if not log_path.exists():
        return out
    first_ts = last_ts = None
    finished_ts = None
    open_batches: dict[tuple[str, str], tuple[datetime, int, str]] = {}
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m_any = RE_ANY_TS.match(line)
        if not m_any:
            continue
        ts = _local_ts(m_any.group(1))
        first_ts = first_ts or ts
        last_ts = ts
        if m := RE_UPLOAD.match(line):
            open_batches[(m.group(2), m.group(3))] = (ts, int(m.group(4)), m.group(5))
        elif m := RE_VERIFIED.match(line):
            key = (m.group(2), m.group(3))
            start = open_batches.pop(key, None)
            if start:
                out["batches"].append(
                    {
                        "batch": f"{key[0]} #{key[1]}",
                        "files": start[1],
                        "size": start[2],
                        "verified": int(m.group(4)),
                        "secs": (ts - start[0]).total_seconds(),
                        "outcome": "verified",
                    }
                )
        elif m := RE_BREAKER.match(line):
            key = (m.group(2), m.group(3))
            start = open_batches.pop(key, None)
            if start:
                out["batches"].append(
                    {
                        "batch": f"{key[0]} #{key[1]}",
                        "files": start[1],
                        "size": start[2],
                        "verified": None,
                        "secs": (ts - start[0]).total_seconds(),
                        "outcome": "rate_limit_breaker",
                    }
                )
        elif RE_CORE.match(line):
            out["core_publish_at"] = ts
        elif RE_HEAVY_TIMEOUT.match(line):
            out["heavy_timeout"] = True
        elif RE_FINISHED.match(line):
            finished_ts = ts
    end = finished_ts or last_ts
    if first_ts and end:
        out["log_secs"] = (end - first_ts).total_seconds()
    out["finished_in_log"] = finished_ts is not None
    return out


def build_report(state_dir: Path, n_runs: int) -> str:
    db_path = state_dir / "catalog.sqlite"
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT run_id, started_utc, finished_utc, mode, status, uploaded_files, uploaded_bytes,
                   verified_files, verified_bytes, errors, notes_json
            FROM runs ORDER BY started_utc DESC LIMIT ?
            """,
            (n_runs,),
        ).fetchall()
    finally:
        conn.close()

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines: list[str] = [
        "# mac-drive-sync Throughput Report",
        "",
        f"Generated {now} from `{db_path}` (read-only) and `{state_dir / 'logs'}`.",
        "",
        "Duration prefers the run log (first line to 'Finished run', which includes Control Plane "
        "publishing); it falls back to the catalog `runs` table (started_utc to finished_utc, which "
        "is stamped before publishing). Wall-clock time includes any period the Mac was asleep.",
        "",
        "## Runs",
        "",
        "| Run | Mode | Status | Duration | Files verified | Bytes verified | MB/s | Files/hour | Errors | Heavy publish |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    totals = {"secs": 0.0, "files": 0, "bytes": 0}
    batch_sections: list[str] = []
    for r in rows:
        started = _parse_iso(r["started_utc"])
        finished = _parse_iso(r["finished_utc"])
        db_secs = (finished - started).total_seconds() if started and finished else None
        log_info = parse_log(state_dir / "logs" / f"run-{r['run_id']}.log")
        secs = log_info["log_secs"] if log_info.get("finished_in_log") else db_secs
        if secs is None:
            secs = log_info["log_secs"]
        vf = int(r["verified_files"] or 0)
        vb = int(r["verified_bytes"] or 0)
        mbps = (vb / 1e6 / secs) if secs else 0.0
        fph = (vf / secs * 3600) if secs else 0.0
        try:
            notes = json.loads(r["notes_json"] or "{}")
        except json.JSONDecodeError:
            notes = {}
        heavy = notes.get("control_plane_heavy")
        if isinstance(heavy, dict):
            heavy_s = str(heavy.get("status", "?"))
        elif log_info["heavy_timeout"]:
            heavy_s = "timeout (legacy 1800s)"
        elif "control_plane_heavy_published" in notes:
            heavy_s = "ok" if notes["control_plane_heavy_published"] else "failed"
        else:
            heavy_s = "n/a"
        if secs and r["status"] != "running":
            totals["secs"] += secs
            totals["files"] += vf
            totals["bytes"] += vb
        lines.append(
            f"| {r['run_id']} | {r['mode']} | {r['status']} | {fmt_dur(secs)} | {vf} | {fmt_bytes(vb)} | "
            f"{mbps:.4f} | {fph:.1f} | {int(r['errors'] or 0)} | {heavy_s} |"
        )
        if log_info["batches"]:
            batch_sections.append(f"### {r['run_id']}")
            batch_sections.append("")
            batch_sections.append("| Batch | Files | Size | Verified | Duration | Sec/file | Outcome |")
            batch_sections.append("|---|---:|---:|---:|---|---:|---|")
            for b in log_info["batches"]:
                spf = b["secs"] / b["files"] if b["files"] else 0.0
                verified = "" if b["verified"] is None else str(b["verified"])
                batch_sections.append(
                    f"| {b['batch']} | {b['files']} | {b['size']} | {verified} | {fmt_dur(b['secs'])} | "
                    f"{spf:.1f} | {b['outcome']} |"
                )
            batch_secs = sum(b["secs"] for b in log_info["batches"])
            batch_sections.append("")
            batch_sections.append(
                f"Batch time {fmt_dur(batch_secs)} of {fmt_dur(secs)} total"
                + (f"; core publish logged at {log_info['core_publish_at']:%H:%M:%S}" if log_info["core_publish_at"] else "")
                + "."
            )
            batch_sections.append("")

    lines.append("")
    if totals["secs"]:
        lines += [
            "## Aggregate (completed runs above)",
            "",
            f"- Wall time: {fmt_dur(totals['secs'])}",
            f"- Files verified: {totals['files']} ({totals['files'] / totals['secs'] * 3600:.1f} files/hour)",
            f"- Bytes verified: {fmt_bytes(totals['bytes'])} ({totals['bytes'] / 1e6 / totals['secs']:.4f} MB/s)",
            "",
        ]
    lines += ["## Per-batch durations (from run logs)", ""]
    lines += batch_sections or ["No batch lines found in available run logs.", ""]
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=15, help="number of most recent runs (default 15)")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--no-write", action="store_true", help="print only; do not write THROUGHPUT_REPORT.md")
    args = ap.parse_args(argv)
    report = build_report(args.state_dir, max(1, args.runs))
    print(report)
    if not args.no_write:
        out = args.state_dir / "reports" / "THROUGHPUT_REPORT.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        print(f"Wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
