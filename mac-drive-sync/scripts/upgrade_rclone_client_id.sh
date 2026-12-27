#!/usr/bin/env bash
# Guided, secret-safe helper to upgrade rclone's Google Drive remote from the
# retiring shared client_id to a personal Google Cloud OAuth 2.0 client_id.
#
# - Prints step-by-step Google Cloud Console instructions for ml-platform-setup-20250714
# - Optional --open opens the exact Credentials page in macOS default browser
# - Uses `read -r -s` for CLIENT_SECRET (never echoes, never logs, clears on exit)
# - Runs `rclone config update gdrive client_id "$CID" client_secret "$CSEC"`
# - Verifies `rclone about gdrive: --ca-cert /etc/ssl/cert.pem` succeeds with
#   ZERO shared-client notice.

set -euo pipefail

PROJECT_ID="ml-platform-setup-20250714"
CONSOLE_URL="https://console.cloud.google.com/apis/credentials?project=${PROJECT_ID}"
DRIVE_API_URL="https://console.cloud.google.com/apis/library/drive.googleapis.com?project=${PROJECT_ID}"
CONSENT_URL="https://console.cloud.google.com/apis/credentials/consent?project=${PROJECT_ID}"
REMOTE="gdrive"
CA_CERT="/etc/ssl/cert.pem"

OPEN_BROWSER=0
DRY_RUN=0

CID=""
CSEC=""
cleanup_secrets() {
  CID=""
  CSEC=""
  unset CID CSEC 2>/dev/null || true
}
trap cleanup_secrets EXIT INT TERM

usage() {
  cat <<EOF
Usage:
  upgrade_rclone_client_id.sh [options]

Guided upgrade of rclone remote '${REMOTE}:' to a personal Google Cloud OAuth
client_id & client_secret (project: ${PROJECT_ID}).

Options:
  --open           Open Google Cloud Console Credentials URL in default browser.
  --dry-run        Print instructions and run read-only prerequisite & current
                   status check WITHOUT opening browser, prompting, or editing
                   rclone config.
  --remote <name>  Target rclone remote name (default: gdrive).
  -h, --help       Show this help message and exit.

Examples:
  # Dry-run preflight & instructions check (makes zero changes)
  ./scripts/upgrade_rclone_client_id.sh --dry-run

  # Interactive upgrade (opens Cloud Console Credentials page first)
  ./scripts/upgrade_rclone_client_id.sh --open
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --open)
      OPEN_BROWSER=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --remote)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: --remote requires a remote name." >&2
        exit 2
      fi
      REMOTE="$2"
      shift 2
      ;;
    --remote=*)
      REMOTE="${1#--remote=}"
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

# Strip trailing colon if user passed e.g. gdrive:
REMOTE="${REMOTE%:}"

if ! command -v rclone >/dev/null 2>&1; then
  echo "ERROR: rclone not found in PATH." >&2
  exit 1
fi

if [ ! -r "$CA_CERT" ]; then
  echo "ERROR: TLS CA bundle not readable at: ${CA_CERT}" >&2
  exit 1
fi

if ! rclone listremotes 2>/dev/null | grep -Fxq "${REMOTE}:"; then
  echo "ERROR: rclone remote '${REMOTE}:' not found in rclone listremotes." >&2
  exit 1
fi

print_instructions() {
  cat <<EOF
========================================================================
Upgrade rclone '${REMOTE}:' to Personal Google Cloud OAuth client_id
========================================================================
Google Cloud Project: ${PROJECT_ID}

Step 1: Ensure Google Drive API is enabled for ${PROJECT_ID}:
  ${DRIVE_API_URL}

Step 2: Check OAuth Consent Screen (External -> add your Google account under Test Users if in Testing mode):
  ${CONSENT_URL}

Step 3: Create a Desktop OAuth 2.0 Client ID:
  ${CONSOLE_URL}
  - Click "+ CREATE CREDENTIALS" -> "OAuth client ID"
  - Application type: "Desktop app"
  - Name: e.g. "rclone-macbook-air"
  - Click "Create", then copy the generated Client ID and Client Secret.

Step 4: Paste Client ID and Client Secret below (secret input is hidden and
  never echoed or logged). rclone will open a browser window to refresh your
  OAuth token under your personal client_id.
========================================================================
EOF
}

check_rclone_about() {
  local tmp_out
  tmp_out="$(mktemp -t rclone_about_check.XXXXXX)"
  local rc=0
  if rclone about "${REMOTE}:" --ca-cert "$CA_CERT" >"$tmp_out" 2>&1; then
    rc=0
  else
    rc=$?
  fi
  cat "$tmp_out"
  local has_shared=0
  if grep -qi "shared Google Drive client_id" "$tmp_out"; then
    has_shared=1
  fi
  rm -f "$tmp_out"
  if [ "$rc" -ne 0 ]; then
    return 1
  fi
  if [ "$has_shared" -eq 1 ]; then
    return 2
  fi
  return 0
}

