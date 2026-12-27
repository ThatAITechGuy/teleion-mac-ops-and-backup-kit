"""Offline, self-contained HTML snapshot of video backups and local cleanup."""

from html import escape
from urllib.parse import quote


def _text(value):
    return escape(str(value or ""), quote=True)


def _bytes(value):
    if value is None:
        return "Unknown"
    size = max(0, int(value))
    for divisor, unit in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
        if size >= divisor:
            return f"{size / divisor:,.2f} {unit}"
    return f"{size:,} B"


def _record(row):
    paths = list(dict.fromkeys(row.get("paths") or []))
    removed = set(row.get("removed") or [])
    drive = str(row.get("drive_id") or "").strip()
    s3 = str(row.get("s3") or "").strip()
    copies = []
    if drive:
        link = "https://drive.google.com/open?id=" + quote(drive, safe="")
        copies.append(
            f'<dt>Google Drive</dt><dd><a href="{link}" target="_blank" rel="noopener noreferrer">Open verified copy ↗</a></dd>'
        )
    else:
        copies.append("<dt>Google Drive</dt><dd>Drive pending</dd>")
    if s3:
        copies.append(f"<dt>Amazon S3</dt><dd><code>{_text(s3)}</code></dd>")
    if removed and all(p in removed for p in paths):
        local = "Removed"
    elif removed:
        local = "Partly removed"
    elif paths:
        local = "No removal logged"
    else:
        local = "Unknown"
    label = (
        "Drive + S3"
        if drive and s3
        else "Drive verified"
        if drive
        else "S3 only"
        if s3
        else "Unverified"
    )
    tags = ["drive" if drive else "drive-pending"]
    if not drive:
        tags.append("s3-only" if s3 else "pending")
    if removed:
        tags.append("removed")
    if row.get("error") or row.get("drive_error"):
        tags.append("errors")

    def entry(label, text, kind=""):
        if not text:
            return ""
        return f'<dt>{label}</dt><dd class="{kind}">{_text(text)}</dd>'

    original = []
    for path in paths + sorted(removed.difference(paths)):
        state = "Removed" if path in removed else "Original"
        original.append(f"<li><span>{state}</span> <code>{_text(path)}</code></li>")
    phase = _text(str(row.get("phase") or "Awaiting update").replace("_", " "))
    note = entry("Note", row.get("note")) + entry(
        "Verified local path", row.get("safe_path")
    )
    error = entry("Drive error", row.get("drive_error"), "warning")
    if row.get("error") != row.get("drive_error"):
        error += entry("Error", row.get("error"), "warning")
    checked = entry("Drive checked", row.get("drive_checked"))
    parent = entry("Drive folder", row.get("drive_parent"))
    batch = entry("Batch", row.get("batch"))
    updated = entry("Last update", row.get("updated"))
    original_html = (
        "<dt>Original paths</dt><dd><ul>" + "".join(original) + "</ul></dd>"
        if original
        else ""
    )
    alert = '<span class="warning"> · Check error</span>' if error else ""
    badge = "verified" if drive else "pending"
    name = _text(row.get("name") or "Untitled file")
    amount = max(0, int(row.get("size") or 0))
    html = f"""
    <details data-status="{" ".join(tags)}" data-bytes="{amount}">
      <summary>
        <span class="title"><strong>{name}</strong><small>{phase}{alert}</small></span>
        <span class="size">{_bytes(amount)}</span>
        <span class="badge {badge}">{label}</span>
        <span class="local">{local}</span>
      </summary>
      <dl>{error}{note}{"".join(copies)}{checked}{parent}{original_html}
        <dt>SHA-256</dt><dd><code>{_text(row.get("sha256"))}</code></dd>
        {batch}{updated}
      </dl>
    </details>"""
    return html, tags


