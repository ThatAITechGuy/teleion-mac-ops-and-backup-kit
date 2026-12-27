"""Fail-closed path filtering, secret detection, and text redaction.

Never logs or returns matched secret values—only rule identifiers.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path

from .config import AppConfig

TEXT_SCAN_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".py",
        ".sh",
        ".zsh",
        ".bash",
        ".js",
        ".ts",
        ".jsx",
        ".tsx",
        ".html",
        ".htm",
        ".css",
        ".csv",
        ".tsv",
        ".xml",
        ".sql",
        ".rtf",
        ".plist",
        ".log",
        ".env",
    }
)

# High-confidence secret patterns. We never capture/emit matched values in reports.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PRIVATE_KEY_BLOCK",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]{16,}?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
    (
        "PRIVATE_KEY_HEADER",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ),
    ("OPENAI_API_KEY", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}\b")),
    ("ANTHROPIC_API_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("AWS_ACCESS_KEY_ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("GITHUB_PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")),
    ("STRIPE_LIVE_KEY", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    ("HUGGINGFACE_TOKEN", re.compile(r"\bhf_[A-Za-z0-9]{24,}\b")),
    (
        "OAUTH_REFRESH_TOKEN",
        re.compile(r'"refresh_token"\s*:\s*"[A-Za-z0-9._/~+-]{24,}"'),
    ),
    (
        "BEARER_JWT",
        re.compile(r"\bBearer\s+eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    (
        "ASSIGNED_SECRET_VALUE",
        re.compile(
            r'(?i)\b(?:api_key|apikey|client_secret|access_token|refresh_token|aws_secret_access_key|database_url)\b\s*[:=]\s*["\']?[A-Za-z0-9._:/~+=-]{24,}["\']?'
        ),
    ),
)

# Paths inside .git that are pure object/pack internals vs useful config/hooks
GIT_INTERNAL_EXCLUDES = frozenset({"objects", "logs", "refs", "hooks", "info"})


@dataclass(frozen=True)
class PathDecision:
    allowed: bool
    classification: str  # "ok", "excluded", "sensitive"
    reason: str = ""


def matches_any_pattern(name: str, patterns: tuple[str, ...]) -> str | None:
    lower = name.lower()
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(lower, pat.lower()):
            return pat
    return None


def classify_relative_path(
    rel_path: str,
    config: AppConfig,
    exclude_rel_prefixes: tuple[str, ...] = (),
    is_dir: bool = False,
) -> PathDecision:
    """Decide whether a relative path is allowed, excluded, or sensitive."""
    norm = rel_path.strip("/")
    if not norm:
        return PathDecision(True, "ok")

    parts = norm.split("/")

    # Source-specific prefix exclusions (supports exact path/dir or stem prefix ending in '-')
    for prefix in exclude_rel_prefixes:
        p = prefix.strip("/")
        if norm == p or norm.startswith(p + "/") or (p.endswith("-") and norm.startswith(p)):
            return PathDecision(False, "excluded", f"source_exclude_prefix:{p}")

    # Skip .git directory entirely (repos have remotes or source trees; .git packs bloat Drive)
    if ".git" in parts:
        return PathDecision(False, "excluded", "git_metadata")

    # Check every directory component for sensitive or excluded dir names
    dir_parts = parts if is_dir else parts[:-1]
    for part in dir_parts:
        if part in config.sensitive_dir_names:
            return PathDecision(False, "sensitive", f"sensitive_dir:{part}")
        if part in config.global_exclude_dir_names:
            return PathDecision(False, "excluded", f"excluded_dir:{part}")

    if is_dir:
        return PathDecision(True, "ok")

    filename = parts[-1]

    # Sensitive filename checks FIRST (fail-closed)
    sens_pat = matches_any_pattern(filename, config.sensitive_file_patterns)
    if sens_pat:
        return PathDecision(False, "sensitive", f"sensitive_file_pattern:{sens_pat}")

    # General exclude filename checks
    excl_pat = matches_any_pattern(filename, config.global_exclude_file_patterns)
    if excl_pat:
        return PathDecision(False, "excluded", f"excluded_file_pattern:{excl_pat}")

    return PathDecision(True, "ok")


def is_text_scannable(path: Path, size: int, max_bytes: int) -> bool:
    if size <= 0 or size > max_bytes:
        return False
    suffix = path.suffix.lower()
    if suffix in TEXT_SCAN_EXTENSIONS:
        return True
    if path.name.lower() in {"dockerfile", "makefile", "procfile", "agents.md", "readme"}:
        return True
    return False


FAST_SECRET_PREFILTER = re.compile(
    r"(?:PRIVATE KEY|sk-|AKIA|gh[pousr]_|github_pat_|AIza|xox[baprs]-|_live_|hf_|refresh_token|Bearer\s+eyJ|api_?key|client_secret|access_token|aws_secret_access_key|database_url)",
    re.IGNORECASE,
)


def scan_text_for_secrets(text: str) -> list[str]:
    """Return sorted list of unique matched rule names (never secret values)."""
    if not FAST_SECRET_PREFILTER.search(text):
        return []
    hits: set[str] = set()
    for rule_name, regex in SECRET_PATTERNS:
        if regex.search(text):
            hits.add(rule_name)
    return sorted(hits)


def scan_file_for_secrets(path: Path, size: int, max_bytes: int) -> list[str]:
    """Scan a local text file for secrets. Fails closed on unreadable scannable files."""
    if not is_text_scannable(path, size, max_bytes):
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return ["UNREADABLE_SCANNABLE_FILE"]
    # Skip obvious binary blobs misnamed with text extension
    if b"\x00" in raw[:4096]:
        return []
    text = raw.decode("utf-8", errors="replace")
    return scan_text_for_secrets(text)


def redact_secrets(text: str) -> tuple[str, dict[str, int]]:
    """Replace matched secrets with [REDACTED:<RULE>]. Returns redacted text & counts."""
    if not FAST_SECRET_PREFILTER.search(text):
        return text, {}
    counts: dict[str, int] = {}
    redacted = text
    for rule_name, regex in SECRET_PATTERNS:
        redacted, n = regex.subn(f"[REDACTED:{rule_name}]", redacted)
        if n > 0:
            counts[rule_name] = counts.get(rule_name, 0) + n
    return redacted, counts
