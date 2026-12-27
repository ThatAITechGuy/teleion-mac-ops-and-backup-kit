# MacBook Air Continuous Improvement & Google Drive Sync (`mac-drive-sync` v2.0)

Continuous, non-destructive local file inventory, cross-Drive MD5 deduplication, AI agent knowledge extraction, checksum-verified Google Drive transfer, fleet Control Plane / Medallion Bronze publishing, and safe SSD space-reclaim engine for `Taylors-MacBook-Air`.

## Design Guarantees
1. **Zero Automatic Deletion:** Uses `rclone copy` with `--backup-dir` versioning only. Never runs `rclone delete`, `purge`, `move`, or `sync --delete`, and never deletes local files automatically.
2. **Strict Checksum Verification:** Every uploaded batch is probed via `rclone lsjson --hash` (and optionally `rclone check --one-way` with `--strict-rclone-check`) to record Google Drive's server-computed `ID`, `md5`, `sha256`, and `size`. A file is marked `verified` only when remote MD5 and size match local disk exactly and a Drive File ID is recorded.
3. **Cross-Drive MD5 Deduplication (Zero Wasted Bandwidth):** Caches MD5s and Drive File IDs from 10 canonical Drive archive roots (`Mac Project Archive - 2026-11-22`, `Creator video backups`, `Wildlight Studio 2026-12-13`, `Motion Lab • Year One • 2026-27`, `Shared Media Library`, `Content System`, `Content Library`, `Luxe-Canvas-Gallery-Reels-2026-11-08`, `Mac personal archive`, `Mac creator workspace archive`). Local files whose MD5+size already exist verbatim on Drive are marked `verified_existing_drive`, skipping gigabytes of redundant re-uploads and unlocking safe reclaim immediately.
4. **Fail-Closed Secret & PII Firewall:** Excludes `.env`, keys, `auth.json`, cookies, `.ssh`, `Organized/Private`, `Muse-private.xlsx`, and scans text/code files for API tokens and private keys. Flagged files are quarantined locally (never uploaded or indexed in shared Control Plane reports). AI agent knowledge exports strictly omit OpenCode's `credential` table and redact secrets from Codex, Gemini, and ZCode exports before upload.
5. **Aligned with Fleet Google Drive Governance (Zero Locked-Folder Mutations):**
   - **Host Archive Mirror:** `gdrive:99_COLD_ARCHIVE_BY_HOST/MacBook-Air-Continuous-Sync/`
   - **Versioned Overwrites:** `gdrive:99_COLD_ARCHIVE_BY_HOST/MacBook-Air-Continuous-Sync/_versions/<YYYY-MM-DD>/<run-id>/`
   - **Control Plane Hub:** `gdrive:00_CONTROL_PLANE/macbook_air_sync/` (`STATUS.json`, `SYNC_REPORT.md`, `DRIVE_ATLAS_INDEX.csv`, `drive_atlas_macbook_air.sqlite`, `DRIVE_ATLAS_MACBOOK_AIR.html`, `PRIORITIZED_REVIEW_BOARD.md`, `VERIFIED_RECLAIM_CANDIDATES.{md,csv}`)
   - **Peer Host Harvester Receipt:** `gdrive:00_CONTROL_PLANE/MACBOOK_AIR_ORG_BRAIN_HARVESTER_RECEIPT_<YYYY-MM-DD>.json`
   - **Cycle Readback Receipt:** `gdrive:00_CONTROL_PLANE/receipts/macbook_air_sync_receipt_latest.json`
   - **Medallion Bronze Partition:** `gdrive:Teleion Labs/Data Architecture (Medallion)/01 Bronze - Landing Zones (per account)/macbook-air-sync/<YYYY-MM-DD>/`

## Everyday Commands
Run from `/Users/taylor/projects/mac-drive-sync`:

