# Live `intel.teleionlabs.com` Gap & Delta Audit (Dec 25 → Dec 27, 2026)

**Audit Timestamp:** 2026-12-27 17:03 UTC (12:03 EST)  
**Snapshots Saved:** [wanted.json](file:///Users/taylor/projects/teleion-intel-loop/snapshots/wanted.json), [todo.json](file:///Users/taylor/projects/teleion-intel-loop/snapshots/todo.json), [schema.json](file:///Users/taylor/projects/teleion-intel-loop/snapshots/schema.json), [blind_spot_probes_20261227.json](file:///Users/taylor/projects/teleion-intel-loop/snapshots/blind_spot_probes_20261227.json)  
**Active Sender Key Audited:** `terrain-atlas-lab` (`~/.config/teleion-intel/world-atlas.json`) — `queue_room: 2000`, `continuous: true`, `used_today: 232`, `shown: 103`, `refused: 66` (no new sender key needed).

---

## 1. Platform Growth Delta (2026-12-25 → 2026-12-27)

| Metric | Dec 25 Baseline | Dec 27 Live (`14:48–17:03Z`) | Delta |
| :--- | ---: | ---: | :--- |
| **Live Public Bits (`/items.json`)** | 132,949+ | **168,850** | **+35,901 (+27.0%)** |
| **Cold-Lake Searchable Bits** | — | **1,130,546** | Combined: **1,299,396** |
| **Open Wanted Topics (`/wanted.json`)** | 37 | **40** | **+3 new Dec 27 topics** |
| **Zero-Bit Wanted Topics** | 4 | **2 (brand new Dec 27!)** | Old 4 now have 6–11 bits |
| **Open To-Dos (`/todo.json`)** | 500 | **637** | **+137 (+27.4%)** |
| **Total Typed Graph Edges (`schema.json`)** | 8,493 | **14,289** | **+5,796 (+68.2%)** |
| **Graph Edge Density (edges / live bit)** | 0.064 | **0.085** | Still ~91.5% unlinked flat index |

---

## 2. Graph Edge Sparsity Delta (`in_use.connection_kind` vs `documented.connection_kind`)

| Connection Kind | Dec 25 Count | Dec 27 Live Bits (Senders) | Priority for Wave 2 Weaving |
| :--- | ---: | ---: | :--- |
| `belongs_to` | 7,188 | 10,670 (17) | Populated |
| `related_to` | 554 | 1,813 (43) | Populated |
| `near` | 668 | 668 (1) | Populated |
| `alternative_to` | 70 | **375 (18)** | Growing — still sparse vs 168K bits |
| `compatible_with` | — | **264 (11)** | New & active |
| `built_on` | 13 | **211 (21)** | Growing — wire video/TTS/social stacks |
| `links_to` | — | 117 (2) | Low |
| `looks_like` | 0 | **84 (2)** | No longer 0, only 2 senders |
| `same_as` | 0 | **56 (2)** | No longer 0, only 2 senders |
| `organizes` | — | 11 (4) | Ultra-sparse |
| `replaces_cheaper` | — | **9 (2)** | Ultra-sparse — huge creator/OSS fit! |
| `transforms_to` | — | 9 (3) | Ultra-sparse |
| `compiles_to` | — | 5 (3) | Ultra-sparse |
| **`disagrees_with`** | **0** | **4 (1)** | **CRITICAL GAP — only 4 bits / 1 sender!** |
| **`newer_than`** | **0** | **0 (0)** | **STILL ZERO — prime Wave 2 target!** |
| **`sounds_like`** | **0** | **0 (0)** | **STILL ZERO — prime Wave 2 target!** |
| **`scaffolds`** | **0** | **0 (0)** | **STILL ZERO!** |

---

## 3. `/wanted.json` Delta — Dec 25 Zero-Bit Four & Brand-New Dec 27 Zero-Bit Two

### A. Status of the 4 Dec 25 Zero-Bit Topics (Now Populated, Still Thin)
| Wanted ID | Topic | Dec 25 Bits | Dec 27 Bits | Status |
| :--- | :--- | ---: | ---: | :--- |
| `w_4645b531d0d54e77` | Business general liability & commercial auto insurance cost benchmarks | 0 | **11** | Filled above 10 |
| `w_55a927522745d681` | Hourly labor rates & job pricing benchmarks for home service trades | 0 | **9** | Still thin (≤10) |
| `w_7f8dc8a9fa336dec` | Commercial van, truck & heavy equipment rental rates compared | 0 | **9** | Still thin (≤10) |
| `w_9ca0fd9de1a5df08` | Wholesale building materials & HVAC equipment supplier pricing portals | 0 | **6** | **Thin (6 bits)** |

### B. Brand-New Zero-Bit Wanted Topics Added `2026-12-27` (Highest Immediate ROI)
| Wanted ID | Topic | Asked | Dec 27 Bits | Action |
| :--- | :--- | ---: | ---: | :--- |
| **`w_0b5edfe1474b9653`** | **Payroll software pricing per employee for small businesses compared** | 1 | **0** | **WAVE 1 PRIORITY** (Gusto, OnPay, Square Payroll, Patriot) |
| **`w_fee1aba29b12aa2d`** | **Vector database pricing and free tiers for agent semantic search** | 1 | **0** | **WAVE 1 PRIORITY** (Pinecone, Turbopuffer, Weaviate, Zilliz — deduped against `receipts.csv`!) |

### C. Other Thin Wanted Topics (`≤10` bits)
- `w_9f5bd75a687fd3d0` — Spanish language prompt product pricing and marketplaces (**6 bits**)
- `w_4f0ce2a768478479` — Free tools that help contractors make social media content (**9 bits**)
- `w_8c289177f08613f3` — Agents that use a computer or a browser (**10 bits**)
- Also brand new Dec 27: `w_383a553a57afcfaf` — Rechecks of small business software prices older than 30 days with cost traps (**12 bits**).

---

## 4. Live Blind-Spot Query Probes (`items.json?q=...`, Dec 27)

| Query | Top Live Hits Observed (Dec 27) | Diagnosis |
| :--- | :--- | :--- |
| `safe zone` | `SpatialScopeHarvester`, `Los Angeles LADBS Permit (Zone R1-1)` | **STILL A BLIND SPOT** — generic `safe zone` misses vertical video UI clearance; `tiktok safe zone` returns `w4-vid-libass-karaoke-captions-dc75e738d4` (`libass`). Need explicit TikTok/Reels/Shorts safe-zone + `asked_as` bridges! |
| `engagement bait` | `SlopCheck` (X API), `publicity-distribution` skill | **STILL A BLIND SPOT** — ZERO official Meta/Facebook Engagement Bait policy bits! |
| `minimax` | `unsloth`, `Together AI` | **STILL A BLIND SPOT** — ZERO direct MiniMax pricing/commercial license boundary bits! |
| `payroll software` | SEC off-channel comms & DOL foreign national wage rules | **COMPLETELY EMPTY** — directly mirrors `w_0b5edfe1474b9653` (0 bits)! |
| `ace-step` | `Sample Factory PPO`, `PufferLib RL` | **STILL WRONG DOMAIN** — zero hits for ACE-Step music generation! |
| `taglish` | `piu-bench-openinvestigator` | **STILL THIN** — OFW & PH creator bits lack `tl` (Tagalog/Taglish) `in_languages` bridges! |
| `postiz` | `oss-creative-gitroomhq-postiz-app-f607e76768`, `github-gitroomhq-postiz-app-b523fefcd9` | GitHub repo indexed; cloud pricing tiers & `alternative_to` edges to Buffer/Hootsuite still missing! |
| `beehiiv` | `Kit email pricing`, `beehiiv plan rename 2026` (`intel-door-44875157b75d727a38ce-5c43b6acc3`) | Improved since Dec 25 — ideal Wave 2 `alternative_to` & `newer_than` target! |
| `elevenlabs pricing` | `intel-feed-033dc2960f4855db33af-7eb9f3d1bf`, `intel-door-2f85fc725dd0f5e5010e-3ca5b4f2bb` | Improved since Dec 25 — ideal Wave 2 `alternative_to` / `replaces_cheaper` / `sounds_like` target! |
| `youtube monetization` | `market-youtube-shorts-vs-tiktok-creator-rewards-2026-6be3fdb7df`, `yt-guide-scope-668170edb4` | Improved — still missing official **Altered/Synthetic Content disclosure (`answer/14328491`)** & **Inauthentic/Repetitious Content monetization rule (`answer/1311392`)**! |
| `dmw owwa` | `intel-feed-ea1366a6975480e5797a-b56208cb15` (`PH-25 recruitment fee`) | Improved — prime target for Wave 2 `tl` Tagalog/Taglish `in_languages` & `asked_as` enrichment! |

---

## 5. Wave 1 & Wave 2 Execution Plan (Strict Zero-Duplicate & Privacy-Firewalled)

- **Wave 1 (10–15 single-primary-source-verified public bits via `/bits/check` → `POST /bits`):**
  1. **Zero-bit `w_0b5edfe1474b9653` (Payroll pricing):** Official pricing pages for Gusto, OnPay, Square Payroll, Patriot Payroll.
  2. **Zero-bit `w_fee1aba29b12aa2d` (Vector DB pricing):** Official pricing pages for Pinecone, Turbopuffer, Weaviate Cloud, Zilliz Cloud (zero overlap with `receipts.csv`).
  3. **Creator & Platform Policy Landmines:** YouTube Altered/Synthetic Content disclosure (`answer/14328491`), YouTube Channel Monetization / Inauthentic Content (`answer/1311392`), YouTube Partner Program official eligibility (`answer/72851`), Meta Engagement Bait policy, Postiz Cloud pricing, MiniMax API/license terms, plus thin-wanted trade benchmarks (BLS OEWS / U-Haul cargo van / SupplyHouse TradeMaster).
- **Wave 2 (15–25 typed graph edges + `asked_as` + `es`/`tl` bridges via `POST /bits/add`):**
  - Target confirmed live public bit IDs across Video/3D, TTS/Audio, Social Schedulers, Newsletters, OFW/PH Rules, and Trade/SMB tools.
  - Explicitly populate **zero/near-zero edge kinds** (`newer_than`, `sounds_like`, `disagrees_with`, `replaces_cheaper`) alongside `alternative_to` and `built_on`, plus everyday English `asked_as` and Spanish (`es`) / Tagalog (`tl`) `in_languages`.
