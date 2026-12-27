#!/usr/bin/env bash
# Safe, dry-run-by-default SSD space-reclaim script for confirmed zero-data-loss
# regenerable caches, superseded Codex daemon releases, and disposable project venvs.
#
# Default behavior: DRY-RUN ONLY (prints exact du -sh sizes; touches nothing).
# Apply behavior:   Requires --apply --confirm (moves targets to ~/.Trash by default;
#                   pass --apply --confirm --purge to remove directly).

set -euo pipefail

HOME_DIR="/Users/taylor"
TRASH_ROOT="${HOME_DIR}/.Trash"

APPLY=0
CONFIRM=0
PURGE=0

usage() {
  cat <<'EOF'
Usage:
  reclaim_regenerable_caches.sh [options]

Targets ONLY confirmed zero-data-loss regenerable caches, old superseded Codex
daemon releases (0.167.0 / 0.167.1), and disposable venvs/toolchains.
NEVER touches active mac-drive-sync/state/, ~/.codex/sessions/, ~/.codex/skills/,
current Codex release 0.169.0, browser profiles/cookies, or user documents/code.

Options:
  --dry-run   Report exact du -sh size of each target without modifying disk (default).
  --apply     Execute cleanup (MUST be paired with --confirm).
  --confirm   Explicit operator confirmation required alongside --apply.
  --purge     When paired with --apply --confirm, delete targets directly (`rm -rf`)
              instead of moving them into a timestamped folder inside ~/.Trash.
  -h, --help  Show this help message and exit.

Examples:
  # Dry-run audit (default; zero changes)
  ./scripts/reclaim_regenerable_caches.sh

  # Reversible move to ~/.Trash/reclaimed-caches-<UTC>/
  ./scripts/reclaim_regenerable_caches.sh --apply --confirm

  # Immediate disk reclaim (permanent removal of regenerable caches only)
  ./scripts/reclaim_regenerable_caches.sh --apply --confirm --purge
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
    --purge)
      PURGE=1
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

if [ "$PURGE" -eq 1 ] && [ "$APPLY" -eq 0 ]; then
  echo "ERROR: --purge can only be used together with --apply --confirm." >&2
  exit 2
fi

if [ "$APPLY" -eq 1 ] && [ "$CONFIRM" -ne 1 ]; then
  echo "ERROR: Refusing to modify disk without explicit --confirm flag." >&2
  echo "Re-run with: $0 --apply --confirm [--purge]" >&2
  exit 2
fi

# Strict allowlist of confirmed zero-data-loss regenerable paths (Bash 3.2 arrays).
TARGET_PATHS=(
  "${HOME_DIR}/Library/Caches/Google"
  "${HOME_DIR}/Library/Caches/BraveSoftware"
  "${HOME_DIR}/Library/Caches/ms-playwright"
  "${HOME_DIR}/Library/Caches/com.openai.codex"
  "${HOME_DIR}/Library/Caches/Codex"
  "${HOME_DIR}/Library/Caches/Homebrew"
  "${HOME_DIR}/Library/Caches/pip"
  "${HOME_DIR}/.codex/packages/app-server-daemon/releases/0.167.0-aarch64-apple-darwin"
  "${HOME_DIR}/.codex/packages/app-server-daemon/releases/0.167.1-aarch64-apple-darwin"
  "${HOME_DIR}/.codex/cache/remote_plugin_catalog"
  "${HOME_DIR}/.codex/.tmp"
  "${HOME_DIR}/projects/lumen-arcade-2026-11-06/.tools"
  "${HOME_DIR}/projects/agent-operations-blueprint-2026-11-14/.venv"
  "${HOME_DIR}/Documents/Codex/2026-11-22/i-n-2/outputs/family-learning/.cache"
  "${HOME_DIR}/Documents/Codex/2026-11-22/i-n-2/work/log-video-studio/drive-review/asr-env"
  "${HOME_DIR}/Documents/Codex/2026-11-22/i-n-2/work/log-video-studio/survival-review/asr-venv"
  "${HOME_DIR}/Documents/Codex/2026-11-22/i-n-2/work/glm-g4-run/.cli-venv"
  "${HOME_DIR}/Documents/Codex/2026-12-02/can-you-help-me-download-some/work/download-env"
)

