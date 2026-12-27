"""Copy-only archive. Drive is mandatory. Local and S3 media are retained."""

import csv
import datetime
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

from dashboard import render

os.umask(0o077)
BASE = Path(__file__).resolve().parent
S = BASE / "state"
DOC = Path.home() / "Documents"
OUT = DOC / "Offload Library"
OLD = DOC / "Video transfer records - 2026-12-27"
ROOT = "s3://teleion-laptop-backup-20261220-k7m2/MacBook-Air/"
PREFIX = ROOT + "Offloads/v1/"
FOLDER = "1RVmfvRpHk7JB1ZvWWF9Mpk6qpG5mlU9B"
DB = S / "library.json"
LOG = S / "events.jsonl"
RC = "/opt/homebrew/bin/rclone"
records = {}


def now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def read(p, fallback=None):
    return json.loads(p.read_bytes()) if p.exists() else fallback


def rows(p):
    if p.exists():
        for line in p.read_text().splitlines():
            if line.strip():
                yield json.loads(line)


def atomic(p, data):
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False, mode="wb") as out:
        out.write(data if isinstance(data, bytes) else data.encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, p)


def event(r, what, **more):
    r["updated"] = now()
    with LOG.open("a") as out:
        print(
            json.dumps(dict(at=r["updated"], sha256=r["sha256"], action=what, **more)),
            file=out,
            flush=True,
        )
        os.fsync(out.fileno())


def save():
    atomic(DB, json.dumps(records, indent=1, ensure_ascii=False))


def publish(worker="Idle"):
    save()
    OUT.mkdir(exist_ok=True)
    data = sorted(
        (dict(r) for r in records.values()), key=lambda x: x["updated"], reverse=True
    )
    for r in data:
        if r.get("audit_alert"):
            r["error"] = "S3 object missing or changed. Review history. " + r["error"]
            r["phase"] = "Check S3 copy"
            r["s3"] = ""
        if r.get("drive_missing"):
            r["drive_id"] = ""
        if r.get("s3_error"):
            r["error"] = r["s3_error"]
    report = read(S / "audit.json", {})
    if report:
        worker += (
            " · S3 inventory "
            + report["at"]
            + " · "
            + str(len(report["alerts"]))
            + " alerts"
        )
    atomic(OUT / "Library.html", render(data, now(), worker, shutil.disk_usage(S).free))
    atomic(OUT / "manifest.json", DB.read_bytes())
    atomic(OUT / "events.jsonl", LOG.read_bytes())
    fields = [
        "sha256",
        "size",
        "name",
        "phase",
        "s3",
        "drive_id",
        "paths",
        "removed",
        "note",
        "batch",
        "drive_checked",
        "drive_parent",
        "drive_error",
        "safe_path",
        "updated",
        "error",
    ]
    import io

    for label, select in [
        ("All files", data),
        ("To Google Drive", [r for r in data if not r["drive_id"]]),
    ]:
        stream = io.StringIO()
        w = csv.writer(stream)
        w.writerow(fields)
        for r in select:
            vals = [
                json.dumps(r[k], ensure_ascii=False)
                if isinstance(r.get(k), list)
                else str(r.get(k, ""))
                for k in fields
            ]
            w.writerow(
                ["'" + v if v.startswith(("=", "+", "-", "@")) else v for v in vals]
            )
        atomic(OUT / (label + ".csv"), stream.getvalue())


def item(h, z, paths, batch, note):
    if not re.fullmatch("[a-f0-9]{64}", h) or z <= 0:
        raise ValueError("Invalid identity")
    if h not in records:
        records[h] = {
            "sha256": h,
            "size": z,
            "name": Path(paths[0]).name,
            "paths": [],
            "removed": [],
            "s3": "",
            "drive_id": "",
            "phase": "Queued",
            "batch": batch,
            "note": note,
            "error": "",
            "updated": now(),
            "reclaimed_bytes": 0,
            "sources": [],
            "released": [],
            "created": now(),
            "attempts": 0,
        }
        event(records[h], "enrolled", batch=batch)
    r = records[h]
    if r["size"] != z:
        raise ValueError("Size mismatch")
    for p in paths:
        if p not in r["paths"]:
            r["paths"].append(p)
            event(r, "origin", path=p)
    return r


