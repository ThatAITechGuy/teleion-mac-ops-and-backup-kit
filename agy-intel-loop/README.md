# AGY A01 Dual-Tier `intel.teleionlabs.com` Continuous Loop

Zero-dependency Python 3 implementation of the **AGY A01 Dual-Tier Privacy-Firewalled Org Brain & Public Intel Loop** (resuming AGY `d1ef0306` Step `#80`), coordinated cleanly with Codex S01–S04 outputs.

## Architecture

- **Tier 1 — Private Local Org Brain Indexer (`intel_loop.py`)**
  - Incrementally indexes local project metadata into `~/.teleion-local-brain/private_shelf.jsonl` (strictly local, ready for `intel_local.py serve --with-public`).
  - Automatically prunes restricted vaults (`06_ENCRYPTED_PROFILES_AND_SECRETS`, `08_RESTRICTED_VAULT_DO_NOT_INDEX`, `Organized/Private`, `Grokbot-Recovery-20261226/private`, `teleion-research/state`, `.ssh`, `.config/rclone`, `.config/teleion-intel`).
- **PII & Private-Boundary Firewall (`pii_firewall.py`)**
  - Hard-blocks private chats (`transcript.jsonl`, `state_5.sqlite`, `opencode.db`), API tokens (`sk-`, `ghp_`, `AKIA`, `AIza`, `Bearer`, JWTs, private keys), emails, phone numbers, SSNs, Facebook group/numeric profile URLs, Google Drive/Docs links, local `/Users/` paths, and non-HTTPS URLs from ever crossing into Tier 2.
- **3-Source Cross-Workstream Deduplication (`dedup.py`)**
  - Loads `/Users/taylor/projects/teleion-research/Published.csv` (124 rows), `/Users/taylor/projects/teleion-generation/atlas/week/intel/status.json` (136 entries), and `/Users/taylor/Grokbot-Recovery-20261226/public/submitted.json` (181 entries), normalizing URLs (`utm_*`/fragment stripping) and titles.
- **Tier 2 — Public Graph Weaver (`graph_weaver.py`) & Creator/Policy Cycle 1 (`staged/cycle01_verified.json`)**
  - **Graph Weaver (`POST /bits/add`)**: 14 verified edge & multilingual enrichments targeting empirically sparse/0-edge types (`newer_than` [live: 0], `disagrees_with` [live: 4], `same_as` [live: 56], `built_on` [live: 211], `alternative_to` [live: 375]) linking live IDs (Meshy 7→7.1/7.5, World Labs Marble shutdown, OnPay & Cloudflare Vectorize pricing disputes, TRELLIS 2 / Hunyuan3D / ComfyUI / RunComfy / A1111, DMW PH-25 `tl` Tagalog/Taglish bridge, Kit/Beehiiv `es` Spanish bridge).
  - **Cycle 1 Public Drafts (`10` bits)**: Feb 1 2027 YouTube YPP update, YouTube GenAI music/content disclosure, 9:16 vertical video safe zones (`top 14% / bottom 35% / 6% sides`), Postiz pricing ($29–$99/mo + MCP + OSS), ElevenLabs 2027 model deprecations (`music_v1` Jan 31 / `eleven_text_to_sound_v2` Mar 1), Spotify `-14 dB LUFS` / `-1 dBTP`, YouTube 3-min Shorts rule, ACE-Step open-source music model, Philippines RA 11641 DMW/AKSYON Fund (`tl` bridge), and beehiiv Ad Network / 60% affiliate terms (`es` bridge).
  - Every draft is validated offline via `/Users/taylor/projects/teleion-research/tools/contributor_review/review_draft.py` AND live non-saving `POST https://intel.teleionlabs.com/bits/check`.

## Usage

```bash
# 1. Run all unit tests (PII firewall, 3-source dedup, Graph Weaver, Tier 1 isolation, Cycle 1 pipeline)
python3 /Users/taylor/projects/agy-intel-loop/test_loop.py

# 2. Run Cycle 1 staged dry-run (runs offline review_draft + live non-saving /bits/check, saves staged/cycle01_verified.json)
python3 /Users/taylor/projects/agy-intel-loop/intel_loop.py --dry-run

# 3. 1-command LIVE push when Taylor approves (requires your sender key JSON):
python3 /Users/taylor/projects/agy-intel-loop/intel_loop.py --live \
  --sender-key-file ~/.config/teleion-intel/your-sender-key.json
```
