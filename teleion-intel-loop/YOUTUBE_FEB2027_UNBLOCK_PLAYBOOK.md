# Feb 1, 2027 YouTube YPP Unblock Playbook (1-Page Action Plan)

**Created:** 2026-12-27 | **Hard Deadline:** **2027-02-01 (~35 days remaining)**  
**Goal:** Beat YouTube's YPP monetization threshold doubling by shipping already-finished, QA-passed longform and vertical cinema onto existing high-subscriber legacy channels instead of spreading thin across 20 cold channels.

---

## 1. The Deadline & Policy Reality (Verified Live via `support.google.com/youtube/answer/12843009` & `answer/14328491`)

- **Feb 1, 2027 YPP Entry Threshold Doubling (New Creators):** Starting **February 1, 2027**, new-channel YPP ads/Premium entry doubles to **1,000 subscribers + 8,000 qualified watch hours (365 days)** OR **20M qualified Shorts views (90 days)** (up from 4,000 hrs / 10M Shorts). *Existing YPP channels keep status*, and fan-funding/Shopping stays at 500 subs + 3,000 hrs / 3M Shorts.
- **Jan 31, 2027 Mandatory Studio Acceptance:** Existing monetizing/fan-funding channels MUST accept the updated YPP terms & **Commerce Product Module** in YouTube Studio by **January 31, 2027** or monetization pauses Feb 1.
- **Ongoing Activity & Shorts Pool Floors (Feb 1, 2027):** Stay "active" in YPP with **1,000 watch hrs (365d)** OR **1M Shorts views (90d)** OR **2 long-form videos / 5 Shorts every 90 days** (90-day recovery grace window). Monthly Shorts Creator Pool payouts now require **10M Shorts views / 90 days** (missing it does NOT remove YPP or long-form ads); Premium Lite expands globally with a **60% net subscription creator pool**.
- **Mandatory GenAI Disclosure (`answer/14328491`) & Inauthentic Content (`answer/1311392`):** Any video where AI-generated music is the main focus or realistic synthetic scenes appear MUST check YouTube Studio **"AI use" = Yes**. Mass-produced/repetitive static loops risk **"inauthentic content"** demonetization.
- **>60s Vertical Short Warning (`answer/15424877`):** Shorts over 60s (e.g., `Motion-Plates-Vertical.mp4` at 80s) are globally blocked if they receive an active Content ID claim—keep audio 100% original/generated.
- **Current Bottleneck:** **`0 / 1,455` scheduled posts** in `gdrive:Claude Opus 5.6 Videos - December 2026/` (`359` finished films / `20` channels) are owner-approved in `gdrive:Grading desk/` (`CHANNELS.html`, 22 cross-model QA parcels).

---

## 2. Immediate Asset Inventory Ready to Publish Today (Zero New Renders Needed)

### A. 21 Legacy Owned Channels (`~328K+` Subs — Already Past the 1,000-Sub Gate!)
Focus first on **4–6 revival flagships** instead of 20 brand-new zero-sub channels:
1. **Relaxation Time (~112K subs)** — #1 immediate YPP watch-hour revival target (ambient/water/sleep).
2. **3AM Relaxation (~152K subs)** — #1B ambient/thunderstorm/night-drive powerhouse.
3. **Phonk Player (~37.5K subs)** & **Phonk DriftWave (~3.71K subs)** — natural homes for Nightline & Phonk Hour Editions.
4. **Ai DJ (`@aidjmusic`, ~22.4K subs)** — electronic/visualizer longform sets.
5. **Nemi FM (`@nemifm`, 9.78K subs)** & **One More Day (`@OneMoreDay-d6d`, 8.12K subs)** — already mapped inside the Dec–Jan 20-channel plan.
6. **`@TaAmpsStudio`** (LIVE, `UCPJvjX9GfG_qBEPcVPyfmeQ`) — showcase home for 4K/8K science & simulation originals.

### B. 7 One-Hour Watch-Time Engines (`~/Movies/Night Relay/Hour Editions/`)
*Math check:* **8,000 watch hours in 35 days = ~229 hours/day** = just **230 full completions/day** of 1-hour ambient/phonk videos!

| Film (01:00:00 each) | Spec & Size | Reused-Content Safety | Best Channel Target |
| :--- | :--- | :--- | :--- |
| **`Willow Run — 1 hour.mp4`** | 1080p24 HEVC · 2.15 GB | **HIGHEST** (86,400 non-repeating fluid-sim frames, 15 camera intervals) | *Relaxation Time* (112K) |
| **`Rain Glass — 1 hour.mp4`** | 1080p24 HEVC · 2.74 GB | **HIGH** (1h rendered thunderstorm/wiper frames) | *3AM Relaxation* (152K) |
| **`Low Beam — 1 hour.mp4`** | 1920×816 24fps HEVC · 581 MB | **MED-HIGH** (12 laps wave phonk; flatten before upload*) | *Phonk Player* (37.5K) |
| **`Fernwater — 1 hour.mp4`** | 1080p24 HEVC · 175 MB | **MEDIUM** (compact sample-table loop; flatten before upload*) | *Relaxation Time* / *Nemi FM* |
| **`Vespera — 1 hour.mp4`** | 1080p25 HEVC · 149 MB | **MEDIUM** (86.4s animated ink loop + 1h Brazilian funk) | *Phonk DriftWave* / *Ai DJ* |
| **`Apex — 1 hour.mp4`** | 1080×1920 30fps HEVC · 121 MB | **MEDIUM** (vertical 150 BPM car edit; 1h longform) | *Phonk Player* |
| **`Contact — 1 hour.mp4`** | 1080p24 H.264 · 78 MB | **LOW (STATIC STILL)** — hold for secondary music upload or add subtle motion | *Ai DJ* (after non-static drops) |

