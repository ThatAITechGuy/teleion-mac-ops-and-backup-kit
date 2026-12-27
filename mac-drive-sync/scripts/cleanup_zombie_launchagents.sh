#!/usr/bin/env bash
# Safe, dry-run-by-default cleanup script for confirmed broken/completed legacy
# macOS LaunchAgents in ~/Library/LaunchAgents/.
#
# Default behavior: DRY-RUN ONLY (lists exact targets + live launchctl status).
# Apply behavior:   Requires --apply --confirm to run `launchctl bootout` and
#                   move ONLY the allowlisted legacy plists into
#                   ~/Library/LaunchAgents.disabled/.

set -euo pipefail

HOME_DIR="/Users/taylor"
AGENTS_DIR="${HOME_DIR}/Library/LaunchAgents"
DISABLED_DIR="${HOME_DIR}/Library/LaunchAgents.disabled"
UID_NUM="$(id -u)"

APPLY=0
CONFIRM=0

usage() {
  cat <<'EOF'
Usage:
  cleanup_zombie_launchagents.sh [options]

Safely unloads (`launchctl bootout gui/$(id -u)`) and moves ONLY confirmed
broken/completed legacy plists to ~/Library/LaunchAgents.disabled/.

NEVER touches:
  - com.taylor.mac-drive-sync.plist
  - com.omninode.kaggle-weight-*
  - local.teleon.server.plist
  - ai.teleion.kaggle.*
  - System / browser updaters (com.google.*, com.brave.*, com.apple.*)

Options:
  --dry-run   Inspect targets and verify protected agents without changes (default).
  --apply     Bootout and disable allowlisted legacy plists (MUST pair with --confirm).
  --confirm   Explicit operator confirmation required alongside --apply.
  -h, --help  Show this help message and exit.

Examples:
  # Dry-run inspection (default; zero changes)
  ./scripts/cleanup_zombie_launchagents.sh

  # Unload and move legacy plists to ~/Library/LaunchAgents.disabled/
  ./scripts/cleanup_zombie_launchagents.sh --apply --confirm
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run)
      APPLY=0
      shift
      ;;
    --apply)
      APPLY=1
      shift
      ;;
    --confirm)
      CONFIRM=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ "$APPLY" -eq 1 ] && [ "$CONFIRM" -ne 1 ]; then
  echo "ERROR: Refusing to bootout or move LaunchAgents without explicit --confirm flag." >&2
  echo "Re-run with: $0 --apply --confirm" >&2
  exit 2
fi

# Exact allowlist of confirmed broken/completed legacy plists (20 plists total:
# 13 failing exit-2 com.baltor.* + 3 completed Nov 2026 Drive offloaders +
# 1 noisy completed loop + 1 crashing checkpoint-index loop + 2 dead tunnel plists).
TARGET_PLISTS=(
  "com.baltor.alpha-radar.daily.plist"
  "com.baltor.alpha-radar.hourly.plist"
  "com.baltor.backup.daily.plist"
  "com.baltor.datasets.hourly.plist"
  "com.baltor.exploration.quarterhour.plist"
  "com.baltor.frontier.hourly.plist"
  "com.baltor.jobs.hourly.plist"
  "com.baltor.jobs.index.hourly.plist"
  "com.baltor.kits.hourly.plist"
  "com.baltor.research.halfhour.plist"
  "com.baltor.risk.hourly.plist"
  "com.baltor.sources.daily.plist"
  "com.baltor.venture-studio.improvement.plist"
  "com.teleion.media-offload-nov6-phase1.plist"
  "com.teleion.research-binary-archive-20261122.plist"
  "com.teleion.evening-walks-season.plist"
  "local.herma.history-contributor.plist"
  "com.omninode.kaggle-checkpoint-index.plist"
  "local.teleon.bore.plist"
  "local.teleon.tunnel.plist"
)