def proof(r, kind, value, source):
    if not value or r[kind] == value:
        return
    if kind == "s3":
        remote(value)
    if kind == "drive_id" and not re.fullmatch("[0-9a-zA-Z_-]{10,}", value):
        raise ValueError("Invalid Drive ID")
    if r[kind]:
        return
    r[kind] = value
    r[kind + "_verified"] = now()
    r[kind + "_proof"] = source
    r["phase"] = "Drive verified" if r["drive_id"] else "S3 verified"
    event(r, "copy verified", destination=kind, ref=value, method=source)


def removed(r, path, file_key):
    if path not in r["removed"]:
        r["removed"].append(path)
        event(r, "removed", path=path)
    if file_key not in r["released"]:
        r["released"].append(file_key)
        r["reclaimed_bytes"] += r["size"]


def ingest():
    for prefix in ["Video", "Additional video"]:
        allrows = list(rows(DOC / (prefix + " cleanup - 2026-12-27.jsonl")))
        for x in allrows:
            if (
                x["action"] != "verified_drive"
                or x["hash"] != x["drive_sha256"]
                or x["drive_bytes"] != x["size"]
            ):
                continue
            paths = [p for p in x["paths"] if "DriveVideoUpload-" not in p]
            r = item(
                x["hash"],
                x["size"],
                paths,
                "Earlier cleanup",
                "Imported from "
                + prefix
                + " cleanup log. Local names may include hard links.",
            )
            proof(
                r,
                "drive_id",
                x["drive_id"],
                "Drive metadata and local SHA-256, " + x["when"],
            )
            for p in paths:
                if any(
                    y.get("path") == p and y["action"] == "unlinked" for y in allrows
                ):
                    removed(r, p, str(x["ino"]))
    job = read(OLD / "job.json", {})
    done = read(OLD / "verified.json", {})
    releases = list(rows(OLD / "reclaimed.jsonl"))
    for x in job.get("files", []):
        r = item(
            x["hash"],
            x["size"],
            x["paths"],
            "Video batch",
            "Tracked by the earlier video transfer. The separate uploader manages the local originals.",
        )
        g = done.get(Path(x["paths"][0]).name, {})
        if g.get("sha256") == x["hash"] and g.get("size") == x["size"]:
            proof(r, "drive_id", g["drive_id"], "Earlier uploader SHA-256 readback")
        for y in releases:
            if y["sha256"] == x["hash"] and y["path"] in r["paths"]:
                removed(r, y["path"], str(x["ino"]))
        if not (r["s3"] or r["drive_id"]) and not r.get("drive_error"):
            r["phase"] = "Drive pending"
        if x["ino"] == 128029329:
            if any(
                y["sha256"] == x["hash"] and y["path"].startswith(job["stage"] + "/")
                for y in releases
            ):
                for old in x["paths"]:
                    removed(r, old, str(x["ino"]))
            if r["note"].startswith("Tracked by"):
                r["note"] = (
                    "Earlier Fernwater render. The original path now holds a newer version."
                )
        if (
            x["ino"] == 118166658
            and (OLD / "AWS verification.md").exists()
            and x["hash"] in (OLD / "AWS verification.md").read_text()
        ):
            proof(
                r,
                "s3",
                ROOT + "Video-backups/2026-12-27/09-new-orleans.mp4",
                "S3 full readback, AWS verification.md",
            )
    for x in rows(OLD / "s3-verified.jsonl"):
        if x["hash"] not in records:
            if (
                x["hash"]
                != "07d669e501325f0098b20b34f8a3944156c881abc4f7e659538fdfa9b6f6c6fc"
            ):
                continue
            r = item(
                x["hash"],
                x["size"],
                [x["source"]],
                "Video batch",
                "Revised Fernwater. Keep locally.",
            )
            r["name"] = x["name"]
        r = records[x["hash"]]
        if x["size"] == r["size"]:
            proof(
                r,
                "s3",
                x["remote"].replace("awsbackup:", "s3://", 1),
                "Full S3 readback " + str(x["when"]),
            )


