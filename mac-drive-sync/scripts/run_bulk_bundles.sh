#!/usr/bin/env bash
# Crash-resilient, idempotent multi-pass bulk bundle runner for mac-drive-sync.
#
# - Pauses the 30-minute LaunchAgent daemon while streaming bundles so it cannot
#   contend for catalog.sqlite or Drive API quota.
# - Streams pending backlog into checksum-verified tar.gz bundles under
#   gdrive:99_COLD_ARCHIVE_BY_HOST/MacBook-Air-Continuous-Sync/_bundles/ with full
#   per-bundle READMEs, FILELISTs, JSONL indices, metadata.json, SHA256SUMS & MD5SUMS.
# - Automatically retries any transient rate-limit failed bundles across passes
#   (completed bundles are never overwritten; failed rows stay pending).
# - On completion, resumes the daemon and publishes fresh Control Plane reports.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYNCCTL="${REPO_DIR}/syncctl"
LOCK_DIR="${REPO_DIR}/state/bundle_supervisor.lock"
LOG_FILE="${REPO_DIR}/state/logs/bulk_bundle_supervisor.log"

PARALLEL="${PARALLEL:-8}"
MAX_BUNDLE_BYTES="${MAX_BUNDLE_BYTES:-512M}"
CHUNK_SIZE="${CHUNK_SIZE:-8M}"
MAX_PASSES="${MAX_PASSES:-6}"
KEEP_PAUSED="${KEEP_PAUSED:-0}"
SOURCES=("file_forge_meta" "archive_exports" "gemini_raw_conversations" "codex_raw_sessions" "codex_archive" "projects")

while [ "$#" -gt 0 ]; do
  case "$1" in
    --parallel) PARALLEL="$2"; shift 2 ;;
    --max-bundle-bytes) MAX_BUNDLE_BYTES="$2"; shift 2 ;;
    --chunk-size) CHUNK_SIZE="$2"; shift 2 ;;
    --max-passes) MAX_PASSES="$2"; shift 2 ;;
    --keep-paused) KEEP_PAUSED=1; shift ;;
    --sources)
      IFS=',' read -r -a SOURCES <<< "$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--parallel 8] [--max-bundle-bytes 512M] [--chunk-size 8M] [--max-passes 6] [--sources s1,s2] [--keep-paused]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "${REPO_DIR}/state/logs"

# Non-blocking atomic lock via mkdir + PID check
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  if [ -f "${LOCK_DIR}/pid" ] && kill -0 "$(cat "${LOCK_DIR}/pid" 2>/dev/null || echo 0)" 2>/dev/null; then
    echo "Another bulk bundle supervisor is already running (PID $(cat "${LOCK_DIR}/pid"))." >&2
    exit 1
  fi
  rm -rf "${LOCK_DIR}"
  mkdir "${LOCK_DIR}"
fi
echo "$$" > "${LOCK_DIR}/pid"

cleanup() {
  rm -rf "${LOCK_DIR}"
}
trap cleanup EXIT INT TERM

log() {
  printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "${LOG_FILE}"
}

"${SYNCCTL}" pause >/dev/null
log "Bulk bundle supervisor started (PID=$$, parallel=${PARALLEL}, max_bundle=${MAX_BUNDLE_BYTES}, chunk=${CHUNK_SIZE}, max_passes=${MAX_PASSES}, sources=${SOURCES[*]})"

# Wait cleanly if an earlier syncctl run is still finishing its transfer batches
while ! /opt/homebrew/bin/python3 -c '
import fcntl, sys
fh = open("'"${REPO_DIR}"'/state/sync.lock", "a+")
try:
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    sys.exit(0)
except BlockingIOError:
    sys.exit(1)
'; do
  log "Waiting 30s for active syncctl run to finish before starting bulk bundler..."
  sleep 30
done

log "Reconciling already-uploaded Drive archive files & scanning newly added personal/agent sources..."
"${SYNCCTL}" reconcile 2>&1 | tee -a "${LOG_FILE}" || log "WARN: reconcile returned non-zero"
"${SYNCCTL}" run --mode full --ignore-pause --no-control-plane --max-files 500 --max-bytes 1G \
  --source knowledge_distillation_2026_12_25 --source phonk_studio \
  --source codex_dictation_history --source ipython_history --source pictures --source downloads \
  --source teleion_kaggle_runner --source bookmarks_export --source codex_artifact_exports \
  --source env_rebuild_kit --source motion_lab_tools_authored --source agent_knowledge_exports \
  --source mac_drive_sync_self 2>&1 | tee -a "${LOG_FILE}" || log "WARN: pre-bundle small-source sync had partial errors"
"${SYNCCTL}" run --mode scan --ignore-pause --no-control-plane \
  --source gemini_raw_conversations --source codex_raw_sessions 2>&1 | tee -a "${LOG_FILE}" || log "WARN: raw session scan returned non-zero"

SRC_ARGS=()
for s in "${SOURCES[@]}"; do
  SRC_ARGS+=("--source" "$s")
done

all_done=0
for pass in $(seq 1 "${MAX_PASSES}"); do
  log "=== Pass ${pass}/${MAX_PASSES} starting ==="
  rc=0
  "${SYNCCTL}" bundle \
    "${SRC_ARGS[@]}" \
    --max-bundle-bytes "${MAX_BUNDLE_BYTES}" \
    --chunk-size "${CHUNK_SIZE}" \
    --parallel "${PARALLEL}" 2>&1 | tee -a "${LOG_FILE}" || rc=$?
  log "=== Pass ${pass}/${MAX_PASSES} finished (rc=${rc}) ==="

  # Check if any pending bundles remain
  remaining="$("${SYNCCTL}" bundle "${SRC_ARGS[@]}" --max-bundle-bytes "${MAX_BUNDLE_BYTES}" --dry-run --json | /opt/homebrew/bin/python3 -c 'import sys,json; print(json.load(sys.stdin).get("planned_bundles", 0))')"
  log "Remaining planned bundles after pass ${pass}: ${remaining}"
  if [ "${remaining}" -eq 0 ]; then
    all_done=1
    break
  fi
  if [ "${pass}" -lt "${MAX_PASSES}" ]; then
    log "Sleeping 45s before next retry pass..."
    sleep 45
  fi
done

if [ "${all_done}" -eq 1 ]; then
  log "ALL planned bundles verified on Google Drive!"
else
  log "Reached max passes (${MAX_PASSES}); re-run script to retry any remaining pending bundles."
fi

log "Publishing updated Control Plane & Medallion Bronze reports..."
"${SYNCCTL}" run --mode improve --ignore-pause 2>&1 | tee -a "${LOG_FILE}" || log "WARN: Control Plane improve run returned non-zero"

if [ "${KEEP_PAUSED}" -eq 0 ]; then
  "${SYNCCTL}" resume >/dev/null
  log "Resumed 30-minute continuous sync daemon."
else
  log "Leaving daemon paused (--keep-paused)."
fi

log "Bulk bundle supervisor complete."
