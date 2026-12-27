#!/usr/bin/env python3
"""Strict Zero-PII & Private-Boundary Firewall between Tier 1 (Local Org Brain) and Tier 2 (Public Intel).

Every outbound public bit and `POST /bits/add` Graph Weaver payload MUST pass
`inspect_payload()` with zero violations before leaving Tier 1.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

# Restricted local/cloud vault paths that Tier 1 itself must NEVER index or read.
RESTRICTED_PATH_SEGMENTS = (
    "06_encrypted_profiles_and_secrets",
    "private_documents_vault",
    "08_restricted_vault_do_not_index",
    "organized/private",
    "legal-court",
    "government-notices",
    "com.openai.atlas",
    "grokbot-recovery-20261226/private",
    "teleion-research/state",
    ".ssh",
    ".gnupg",
    ".aws",
    ".config/teleion-intel",
    ".config/rclone",
    ".kaggle",
)

# Forbidden secret/token/PII patterns across any public field.
SECRET_AND_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("us_phone_number", re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")),
    ("us_ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("openai_or_anthropic_key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,})\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("local_unix_path", re.compile(r"(?:/Users/|/home/|/workspace/|/private/var/|/Volumes/)")),
    ("local_windows_path", re.compile(r"(?:[A-Za-z]:\\Users\\|[A-Za-z]:\\Documents\\)")),
    ("private_scheme_or_shelf", re.compile(r"(?i)\b(?:file://|sandbox:|private-shelf|gdrive:|awsbackup:)")),
    ("google_drive_private_url", re.compile(r"(?i)(?:drive\.google\.com|docs\.google\.com/(?:document|spreadsheets|presentation|forms)/d/)")),
    ("facebook_group_or_numeric_profile", re.compile(r"(?i)facebook\.com/(?:groups/\d+|profile\.php\?id=\d+|\d{10,})")),
    ("private_chat_export_marker", re.compile(r"(?i)(?:transcript\.jsonl|rollout-202\d|primary\.sqlite3|opencode\.db|state_5\.sqlite|thread_history_1\.sqlite|private/index\.sqlite)")),
    ("personal_secret_filename", re.compile(r"(?i)\b(?:rclone\.conf|grokbot-recovery\.json|client_secret_|passwords\.txt|cookies\.json|id_ed25519|id_rsa)\b")),
]

SENSITIVE_QUERY_KEYS = {"token", "key", "api_key", "apikey", "secret", "auth", "password", "passwd", "access_token", "sig", "signature"}


def is_restricted_path(path: str | Path) -> bool:
    """Return True if a local path falls inside a restricted/private/secret directory."""
    norm = str(path).replace("\\", "/").casefold()
    return any(seg in norm for seg in RESTRICTED_PATH_SEGMENTS)


def check_public_url(url: str) -> list[str]:
    """Validate that an outbound link is a clean public HTTPS URL without credentials or private hosts."""
    issues: list[str] = []
    if not isinstance(url, str) or not url.strip():
        return ["empty_url"]
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https":
        issues.append("non_https_url")
    host = (parsed.hostname or "").casefold()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith((".local", ".internal", ".lan")):
        issues.append("private_or_local_host")
    if parsed.username is not None or parsed.password is not None:
        issues.append("url_embedded_credentials")
    if host in ("drive.google.com", "docs.google.com"):
        issues.append("google_drive_private_url")
    for k, _ in parse_qsl(parsed.query, keep_blank_values=True):
        if k.casefold() in SENSITIVE_QUERY_KEYS:
            issues.append(f"sensitive_query_param:{k}")
    return sorted(set(issues))


def _iter_strings(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((prefix or "root", obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_iter_strings(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.extend(_iter_strings(v, f"{prefix}[{i}]"))
    return out


def inspect_payload(payload: dict[str, Any], require_link: bool = True) -> list[dict[str, str]]:
    """Scan a public bit or /bits/add addition dict and return a list of firewall violations."""
    violations: list[dict[str, str]] = []
    if not isinstance(payload, dict):
        return [{"field": "root", "rule": "invalid_payload_type"}]

    if require_link:
        link = payload.get("link", "")
        for issue in check_public_url(link):
            violations.append({"field": "link", "rule": issue})
    elif "link" in payload and payload["link"]:
        for issue in check_public_url(payload["link"]):
            violations.append({"field": "link", "rule": issue})

    for field_path, text in _iter_strings(payload):
        if is_restricted_path(text):
            violations.append({"field": field_path, "rule": "restricted_vault_path"})
        for rule_name, pattern in SECRET_AND_PII_PATTERNS:
            if pattern.search(text):
                violations.append({"field": field_path, "rule": rule_name})

    # Deduplicate violations preserving order
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for v in violations:
        key = (v["field"], v["rule"])
        if key not in seen:
            seen.add(key)
            unique.append(v)
    return unique


def assert_public_safe(payload: dict[str, Any], require_link: bool = True) -> None:
    """Raise ValueError if a payload violates any Tier 1 -> Tier 2 PII/privacy rule."""
    v = inspect_payload(payload, require_link=require_link)
    if v:
        summary = ", ".join(f"{x['field']}:{x['rule']}" for x in v[:6])
        raise ValueError(f"PII firewall blocked payload ({len(v)} violations): {summary}")