def onboard():
    direct = read(S / "direct.json")
    for x in read(S / "candidates.json"):
        r = item(
            x["sha256"],
            x["size"],
            [x["path"]],
            "Dec 27 media",
            "Reviewed media or archive. Source catalog status at selection: "
            + x["status"],
        )
        if r["batch"] != "Dec 27 media":
            continue
        if x not in r["sources"]:
            r["sources"].append(x)
        for f in direct:
            if f["sha256"] == r["sha256"] and f["size"] == r["size"]:
                proof(
                    r,
                    "drive_id",
                    f["drive_id"],
                    "Live downloadable Drive listing, SHA-256 and size matched on Dec 27",
                )


def sha(p):
    with p.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def remote(uri):
    if not uri.startswith(ROOT) and uri not in {
        "s3://teleion-laptop-backup-20261220-k7m2/" + x["key"]
        for x in read(S / "legacy-verified.json", [])
    }:
        raise ValueError("Wrong bucket")
    return uri.replace("s3://", "awsbackup:", 1)


def cli(*args, timeout=3600, folder=FOLDER):
    cmd = [
        RC,
        *args,
        "--retries",
        "1",
        "--low-level-retries",
        "3",
        "--timeout",
        "100s",
        "--contimeout",
        "20s",
        "--s3-no-check-bucket",
    ]
    if "gdrive:" in " ".join(args):
        cmd += ["--drive-root-folder-id", folder, "--tpslimit", "1"]
    q = sp.run(cmd, capture_output=True, timeout=timeout, check=False)
    if q.returncode:
        err = q.stderr.decode(errors="replace")
        raise RuntimeError(
            "Drive quota exceeded"
            if "rateLimitExceeded" in err
            else (
                "rclone "
                + args[0]
                + " failed "
                + str(q.returncode)
                + " "
                + err.splitlines()[-1][:160]
                if err
                else "Transfer failed"
            )
        )
    return q.stdout


def upload(src, uri):
    cli(
        "copyto",
        str(src),
        remote(uri),
        "--immutable",
        "--checksum",
        "--s3-server-side-encryption",
        "AES256",
        "--s3-upload-cutoff",
        "32M",
        "--s3-chunk-size",
        "16M",
        "--s3-upload-concurrency",
        "1",
    )


def readback(uri, h, z):
    # Stream in bounded chunks, including large files. Reject partial reads and extra data.
    digest = hashlib.sha256()
    total = 0
    with sp.Popen(
        [
            RC,
            "cat",
            remote(uri),
            "--s3-no-check-bucket",
            "--retries",
            "1",
            "--timeout",
            "100s",
            "--contimeout",
            "20s",
        ],
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
    ) as proc:
        for part in iter(lambda: proc.stdout.read(1024 * 1024), b""):
            digest.update(part)
            total += len(part)
        if proc.wait() or total != z or digest.hexdigest() != h:
            raise ValueError("S3 readback mismatch")


def pack_catalog():
    save()
    gz = gzip.compress(
        json.dumps(
            {
                "schema": 1,
                "drive_folder": FOLDER,
                "records": records,
                "events": list(rows(LOG)),
                "legacy_mirror": read(S / "legacy-verified.json", []),
            },
            sort_keys=True,
        ).encode(),
        mtime=0,
    )
    p = S / "receipt.json.gz"
    atomic(p, gz)
    return p, hashlib.sha256(gz).hexdigest()


def snapshot():
    p, h = pack_catalog()
    uri = PREFIX + "receipts/" + h + ".json.gz"
    if (S / "last-receipt").exists() and (S / "last-receipt").read_text() == uri:
        return
    upload(p, uri)
    readback(uri, h, p.stat().st_size)
    atomic(S / "last-receipt", uri)
    atomic(OUT / "Recovery pointer.txt", uri + "\nSHA-256 " + h + "\n")


def fingerprint(p):
    s = p.lstat()
    if not stat.S_ISREG(s.st_mode) or p.resolve() != p:
        raise ValueError("Changed path type")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_nlink)


def status(r):
    if r["drive_id"]:
        return "Drive verified"
    if r["s3"]:
        return "S3 verified"
    return "Queued"


