#!/usr/bin/env python3
"""Cross-Workstream Deduplication Engine for AGY Dual-Tier Intel Loop.

Loads ALL THREE local submission logs so Cycle 1+ never resubmits a duplicate URL or claim:
  1. /Users/taylor/projects/teleion-research/Published.csv (124 rows, UTF-8 BOM aware)
  2. /Users/taylor/projects/teleion-generation/atlas/week/intel/status.json (136 entries)
  3. /Users/taylor/Grokbot-Recovery-20261226/public/submitted.json (181 entries)
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

DEFAULT_PUBLISHED_CSV = Path("/Users/taylor/projects/teleion-research/Published.csv")
DEFAULT_TELEION_GEN_STATUS = Path("/Users/taylor/projects/teleion-generation/atlas/week/intel/status.json")
DEFAULT_GROKBOT_SUBMITTED = Path("/Users/taylor/Grokbot-Recovery-20261226/public/submitted.json")
DEFAULT_CYCLE01_STAGED = Path("/Users/taylor/projects/agy-intel-loop/staged/cycle01_verified.json")


def canonical_url(url: str) -> str:
    """Normalize public HTTPS URLs (ignore fragments, utm_* params, trailing slash, host case)."""
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        p = urlsplit(url.strip())
        if not p.hostname:
            return url.strip().casefold()
        host = p.hostname.casefold().removeprefix("www.")
        path = p.path.rstrip("/")
        query = sorted(
            (k, v)
            for k, v in parse_qsl(p.query, keep_blank_values=True)
            if not k.casefold().startswith("utm_")
        )
        qs = urlencode(query)
        return f"https://{host}{path}" + (f"?{qs}" if qs else "")
    except Exception:
        return url.strip().casefold()


def normalize_title(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (title or "").casefold()).split())


def title_tokens(title: str) -> set[str]:
    stop = {"the", "a", "an", "and", "or", "for", "of", "to", "in", "on", "with", "at", "by", "is", "are", "its"}
    return {t for t in normalize_title(title).split() if len(t) > 2 and t not in stop}


@dataclass
class DedupIndex:
    urls: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    titles: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    token_sets: list[tuple[set[str], dict[str, str]]] = field(default_factory=list)
    source_counts: dict[str, int] = field(default_factory=dict)

    def _add(self, origin: str, rec_id: str, title: str, url: str, state: str = "") -> None:
        meta = {"origin": origin, "id": rec_id, "title": title, "url": url, "state": state}
        cu = canonical_url(url)
        if cu:
            self.urls.setdefault(cu, []).append(meta)
        nt = normalize_title(title)
        if nt:
            self.titles.setdefault(nt, []).append(meta)
            toks = title_tokens(title)
            if len(toks) >= 3:
                self.token_sets.append((toks, meta))

    @classmethod
    def load_default(
        cls,
        published_csv: Path = DEFAULT_PUBLISHED_CSV,
        teleion_gen_status: Path = DEFAULT_TELEION_GEN_STATUS,
        grokbot_submitted: Path = DEFAULT_GROKBOT_SUBMITTED,
        extra_staged_bundles: list[Path] | None = None,
    ) -> "DedupIndex":
        idx = cls()

        # 1. teleion-research/Published.csv (UTF-8-SIG strips BOM cleanly)
        c1 = 0
        if published_csv.is_file():
            with published_csv.open(encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    rid = row.get("id", "")
                    title = row.get("title", "")
                    url = row.get("source", "")
                    state = row.get("state", "")
                    idx._add("teleion-research/Published.csv", rid, title, url, state)
                    c1 += 1
        idx.source_counts["teleion-research/Published.csv"] = c1

        # 2. teleion-generation/atlas/week/intel/status.json
        c2 = 0
        if teleion_gen_status.is_file():
            raw = json.loads(teleion_gen_status.read_text(encoding="utf-8"))
            entries = raw.items() if isinstance(raw, dict) else enumerate(raw)
            for rid, val in entries:
                if isinstance(val, dict):
                    title = val.get("title", "")
                    url = val.get("source", val.get("link", ""))
                    state = val.get("state", "")
                    idx._add("teleion-generation/status.json", str(rid), title, url, state)
                    c2 += 1
        idx.source_counts["teleion-generation/status.json"] = c2

        # 3. Grokbot-Recovery-20261226/public/submitted.json
        c3 = 0
        if grokbot_submitted.is_file():
            raw = json.loads(grokbot_submitted.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    bit = item.get("bit", {}) if isinstance(item, dict) else {}
                    rid = item.get("receipt", "")
                    title = bit.get("title", "")
                    url = bit.get("link", bit.get("source", ""))
                    state = item.get("state", "")
                    idx._add("Grokbot-Recovery/submitted.json", rid, title, url, state)
                    c3 += 1
        idx.source_counts["Grokbot-Recovery/submitted.json"] = c3

        # 4. Optional prior AGY cycle bundles (e.g., Cycle 1 when checking Cycle 2)
        for bundle_path in extra_staged_bundles or []:
            if not bundle_path.is_file():
                continue
            c_extra = 0
            raw = json.loads(bundle_path.read_text(encoding="utf-8"))
            for d in raw.get("drafts", []):
                bit = d.get("bit", {}) if isinstance(d, dict) else {}
                idx._add(bundle_path.name, "", bit.get("title", ""), bit.get("link", ""), "staged_or_sent")
                c_extra += 1
            idx.source_counts[bundle_path.name] = c_extra
        return idx

    def check_bit(self, bit: dict[str, Any], jaccard_threshold: float = 0.72) -> dict[str, Any]:
        """Check a candidate bit against all loaded logs; returns exact/near collision details."""
        cu = canonical_url(bit.get("link", ""))
        nt = normalize_title(bit.get("title", ""))
        toks = title_tokens(bit.get("title", ""))

        url_hits = self.urls.get(cu, []) if cu else []
        title_hits = self.titles.get(nt, []) if nt else []
        near_hits = []
        if toks and not title_hits:
            for existing_toks, meta in self.token_sets:
                inter = len(toks & existing_toks)
                union = len(toks | existing_toks)
                if union and (inter / union) >= jaccard_threshold:
                    near_hits.append({"similarity": round(inter / union, 3), **meta})

        is_dup = bool(url_hits or title_hits)
        return {
            "duplicate": is_dup,
            "url_matches": url_hits,
            "title_matches": title_hits,
            "near_title_matches": near_hits[:3],
        }
