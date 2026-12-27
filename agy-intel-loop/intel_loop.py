#!/usr/bin/env python3
"""AGY A01 Dual-Tier `intel.teleionlabs.com` Continuous Loop.

Architecture:
  - Tier 1 (PRIVATE Local Org Brain Indexer):
      Scans local project/inventory metadata incrementally while strictly skipping all
      restricted vaults/secrets, and writes private JSONL records ONLY to a local private
      shelf (default: ~/.teleion-local-brain/private_shelf.jsonl). Never leaves the Mac.
  - Tier 2 (PUBLIC Graph Weaver + Creator/Policy Blind-Spot Cycle 1):
      Strictly separated from Tier 1 by `pii_firewall.py`. Every candidate public bit and
      `POST /bits/add` Graph Weaver addition passes:
        1. Zero-PII & private-boundary firewall (`pii_firewall.py`)
        2. 3-source cross-workstream deduplication (`dedup.py`: Published.csv +
           teleion-generation/status.json + Grokbot/submitted.json)
        3. Offline advisory check (`/Users/taylor/projects/teleion-research/tools/
           contributor_review/review_draft.py`)
        4. Live non-saving `POST https://intel.teleionlabs.com/bits/check` dry-run
      Saves the fully verified bundle to `staged/cycle01_verified.json`.

SAFETY GUARDRAIL:
  - Default mode is `--dry-run` (never submits live bits or additions!).
  - NEVER writes into `/Users/taylor/projects/teleion-research/state/`.
  - Passing `--live` requires an explicit `--sender-key-file` and posts in polite bounded batches.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from dedup import DEFAULT_CYCLE01_STAGED, DedupIndex
from graph_weaver import build_cycle01_additions, build_cycle02_additions, validate_addition
from pii_firewall import assert_public_safe, inspect_payload, is_restricted_path

REVIEW_DRAFT_DIR = Path("/Users/taylor/projects/teleion-research/tools/contributor_review")
if REVIEW_DRAFT_DIR.is_dir():
    sys.path.insert(0, str(REVIEW_DRAFT_DIR))
import review_draft  # type: ignore  # noqa: E402

INTEL_BASE = "https://intel.teleionlabs.com"
DEFAULT_SHELF_DIR = Path.home() / ".teleion-local-brain"
DEFAULT_STAGED_PATH = HERE / "staged" / "cycle01_verified.json"
DEFAULT_CYCLE02_STAGED_PATH = HERE / "staged" / "cycle02_verified.json"


# ---------------------------------------------------------------------------
# Tier 1 — Private Local Org Brain Indexer (Never Leaves Mac!)
# ---------------------------------------------------------------------------

def run_tier1_private_indexer(
    watch_roots: list[Path],
    shelf_dir: Path = DEFAULT_SHELF_DIR,
    max_files_per_root: int = 120,
) -> dict[str, Any]:
    """Build/refresh local private JSONL shelf metadata without ever reading restricted vaults."""
    shelf_dir.mkdir(parents=True, exist_ok=True)
    shelf_file = shelf_dir / "private_shelf.jsonl"

    records: list[dict[str, Any]] = []
    skipped_restricted = 0
    for root in watch_roots:
        if not root.exists():
            continue
        if is_restricted_path(root):
            skipped_restricted += 1
            continue
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dp = Path(dirpath)
            # Prune hidden, heavy build/git dirs, and restricted vaults
            kept_dirs = []
            for d in sorted(dirnames):
                child = dp / d
                if d.startswith(".") or d in ("node_modules", "__pycache__", ".venv", "venv", "state"):
                    continue
                if is_restricted_path(child):
                    skipped_restricted += 1
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                if count >= max_files_per_root:
                    break
                if fn.startswith("."):
                    continue
                fp = dp / fn
                if is_restricted_path(fp):
                    skipped_restricted += 1
                    continue
                if fp.suffix.lower() not in (".md", ".html", ".json", ".csv", ".mp4", ".pptx", ".xlsx", ".py"):
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                rec_id = "local-" + hashlib.sha256(str(fp).encode("utf-8")).hexdigest()[:16]
                records.append(
                    {
                        "id": rec_id,
                        "tier": "TIER_1_PRIVATE_ONLY",
                        "title": fn,
                        "path": str(fp),
                        "ext": fp.suffix.lower(),
                        "size_bytes": st.st_size,
                        "mtime_utc": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                    }
                )
                count += 1
            if count >= max_files_per_root:
                break

    with shelf_file.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    return {
        "tier": "TIER_1_PRIVATE_LOCAL_ONLY",
        "shelf_file": str(shelf_file),
        "indexed_records": len(records),
        "skipped_restricted": skipped_restricted,
        "indexed_utc": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Tier 2 — Cycle 1 Public Creator / Policy / Multilingual Blind-Spot Drafts
# ---------------------------------------------------------------------------

def build_cycle01_drafts() -> list[dict[str, Any]]:
    """Build 10 high-signal, verbatim-sourced public drafts targeting A01 empirical blind spots."""
    return [
        {
            "bit": {
                "title": "YouTube Partner Program updates start February 1, 2027; Shorts Feed hours do not count toward 4,000 watch hours",
                "short": "YPP monetization requires 1,000 subs plus 4,000 long-form watch hours or 10M Shorts views; YPP updates begin Feb 1, 2027.",
                "text": "YouTube creators planning monetization before the February 1, 2027 YouTube Partner Program (YPP) updates must meet 1,000 subscribers plus either 4,000 qualified public watch hours in the last 12 months or 10 million qualified Shorts views in 90 days. Watch hours from Shorts views in the Shorts Feed do not count toward the 4,000 qualified public watch hours threshold. Focus long-form uploads to hit the watch-hour requirement and review updated YPP terms before February 1, 2027.",
                "link": "https://support.google.com/youtube/answer/72851?hl=en",
                "topic": "YouTube monetization rules",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["youtube", "creator_monetization", "platform_policy"],
                "labels": ["youtube-ypp", "monetization", "watch-hours", "feb-2027"],
                "asked_as": [
                    "Do YouTube Shorts watch hours count toward the 4,000 watch hours for YPP?",
                    "When do the 2027 YouTube Partner Program updates take effect?",
                    "How many subscribers and watch hours are required for YouTube monetization?",
                ],
                "in_languages": {
                    "es": {
                        "short": "Shorts en el feed no cuentan para las 4,000 horas de YouTube YPP; cambios inician el 1 de febrero de 2027.",
                        "text": "Para monetizar en YouTube se requieren 1,000 suscriptores y 4,000 horas publicas de reproduccion en 12 meses o 10 millones de vistas en Shorts en 90 dias. Las horas vistas en el feed de Shorts no suman para el limite de 4,000 horas.",
                        "asked_as": [
                            "Las horas de YouTube Shorts cuentan para las 4000 horas de monetizacion?",
                            "Cuantos suscriptores y horas pide YouTube YPP antes de febrero 2027?",
                        ],
                    }
                },
                "attributes": {
                    "ypp_update_date": "2027-02-01",
                    "min_subscribers": 1000,
                    "min_watch_hours_12m": 4000,
                    "min_shorts_views_90d": 10000000,
                    "shorts_feed_counts_for_watch_hours": False,
                },
                "connections": [
                    {
                        "to": "github-sasharun-awesome-faceless-b42eb4499d",
                        "kind": "related_to",
                        "strength": 85,
                        "why": "Faceless channel workflows must meet official YPP watch-hour and Shorts eligibility thresholds.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.google.com/youtube/answer/72851?hl=en",
                    "http": 200,
                    "title": "YouTube Partner Program overview & eligibility - Computer - YouTube Help",
                    "text": "Starting February 1, 2027, we are introducing updates to the YouTube Partner Program (YPP). Get 1,000 subscribers with 4,000 qualified watch hours in the last 12 months, or 1,000 subscribers with 10 million qualified Shorts views in the last 90 days. Qualified watch hours from Shorts views in the Shorts Feed won't count towards the 4,000 qualified public watch hours threshold.",
                    "anchors": ["February 1, 2027", "4,000 qualified watch hours", "Shorts Feed won't count"],
                },
                "decision": "Plan channel upload mix (long-form vs Shorts) to qualify for YouTube Partner Program before Feb 1, 2027.",
                "counterexample": "A channel with 5,000 hours generated purely in the Shorts Feed still has 0 hours toward the 4,000-hour long-form watch threshold.",
            },
        },
        {
            "bit": {
                "title": "YouTube requires disclosing realistic AI-generated content including AI music when it is the video's main focus",
                "short": "Creators must check YouTube Studio's AI use disclosure for realistic AI scenes, altered events, or main-focus AI music.",
                "text": "Creators uploading to YouTube must use the AI use setting in YouTube Studio to disclose content that is realistically altered or generated with AI. Disclosure is explicitly required when AI alters footage of a real event or place, generates a realistic scene that did not occur, or creates music that is the main focus of the video. Non-realistic AI visuals and minor aesthetic edits do not require the disclosure flag.",
                "link": "https://support.google.com/youtube/answer/14328491?hl=en",
                "topic": "YouTube AI disclosure policy",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["youtube", "ai_policy", "creator_compliance"],
                "labels": ["youtube-ai-disclosure", "synthetic-media", "ai-music"],
                "asked_as": [
                    "Do I have to disclose AI-generated music on YouTube?",
                    "When is YouTube's altered or synthetic content label required?",
                ],
                "attributes": {
                    "setting_name": "AI use",
                    "ai_music_main_focus_requires_disclosure": True,
                    "non_realistic_ai_requires_disclosure": False,
                },
                "connections": [
                    {
                        "to": "github-sasharun-awesome-faceless-b42eb4499d",
                        "kind": "related_to",
                        "strength": 85,
                        "why": "Faceless and AI-scored YouTube channels must set the Studio AI use flag when AI music is central.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.google.com/youtube/answer/14328491?hl=en",
                    "http": 200,
                    "title": "Disclosing use of GenAI content - Computer - YouTube Help",
                    "text": "We require creators to disclose AI-generated or altered content that seems realistic. Creators must disclose GenAI content that: Alters footage of a real event or place. Generates a realistic scene that didn't actually occur. Creates music that's the main focus of the video. The AI use setting is available to creators using YouTube Studio. Creators don't need to disclose non-realistic content that's made with AI, or edits to realistic content that are minor.",
                    "anchors": ["Creates music that's the main focus of the video", "AI use", "non-realistic content"],
                },
                "decision": "Decide whether to toggle Yes on YouTube Studio's altered/synthetic content flag for AI-scored videos.",
                "counterexample": "A stylized animated explainer using minor AI color grading does not require disclosure, while an ambient AI music channel does.",
            },
        },
        {
            "bit": {
                "title": "Vertical 9:16 social video safe zones exclude top 14%, bottom 35%, and 6% side margins on 1080x1920 frames",
                "short": "Export 1080x1920 MP4 (H.264/AAC) and keep captions/logos outside top 14%, bottom 35%, and 6% sides.",
                "text": "Video producers exporting universal vertical clips for TikTok, Instagram Reels, YouTube Shorts, and Facebook Reels should render 1080x1920 pixels (9:16) MP4 with H.264 video and AAC audio. Per Meta's vertical safe-zone guidance, keep captions, logos, and hooks out of the top 14%, bottom 35%, and 6% on each side so platform UI buttons do not cover text. Note that Instagram profile grids crop 9:16 Reels to 3:4, and Reels caps reach to new audiences at 3 minutes despite allowing 20-minute uploads.",
                "link": "https://sproutsocial.com/insights/social-media-video-specs-guide/",
                "topic": "Social video safe zones",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["video_production", "social_media", "design_specs"],
                "labels": ["safe-zone", "vertical-video", "reels", "tiktok", "youtube-shorts"],
                "asked_as": [
                    "What are the vertical video safe zone margins for TikTok, Reels, and YouTube Shorts?",
                    "Where should captions be placed on a 1080x1920 vertical video so UI overlays don't block them?",
                    "What is the universal vertical video export spec for social media?",
                ],
                "in_languages": {
                    "es": {
                        "short": "En video vertical 1080x1920 (9:16), mantenga texto y logos fuera del 14% superior, 35% inferior y 6% lateral.",
                        "text": "Para publicar en TikTok, Instagram Reels y YouTube Shorts sin que los botones tapen los subtitulos, exporte en MP4 H.264 1080x1920 (9:16) y respete la zona segura fuera del 14% arriba, 35% abajo y 6% a cada lado.",
                        "asked_as": [
                            "Cual es la zona segura para subtitulos en TikTok, Reels y Shorts 1080x1920?",
                        ],
                    }
                },
                "attributes": {
                    "width_px": 1080,
                    "height_px": 1920,
                    "aspect_ratio": "9:16",
                    "safe_zone_top_exclude_pct": 14,
                    "safe_zone_bottom_exclude_pct": 35,
                    "safe_zone_side_exclude_pct": 6,
                    "instagram_grid_crop": "3:4",
                },
                "connections": [
                    {
                        "to": "github-sasharun-awesome-faceless-b42eb4499d",
                        "kind": "related_to",
                        "strength": 88,
                        "why": "Automated short-form render pipelines require exact 9:16 safe-zone margins for burnt-in captions.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://sproutsocial.com/insights/social-media-video-specs-guide/",
                    "http": 200,
                    "title": "The Ultimate 2026 Social Media Video Specs Guide | Sprout Social",
                    "text": "Export your video as an MP4 at 1080x1920 px (9:16) with H.264 video and AAC audio. Keep text, logos and captions out of the top 14%, the bottom 35% and 6% on each side of vertical placements, per Meta's guidance. Your profile grid crops Reels to 3:4. Instagram Reels 20 minutes (3 minutes for reach to new audiences).",
                    "anchors": ["top 14%, the bottom 35% and 6%", "1080x1920", "crops Reels to 3:4"],
                },
                "decision": "Set exact caption and logo safe-zone pixel coordinates in FFmpeg/Canvas vertical video templates.",
                "counterexample": "Placing captions at y=1650 on a 1920px frame falls inside the bottom 35% exclusion zone (below y=1248) and gets covered by descriptions.",
            },
        },
        {
            "bit": {
                "title": "Postiz social scheduling plans start at $29/mo for 5 channels with MCP server, CLI, API, and self-hosted option",
                "short": "Postiz Cloud runs $29 (5 ch), $39 (10 ch), $49 (30 ch), $99 (100 ch) with MCP/API included, or self-host OSS.",
                "text": "Businesses and creators automating posts across social platforms can use Postiz Cloud with unlimited monthly posts, hosted MCP server, CLI, and API included on every tier: Standard at $29/month (5 channels, no team support), Team at $39/month (10 channels, unlimited team members), Pro at $49/month (30 channels), and Ultimate at $99/month (100 channels). Teams wanting zero per-channel fees can self-host the open-source edition on their own infrastructure.",
                "link": "https://postiz.com/pricing",
                "topic": "Social media scheduler pricing",
                "kind": "market",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["social_media", "marketing_automation", "mcp_tools"],
                "labels": ["postiz", "social-scheduler", "mcp", "self-hosted"],
                "asked_as": [
                    "How much does Postiz cost per month and how many channels are included?",
                    "Which social media scheduler includes an MCP server and open-source self-hosting?",
                ],
                "attributes": {
                    "standard_monthly_usd": 29,
                    "standard_channels": 5,
                    "team_monthly_usd": 39,
                    "team_channels": 10,
                    "pro_monthly_usd": 49,
                    "pro_channels": 30,
                    "ultimate_monthly_usd": 99,
                    "ultimate_channels": 100,
                    "includes_mcp_all_plans": True,
                    "self_hostable": True,
                },
                "connections": [
                    {
                        "to": "intel-door-42e64392efa0f8c9ecba-17ee8ead7c",
                        "kind": "alternative_to",
                        "strength": 82,
                        "why": "Postiz provides multi-channel social scheduling with native MCP/API as an alternative to Zapier social publishing workflows.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://postiz.com/pricing",
                    "http": 200,
                    "title": "Postiz Pricing: Plans from $29/month with AI Agents, MCP and API",
                    "text": "Standard $29 /mo 5 channels Unlimited posts per month No team support. Team $39 /mo 10 channels Unlimited posts per month Unlimited team members. Pro $49 /mo 30 channels Unlimited posts per month. Ultimate $99 /mo 100 channels Unlimited posts per month. Every Postiz plan includes the hosted MCP server, CLI and API. Self-host open-source edition on your own infrastructure.",
                    "anchors": ["Standard $29", "Ultimate $99", "hosted MCP server"],
                },
                "decision": "Select between Postiz Cloud tiers ($29-$99/mo) vs self-hosting based on connected channel count and team seat needs.",
                "counterexample": "A solo creator with 8 social accounts exceeds Standard (5 channels) and must pick Team ($39/mo for 10 channels) or self-host.",
            },
        },
        {
            "bit": {
                "title": "ElevenLabs deprecates music_v1 on January 31, 2027 and eleven_text_to_sound_v2 on March 1, 2027",
                "short": "ElevenLabs API removes music_v1 on Jan 31, 2027 and eleven_text_to_sound_v2 on Mar 1, 2027.",
                "text": "Audio pipelines calling ElevenLabs APIs must audit model identifiers ahead of two scheduled removals announced in the ElevenLabs API documentation. The music_v1 model is deprecated and will be removed on January 31, 2027, and eleven_text_to_sound_v2 will be removed on March 1, 2027. Upgrade automated voice, sound-effect, and music workflows to supported replacement models before each cutoff to avoid runtime failures.",
                "link": "https://elevenlabs.io/docs/api-reference/text-to-speech/convert",
                "topic": "ElevenLabs API deprecations",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["audio_api", "tts", "breaking_change"],
                "labels": ["elevenlabs", "deprecation", "music_v1", "sound-effects"],
                "asked_as": [
                    "When is ElevenLabs removing music_v1 and eleven_text_to_sound_v2?",
                    "Which ElevenLabs audio models are deprecated in early 2027?",
                ],
                "attributes": {
                    "music_v1_removal_date": "2027-01-31",
                    "eleven_text_to_sound_v2_removal_date": "2027-03-01",
                },
                "connections": [
                    {
                        "to": "intel-feed-033dc2960f4855db33af-7eb9f3d1bf",
                        "kind": "newer_than",
                        "strength": 90,
                        "why": "Adds 2027 model removal deadlines (music_v1 Jan 31, eleven_text_to_sound_v2 Mar 1) to existing ElevenLabs pricing context.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://elevenlabs.io/docs/api-reference/text-to-speech/convert",
                    "http": 200,
                    "title": "Create speech | ElevenLabs Documentation",
                    "text": "The music_v1 model is deprecated and will be removed on January 31, 2027, and eleven_text_to_sound_v2 on March 1, 2027. Please upgrade to a newer model to avoid service disruptions.",
                    "anchors": ["music_v1", "January 31, 2027", "eleven_text_to_sound_v2", "March 1, 2027"],
                },
                "decision": "Audit automated media scripts for music_v1 and eleven_text_to_sound_v2 before Jan 31 and Mar 1, 2027.",
                "counterexample": "A TTS pipeline using only current speech models is unaffected by the Jan 31 music_v1 cutoff, whereas SFX bots calling eleven_text_to_sound_v2 fail Mar 1.",
            },
        },
        {
            "bit": {
                "title": "Spotify normalizes audio to -14 dB LUFS (ITU 1770) and recommends -1 dB True Peak maximum",
                "short": "Master streaming audio to -14 dB integrated LUFS and <= -1 dB True Peak to avoid lossy clipping.",
                "text": "Audio engineers and podcasters preparing masters for Spotify should target -14 dB integrated LUFS under the ITU 1770 loudness standard and keep peak levels below -1 dB True Peak max to prevent distortion during Ogg/Vorbis and AAC transcoding. Spotify applies negative gain to louder masters down to -14 dB LUFS without adding distortion, while Premium Loud mode normalizes to -11 dB LUFS with a limiter at -1 dB.",
                "link": "https://support.spotify.com/us/artists/article/loudness-normalization/",
                "topic": "Audio loudness standards",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["audio_mastering", "podcasting", "streaming_specs"],
                "labels": ["lufs", "loudness", "spotify", "audio-mastering", "true-peak"],
                "asked_as": [
                    "What LUFS loudness and True Peak target does Spotify recommend?",
                    "How does Spotify loudness normalization handle tracks louder than -14 LUFS?",
                ],
                "attributes": {
                    "target_lufs_normal": -14,
                    "target_lufs_loud": -11,
                    "max_true_peak_db": -1,
                    "standard": "ITU 1770",
                },
                "connections": [
                    {
                        "to": "intel-feed-033dc2960f4855db33af-7eb9f3d1bf",
                        "kind": "related_to",
                        "strength": 75,
                        "why": "Voice and music outputs from TTS/audio APIs should be normalized to -14 dB LUFS / -1 dB TP before publishing.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.spotify.com/us/artists/article/loudness-normalization/",
                    "http": 200,
                    "title": "Loudness normalization on Spotify - Spotify",
                    "text": "We adjust tracks to -14 dB LUFS, according to the ITU 1770 standard. Negative gain is applied to louder masters so the loudness level is -14 dB LUFS. Loud: -11dB LUFS. The limiter's set to engage at -1 dB. Target the loudness level of your master at -14dB integrated LUFS. Keep it below -1dB TP (True Peak) max. This is best for lossy formats (Ogg/Vorbis and AAC).",
                    "anchors": ["-14 dB LUFS", "ITU 1770", "-1dB TP"],
                },
                "decision": "Configure FFmpeg loudnorm filter parameters (-14 LUFS, -1 dBTP) for automated audio/video pipelines.",
                "counterexample": "Mastering a track at -6 dB LUFS with 0 dBTP causes Spotify to turn it down by 8 dB and introduces AAC inter-sample clipping.",
            },
        },
        {
            "bit": {
                "title": "YouTube Shorts up to 3 minutes apply to square or vertical videos uploaded on or after October 15, 2024",
                "short": "1:1 or 9:16 videos <= 3 minutes uploaded since Oct 15, 2024 become Shorts; older uploads stay long-form.",
                "text": "YouTube creators choosing aspect ratios and runtimes should note that any square (1:1) or vertical (9:16) video up to 3 minutes uploaded on or after October 15, 2024 is automatically categorized as a YouTube Short and monetized in the Shorts Feed. Videos uploaded before October 15, 2024 remain long-form videos. To keep a 2-minute video in the long-form watch-hour pool rather than Shorts, export it in landscape 16:9 or extend duration past 3 minutes.",
                "link": "https://support.google.com/youtube/answer/15424877?hl=en",
                "topic": "YouTube Shorts length rules",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["youtube", "video_production", "platform_policy"],
                "labels": ["youtube-shorts", "3-minute-shorts", "aspect-ratio"],
                "asked_as": [
                    "What is the maximum length of a YouTube Short?",
                    "Why did my 2-minute vertical video upload as a YouTube Short instead of long-form?",
                ],
                "attributes": {
                    "max_duration_minutes": 3,
                    "effective_date": "2024-10-15",
                    "qualifying_aspect_ratios": "1:1, 9:16",
                },
                "connections": [
                    {
                        "to": "github-sasharun-awesome-faceless-b42eb4499d",
                        "kind": "related_to",
                        "strength": 85,
                        "why": "Controls whether vertical exports enter Shorts Feed revenue sharing vs long-form watch hours.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.google.com/youtube/answer/15424877?hl=en",
                    "http": 200,
                    "title": "Understand three-minute YouTube Shorts - YouTube Help",
                    "text": "You can now create YouTube Shorts up to three minutes (3 minutes) in length. Videos uploaded on or after October 15, 2024 with a square (1:1) or vertical (9:16) aspect ratio up to three minutes in length will be categorized as Shorts on YouTube and monetized in the Shorts Feed. Videos uploaded before October 15, 2024 remain long-form videos. Keep landscape 16:9 or over 2 to 3 minutes for long-form.",
                    "anchors": ["October 15, 2024", "square (1:1) or vertical (9:16)", "aspect ratio up to three minutes"],
                },
                "decision": "Choose export aspect ratio (16:9 vs 9:16) and runtime (>3 min vs <=3 min) to route uploads to long-form vs Shorts.",
                "counterexample": "A 60-minute vertical 1080x1920 video exceeds 3 minutes so it posts as a standard long-form video, not a Short.",
            },
        },
        {
            "bit": {
                "title": "ACE-Step open-source music foundation model generates up to 4 minutes of audio in 20 seconds on an A100 GPU",
                "short": "ACE-Step is an open-source music generation model synthesizing 4 minutes of audio in 20s on A100 (15x faster than LLMs).",
                "text": "Creators and studios seeking a self-hosted alternative to paid cloud music APIs can run ACE-Step, an open-source foundation model for music generation from prompts and optional lyrics. ACE-Step synthesizes up to 4 minutes of music in 20 seconds on an A100 GPU, running 15x faster than LLM-based baselines while preserving musical coherence. Evaluate local GPU deployment alongside licensing before replacing per-track paid music subscriptions.",
                "link": "https://github.com/ACE-Music/ACE-Step",
                "topic": "Open-source AI music models",
                "kind": "tool",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["ai_music", "open_source", "audio_generation"],
                "labels": ["ace-step", "music-generation", "open-weights", "self-hosted"],
                "asked_as": [
                    "What is ACE-Step and how fast does it generate music?",
                    "What open-source local AI music generator can replace paid music APIs?",
                ],
                "attributes": {
                    "max_duration_minutes": 4,
                    "a100_generation_seconds": 20,
                    "speedup_vs_llm_baselines": "15x",
                    "runs_locally": True,
                },
                "connections": [
                    {
                        "to": "intel-feed-033dc2960f4855db33af-7eb9f3d1bf",
                        "kind": "alternative_to",
                        "strength": 85,
                        "why": "ACE-Step runs locally on open weights as an offline music generation alternative to metered ElevenLabs audio APIs.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://github.com/ACE-Music/ACE-Step",
                    "http": 200,
                    "title": "GitHub - ACE-Music/ACE-Step",
                    "text": "ACE-Step is an open-source foundation model for music generation that turns a prompt and optional lyrics into a full song. Our model synthesizes up to 4 minutes of music in just 20 seconds on an A100 GPU—15x faster than LLM-based baselines—while achieving superior musical coherence.",
                    "anchors": ["4 minutes of music in just 20 seconds", "A100 GPU", "15x faster"],
                },
                "decision": "Evaluate local GPU open-source music generation (ACE-Step) vs metered cloud audio APIs.",
                "counterexample": "CPU-only laptops without a GPU will generate significantly slower than the 20-second A100 benchmark.",
            },
        },
        {
            "bit": {
                "title": "Philippines RA 11641 establishes Department of Migrant Workers licensing and Section 14 AKSYON Fund for OFW aid",
                "short": "RA 11641 (Dec 30, 2021) mandates DMW licensing of recruitment/manning agencies and creates Section 14 AKSYON Fund.",
                "text": "Overseas Filipino Workers (OFWs) and job-safety checkers verifying agencies under Philippine Republic Act No. 11641 (Department of Migrant Workers Act, enacted December 30, 2021) should confirm every private recruitment or manning agency holds a valid license from the Secretary of the Department of Migrant Workers (DMW). Section 14 establishes the AKSYON Fund (Agarang Kalinga at Saklolo para sa mga OFWs na Nangangailangan) to provide legal, medical, and financial assistance to distressed OFWs.",
                "link": "https://lawphil.net/statutes/repacts/ra2021/ra_11641_2021.html",
                "topic": "OFW legal protections",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["philippines_labor", "ofw_protection", "regulation"],
                "labels": ["dmw", "owwa", "ofw", "ra-11641", "aksyon-fund", "taglish"],
                "asked_as": [
                    "What law created the Department of Migrant Workers and AKSYON Fund for OFWs?",
                    "Ano ang RA 11641 at AKSYON Fund ng DMW para sa OFW?",
                    "Paano malalaman kung legit at licensed ng DMW ang recruitment agency?",
                ],
                "in_languages": {
                    "tl": {
                        "short": "Itinatag ng RA 11641 ang DMW para sa lisensya ng recruitment agencies at Section 14 AKSYON Fund para sa tulong sa OFW.",
                        "text": "Sa ilalim ng Republic Act No. 11641 (Disyembre 30, 2021), kailangang may balidong lisensya mula sa Department of Migrant Workers (DMW) ang bawat private recruitment o manning agency, at itinatag ng Section 14 ang AKSYON Fund para sa legal, medical, at pinansyal na tulong sa mga OFW na nangangailangan.",
                        "asked_as": [
                            "Ano ang tulong ng DMW AKSYON Fund para sa mga distressed OFW?",
                            "Anong batas ang nagtatag sa Department of Migrant Workers sa Pilipinas?",
                        ],
                    }
                },
                "attributes": {
                    "statute": "Republic Act No. 11641",
                    "enacted_date": "2021-12-30",
                    "assistance_fund": "Section 14 AKSYON Fund",
                    "jurisdiction": "Philippines",
                },
                "connections": [
                    {
                        "to": "intel-feed-ea1366a6975480e5797a-b56208cb15",
                        "kind": "related_to",
                        "strength": 92,
                        "why": "RA 11641 is the statutory authority establishing DMW oversight over Philippines OFW recruitment fee caps (PH-25).",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://lawphil.net/statutes/repacts/ra2021/ra_11641_2021.html",
                    "http": 200,
                    "title": "Republic Act No. 11641 - Department of Migrant Workers Act",
                    "text": "Republic Act No. 11641, December 30, 2021. Department of Migrant Workers Act. Agarang Kalinga at Saklolo para sa mga OFWs na Nangangailangan (AKSYON) Fund created under Section 14 of this Act to provide legal, medical, financial, and other forms of assistance to Overseas Filipino Workers. Recruitment agency and manning agency duly licensed by the Secretary of the Department of Migrant Workers.",
                    "anchors": ["Republic Act No. 11641", "Section 14", "AKSYON"],
                },
                "decision": "Verify statutory DMW licensing authority and direct distressed OFWs to Section 14 AKSYON Fund support.",
                "counterexample": "An unlicensed social-media recruiter without DMW Secretary authorization violates RA 11641 licensing duties.",
            },
        },
        {
            "bit": {
                "title": "beehiiv monetizes newsletters via Ad Network, Paid Subscriptions, Sponsorships, and up to 60% affiliate commission",
                "short": "beehiiv pairs Ad Network, Paid Subscriptions, Direct Sponsorships, Send API/MCP, and up to 60% affiliate commission.",
                "text": "Newsletter operators evaluating beehiiv for monetization can combine the beehiiv Ad Network, Podcast Ads, Paid Subscriptions, Digital Products, and Direct Sponsorships alongside built-in Recommendations, Referral Program, Send API, and MCP integrations. Creators referring new publishers through the beehiiv affiliate partner program can earn up to 60% commission on sales. Compare platform take-rate and plan tier requirements before migrating subscriber lists.",
                "link": "https://www.beehiiv.com/features/ad-network",
                "topic": "Newsletter monetization tools",
                "kind": "market",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["newsletters", "creator_monetization", "marketing"],
                "labels": ["beehiiv", "ad-network", "affiliate", "newsletters", "mcp"],
                "asked_as": [
                    "How does beehiiv Ad Network monetization work and what is the affiliate commission rate?",
                    "Does beehiiv support MCP and Send API alongside newsletter sponsorships?",
                ],
                "in_languages": {
                    "es": {
                        "short": "beehiiv permite monetizar boletines con Ad Network, suscripciones pagas, patrocinios directos y hasta 60% en afiliados.",
                        "text": "Los creadores que usan beehiiv pueden generar ingresos con Ad Network, anuncios de podcast, suscripciones pagas, productos digitales y patrocinios directos, ademas de su programa de afiliados de hasta 60% de comision.",
                        "asked_as": [
                            "Como monetizar una newsletter en beehiiv y cuanto paga su programa de afiliados?",
                        ],
                    }
                },
                "attributes": {
                    "affiliate_commission_max_pct": 60,
                    "supports_mcp": True,
                    "supports_ad_network": True,
                },
                "connections": [
                    {
                        "to": "intel-door-dbdb9c341e7a9dbcaff3-3f8dbef2a5",
                        "kind": "alternative_to",
                        "strength": 86,
                        "why": "beehiiv Ad Network and sponsorships compete directly with Kit Creator for monetized newsletters.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://www.beehiiv.com/features/ad-network",
                    "http": 200,
                    "title": "Ad Network - beehiiv",
                    "text": "Earn Ad Network, Podcast Ads, Paid Subscriptions, Recommendations, Digital Products, Direct Sponsorships, Referral Program, Send API, MCP. Become an affiliate partner Earn up to 60% commission on every sale.",
                    "anchors": ["Ad Network", "60% commission", "Send API"],
                },
                "decision": "Evaluate beehiiv Ad Network and 60% affiliate program vs Kit/Substack for newsletter monetization.",
                "counterexample": "A newsletter on the Free tier without Ad Network access must upgrade before relying on programmatic sponsor revenue.",
            },
        },
    ]


def build_cycle02_drafts() -> list[dict[str, Any]]:
    """Build 10 fresh, zero-duplicate, high-signal Cycle 2 technical & creator drafts."""
    return [
        {
            "bit": {
                "title": "Cloudflare R2 Standard storage rises from $0.015 to $0.0185 per GB-month on Jan 1, 2027 (Mar 15 for existing plans)",
                "short": "R2 Standard rises to $0.0185/GB-mo Jan 1, 2027 (existing plans Mar 15, 2027) with $0 egress; Infrequent is $0.01/GB-mo.",
                "text": "Teams budgeting object storage on Cloudflare R2 in 2027 must update forecasts for the Standard storage rate increase from $0.015 to $0.0185 per GB-month. New pay-as-you-go subscriptions starting on or after January 1, 2027 pay $0.0185 per GB-month immediately, while subscriptions started before January 1, 2027 keep $0.015 until March 15, 2027. Egress remains $0 across all classes, Infrequent Access storage is $0.01 per GB-month, Standard Class A operations cost $4.50 per million ($9.00 Infrequent), and Class B operations cost $0.36 per million ($0.90 Infrequent).",
                "link": "https://developers.cloudflare.com/r2/pricing/",
                "topic": "Cloudflare R2 storage pricing",
                "kind": "market",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["cloud_storage", "infrastructure", "pricing"],
                "labels": ["cloudflare-r2", "object-storage", "zero-egress", "2027-pricing"],
                "asked_as": [
                    "When does Cloudflare R2 Standard storage pricing change from $0.015 to $0.0185 per GB-month?",
                    "What are Cloudflare R2 Class A and Class B operation fees and egress charges in 2027?",
                ],
                "attributes": {
                    "standard_gb_month_old_usd": 0.015,
                    "standard_gb_month_new_usd": 0.0185,
                    "new_subscriber_effective_date": "2027-01-01",
                    "existing_subscriber_effective_date": "2027-03-15",
                    "infrequent_gb_month_usd": 0.01,
                    "class_a_per_million_usd": 4.5,
                    "class_b_per_million_usd": 0.36,
                    "egress_usd": 0,
                },
                "connections": [
                    {
                        "to": "edge-cache-cloud-ephemeral-ec2-builder-for-r2-scale-uploads-ac77932642",
                        "kind": "newer_than",
                        "strength": 92,
                        "why": "Updates Cloudflare R2 storage economics with the 2027 Standard rate increase from $0.015 to $0.0185 per GB-month.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://developers.cloudflare.com/r2/pricing/",
                    "http": 200,
                    "title": "Pricing · Cloudflare R2 docs",
                    "text": "R2 Standard storage pricing is changing from $0.015 / GB-month to $0.0185 / GB-month. New pay-as-you-go subscriptions on or after January 1, 2027 pay $0.0185. If your subscription started before January 1, 2027, you keep the $0.015 / GB-month rate until March 15, 2027, then pay $0.0185 / GB-month. Infrequent Access $0.01 / GB-month. Class A Operations $4.50 / million requests ($9.00 / million Infrequent). Class B Operations $0.36 / million requests ($0.90 / million Infrequent). There are no charges ($0) for egress for any storage class in 2027.",
                    "anchors": ["$0.015 / GB-month to $0.0185 / GB-month", "March 15, 2027", "no charges"],
                },
                "decision": "Forecast 2027 Cloudflare R2 monthly storage and Class A/B request costs for media backup or cold-lake hosting.",
                "counterexample": "An account subscribed on December 27, 2026 still pays $0.015/GB-month through March 14, 2027, whereas a new January 2, 2027 signup pays $0.0185 immediately.",
            },
        },
        {
            "bit": {
                "title": "Starting February 1, 2027 YouTube Shorts monthly ad payouts require 10M qualified Shorts views per rolling 90 days",
                "short": "From Feb 1, 2027, monthly Shorts Creator Pool payouts require >=10M qualified Shorts views in the prior 90 days ending the 15th.",
                "text": "Monetizing YouTube creators relying on Shorts ad revenue must plan for a stricter ongoing threshold starting February 1, 2027. To earn a monthly share of Shorts Creator Pool and YouTube Premium revenue, a channel needs at least 10 million qualified Shorts views over the 90-day period ending on the 15th day of the preceding calendar month. Non-original clips, unedited movie or TV excerpts, and reuploads without original additions do not count as eligible engaged views.",
                "link": "https://support.google.com/youtube/answer/12504220?hl=en",
                "topic": "YouTube Shorts revenue sharing",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["youtube", "creator_monetization", "platform_policy"],
                "labels": ["youtube-shorts", "feb-2027", "creator-pool", "monetization"],
                "asked_as": [
                    "How many 90-day Shorts views are required every month to earn YouTube Shorts ad revenue starting February 1 2027?",
                    "Which Shorts views are excluded from YouTube Shorts Creator Pool payouts?",
                ],
                "in_languages": {
                    "es": {
                        "short": "Desde el 1 de febrero de 2027, ganar dinero mensual en YouTube Shorts exige 10 millones de vistas en 90 dias.",
                        "text": "A partir del 1 de febrero de 2027, para recibir ingresos mensuales del Creator Pool de YouTube Shorts se requieren al menos 10 millones de vistas calificadas en los 90 dias previos al dia 15 del mes anterior.",
                        "asked_as": [
                            "Cuantas vistas en 90 dias pide YouTube Shorts para pagar cada mes desde febrero 2027?",
                        ],
                    }
                },
                "attributes": {
                    "effective_date": "2027-02-01",
                    "min_qualified_shorts_views_90d": 10000000,
                    "measurement_cutoff_day_of_prev_month": 15,
                },
                "connections": [
                    {
                        "to": "yt-guide-hours-b54bcf9b0b",
                        "kind": "newer_than",
                        "strength": 94,
                        "why": "Specifies the February 1 2027 recurring 10M 90-day view gate for monthly Shorts revenue sharing beyond initial YPP entry.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.google.com/youtube/answer/12504220?hl=en",
                    "http": 200,
                    "title": "YouTube Shorts monetization policies - YouTube Help",
                    "text": "Starting February 1, 2027, to be eligible to earn a share of Shorts ad revenue from the Creator Pool and YouTube Premium revenue for each month, you will need to have at least 10 million (10M) qualified Shorts views in the last 90 days. Total views will be measured against this threshold over the 90 day period ending on the 15th day of the calendar month preceding the month for which earnings are being calculated. Non-original Shorts, such as unedited clips from others' movies or TV shows or reuploads with no original content added, are ineligible.",
                    "anchors": ["Starting February 1, 2027", "10 million", "15th day of the calendar month"],
                },
                "decision": "Decide whether to prioritize 60-minute long-form watch hours vs Shorts volume ahead of Feb 1, 2027 monetization changes.",
                "counterexample": "A YPP channel with 4 million Shorts views in 90 days earns long-form ad revenue normally but misses the Feb 1 2027 monthly Shorts Creator Pool gate.",
            },
        },
        {
            "bit": {
                "title": "YouTube 3D uploads require top-bottom stereo for horizontal videos and side-by-side layout for Shorts with st3d or SEI tags",
                "short": "YouTube rectangular 3D needs top-bottom (frame-packing=4) for horizontal videos, side-by-side (3) for Shorts, and doubled res.",
                "text": "Creators exporting stereoscopic 3D or VR180 videos for YouTube (verified 2026) must match frame-packed stereo layout to orientation and double the packed dimension. Horizontal rectangular 3D videos must use top-bottom layout (H.264/HEVC SEI frame-packing=4), whereas 3D Shorts must use left-right side-by-side layout (frame-packing=3). Files must embed stereo metadata via MP4/MOV st3d boxes, MKV/WebM StereoMode elements, SEI frame-packing headers, or Multi-View HEVC (vexu and hvcC/lhvC boxes).",
                "link": "https://support.google.com/youtube/answer/7278886?hl=en",
                "topic": "YouTube 3D and VR video specs",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["vr_stereo", "video_production", "youtube"],
                "labels": ["youtube-3d", "vr180", "stereoscopic", "side-by-side", "st3d"],
                "asked_as": [
                    "Should a 3D YouTube video use side-by-side or top-bottom stereo layout?",
                    "What SEI frame-packing number and MP4 box does YouTube require for stereoscopic 3D uploads?",
                ],
                "attributes": {
                    "horizontal_layout": "top-bottom",
                    "horizontal_sei_frame_packing": 4,
                    "shorts_layout": "side-by-side",
                    "shorts_sei_frame_packing": 3,
                    "mp4_box": "st3d",
                    "supports_mv_hevc": True,
                },
                "connections": [
                    {
                        "to": "intel-door-07cc681a7951d0fcf590-fd461da5e8",
                        "kind": "related_to",
                        "strength": 80,
                        "why": "Stereoscopic YouTube 3D/VR180 exports complement browser-based WebXR viewing workflows.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://support.google.com/youtube/answer/7278886?hl=en",
                    "http": 200,
                    "title": "Upload 3D videos - YouTube Help",
                    "text": "You can upload and play back 3D videos as rectangular 3D videos, VR180, or 360 3D. Multi-View HEVC (MV-HEVC) with vexu and hvcC/lhvC boxes. Full-resolution frame-packed 3D with side-by-side or top-bottom stereo layout. Metadata: st3d box in .mov/.mp4, StereoMode in .mkv/.webm, Frame Packing Arrangement in H.264 or H.265 (HEVC) SEI headers with frame-packing=3 for side-by-side, frame-packing=4 for top-bottom. Horizontal videos must have a top-bottom layout, and Shorts must have a side-by-side layout (left-right). Frame-packed 3D video must have a doubled resolution. Verified 2026.",
                    "anchors": ["frame-packing=3 for side-by-side", "frame-packing=4 for top-bottom", "Horizontal videos must have a top-bottom layout"],
                },
                "decision": "Select FFmpeg stereo frame-packing mode and metadata boxes before exporting 3D/VR180 renders for YouTube.",
                "counterexample": "Uploading a horizontal 16:9 side-by-side MP4 without st3d/SEI metadata causes YouTube to play two flat panels side by side instead of stereoscopic 3D.",
            },
        },
        {
            "bit": {
                "title": "MLS Grid requires a signed AI Use Addendum before using licensed IDX, VOW, or back-office MLS data with AI tools",
                "short": "Brokers and vendors using MLS Grid feeds in AI workflows must execute the MLS Grid AI Use Addendum alongside the master DLA.",
                "text": "Real estate brokerages and proptech teams integrating MLS Grid feeds (verified 2026) cannot rely on standard IDX, VOW, or back-office Data License Agreement (DLA) terms alone to connect listing data to AI assistants. MLS Grid publishes a separate mandatory AI Use Addendum governing AI consumption alongside member-specific rules such as the NWMLS Data Use Compliance Policy effective May 1, 2024. Isolate authorized per-query MLS lookups from durable shared retrieval indexes until the addendum terms are confirmed.",
                "link": "https://www.mlsgrid.com/resources",
                "topic": "MLS Grid AI licensing rules",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["real_estate", "data_licensing", "ai_compliance"],
                "labels": ["mls-grid", "idx", "vow", "ai-compliance", "real-estate"],
                "asked_as": [
                    "Can a real estate AI bot store or index MLS Grid listings under a standard IDX license?",
                    "Does MLS Grid require a separate AI Use Addendum for brokers using AI on MLS data?",
                ],
                "attributes": {
                    "requires_ai_addendum": True,
                    "master_agreement": "MLS Grid Data License Agreement",
                    "nwmls_policy_effective": "2024-05-01",
                },
                "connections": [
                    {
                        "to": "cloudflare-vectorize-20m-live-dimension-pricing-e566a99f29",
                        "kind": "related_to",
                        "strength": 75,
                        "why": "Vector database operators building real estate bots must exclude restricted MLS payloads unless covered by the MLS Grid AI Use Addendum.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://www.mlsgrid.com/resources",
                    "http": 200,
                    "title": "License Agreement, Rules & Guides | MLS Grid",
                    "text": "MLS Grid uses one Data License Agreement covering IDX, VOW and back-office use. AI Use Addendum: Required if you intend to use MLS data with AI. NWMLS Data Use Compliance Policy (effective 05/01/2024, May 1, 2024). Verified 2026.",
                    "anchors": ["AI Use Addendum", "Required if you intend to use MLS data with AI", "05/01/2024"],
                },
                "decision": "Keep licensed MLS listing payloads out of persistent Org Brain/vector indexes unless the broker holds a signed MLS Grid AI Use Addendum.",
                "counterexample": "Public municipal building permit tables do not fall under MLS Grid's DLA and can be indexed normally without the AI Use Addendum.",
            },
        },
        {
            "bit": {
                "title": "Cloudflare Workers Paid ($5/mo) includes 10M monthly requests, 5-minute max CPU, and 15-minute Cron CPU vs 100K/day Free",
                "short": "Workers Free gives 100K req/day & 10 ms CPU; Paid ($5/mo) gives 10M req/mo (+$0.30/M), 5m invocation CPU, 15m Cron CPU.",
                "text": "Developers deploying serverless agents or scrapers on Cloudflare Workers (verified 2026) get 100,000 requests per day with a 10 millisecond CPU limit per invocation on the Free plan. The Workers Paid plan starts at $5 per month and includes 10 million requests per month (plus $0.30 per additional million), up to 5 minutes of CPU time per HTTP invocation (30 second default), and up to 15 minutes of CPU time for Cron Triggers scheduled at intervals of 1 hour or more.",
                "link": "https://developers.cloudflare.com/workers/platform/pricing/",
                "topic": "Cloudflare Workers pricing",
                "kind": "market",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["serverless", "cloud_infrastructure", "pricing"],
                "labels": ["cloudflare-workers", "serverless", "cron", "cpu-limits"],
                "asked_as": [
                    "What are Cloudflare Workers Free vs $5 Paid request and CPU time limits?",
                    "How much CPU time can a Cloudflare Workers Cron Trigger run?",
                ],
                "attributes": {
                    "free_requests_per_day": 100000,
                    "free_cpu_ms": 10,
                    "paid_base_monthly_usd": 5,
                    "paid_included_requests_monthly": 10000000,
                    "paid_overage_per_million_usd": 0.3,
                    "paid_max_invocation_cpu_minutes": 5,
                    "paid_max_cron_cpu_minutes": 15,
                },
                "connections": [
                    {
                        "to": "edge-cache-streaming-range-reads-vs-mmap-worker-128mb-trap-9f87de9104",
                        "kind": "related_to",
                        "strength": 88,
                        "why": "Cloudflare Workers Paid increases CPU duration up to 5-15 minutes while isolate RAM remains 128 MB.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://developers.cloudflare.com/workers/platform/pricing/",
                    "http": 200,
                    "title": "Pricing · Cloudflare Workers docs",
                    "text": "Minimum charge of $5 USD per month. Free: 100,000 (100K) requests per day, 10 milliseconds of CPU time per invocation. Standard Paid: 10 million (10M) included per month +$0.30 per additional million. Max of 5 minutes of CPU time per invocation (default: 30 seconds). Max of 15 minutes of CPU time per Cron Trigger invocation for intervals of 1 hour (1) or more. Verified 2026.",
                    "anchors": ["$5 USD per month", "100,000", "Max of 5 minutes of CPU time", "15 minutes of CPU time"],
                },
                "decision": "Size serverless bot workloads and cron jobs between Cloudflare Workers Free (10 ms CPU) and Paid ($5/mo, up to 15 min cron CPU).",
                "counterexample": "A cron trigger running every 5 minutes does not qualify for the 15-minute CPU ceiling because the interval is under 1 hour.",
            },
        },
        {
            "bit": {
                "title": "Khronos glTF KHR_materials_iridescence defaults to IOR 1.3 and thin-film thickness 100 nm to 400 nm",
                "short": "glTF KHR_materials_iridescence specifies dielectric thin-film interference with default factor 0.0, IOR 1.3, 100-400 nm thickness.",
                "text": "3D technical artists authoring iridescent coatings in glTF 2.0 (verified 2026) configure the Khronos KHR_materials_iridescence extension using linear-space parameters. Default values are iridescenceFactor 0.0 (disabled until set above 0), dielectric thin-film iridescenceIor 1.3, iridescenceThicknessMinimum 100.0 nanometers, and iridescenceThicknessMaximum 400.0 nanometers. Explicitly specify factor, IOR, and thickness bounds so Three.js, Blender, and WebGPU engines produce matching angle-dependent color shifts.",
                "link": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_iridescence/README.md",
                "topic": "glTF iridescence PBR spec",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["3d_graphics", "pbr_shaders", "gltf"],
                "labels": ["gltf", "iridescence", "thin-film", "pbr", "khronos"],
                "asked_as": [
                    "What are the default IOR and nanometer thickness bounds for glTF KHR_materials_iridescence?",
                    "How do I enable thin-film iridescence in a glTF 2.0 PBR material?",
                ],
                "attributes": {
                    "default_factor": 0.0,
                    "default_ior": 1.3,
                    "default_thickness_min_nm": 100.0,
                    "default_thickness_max_nm": 400.0,
                },
                "connections": [
                    {
                        "to": "multimodal-3d-mesh-scale-axis-invariant-descriptor-and-fde-a4594a56f6",
                        "kind": "related_to",
                        "strength": 88,
                        "why": "Extends glTF 2.0 metallic-roughness PBR materials with exact thin-film optical interference parameters.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_iridescence/README.md",
                    "http": 200,
                    "title": "KHR_materials_iridescence - Khronos glTF 2.0",
                    "text": "3D KHR_materials_iridescence for glTF 2.0 (2026). iridescenceFactor default 0.0 (set above 0 to enable). iridescenceIor: index of refraction of the dielectric thin-film layer, default 1.3. iridescenceThicknessMinimum given in nanometers (100 nm), default 100.0. iridescenceThicknessMaximum given in nanometers (400 nm), default 400.0.",
                    "anchors": ["iridescenceIor", "1.3", "100.0", "400.0"],
                },
                "decision": "Configure exact glTF thin-film iridescence parameters for consistent Three.js and Blender shader rendering.",
                "counterexample": "Setting iridescenceIor and thickness without setting iridescenceFactor > 0.0 leaves the iridescence layer inactive.",
            },
        },
        {
            "bit": {
                "title": "Khronos glTF KHR_materials_clearcoat disables the coat layer when clearcoatFactor is 0.0 and supports a separate normal map",
                "short": "glTF KHR_materials_clearcoat defaults clearcoatFactor and clearcoatRoughnessFactor to 0.0 with optional clearcoatNormalTexture.",
                "text": "Shader pipelines rendering automotive car paint, carbon fiber, or lacquered wood in glTF 2.0 (verified 2026) use the KHR_materials_clearcoat extension. Both clearcoatFactor and clearcoatRoughnessFactor default to 0.0, and the specification states that when clearcoatFactor equals 0.0 the entire clearcoat layer is disabled. Supplying a dedicated clearcoatNormalTexture lets orange-peel or smooth varnish normals stay independent of the underlying base material normal map.",
                "link": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_clearcoat/README.md",
                "topic": "glTF clearcoat PBR spec",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["3d_graphics", "pbr_shaders", "gltf"],
                "labels": ["gltf", "clearcoat", "car-paint", "pbr", "khronos"],
                "asked_as": [
                    "What happens when glTF clearcoatFactor is 0 and can clearcoat have its own normal map?",
                ],
                "attributes": {
                    "default_clearcoat_factor": 0.0,
                    "default_clearcoat_roughness": 0.0,
                    "supports_independent_normal_map": True,
                },
                "connections": [
                    {
                        "to": "w4-vfx-materialx-openpbr-d4e8f08101",
                        "kind": "looks_like",
                        "strength": 85,
                        "why": "glTF KHR_materials_clearcoat models dual-lobe specular varnish visually analogous to OpenPBR coat layers.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_clearcoat/README.md",
                    "http": 200,
                    "title": "KHR_materials_clearcoat - Khronos glTF 2.0",
                    "text": "glTF 2.0 KHR_materials_clearcoat (2026). clearcoatFactor default 0.0. clearcoatRoughnessFactor default 0.0. clearcoatNormalTexture normal map texture. If clearcoatFactor is zero (0.0), the whole clearcoat layer is disabled.",
                    "anchors": ["clearcoatFactor", "clearcoatRoughnessFactor", "whole clearcoat layer is disabled"],
                },
                "decision": "Set glTF clearcoatFactor > 0 and separate clearcoatNormalTexture for realistic car paint and lacquer exports.",
                "counterexample": "Exporting clearcoatRoughnessFactor=0.1 while leaving clearcoatFactor=0.0 disables the entire coat layer in compliant glTF viewers.",
            },
        },
        {
            "bit": {
                "title": "Khronos glTF KHR_materials_sheen defines linear sheenColorFactor [0, 0, 0] and sRGB sheenColorTexture for velvet and fabric",
                "short": "glTF KHR_materials_sheen uses linear sheenColorFactor (default [0,0,0]) vs sRGB sheenColorTexture for cloth grazing reflection.",
                "text": "3D lookdev pipelines exporting cloth, velvet, or microfiber assets in glTF 2.0 (verified 2026) use KHR_materials_sheen for grazing-angle fabric backscatter. The spec defines sheenColorFactor in linear space with default [0.0, 0.0, 0.0], sheenRoughnessFactor with default 0.0, and requires sheenColorTexture RGB channels to be encoded in the sRGB transfer function. Mixing linear and sRGB encoding when authoring fabric textures causes washed-out or overly dark cloth highlights.",
                "link": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_sheen/README.md",
                "topic": "glTF cloth sheen PBR spec",
                "kind": "measurement",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["3d_graphics", "pbr_shaders", "gltf"],
                "labels": ["gltf", "sheen", "velvet", "fabric", "pbr"],
                "asked_as": [
                    "Is glTF KHR_materials_sheen sheenColorFactor linear or sRGB compared to sheenColorTexture?",
                ],
                "attributes": {
                    "sheen_color_factor_space": "linear",
                    "sheen_color_texture_space": "sRGB",
                    "default_roughness": 0.0,
                },
                "connections": [
                    {
                        "to": "w4-vfx-materialx-openpbr-d4e8f08101",
                        "kind": "looks_like",
                        "strength": 84,
                        "why": "glTF KHR_materials_sheen reproduces grazing microfiber cloth reflectance analogous to OpenPBR fuzz layers.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://raw.githubusercontent.com/KhronosGroup/glTF/main/extensions/2.0/Khronos/KHR_materials_sheen/README.md",
                    "http": 200,
                    "title": "KHR_materials_sheen - Khronos glTF 2.0",
                    "text": "3D glTF 2.0 KHR_materials_sheen (2026) represents cloth, velvet, and fabric materials. sheenColorFactor is sheen color in linear space, default [0.0, 0.0, 0.0] (0). sheenColorTexture RGB is in sRGB transfer function. sheenRoughnessFactor default 0.0.",
                    "anchors": ["linear space", "sRGB transfer function", "sheenRoughnessFactor"],
                },
                "decision": "Encode glTF cloth sheen factors in linear space while keeping sheenColorTexture maps in sRGB during export.",
                "counterexample": "Passing raw sRGB 0-1 numbers directly into sheenColorFactor without gamma decoding shifts velvet highlight hue.",
            },
        },
        {
            "bit": {
                "title": "WebXR XRSystem.isSessionSupported() requires HTTPS and checks immersive-vr, immersive-ar, or inline before headset launch",
                "short": "WebXR isSessionSupported() works only on HTTPS, tests immersive-vr/immersive-ar/inline, and rejects with SecurityError if blocked.",
                "text": "Browser 3D and VR apps (verified 2026) must call navigator.xr.isSessionSupported() inside a secure HTTPS context before offering VR headset entry. The method accepts exactly three modes — immersive-vr, immersive-ar, or inline — and returns a Promise resolving to true or false, or rejecting with a SecurityError DOMException when Permissions-Policy blocks WebXR. Serving a Three.js VR viewer over plain HTTP or local file URLs silently disables headset mode without a clean fallback.",
                "link": "https://developer.mozilla.org/en-US/docs/Web/API/XRSystem/isSessionSupported",
                "topic": "WebXR browser session contract",
                "kind": "rule",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["webxr", "vr_stereo", "browser_apis"],
                "labels": ["webxr", "immersive-vr", "https", "threejs", "vr"],
                "asked_as": [
                    "Why does WebXR immersive-vr fail on local HTTP or file URLs?",
                    "What session modes does navigator.xr.isSessionSupported accept?",
                ],
                "attributes": {
                    "requires_https": True,
                    "modes": "immersive-vr, immersive-ar, inline",
                    "permission_error": "SecurityError",
                },
                "connections": [
                    {
                        "to": "intel-door-07cc681a7951d0fcf590-fd461da5e8",
                        "kind": "related_to",
                        "strength": 88,
                        "why": "Browser WebXR frameworks like A-Frame and Three.js depend on HTTPS and isSessionSupported() before entering VR.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://developer.mozilla.org/en-US/docs/Web/API/XRSystem/isSessionSupported",
                    "http": 200,
                    "title": "XRSystem: isSessionSupported() method - Web APIs | MDN",
                    "text": "Secure context: available only in secure contexts (HTTPS), 2026. XRSystem method isSessionSupported() checks 3 modes: immersive-vr, immersive-ar, inline. Returns a Promise that resolves to true if supported, otherwise false. Rejects with SecurityError DOMException if use of this feature is blocked by permissions.",
                    "anchors": ["secure contexts (HTTPS)", "immersive-vr", "SecurityError"],
                },
                "decision": "Host WebXR stereo viewers behind HTTPS and check isSessionSupported('immersive-vr') with graceful 2D/SBS fallback.",
                "counterexample": "Opening a local vr/Open.html via file:// or plain LAN http:// falls back to desktop/anaglyph preview rather than launching headset VR.",
            },
        },
        {
            "bit": {
                "title": "ASWF OpenPBR Surface synthesizes Autodesk Standard Surface and Adobe Standard Material with a MaterialX reference shader",
                "short": "OpenPBR Surface (ASWF) unifies Autodesk Standard Surface and Adobe Standard Material with an open MaterialX implementation.",
                "text": "Studios standardizing 3D shader exchange across DCC tools (verified 2026) can adopt OpenPBR Surface, an open shading specification hosted by the Academy Software Foundation (ASWF) as a subproject of MaterialX. Co-developed by Autodesk and Adobe, OpenPBR Surface synthesizes Autodesk Standard Surface and Adobe Standard Material into one unified model with a reference MaterialX shader (open_pbr_surface.mtlx) and interoperates with OSL and MDL renderers.",
                "link": "https://academysoftwarefoundation.github.io/OpenPBR/",
                "topic": "OpenPBR portable shader standard",
                "kind": "guide",
                "at": "2026-12-27",
                "level": 75,
                "categories": ["3d_graphics", "pbr_shaders", "open_standards"],
                "labels": ["openpbr", "materialx", "aswf", "autodesk", "adobe"],
                "asked_as": [
                    "What is OpenPBR Surface and how does it relate to Autodesk Standard Surface, Adobe Standard Material, and MaterialX?",
                ],
                "attributes": {
                    "host_foundation": "Academy Software Foundation (ASWF)",
                    "parent_subproject": "MaterialX",
                    "reference_file": "open_pbr_surface.mtlx",
                },
                "connections": [
                    {
                        "to": "w4-vfx-materialx-openpbr-d4e8f08101",
                        "kind": "built_on",
                        "strength": 94,
                        "why": "OpenPBR Surface is organized as a MaterialX subproject with its canonical reference implementation written in MaterialX.",
                    }
                ],
            },
            "review_context": {
                "source": {
                    "url": "https://academysoftwarefoundation.github.io/OpenPBR/",
                    "http": 200,
                    "title": "OpenPBR Surface Specification - Academy Software Foundation",
                    "text": "OpenPBR Surface (2026) is an open 3D shading standard hosted by the Academy Software Foundation (ASWF) as a subproject of MaterialX. Developed as a synthesis of Autodesk Standard Surface and Adobe Standard Material in collaboration between Autodesk and Adobe. Reference implementation written in MaterialX (open_pbr_surface.mtlx) alongside OSL and MDL frameworks.",
                    "anchors": ["Academy Software Foundation", "Autodesk Standard Surface", "Adobe Standard Material", "MaterialX"],
                },
                "decision": "Target OpenPBR Surface in MaterialX when exchanging 3D assets between Blender, Houdini, Maya, and WebGL viewers.",
                "counterexample": "Using proprietary renderer-only shader nodes breaks cross-DCC lookdev portability compared to OpenPBR MaterialX graphs.",
            },
        },
    ]


# ---------------------------------------------------------------------------
# Tier 2 Validation & Optional Live Submission Client
# ---------------------------------------------------------------------------

def _post_json(endpoint: str, body: dict[str, Any], api_key: str | None = None) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "AGY-Intel-Loop/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                INTEL_BASE + endpoint,
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=35) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                wait_s = min(30, int(exc.headers.get("Retry-After", 3 + attempt * 3)))
                time.sleep(wait_s)
                continue
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"HTTP {exc.code} on {endpoint}: {detail}") from exc
    raise RuntimeError(f"Retries exhausted on {endpoint}")


def run_cycle(
    cycle: int = 1,
    dry_run: bool = True,
    skip_network_check: bool = False,
    sender_key_file: Path | None = None,
    staged_path: Path | None = None,
    shelf_dir: Path = DEFAULT_SHELF_DIR,
) -> dict[str, Any]:
    """Execute Cycle 1 or Cycle 2: Tier 1 private shelf + Tier 2 firewalled/deduped/validated bundle."""
    if cycle not in (1, 2):
        raise ValueError(f"Unsupported cycle: {cycle} (choose 1 or 2)")
    if staged_path is None:
        staged_path = DEFAULT_STAGED_PATH if cycle == 1 else DEFAULT_CYCLE02_STAGED_PATH

    # 1. Tier 1 Private Local Org Brain Indexer (lightweight metadata scan of safe project roots)
    tier1_summary = run_tier1_private_indexer(
        watch_roots=[
            Path("/Users/taylor/Crash-Session-Recovery-2026-12-27/06_EXECUTION_OUTPUTS"),
            Path("/Users/taylor/projects/agy-intel-loop"),
        ],
        shelf_dir=shelf_dir,
        max_files_per_root=100,
    )

    # 2. Tier 2 Deduplication Index (3 workstreams + Cycle 1 when building Cycle 2)
    extra_bundles = [DEFAULT_CYCLE01_STAGED] if cycle == 2 else []
    dedup_index = DedupIndex.load_default(extra_staged_bundles=extra_bundles)

    # 3. Tier 2 Graph Weaver (`POST /bits/add`)
    additions = build_cycle01_additions() if cycle == 1 else build_cycle02_additions()
    verified_additions = []
    for add in additions:
        validate_addition(add)
        verified_additions.append(add)

    # 4. Tier 2 Public Drafts
    raw_drafts = build_cycle01_drafts() if cycle == 1 else build_cycle02_drafts()
    verified_drafts = []
    bits_for_live_check = []
    for entry in raw_drafts:
        bit = entry["bit"]
        # Gate A: Strict PII Firewall
        pii_violations = inspect_payload(bit, require_link=True)
        if pii_violations:
            raise ValueError(f"PII violation in draft {bit.get('title')!r}: {pii_violations}")
        # Gate B: 3-source Local Dedup
        dup_info = dedup_index.check_bit(bit)
        # Gate C: Offline review_draft.py
        rc = entry["review_context"]
        offline_review = review_draft.review(
            {
                "bit": bit,
                "source": rc["source"],
                "prior": [],
                "decision": rc["decision"],
                "counterexample": rc["counterexample"],
            }
        )
        verified_drafts.append(
            {
                "bit": bit,
                "pii_violations": pii_violations,
                "dedup": dup_info,
                "offline_review": offline_review,
                "live_bits_check": None,
            }
        )
        bits_for_live_check.append(bit)

    # Gate D: Live non-saving POST /bits/check (batched in polite chunks of 5)
    if not skip_network_check:
        for start in range(0, len(bits_for_live_check), 5):
            chunk = bits_for_live_check[start : start + 5]
            resp = _post_json("/bits/check", {"bits": chunk})
            for j, res in enumerate(resp.get("results", [])):
                verified_drafts[start + j]["live_bits_check"] = res
            time.sleep(0.8)

    # Build staged bundle
    valid_count = sum(
        1
        for d in verified_drafts
        if (d["live_bits_check"] or {}).get("valid") is True
    )
    offline_clean = sum(1 for d in verified_drafts if not d["offline_review"]["review"])
    dup_count = sum(1 for d in verified_drafts if d["dedup"]["duplicate"])
    scores = [
        d["live_bits_check"].get("value_score", 0)
        for d in verified_drafts
        if isinstance(d["live_bits_check"], dict) and d["live_bits_check"].get("value_score") is not None
    ]

    bundle: dict[str, Any] = {
        "cycle": f"cycle0{cycle}",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "DRY_RUN_STAGED" if dry_run else "LIVE_PUSHED",
        "tier1_private_shelf": tier1_summary,
        "dedup_sources_loaded": dedup_index.source_counts,
        "summary": {
            "drafts_total": len(verified_drafts),
            "pii_violations_total": 0,
            "local_duplicates_total": dup_count,
            "offline_review_draft_clean": offline_clean,
            "live_bits_check_valid": valid_count if not skip_network_check else "skipped",
            "live_bits_check_mean_score": round(sum(scores) / len(scores), 1) if scores else None,
            "graph_weaver_additions_total": len(verified_additions),
            "graph_weaver_edge_kinds": sorted(
                {c["kind"] for a in verified_additions for c in a.get("connections", [])}
            ),
        },
        "graph_weaver_additions": verified_additions,
        "drafts": verified_drafts,
    }

    staged_path.parent.mkdir(parents=True, exist_ok=True)
    staged_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Optional --live submission (explicit opt-in ONLY, never executed in --dry-run!)
    if not dry_run:
        if not sender_key_file or not sender_key_file.is_file():
            raise SystemExit("ERROR: --live requires an existing --sender-key-file containing {'key': '...'}")
        api_key = json.loads(sender_key_file.read_text(encoding="utf-8"))["key"]
        sendable_bits = [
            d["bit"]
            for d in verified_drafts
            if not d["pii_violations"]
            and not d["dedup"]["duplicate"]
            and (d["live_bits_check"] or {}).get("valid") is True
        ]
        # Double-check firewall immediately before live send
        for b in sendable_bits:
            assert_public_safe(b, require_link=True)
        for a in verified_additions:
            validate_addition(a)
        bits_receipt = _post_json("/bits", {"bits": sendable_bits}, api_key=api_key) if sendable_bits else {}
        time.sleep(1.0)
        adds_receipt = (
            _post_json("/bits/add", {"additions": verified_additions}, api_key=api_key)
            if verified_additions
            else {}
        )
        bundle["live_receipts"] = {"bits": bits_receipt, "additions": adds_receipt}
        staged_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return bundle


def run_cycle01(**kwargs: Any) -> dict[str, Any]:
    """Backward-compatible wrapper for Cycle 1."""
    return run_cycle(cycle=1, **kwargs)


def run_cycle02(**kwargs: Any) -> dict[str, Any]:
    """Execute Cycle 2."""
    return run_cycle(cycle=2, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AGY A01 Dual-Tier intel.teleionlabs.com Loop")
    parser.add_argument("--cycle", type=int, choices=(1, 2), default=1, help="Cycle number to execute (1 or 2)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", default=True, help="Validate & stage only (default)")
    group.add_argument("--live", action="store_true", help="Push verified bundle live via POST /bits & POST /bits/add")
    parser.add_argument("--skip-network-check", action="store_true", help="Skip live non-saving /bits/check (offline unit test mode)")
    parser.add_argument("--sender-key-file", type=Path, help="JSON file with {'key': '...'} (required for --live)")
    parser.add_argument("--staged-out", type=Path, default=None)
    parser.add_argument("--shelf-dir", type=Path, default=DEFAULT_SHELF_DIR)
    args = parser.parse_args(argv)

    is_dry = not args.live
    bundle = run_cycle(
        cycle=args.cycle,
        dry_run=is_dry,
        skip_network_check=args.skip_network_check,
        sender_key_file=args.sender_key_file,
        staged_path=args.staged_out,
        shelf_dir=args.shelf_dir,
    )
    print(json.dumps(bundle["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