def next_key(r):
    h = r["sha256"]
    return PREFIX + "objects/" + h[:2] + "/" + h + Path(r["name"]).suffix.lower()


def audit(force=False):
    # Check object presence and size without recurring video downloads.
    path = S / "audit.json"
    if not force and path.exists() and time.time() - path.stat().st_mtime < 86400:
        return
    objects = json.loads(
        cli(
            "lsjson",
            "awsbackup:teleion-laptop-backup-20261220-k7m2",
            "--files-only",
            "--recursive",
            timeout=180,
        )
    )
    sizes = {
        "s3://teleion-laptop-backup-20261220-k7m2/" + f["Path"]: f["Size"]
        for f in objects
    }
    result = {"at": now(), "checked": 0, "alerts": []}
    for r in records.values():
        if not r["s3"]:
            continue
        result["checked"] += 1
        problem = sizes.get(r["s3"]) != r["size"]
        if problem:
            result["alerts"].append(r["s3"])
        if problem != r.get("audit_alert", False):
            event(r, "audit warning" if problem else "audit restored", ref=r["s3"])
        r["audit_alert"] = problem
    atomic(path, json.dumps(result, indent=2))
    atomic(OUT / "S3 audit.json", path.read_bytes())


# All copies are additive. Never rename, sync, overwrite or remove media.
VIDEO_FOLDER = "1Jxv5B8kDsgqyEU2vCo3i0E1v8DHXe4rS"
FAILURES = (OSError, ValueError, KeyError, TypeError, RuntimeError, sp.SubprocessError)


def stopped():
    return (S / "PAUSE").exists()


def local(r):
    for name in dict.fromkeys([r.get("safe_path", "")] + r["paths"]):
        if not name:
            continue
        p = Path(name)
        try:
            if (
                p.is_relative_to(Path.home())
                and p.resolve() == p
                and p.is_file()
                and p.stat().st_size == r["size"]
                and sha(p) == r["sha256"]
            ):
                return p
        except OSError:
            continue
    return None


def pending(r):
    return not r["drive_id"] or bool(r.get("drive_missing"))


def retry_later(r, lane, err):
    n = r.get(lane + "_attempts", 0) + 1
    r[lane + "_attempts"] = n
    r[lane + "_after"] = time.time() + min(6 * 3600, 300 * 2 ** min(7, n))
    r[lane + "_error"] = str(err)[:200]
    r["phase"] = lane.upper() + " retry pending"
    event(
        r,
        "retry",
        provider=lane,
        reason=r[lane + "_error"],
        next_attempt=r[lane + "_after"],
    )
    save()


def reset_error(r, lane):
    r[lane + "_attempts"] = 0
    r[lane + "_after"] = 0
    r[lane + "_error"] = ""


def match(r, m):
    return (
        bool(m.get("ID"))
        and m.get("Size") == r["size"]
        and m.get("Hashes", {}).get("sha256") == r["sha256"]
    )


def confirm(r, m, parent):
    if not match(r, m):
        raise ValueError("Drive ID, size or SHA-256 missing or different")
    if r["drive_id"] and r["drive_id"] != m["ID"]:
        r.setdefault("previous_drive_ids", []).append(r["drive_id"])
        r["drive_id"] = ""
    proof(r, "drive_id", m["ID"], "Drive size and SHA-256 match")
    r.update(
        drive_parent=parent,
        drive_checked=now(),
        drive_missing=False,
        phase="Drive verified",
    )
    reset_error(r, "drive")
    r["error"] = ""
    save()


def listing(parent):
    return json.loads(
        cli(
            "lsjson",
            "gdrive:",
            "--files-only",
            "--drive-skip-shortcuts",
            "--hash-type",
            "sha256",
            timeout=120,
            folder=parent,
        )
    )