*\*Pre-upload rule (`Credits.html`):* Compact MP4s (`Low Beam`, `Fernwater`, `Vespera`, `Apex`) reuse sample tables—flatten with `ffmpeg -i "in.mp4" -c copy -movflags +faststart "flat.mp4"` if YouTube ingestion stalls. Include `Credits.html` CC BY 4.0 BMW M4 attribution in descriptions for driving films.

### C. 10 Brand-New YouTube-Mastered Releases (`~/projects/teleion-generation/atlas/week/publish/`)
All 10 are QA-passed (H.264 progressive 4:20 BT.709, 48 kHz AAC-LC, fast-start, `-15.3` to `-16.7 LUFS`, paired `.en.srt`/`.vtt`, main + alt `.jpg` covers, `Posting-materials.zip`):
- **6 Widescreen Flagships:** `Parallax-4K.mp4` (3840×2160, 60s — **#1 launch piece**), `Motion-Plates.mp4` (1080p, 80s), `Atlas-Editions.mp4` (1080p, 60s), `Nightline.mp4` (1080p, 48s — drift-phonk), `One-Disk.mp4` (1080p, 40s — narrated), `One-Thousandth.mp4` (1080p, 40s — narrated).
- **4 Vertical Shorts / Detail:** `Parallax-Vertical.mp4` (60s), `Atlas-Editions-Vertical.mp4` (60s), `Motion-Plates-Vertical.mp4` (80s), `Light-in-Orbit-8K.mp4` (7680×4320, 6s).

---

## 3. Concrete 5-Week Unblock Checklist (Dec 27 → Jan 31, 2027)

- [ ] **Day 1 (Dec 27–28) — Auth & Sanity Check:** Verify YouTube Studio sign-in on *Relaxation Time*, *3AM Relaxation*, *Phonk Player*, *Nemi FM*, *One More Day*, and `@TaAmpsStudio`. Check current 365-day watch-hour distance to 4,000 hrs (pre-Feb 1) vs 8,000 hrs on each channel!
- [ ] **Day 1–2 (Dec 28–29) — Ship First 5 Zero-Blocker Local Masters (Unlisted → Public after preview check):**
  1. Upload `Willow Run — 1 hour.mp4` to *Relaxation Time* (non-repeating fluid flow = safest watch-hour magnet).
  2. Upload `Rain Glass — 1 hour.mp4` to *3AM Relaxation* (include lightning/flash note in description).
  3. Flatten & upload `Low Beam — 1 hour.mp4` + `Nightline.mp4` to *Phonk Player* (include CC BY 4.0 BMW M4 credit).
  4. Upload `Parallax-4K.mp4` + `Parallax-Vertical.mp4` (with `.en.srt` + NASA/Bruneton credits + **Synthetic Content = Yes**) to `@TaAmpsStudio`.
- [ ] **Day 3–5 (Dec 30–Jan 1) — Clear First Grading Desk Approval Batch (`gdrive:Grading desk/`):**
  - Open `CHANNELS.html` and approve **only 25–40 top-graded films** from `Claude Opus 5.6 Videos` targeting *Nemi FM*, *One More Day*, and 1–2 highest-retention new channels (*Fox-Fi* / *Who Wakes Up*) rather than all 20 channels at once.
  - Keep `0` reused-content violations: prioritize narrated, physics-simulated, and multi-scene edits over static-image loops.
- [ ] **Week 2–3 (Jan 2–15) — Ship Remaining `publish/` Slate + Watch-Hour Cadence:**
  - Release `Motion-Plates`, `Atlas-Editions`, `One-Disk`, `One-Thousandth`, and remaining flattened Hour Editions (`Fernwater`, `Vespera`, `Apex`) spaced 48–72 hours apart with end-screen playlists chaining 1-hour editions together.
- [ ] **Week 4–5 (Jan 16–31) — YPP Application Checkpoint:**
  - Any legacy channel crossing **1,000 subs + 4,000 watch hours BEFORE Feb 1, 2027** submits YPP application immediately to beat the threshold doubling!
  - Audit Studio Analytics (`CTR`, `AVD`, `Altered content` flag, zero copyright claims) and promote only the top 3 performing channels into February automated scheduling.