def render(records, updated, worker, free_bytes) -> str:
    """Render a snapshot from records grouped by SHA-256, without reading the disk."""
    rows = list(records)
    groups = (
        ("all", "All"),
        ("drive-pending", "Drive pending"),
        ("s3-only", "S3 only"),
        ("pending", "No verified copy"),
        ("drive", "Drive verified"),
        ("removed", "Past removals"),
        ("errors", "Errors"),
    )
    count = dict.fromkeys((key for key, _ in groups), 0)
    count["all"] = len(rows)
    total = verified = s3_only = reclaimed = 0
    measured = False
    contents = []
    for row in rows:
        html, tags = _record(row)
        contents.append(html)
        for tag in tags:
            count[tag] += 1
        size = max(0, int(row.get("size") or 0))
        total += size
        if "drive" in tags:
            verified += size
        if "s3-only" in tags:
            s3_only += size
        if row.get("reclaimed_bytes") is not None:
            reclaimed += max(0, int(row["reclaimed_bytes"]))
            measured = True

    filters = "".join(
        f'<button type="button" data-filter="{key}" aria-pressed="{str(key == "all").lower()}">{label} <b>{count[key]:,}</b></button>'
        for key, label in groups
    )
    cleanup = (
        f"Recorded past removals total {_bytes(reclaimed)}."
        if measured
        else "Past removal totals are unavailable."
    )
    coverage = f"{100 * verified / total:.1f}%" if total else "0%"
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Google Drive migration · MacBook Air</title>
<style>{_STYLE}</style>
</head><body>
<main>
<header>
  <div><div class="eyebrow">MacBook Air &nbsp; / &nbsp; Offload library</div><h1>Google Drive migration</h1></div>
  <div class="refresh"><span>Snapshot<br><strong>{_text(updated)}</strong></span>
    <button id="reload" type="button">↻ &nbsp; Reload</button></div>
</header>
<div class="worker"><strong>Backup process</strong> &nbsp; {_text(worker)}</div>
<section class="metrics" aria-label="Storage totals">
  <div><small>Verified on Google Drive</small><strong>{_bytes(verified)}</strong><span>{count["drive"]:,} of {len(rows):,} unique files</span></div>
  <div><small>Drive pending</small><strong>{_bytes(total - verified)}</strong><span>{count["drive-pending"]:,} files including S3 only</span></div>
  <div><small>S3 only</small><strong>{_bytes(s3_only)}</strong><span>{count["s3-only"]:,} files awaiting Drive</span></div>
  <div><small>Free on disk</small><strong>{_bytes(free_bytes)}</strong><span>At last update</span></div>
</section>
<div class="coverage"><span>Share of {_bytes(total)} verified on Google Drive</span><strong>{coverage}</strong></div>
<progress max="{total or 1}" value="{verified}" aria-label="File bytes verified on Google Drive"></progress>
<p class="explain"><a href="Guide.md">Guide</a> · <a href="To%20Google%20Drive.csv">Drive migration queue</a> · <a href="All%20files.csv">All records</a> · <a href="events.jsonl">History</a><br>
Each SHA-256 counts once. Drive pending includes files backed up only to S3 and files without a verified copy.<br>
<strong>Automatic removal is off.</strong> {cleanup} Original paths reflect the cleanup history.</p>
<section aria-label="Backup inventory">
  <div class="tools"><h2>Inventory</h2>
  <input id="query" type="search" placeholder="Search names, paths, hashes…" aria-label="Search file records" autocomplete="off"></div>
  <nav aria-label="Filter by status">{filters}</nav>
  <div class="sub"><span id="matches" role="status">{len(rows):,} results · {_bytes(total)}</span><span>Expand any row for recovery details</span></div>
  <div class="list">
    <div class="head"><span>File and phase</span><span>Size</span><span>Verified copies</span><span>Local history</span></div>
    {"".join(contents)}
    <p id="empty" {("hidden" if rows else "")}>No files to show.</p>
  </div>