def reconcile_folder(parent):
    files = listing(parent)
    byhash = {x.get("Hashes", {}).get("sha256"): x for x in files}
    byid = {x["ID"]: x for x in files if x.get("ID")}
    for r in records.values():
        if r.get("drive_parent") == parent and r["drive_id"]:
            m = byid.get(r["drive_id"], {})
            if match(r, m):
                r["drive_checked"] = now()
                if r.get("drive_missing"):
                    confirm(r, m, parent)
            elif not r.get("drive_missing"):
                r["drive_missing"] = True
                r["drive_error"] = (
                    "Missing or changed at last verified location. Check for a move."
                )
                event(r, "Drive audit alert", previous=r["drive_id"])
        if pending(r) and match(r, byhash.get(r["sha256"], {})):
            confirm(r, byhash[r["sha256"]], parent)
    save()


def scan():
    checks = read(S / "drive-checks.json", {})
    parents = {r.get("drive_parent") for r in records.values()} - {None, ""}
    parents.update([VIDEO_FOLDER, FOLDER])
    for parent in sorted(
        parents,
        key=lambda k: (
            k not in (FOLDER, VIDEO_FOLDER),
            checks.get(k, {}).get("success", 0),
            k,
        ),
    ):
        if stopped():
            return
        row = checks.get(parent, {})
        interval = (
            1800
            if parent in [VIDEO_FOLDER, FOLDER]
            and any(pending(r) for r in records.values())
            else 86400
        )
        if (
            row.get("success", 0) + interval > time.time()
            or row.get("retry", 0) > time.time()
        ):
            continue
        try:
            reconcile_folder(parent)
            checks[parent] = {"success": time.time()}
        except FAILURES as err:
            checks[parent] = {
                **row,
                "retry": time.time() + 1800,
                "issue": str(err)[:150],
            }
            atomic(S / "drive-checks.json", json.dumps(checks))
            break
        atomic(S / "drive-checks.json", json.dumps(checks))
        if sum(time.time() - v.get("success", 0) < 180 for v in checks.values()) >= 3:
            break


def migrate(r):
    if stopped():
        raise ValueError("Paused")
    if not pending(r):
        return
    src = local(r)
    if not src and r["s3"] and not r.get("audit_alert"):
        src = remote(r["s3"])
    if not src:
        raise ValueError("No matching source. Inspect original path, Drive ID and S3.")
    name = Path(r["name"])
    dest = "gdrive:" + name.stem[:80] + " [" + r["sha256"] + "]" + name.suffix
    if r.get("drive_missing"):
        dest = (
            "gdrive:Recovered-" + r["drive_id"][:12] + "-" + r["sha256"] + name.suffix
        )
    r["phase"] = "Uploading to Drive"
    event(r, "Drive transfer started", destination=dest)
    publish("Copying to Drive · " + r["name"])
    cli(
        "copyto",
        str(src),
        dest,
        "--immutable",
        "--checksum",
        "--drive-chunk-size",
        "32M",
        timeout=14400,
    )
    meta = json.loads(
        cli("lsjson", dest, "--stat", "--hash-type", "sha256", timeout=180)
    )
    confirm(r, meta, FOLDER)
    publish("Verified Drive copy · " + r["name"])


def transfer(r):
    if stopped() or r["s3"]:
        return
    src = local(r)
    if not src:
        raise ValueError("No matching local source")
    target = next_key(r)
    r["phase"] = "Uploading to S3"
    event(r, "sending", destination=target)
    publish("Backing up to S3 · " + r["name"])
    upload(src, target)
    publish("Reading back S3 · " + r["name"])
    readback(target, r["sha256"], r["size"])
    proof(r, "s3", target, "Full S3 readback and SHA-256 match")
    reset_error(r, "s3")
    save()