TARGET_REASONS=(
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "failing exit-2 legacy com.baltor job"
  "completed Nov 2026 Drive offloader"
  "completed Nov 2026 Drive offloader"
  "completed Nov 2026 Drive offloader"
  "noisy completed legacy loop"
  "crashing 18.56 MB error-log loop"
  "dead crash-looping tunnel plist"
  "dead crash-looping tunnel plist"
)

# Fail-closed guardrail: explicitly forbid touching any active or system plist.
is_protected_plist() {
  local name="$1"
  case "$name" in
    com.taylor.mac-drive-sync.plist) return 0 ;;
    com.omninode.kaggle-weight-*) return 0 ;;
    local.teleon.server.plist) return 0 ;;
    ai.teleion.kaggle.*) return 0 ;;
    com.google.*) return 0 ;;
    com.brave.*) return 0 ;;
    com.apple.*) return 0 ;;
    *) return 1 ;;
  esac
}

is_in_targets() {
  local needle="$1"
  local item
  for item in "${TARGET_PLISTS[@]}"; do
    if [ "$item" = "$needle" ]; then
      return 0
    fi
  done
  return 1
}

LAUNCHCTL_SNAPSHOT="$(launchctl list 2>/dev/null || true)"

launchctl_status_for_label() {
  local label="$1"
  local line
  line="$(printf '%s\n' "$LAUNCHCTL_SNAPSHOT" | awk -v lbl="$label" '$3 == lbl {print "PID="$1" EXIT="$2; found=1; exit} END {if (!found) print "NOT_LOADED"}')"
  printf '%s' "$line"
}

plist_label() {
  local plist_path="$1"
  local fallback="$2"
  local lbl
  lbl="$(/usr/libexec/PlistBuddy -c 'Print :Label' "$plist_path" 2>/dev/null || true)"
  if [ -n "$lbl" ]; then
    printf '%s' "$lbl"
  else
    printf '%s' "$fallback"
  fi
}

echo "========================================================================"
if [ "$APPLY" -eq 0 ]; then
  echo "Mode: DRY-RUN (read-only audit; zero LaunchAgents unloaded or moved)"
else
  echo "Mode: APPLY + CONFIRM (launchctl bootout + move to ${DISABLED_DIR})"
fi
echo "Domain: gui/${UID_NUM}"
echo "Source: ${AGENTS_DIR}"
echo "Target archive dir: ${DISABLED_DIR}"
echo "Allowlisted legacy plists: ${#TARGET_PLISTS[@]}"
echo "========================================================================"
echo ""

echo "=== Target Legacy LaunchAgents ==="
printf "%-48s  %-10s  %-18s  %s\n" "PLIST" "FILE" "LAUNCHCTL" "REASON"
printf "%-48s  %-10s  %-18s  %s\n" "------------------------------------------------" "----------" "------------------" "----------------------------------"

PRESENT_COUNT=0
LOADED_COUNT=0

idx=0
while [ "$idx" -lt "${#TARGET_PLISTS[@]}" ]; do
  plist="${TARGET_PLISTS[$idx]}"
  reason="${TARGET_REASONS[$idx]}"
  full_path="${AGENTS_DIR}/${plist}"

  if is_protected_plist "$plist"; then
    echo "FATAL GUARDRAIL: Protected plist found in target list: $plist" >&2
    exit 3
  fi

  fallback_label="${plist%.plist}"
  if [ -f "$full_path" ]; then
    file_state="PRESENT"
    PRESENT_COUNT=$((PRESENT_COUNT + 1))
    label="$(plist_label "$full_path" "$fallback_label")"
  else
    file_state="ABSENT"
    label="$fallback_label"
  fi

  lc_state="$(launchctl_status_for_label "$label")"
  if [ "$lc_state" != "NOT_LOADED" ]; then
    LOADED_COUNT=$((LOADED_COUNT + 1))
  fi

  printf "%-48s  %-10s  %-18s  %s\n" "$plist" "$file_state" "$lc_state" "$reason"
  idx=$((idx + 1))