print_instructions
echo ""

if [ "$DRY_RUN" -eq 1 ]; then
  echo "=== DRY-RUN Preflight Check (read-only; no rclone config modified) ==="
  echo "  rclone binary : $(command -v rclone) ($(rclone version | head -n 1))"
  echo "  CA bundle     : ${CA_CERT} (present)"
  echo "  Target remote : ${REMOTE}: (present)"
  if [ "$OPEN_BROWSER" -eq 1 ]; then
    echo "  Browser action: [DRY-RUN] would run: open \"${CONSOLE_URL}\""
  fi
  echo ""
  echo "=== Current Read-Only Probe: rclone about ${REMOTE}: --ca-cert ${CA_CERT} ==="
  probe_rc=0
  check_rclone_about || probe_rc=$?
  echo ""
  if [ "$probe_rc" -eq 0 ]; then
    echo "STATUS: '${REMOTE}:' already succeeded with ZERO shared-client notice."
  elif [ "$probe_rc" -eq 2 ]; then
    echo "STATUS: '${REMOTE}:' is currently using rclone's retiring shared client_id."
    echo "        Run without --dry-run (optionally with --open) to upgrade:"
    echo "        $0 --open"
  else
    echo "STATUS: Read-only probe returned an error (exit ${probe_rc}). Check network/auth."
  fi
  echo ""
  echo "Commands that interactive mode will run after secure credential entry:"
  echo "  rclone config update ${REMOTE} client_id \"<CLIENT_ID>\" client_secret \"<REDACTED>\" --ca-cert ${CA_CERT}"
  echo "  rclone about ${REMOTE}: --ca-cert ${CA_CERT}"
  echo "========================================================================"
  exit 0
fi

if [ "$OPEN_BROWSER" -eq 1 ]; then
  echo "Opening Google Cloud Console Credentials page in your default browser..."
  open "$CONSOLE_URL"
  echo ""
fi

if [ ! -t 0 ]; then
  echo "ERROR: Interactive terminal required to prompt securely for credentials." >&2
  echo "Run in an interactive shell, or pass --dry-run for a non-interactive check." >&2
  exit 1
fi

read -r -p "Paste Google OAuth Client ID: " CID
# Strip leading/trailing whitespace
CID="$(printf '%s' "$CID" | awk '{$1=$1; print}')"
if [ -z "$CID" ]; then
  echo "ERROR: Client ID cannot be empty. Aborting without modifying rclone config." >&2
  exit 2
fi

case "$CID" in
  *.apps.googleusercontent.com) ;;
  *)
    echo "WARNING: Client ID does not end with '.apps.googleusercontent.com'."
    read -r -p "Continue anyway? [y/N]: " ans
    case "$ans" in
      y|Y|yes|YES) ;;
      *)
        echo "Aborted without modifying rclone config."
        exit 1
        ;;
    esac
    ;;
esac

read -r -s -p "Paste Google OAuth Client Secret (hidden): " CSEC
echo ""
CSEC="$(printf '%s' "$CSEC" | awk '{$1=$1; print}')"
if [ -z "$CSEC" ]; then
  echo "ERROR: Client Secret cannot be empty. Aborting without modifying rclone config." >&2
  exit 2
fi

echo ""
echo "Updating rclone remote '${REMOTE}' with personal OAuth credentials..."
echo "(Follow any browser OAuth prompt to re-authorize your Google Drive token.)"
rclone config update "$REMOTE" client_id "$CID" client_secret "$CSEC" --ca-cert "$CA_CERT"

# Clear credentials from shell memory immediately after config update
cleanup_secrets

echo ""
echo "=== Verifying: rclone about ${REMOTE}: --ca-cert ${CA_CERT} ==="
verify_rc=0
check_rclone_about || verify_rc=$?
echo ""

if [ "$verify_rc" -eq 0 ]; then
  echo "SUCCESS: '${REMOTE}:' verified with personal OAuth client_id and ZERO shared-client notice!"
  exit 0
elif [ "$verify_rc" -eq 2 ]; then
  echo "ERROR: rclone still emitted the shared Google Drive client_id notice." >&2
  echo "Verify both client_id and client_secret were saved cleanly with:" >&2
  echo "  rclone config reconnect ${REMOTE}: --ca-cert ${CA_CERT}" >&2
  exit 1
else
  echo "ERROR: Verification probe 'rclone about ${REMOTE}: --ca-cert ${CA_CERT}' failed." >&2
  exit 1
fi