def running(pid, needle):
    return (
        needle
        in sp.run(
            ["/bin/ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
    )


def drive_queue():
    old = running(39494, "DriveVideoUpload-8w35vszv") and time.time() < 1798416000
    rescue = running(54365, "python3") and time.time() < 1798416000
    eligible = [
        r
        for r in records.values()
        if pending(r)
        and r.get("drive_after", 0) <= time.time()
        and not (
            old
            and r["batch"] == "Video batch"
            and not r["name"].endswith("(revised 04-00).mp4")
        )
        and not (rescue and r.get("safe_path") and "Safety copies/" in r["safe_path"])
    ]
    # Never cap the number of attempts. Give other records a turn during backoff.
    eligible.sort(
        key=lambda r: (not r["removed"], r.get("drive_attempts", 0), r["size"])
    )
    for r in eligible[:2]:
        if stopped():
            return
        try:
            migrate(r)
        except FAILURES as err:
            retry_later(r, "drive", err)
            if "quota" in str(err).lower():
                return


def store_catalog():
    # Upload a version when coverage or recorded notes change, and at least once daily.
    current = read(S / "drive-receipt.json", {})
    signature = hashlib.sha256(
        json.dumps(
            [
                (k, r["drive_id"], r["s3"], r["note"], r.get("drive_missing"))
                for k, r in records.items()
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if (
        current.get("signature") == signature
        and time.time() - current.get("time", 0) < 86400
    ):
        return
    p, digest = pack_catalog()
    dest = "gdrive:Recovery catalog " + digest + ".json.gz"
    cli("copyto", str(p), dest, "--immutable", "--checksum", timeout=180)
    m = json.loads(cli("lsjson", dest, "--stat", "--hash-type", "sha256", timeout=120))
    if not match({"size": p.stat().st_size, "sha256": digest}, m):
        raise ValueError("Drive catalog verification failed")
    data = {
        "time": time.time(),
        "checked": now(),
        "signature": signature,
        "sha256": digest,
        "id": m["ID"],
    }
    atomic(S / "drive-receipt.json", json.dumps(data))
    atomic(OUT / "Drive recovery.json", json.dumps(data, indent=2))


def cycle():
    ingest()
    for p in S.glob("connector-*.json"):
        m = read(p)
        r = records.get(m.get("Hashes", {}).get("sha256"))
        if r and not r["drive_id"] and m.get("parent") in (FOLDER, VIDEO_FOLDER):
            confirm(r, m, m["parent"])
    if stopped():
        publish("Transfers paused. Automatic removal disabled.")
        return
    alerts = {}
    for p in S.glob("rescue-*.json"):
        h = p.stem[7:]
        if h in records and not records[h]["drive_id"]:
            confirm(records[h], read(p), FOLDER)
    publish("Checking Google Drive")
    try:
        audit()
    except FAILURES as err:
        alerts["S3 audit"] = str(err)[:160]
    scan()
    drive_queue()
    if stopped():
        publish("Paused")
        return
    ingest()
    old = running(45307, "s3.py") and time.time() < 1798416000
    queue = [
        r
        for r in records.values()
        if not r["s3"]
        and (
            r.get("enabled")
            or (r["batch"] == "Video batch" and not old and not r["removed"])
        )
        and r.get("s3_after", 0) <= time.time()
    ]
    for r in sorted(queue, key=lambda r: (not pending(r), r["size"]))[:1]:
        if stopped():
            break
        try:
            transfer(r)
        except FAILURES as err:
            retry_later(r, "s3", err)
    if not stopped():
        try:
            snapshot()
        except FAILURES as err:
            alerts["S3 catalog"] = str(err)[:180]
        try:
            store_catalog()
        except FAILURES as err:
            alerts["Drive catalog"] = str(err)[:180]
    atomic(
        OUT / "Health.json",
        json.dumps(
            {
                "checked": now(),
                "alerts": alerts,
                "folders": read(S / "drive-checks.json", {}),
                "pending": sum(pending(r) for r in records.values()),
            },
            indent=2,
        ),
    )
    publish(
        "Paused"
        if stopped()
        else (
            " · ".join(alerts) + " needs retry" if alerts else "Waiting for next check"
        )
    )


def restore(r, directory):
    if not r["s3"]:
        if r["drive_id"]:
            print(
                "Download at https://drive.google.com/open?id=" + r["drive_id"],
                "and verify SHA-256",
                r["sha256"],
            )
            return
        raise ValueError("No verified remote copy")
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / Path(r["name"]).name
    if dest.exists():
        raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=directory) as d:
        tmp = Path(d) / "download"
        cli("copyto", remote(r["s3"]), str(tmp), "--immutable", timeout=14400)
        if tmp.stat().st_size != r["size"] or sha(tmp) != r["sha256"]:
            raise ValueError("Restore checksum mismatch")
        os.link(tmp, dest)
    print("Verified restore", dest)


def enroll(paths):
    # Explicit inputs only; no shell globbing in the worker.
    for p in paths:
        p = Path(p).expanduser().absolute()
        if (
            not p.is_relative_to(Path.home())
            or p.suffix.lower()
            not in (
                ".mp4",
                ".webm",
                ".mov",
                ".mkv",
                ".m4a",
                ".wav",
                ".flac",
                ".mp3",
                ".jpg",
                ".png",
                ".zip",
                ".pdf",
            )
            or any(s.startswith(".") for s in p.parts)
            or p.is_relative_to(Path.home() / "Library")
            or p.is_relative_to(BASE)
        ):
            raise ValueError("Unsupported path")
        dev, ino, z, t, n = fingerprint(p)
        if z > 500000000 or n != 1 or time.time() - t / 1e9 < 86400:
            raise ValueError("Use a stable, single-link file under 500 MB")
        h = sha(p)
        if h in records:
            raise ValueError("Already cataloged: " + h)
        r = item(h, z, [str(p)], "Manual", "Explicit enrollment")
        r.update(
            sources=[
                {
                    "path": str(p),
                    "dev": dev,
                    "ino": ino,
                    "size": z,
                    "mtime": t,
                    "nlink": n,
                    "sha256": h,
                }
            ],
            enabled=True,
            release_ok=False,
            release_until=0,
        )
        event(r, "queued", offload=False)
        save()


def find(prefix):
    values = [r for k, r in records.items() if k.startswith(prefix)]
    if len(prefix) < 8 or len(values) != 1:
        raise ValueError("Use at least eight unique SHA-256 characters")
    return values[0]


def main(args):
    cmd = args[0] if args else "status"
    if cmd == "pause":
        (S / "PAUSE").touch()
        print("Paused before the next transfer")
        return
    if cmd == "stop-migration":
        (S / "PAUSE").touch()
        return
    if cmd == "resume":
        (S / "PAUSE").unlink(missing_ok=True)
        return
    if not DB.exists():
        raise FileNotFoundError("Missing catalog. Recover from S3 receipt.")
    if cmd in ("status", "restore"):
        records.update(read(DB))
        if cmd == "restore":
            restore(find(args[1]), Path(args[2]).expanduser())
            return
        from collections import Counter

        print(Counter(r["phase"] for r in records.values()))
        print("Paused" if (S / "PAUSE").exists() else "Enabled", OUT / "Library.html")
        return
    with (S / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Worker busy. Retry after this batch.")
            sys.exit(2)
        records.update(read(DB))
        if cmd == "run":
            try:
                cycle()
            except (
                ValueError,
                RuntimeError,
                OSError,
                sp.SubprocessError,
                KeyError,
                IndexError,
                TypeError,
            ) as exc:
                publish("Worker check failed. See service.log. " + str(exc)[:110])
                raise
            return
        if cmd == "audit":
            audit(True)
            publish("S3 audit finished")
            snapshot()
            return
        if cmd == "queue-drive":
            print(
                "Automatic for every pending record",
                sum(pending(x) for x in records.values()),
            )
            return
        if cmd == "migrate":
            migrate(find(args[1]))
            snapshot()
            return
        if cmd == "note":
            r = find(args[1])
            r["note"] += " | " + args[2]
            event(r, "note", note=args[2])
        elif cmd == "retry":
            r = find(args[1])
            r.update(
                error="",
                attempts=0,
                after=0,
                drive_attempts=0,
                drive_after=0,
                phase=status(r),
            )
            reset_error(r, "s3")
            reset_error(r, "drive")
            event(r, "retry requested")
        elif cmd in ("add", "offload"):
            enroll(args[1:])
        elif cmd == "refresh":
            ingest()
        else:
            raise ValueError(
                "Commands: status run add offload refresh note pause resume restore retry migrate"
            )
        publish("Updated")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (
        ValueError,
        RuntimeError,
        OSError,
        sp.SubprocessError,
        KeyError,
        IndexError,
        TypeError,
    ) as err:
        print(now(), type(err).__name__, str(err)[:350], file=sys.stderr, flush=True)
        sys.exit(1)