</section>
<footer>This report is a local snapshot. Reload to see changes written by the backup process. Opening a cloud link requires an internet connection.</footer>
</main>
<script>{_SCRIPT}</script>
</body></html>"""


_STYLE = """
*{box-sizing:border-box}
:root{color-scheme:light;--ink:#172c32;--muted:#536870;--line:#d7e1e1;--accent:#00685b}
body{margin:0;background:#f5f7f6;color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1160px;margin:auto;padding:48px 36px}
header,.tools,.refresh,.sub,.coverage{display:flex;align-items:center;justify-content:space-between;gap:18px}
.eyebrow,.head{text-transform:uppercase;letter-spacing:.1em;font-size:11px;font-weight:700;color:var(--muted)}
h1,h2{line-height:1.14;letter-spacing:-.04em;margin:6px 0;font-weight:650}
h1{font-size:clamp(32px,5vw,48px)}h2{font-size:26px}
.refresh,.sub,.coverage,.explain,footer,small,.metrics span,.worker{font-size:13px;color:var(--muted)}
.refresh{text-align:right}.worker{margin:12px 0 26px;overflow-wrap:anywhere}
button,input{font:inherit;border-radius:8px;border:1px solid var(--line);background:white;color:var(--ink);padding:8px 13px}
button{cursor:pointer;font-size:13px;font-weight:550;white-space:nowrap}button:hover,summary:hover{background:#edf5f3}
button[aria-pressed=true]{background:var(--ink);border-color:var(--ink);color:white}
button b{margin-left:5px;opacity:.8;font-weight:500}
:focus-visible{outline:3px solid #42a796;outline-offset:2px}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);border-radius:14px;overflow:hidden;border:1px solid var(--line)}
.metrics div{background:white;padding:20px}.metrics div:first-child{background:#123e40;color:white}
.metrics div:first-child :is(small,span){color:#cae6df}.metrics strong{display:block;font-size:clamp(21px,3vw,31px);letter-spacing:-.04em;margin:2px 0}
.coverage{margin-top:22px}.coverage strong,a{color:var(--accent)}
progress{height:8px;appearance:none;width:100%;border:0;background:#dce5e3;border-radius:8px;overflow:hidden}
progress::-webkit-progress-bar{background:#dce5e3}progress::-webkit-progress-value{background:#098476}progress::-moz-progress-bar{background:#098476}
.explain{margin:6px 0 32px;max-width:880px}
input{width:min(100%,340px);font-size:14px}nav{display:flex;gap:7px;flex-wrap:wrap;margin:15px 0}
.list{border:1px solid var(--line);border-radius:12px;background:white;overflow:hidden}
.sub{margin-bottom:8px;font-size:12px}
.head,summary{display:grid;grid-template-columns:minmax(0,1fr) 114px 134px 125px;gap:12px;align-items:center;padding:14px 20px}
.head{padding-left:44px;background:#edf1f0}details{border-top:1px solid var(--line)}
summary{cursor:pointer;list-style:none;position:relative;padding-left:44px}
summary::-webkit-details-marker{display:none}summary:before{content:"›";position:absolute;left:19px;color:var(--accent);font-size:23px}
details[open] summary:before{transform:rotate(90deg)}details[open] summary{background:#f2f8f7}
.title,dd{overflow-wrap:anywhere}.title small{display:block;margin-top:3px}.title small:first-letter{text-transform:uppercase}
.badge{width:fit-content;padding:4px 10px;border-radius:20px;font-weight:600;font-size:12px}
.verified{color:#00594c;background:#daf4eb}.pending{color:#82460b;background:#fff0d8}
.local,.size{font-size:14px}.local{color:var(--muted)}.warning{color:#a13324}
dl{display:grid;grid-template-columns:115px minmax(0,1fr);margin:0;gap:10px;padding:20px 44px;font-size:14px}
dt,li span{color:var(--muted)}dd,ul{margin:0;padding:0;white-space:pre-wrap}li{list-style:none;margin-bottom:4px}
code{font:12px/1.6 ui-monospace,Menlo,monospace;user-select:all}
footer{padding:20px 0}#empty{text-align:center;padding:18px}
@media(max-width:830px){main{padding:27px 18px}.metrics{grid-template-columns:repeat(2,1fr)}.metrics div{padding:15px}.head{display:none}
summary{grid-template-columns:1fr auto;gap:8px;padding-left:34px}summary:before{left:12px}.local{text-align:right}
dl{grid-template-columns:1fr;gap:4px;padding:15px}dd{margin-bottom:8px}}
@media(max-width:600px){header,.tools{display:block}.refresh{text-align:left;margin-top:16px}input{width:100%;margin-top:10px}
.sub span+span{display:none}.metrics div{padding:12px}.metrics span,.metrics small{font-size:12px}}
"""

_SCRIPT = r"""
const query=document.querySelector('#query'), buttons=[...document.querySelectorAll('[data-filter]')];
const rows=[...document.querySelectorAll('details')].map(el=>({
  el,text:el.textContent.toLowerCase(),tags:el.dataset.status.split(' '),bytes:Number(el.dataset.bytes)
}));
let filter='all';
function refresh(){
  const parts=query.value.trim().toLowerCase().split(/\s+/);
  let count=0, bytes=0;
  for(const row of rows){
    row.el.hidden=!(filter==='all'||row.tags.includes(filter))||!parts.every(s=>row.text.includes(s));
    if(!row.el.hidden){count++;bytes+=row.bytes;}
  }
  const unit=Math.min(4,Math.floor(Math.log10(Math.max(1,bytes))/3));
  const label=(bytes/1000**unit).toFixed(unit?2:0)+' '+['B','KB','MB','GB','TB'][unit];
  document.querySelector('#matches').textContent=count.toLocaleString()+' results · '+label;
  document.querySelector('#empty').hidden=count>0;
}
for(const button of buttons)button.addEventListener('click',()=>{
  filter=button.dataset.filter;
  buttons.forEach(el=>el.setAttribute('aria-pressed',String(el===button)));
  refresh();
});
query.addEventListener('input',refresh);
document.querySelector('#reload').addEventListener('click',()=>location.reload());
refresh();
"""