TARGET_NOTES=(
  "Google browser/app cache (regenerable)"
  "Brave browser cache (regenerable; profiles/cookies untouched)"
  "Playwright browser cache (regenerable via playwright install)"
  "OpenAI Codex desktop cache (regenerable)"
  "Codex cache (regenerable)"
  "Homebrew downloads/bottle cache (regenerable)"
  "pip wheel/http cache (regenerable)"
  "Superseded Codex app-server-daemon 0.167.0 (0.169.0 untouched)"
  "Superseded Codex app-server-daemon 0.167.1 (0.169.0 untouched)"
  "Codex remote plugin catalog cache (regenerable)"
  "Codex temporary scratch directory (regenerable)"
  "Unpacked Node toolchain in lumen-arcade-2026-11-06 (regenerable)"
  "Python virtualenv in agent-operations-blueprint-2026-11-14 (regenerable)"
  "Embedded Codex family-learning .cache (regenerable)"
  "Embedded Codex drive-review asr-env venv (regenerable)"
  "Embedded Codex survival-review asr-venv venv (regenerable)"
  "Embedded Codex glm-g4-run .cli-venv venv (regenerable)"
  "Embedded Codex download-env venv (regenerable)"
)

PROTECTED_PATHS=(
  "${HOME_DIR}/projects/mac-drive-sync/state"
  "${HOME_DIR}/projects/mac-drive-sync/mac_drive_sync"
  "${HOME_DIR}/projects/mac-drive-sync/config.json"
  "${HOME_DIR}/.codex/sessions"
  "${HOME_DIR}/.codex/skills"
  "${HOME_DIR}/.codex/packages/app-server-daemon/releases/0.169.0-aarch64-apple-darwin"
  "${HOME_DIR}/Library/Application Support/Google"
  "${HOME_DIR}/Library/Application Support/BraveSoftware"
)

# Fail-closed guardrail: guarantee no target can ever overlap protected data.
assert_safe_target() {
  local target="$1"
  case "$target" in
    ""|"/"|"${HOME_DIR}"|"${HOME_DIR}/"|"${HOME_DIR}/Documents"|"${HOME_DIR}/projects"|"${HOME_DIR}/Library"|"${HOME_DIR}/.codex")
      echo "FATAL GUARDRAIL: Refusing unsafe broad path: $target" >&2
      exit 3
      ;;
    "${HOME_DIR}/"*) ;;
    *)
      echo "FATAL GUARDRAIL: Target outside ${HOME_DIR}: $target" >&2
      exit 3
      ;;
  esac

  local prot
  for prot in "${PROTECTED_PATHS[@]}"; do
    case "$target" in
      "$prot"|"$prot/"*)
        echo "FATAL GUARDRAIL: Target overlaps protected path ($prot): $target" >&2
        exit 3
        ;;
    esac
  done

  if [ -L "$target" ]; then
    echo "FATAL GUARDRAIL: Refusing to operate on symlink target: $target" >&2
    exit 3
  fi
}

format_kb() {
  local kb="$1"
  awk -v k="$kb" 'BEGIN {
    if (k >= 1048576) {
      printf "%.2f GiB (%.1f MiB)", k / 1048576.0, k / 1024.0
    } else if (k >= 1024) {
      printf "%.1f MiB (%d KiB)", k / 1024.0, k
    } else {
      printf "%d KiB", k
    }
  }'
}

echo "========================================================================"
if [ "$APPLY" -eq 0 ]; then
  echo "Mode: DRY-RUN (read-only audit; zero files moved or deleted)"
elif [ "$PURGE" -eq 1 ]; then
  echo "Mode: APPLY + CONFIRM + PURGE (permanent deletion of regenerable targets)"
else
  echo "Mode: APPLY + CONFIRM (reversible move to ~/.Trash)"
fi
echo "Targets in allowlist: ${#TARGET_PATHS[@]}"
echo "========================================================================"
echo ""

echo "=== Current SSD Free Space (df -h ${HOME_DIR}) ==="
df -h "$HOME_DIR"
echo ""

