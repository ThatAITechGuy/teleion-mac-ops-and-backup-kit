#!/usr/bin/env bash
# Safe, dry-run-by-default SSD space-reclaim helper for Drive-verified files.
# Wraps /Users/taylor/projects/mac-drive-sync/syncctl trash-preview / trash-apply.
#
# Default behavior: DRY-RUN ONLY (never moves or deletes any file).
# Apply behavior:   Requires ALL of --apply --confirm --tier <tier1|tier2|all>.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SYNCCTL="${REPO_DIR}/syncctl"
HOME_MOUNT="/Users/taylor"

APPLY=0
CONFIRM=0
TIER=""
LIMIT=50

usage() {
  cat <<'EOF'
Usage:
  reclaim_verified_ssd.sh [options]

Safe, dry-run-by-default wrapper around `syncctl trash-preview` and `syncctl trash-apply`.
Only strictly Google Drive MD5+size+FileID verified files are ever considered, and
`trash-apply` re-verifies BOTH local and live Google Drive checksums before moving
files to ~/.Trash (never runs rm -rf).

Options:
  --dry-run                Preview candidates only (default; makes zero changes).
  --apply                  Execute `syncctl trash-apply` (MUST be paired with --confirm and --tier).
  --confirm                Explicit operator confirmation required alongside --apply.
  --tier <tier1|tier2|all> Candidate tier:
                             tier1 = distinct-inode local duplicates verified on Drive
                             tier2 = large cold files already verified on Drive
                             all   = tier1 + tier2
                           In dry-run mode, omitting --tier previews BOTH tier1 and tier2.
                           In --apply mode, --tier is REQUIRED.
  --limit <N>              Max items to preview (tier2) or apply (default: 50).
  -h, --help               Show this help message and exit.

Examples:
  # Dry-run preview (default: shows SSD headroom, tier1, and tier2 --limit 50)
  ./scripts/reclaim_verified_ssd.sh

  # Apply tier1 verified duplicates to ~/.Trash (live-rechecks Drive MD5)
  ./scripts/reclaim_verified_ssd.sh --apply --confirm --tier tier1

  # Apply up to 25 tier2 verified cold archives to ~/.Trash
  ./scripts/reclaim_verified_ssd.sh --apply --confirm --tier tier2 --limit 25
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
    --tier)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --tier requires an argument: tier1, tier2, or all." >&2
        exit 2
      fi
      TIER="$2"
      shift 2
      ;;
    --tier=*)
      TIER="${1#--tier=}"
      shift
      ;;
    --limit)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --limit requires a positive integer." >&2
        exit 2
      fi
      LIMIT="$2"
      shift 2
      ;;
    --limit=*)
      LIMIT="${1#--limit=}"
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

# Validate --limit is a positive integer
case "$LIMIT" in
  ''|*[!0-9]*)
    echo "ERROR: --limit must be a positive integer (got: '$LIMIT')." >&2
    exit 2
    ;;
  0)
    echo "ERROR: --limit must be >= 1." >&2
    exit 2
    ;;
esac

# Validate --tier if provided
if [ -n "$TIER" ]; then
  case "$TIER" in
    tier1|tier2|all) ;;
    *)
      echo "ERROR: Invalid --tier '$TIER'. Expected one of: tier1, tier2, all." >&2
      exit 2
      ;;
  esac
fi

if [ ! -x "$SYNCCTL" ]; then
  echo "ERROR: syncctl executable not found at: $SYNCCTL" >&2
  exit 1
fi

print_hardlink_note() {
  cat <<'EOF'
=== POSIX / APFS Hardlink Behavior (nlink > 1) ===
- Each preview line prints `[nlink=N]` showing how many directory entries point
  to the same underlying APFS/POSIX inode on disk.
- When `nlink > 1`, multiple paths share the EXACT same disk blocks:
    * Moving only ONE hardlink to ~/.Trash decrements nlink by 1 and frees
      0 bytes on the SSD until ALL hardlinks to that inode are removed.
    * `syncctl` automatically excludes hardlink-only duplicate clusters from
      Tier 1 (because removing one link frees nothing) and deduplicates bytes
      by unique inode in Tier 2 totals.
- Moving files to ~/.Trash is reversible; actual SSD blocks are only returned
  to `df -h` after you empty ~/.Trash (and after macOS thins any APFS local
  Time Machine snapshots, inspectable via `tmutil listlocalsnapshots /`).
EOF
}

echo "========================================================================"
if [ "$APPLY" -eq 1 ]; then
  echo "Mode: APPLY (--apply --confirm) -> live Drive verification + move to ~/.Trash"
else
  echo "Mode: DRY-RUN (read-only preview; no files will be moved or deleted)"
fi
echo "syncctl: $SYNCCTL"
echo "========================================================================"
echo ""

echo "=== Current SSD Free Space (df -h ${HOME_MOUNT}) ==="
df -h "$HOME_MOUNT"
echo ""

print_hardlink_note
echo ""

if [ "$APPLY" -eq 0 ]; then
  if [ "$CONFIRM" -eq 1 ]; then
    echo "NOTE: --confirm was provided without --apply; staying in DRY-RUN mode."
    echo ""
  fi

  if [ -z "$TIER" ]; then
    echo "=== Preview: Tier 1 (Drive-verified distinct-inode duplicates) ==="
    "$SYNCCTL" trash-preview --tier tier1
    echo ""
    echo "=== Preview: Tier 2 (Drive-verified cold archives, --limit ${LIMIT}) ==="
    "$SYNCCTL" trash-preview --tier tier2 --limit "$LIMIT"
  else
    echo "=== Preview: ${TIER} (--limit ${LIMIT}) ==="
    "$SYNCCTL" trash-preview --tier "$TIER" --limit "$LIMIT"
  fi

  echo ""
  echo "========================================================================"
  echo "DRY-RUN COMPLETE. Zero files were moved or deleted."
  echo "To execute live Drive MD5 verification and move candidates to ~/.Trash:"
  echo "  $0 --apply --confirm --tier tier1"
  echo "  $0 --apply --confirm --tier tier2 --limit ${LIMIT}"
  echo "  $0 --apply --confirm --tier all --limit ${LIMIT}"
  echo "========================================================================"
  exit 0
fi

# APPLY mode strict safety gates
if [ "$CONFIRM" -ne 1 ]; then
  echo "ERROR: Refusing to run trash-apply without explicit --confirm flag." >&2
  echo "Re-run with: $0 --apply --confirm --tier <tier1|tier2|all> [--limit ${LIMIT}]" >&2
  exit 2
fi

if [ -z "$TIER" ]; then
  echo "ERROR: --apply requires an explicit --tier <tier1|tier2|all>." >&2
  echo "Re-run with: $0 --apply --confirm --tier <tier1|tier2|all> [--limit ${LIMIT}]" >&2
  exit 2
fi

echo "=== Executing: syncctl trash-apply --tier ${TIER} --limit ${LIMIT} --confirm ==="
"$SYNCCTL" trash-apply --tier "$TIER" --limit "$LIMIT" --confirm
echo ""
echo "=== Post-Apply SSD Free Space (df -h ${HOME_MOUNT}) ==="
df -h "$HOME_MOUNT"
echo ""
echo "NOTE: Reclaimed files are in ~/.Trash (recoverable until Trash is emptied)."