done

echo ""
echo "Summary: ${PRESENT_COUNT}/${#TARGET_PLISTS[@]} plist files present in ${AGENTS_DIR}; ${LOADED_COUNT} currently loaded in launchd."
echo ""

echo "=== Protected / Non-Target LaunchAgents Verification (NEVER touched) ==="
if [ -d "$AGENTS_DIR" ]; then
  for entry in "${AGENTS_DIR}"/*.plist; do
    [ -e "$entry" ] || continue
    base="$(basename "$entry")"
    if is_in_targets "$base"; then
      continue
    fi
    lbl="$(plist_label "$entry" "${base%.plist}")"
    lc_state="$(launchctl_status_for_label "$lbl")"
    if is_protected_plist "$base"; then
      printf "  [PROTECTED / UNTOUCHED]  %-52s  (%s)\n" "$base" "$lc_state"
    else
      printf "  [NON-TARGET / UNTOUCHED] %-52s  (%s)\n" "$base" "$lc_state"
    fi
  done
fi
echo ""

if [ "$APPLY" -eq 0 ]; then
  if [ "$CONFIRM" -eq 1 ]; then
    echo "NOTE: --confirm was provided without --apply; staying in DRY-RUN mode."
  fi
  echo "========================================================================"
  echo "DRY-RUN COMPLETE. Zero LaunchAgents were unloaded or moved."
  echo "To bootout and move ONLY the ${PRESENT_COUNT} present legacy plists to ${DISABLED_DIR}:"
  echo "  $0 --apply --confirm"
  echo "========================================================================"
  exit 0
fi

mkdir -p "$DISABLED_DIR"

BOOTED_OUT=0
MOVED=0

idx=0
while [ "$idx" -lt "${#TARGET_PLISTS[@]}" ]; do
  plist="${TARGET_PLISTS[$idx]}"
  full_path="${AGENTS_DIR}/${plist}"
  fallback_label="${plist%.plist}"

  if is_protected_plist "$plist"; then
    echo "FATAL GUARDRAIL: Refusing to touch protected plist: $plist" >&2
    exit 3
  fi

  if [ -f "$full_path" ]; then
    label="$(plist_label "$full_path" "$fallback_label")"
  else
    label="$fallback_label"
  fi

  lc_state="$(launchctl_status_for_label "$label")"
  if [ "$lc_state" != "NOT_LOADED" ]; then
    echo "[BOOTOUT] launchctl bootout gui/${UID_NUM} ${full_path}"
    if launchctl bootout "gui/${UID_NUM}" "$full_path" 2>/dev/null; then
      BOOTED_OUT=$((BOOTED_OUT + 1))
    elif launchctl bootout "gui/${UID_NUM}/${label}" 2>/dev/null; then
      BOOTED_OUT=$((BOOTED_OUT + 1))
    else
      echo "  WARN: launchctl bootout returned non-zero for ${label} (may already be unloaded)."
    fi
  fi

  if [ -f "$full_path" ]; then
    dest="${DISABLED_DIR}/${plist}"
    if [ -e "$dest" ]; then
      stamp="$(date -u +%Y%m%dT%H%M%SZ)"
      dest="${DISABLED_DIR}/${plist}.${stamp}.bak"
    fi
    echo "[DISABLE] mv -- ${full_path} -> ${dest}"
    mv -- "$full_path" "$dest"
    MOVED=$((MOVED + 1))
  fi

  idx=$((idx + 1))
done

echo ""
echo "========================================================================"
echo "Completed: ${BOOTED_OUT} agent(s) booted out, ${MOVED} plist(s) moved to ${DISABLED_DIR}."
echo "Rollback any single plist if ever needed:"
echo "  mv ~/Library/LaunchAgents.disabled/<name>.plist ~/Library/LaunchAgents/"
echo "  launchctl bootstrap gui/${UID_NUM} ~/Library/LaunchAgents/<name>.plist"
echo "========================================================================"