echo "=== Regenerable Cache & Venv Targets (exact du -sh) ==="
printf "%-10s  %-8s  %s\n" "SIZE" "STATUS" "PATH"
printf "%-10s  %-8s  %s\n" "----------" "--------" "------------------------------------------------------------"

TOTAL_KB=0
PRESENT_COUNT=0
MISSING_COUNT=0

# First pass: validate every target and collect exact sizes
idx=0
while [ "$idx" -lt "${#TARGET_PATHS[@]}" ]; do
  target="${TARGET_PATHS[$idx]}"
  note="${TARGET_NOTES[$idx]}"
  assert_safe_target "$target"

  if [ -e "$target" ]; then
    size_h="$(du -sh "$target" 2>/dev/null | awk '{print $1}')"
    size_k="$(du -sk "$target" 2>/dev/null | awk '{print $1}')"
    size_h="${size_h:-?}"
    size_k="${size_k:-0}"
    TOTAL_KB=$((TOTAL_KB + size_k))
    PRESENT_COUNT=$((PRESENT_COUNT + 1))
    printf "%-10s  %-8s  %s\n" "$size_h" "PRESENT" "$target"
    printf "                      # %s\n" "$note"
  else
    MISSING_COUNT=$((MISSING_COUNT + 1))
    printf "%-10s  %-8s  %s\n" "0B" "ABSENT" "$target"
    printf "                      # %s\n" "$note"
  fi
  idx=$((idx + 1))
done

echo ""
echo "Summary: ${PRESENT_COUNT} present, ${MISSING_COUNT} absent; total reclaimable: $(format_kb "$TOTAL_KB")"
echo ""

echo "=== Protected Paths Verification (NEVER touched) ==="
for prot in "${PROTECTED_PATHS[@]}"; do
  if [ -e "$prot" ]; then
    echo "  [PROTECTED / PRESENT]  $prot"
  else
    echo "  [PROTECTED / ABSENT]   $prot"
  fi
done
echo ""

if [ "$APPLY" -eq 0 ]; then
  if [ "$CONFIRM" -eq 1 ]; then
    echo "NOTE: --confirm was provided without --apply; staying in DRY-RUN mode."
  fi
  echo "========================================================================"
  echo "DRY-RUN COMPLETE. Zero files were moved or deleted."
  echo "To move present targets safely to ~/.Trash:"
  echo "  $0 --apply --confirm"
  echo "To permanently purge present targets immediately:"
  echo "  $0 --apply --confirm --purge"
  echo "========================================================================"
  exit 0
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TRASH_BATCH_DIR="${TRASH_ROOT}/reclaimed-caches-${STAMP}"
if [ "$PURGE" -eq 0 ]; then
  mkdir -p "$TRASH_BATCH_DIR"
  echo "Staging moved caches under: ${TRASH_BATCH_DIR}"
fi

PROCESSED=0
idx=0
while [ "$idx" -lt "${#TARGET_PATHS[@]}" ]; do
  target="${TARGET_PATHS[$idx]}"
  assert_safe_target "$target"

  if [ ! -e "$target" ]; then
    idx=$((idx + 1))
    continue
  fi

  if [ "$PURGE" -eq 1 ]; then
    echo "[PURGE] rm -rf -- ${target}"
    rm -rf -- "$target"
  else
    rel_safe="${target#${HOME_DIR}/}"
    rel_safe="$(printf '%s' "$rel_safe" | tr '/ ' '__')"
    dest="${TRASH_BATCH_DIR}/$(printf '%02d' "$((idx + 1))")__${rel_safe}"
    echo "[TRASH] mv -- ${target} -> ${dest}"
    mv -- "$target" "$dest"
  fi
  PROCESSED=$((PROCESSED + 1))
  idx=$((idx + 1))
done

echo ""
echo "Completed: ${PROCESSED} target(s) processed."
if [ "$PURGE" -eq 0 ]; then
  echo "Reversible Trash folder: ${TRASH_BATCH_DIR}"
  echo "NOTE: Empty ~/.Trash to return disk blocks to df -h."
fi
echo ""
echo "=== Post-Apply SSD Free Space (df -h ${HOME_DIR}) ==="
df -h "$HOME_DIR"