```bash
# View SSD headroom, verified coverage, cross-Drive dedup savings, and recent runs
./syncctl status

# Unified FTS5 search across BOTH local files AND cached Google Drive archives
./syncctl search "Water List" --scope all
./syncctl search "muse v5" --scope local
./syncctl search "tsunami" --scope drive

# Inspect prioritized P0-P3 transfer queue & Drive-verified SSD reclaim totals
./syncctl prioritize
./syncctl review

# Refresh cross-Drive MD5 archive cache & match already-backed-up local files
./syncctl sync-drive-index

# Reconcile files already uploaded in Drive archive mirror against local catalog
./syncctl reconcile

# Optimize FTS5, checkpoint WAL, and VACUUM catalog.sqlite to reclaim disk space
./syncctl compact

# Run one immediate scan + dedup + improve + bounded transfer + verify + publish cycle
./syncctl run

# Run a dry-run (scan + reports only, no uploads)
./syncctl run --dry-run

# Pause / resume the background 30-minute LaunchAgent daemon
./syncctl pause
./syncctl resume

# Check LaunchAgent daemon state
./syncctl daemon-status

# Preview strictly Drive-verified local files eligible to move to ~/.Trash
./syncctl trash-preview --tier tier1
./syncctl trash-preview --tier tier2

# Explicitly move verified candidates to ~/.Trash (re-checks local + Drive MD5 live)
./syncctl trash-apply --tier tier1 --confirm
```

## Safe Hygiene & SSD Space-Rescue Scripts (`scripts/`, Dry-Run by Default)
- `./scripts/reclaim_verified_ssd.sh` - previews Drive-verified Tier 1 duplicates (`3.04 GiB`) and Tier 2 verified cold files (`12.41 GiB`); requires `--apply --confirm --tier <tier1|tier2|all>`.
- `./scripts/reclaim_regenerable_caches.sh` - previews 18 confirmed zero-data-loss regenerable caches & old Codex daemon releases (`11.41 GiB` total); requires `--apply --confirm` (moves to `~/.Trash`) or `--apply --confirm --purge`.
- `./scripts/cleanup_zombie_launchagents.sh` - previews 20 broken/completed legacy LaunchAgents (protecting `com.taylor.mac-drive-sync` and active Kaggle workers); requires `--apply --confirm`.
- `./scripts/upgrade_rclone_client_id.sh` - guided 3-minute personal Google Cloud OAuth `client_id` upgrade helper (`--open` or `--dry-run`).

## Background Schedule (macOS LaunchAgent)
- Plist: `~/Library/LaunchAgents/com.taylor.mac-drive-sync.plist`
- Cadence: Every **30 minutes** (`StartInterval = 1800`, `Nice = 10`, `LowPriorityIO = true`).
- Concurrency protection: Exclusive non-blocking lockfile (`state/sync.lock`) prevents overlapping runs.
- Logs: `state/logs/run-*.log` (auto-rotated to max 25 files) and `state/logs/launchd.{out,err}.log`.

To unload or reload manually:
```bash
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.taylor.mac-drive-sync.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.taylor.mac-drive-sync.plist
```

## Important 2026 Advisory: Upgrade rclone's Google Drive OAuth `client_id`
`rclone` currently logs:
> `This remote uses rclone's shared Google Drive client_id, which is being retired and will stop working during 2026.`

Upgrading to a personal Google Cloud OAuth `client_id` takes ~3 minutes and eliminates shared-client throttling stalls:
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create/select a project.
2. Enable **Google Drive API** under *APIs & Services -> Library*.
3. Configure *OAuth consent screen* (External -> add your Google account as a Test User, or Internal if Workspace).
4. Create *Credentials -> OAuth client ID -> Desktop app* and copy the Client ID and Client Secret.
5. Run:
   ```bash
   rclone config update gdrive client_id "<YOUR_CLIENT_ID>" client_secret "<YOUR_CLIENT_SECRET>"
   ```
   Follow the browser OAuth prompt to refresh the token. No code changes to `mac-drive-sync` are needed afterward.
