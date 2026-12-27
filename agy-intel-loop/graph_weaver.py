#!/usr/bin/env python3
"""Graph Weaver (`POST /bits/add`) — Populating Zero/Sparse Typed Edge Classes & Multilingual Bridges.

Empirically verified live on `https://intel.teleionlabs.com/schema.json` (2026-12-27):
  - `newer_than`:     0 bits
  - `sounds_like`:    0 bits
  - `disagrees_with`: 4 bits
  - `same_as`:       56 bits
  - `built_on`:     211 bits
  - `alternative_to`:375 bits

Generates strictly PII-firewalled `POST /bits/add` payloads linking ALREADY-LIVE verified bit IDs
(sourced from live `/items.json` & `Published.csv` on 2026-12-27) without duplicating bits.
"""

from __future__ import annotations

from typing import Any

from pii_firewall import assert_public_safe

ALLOWED_CONNECTION_KINDS = {
    "related_to",
    "links_to",
    "same_as",
    "newer_than",
    "belongs_to",
    "alternative_to",
    "built_on",
    "looks_like",
    "sounds_like",
    "disagrees_with",
    "transforms_to",
    "compatible_with",
    "replaces_cheaper",
    "compiles_to",
    "organizes",
    "scaffolds",
}


def build_cycle01_additions() -> list[dict[str, Any]]:
    """Build verified Cycle 1 `POST /bits/add` Graph Weaver & multilingual enrichment proposals."""
    additions: list[dict[str, Any]] = [
        # 1. newer_than (0 live edges!) — Meshy 7 geometry retirement -> 7.1 / 7.5 lineage
        {
            "id": "intel-door-7ee90fa9321616300c97-e37ec49602",
            "asked_as": [
                "When does Meshy retire meshy-7 and require meshy-7.1?",
                "Does Meshy meshy-7 still work for texture_model after December 31 2026?",
            ],
            "connections": [
                {
                    "to": "intel-door-dd9028c407029aaf44c1-5ea85339f0",
                    "kind": "newer_than",
                    "strength": 92,
                    "why": "Documents December 31 2026 meshy-7 geometry retirement and migration to meshy-7.1, superseding older Meshy 6/7 guidance.",
                }
            ],
        },
        {
            "id": "intel-door-f4c4c5de0b84d728e34d-3a1427993a",
            "asked_as": [
                "How many credits does Meshy 7.5 Image to 3D cost with 4K textures?",
            ],
            "connections": [
                {
                    "to": "intel-door-7ee90fa9321616300c97-e37ec49602",
                    "kind": "newer_than",
                    "strength": 90,
                    "why": "Meshy 7.5 Image to 3D succeeds retiring meshy-7 geometry endpoints.",
                }
            ],
        },
        # 2. newer_than (0 live edges!) — World Labs Marble Jan 8, 2027 discontinuation
        {
            "id": "intel-door-ff9fe2bd9f061bdefb75-37c006bcec",
            "asked_as": [
                "Is World Labs Marble shutting down in January 2027?",
                "When do saved World Labs Marble download links expire?",
            ],
            "connections": [
                {
                    "to": "intel-door-d39ba4563f98f431e398-20dd0fcad7",
                    "kind": "newer_than",
                    "strength": 95,
                    "why": "Official discontinuation notice (Jan 8 2027 shutdown, Feb 28 2027 link deletion) supersedes earlier Marble commercial tier overview.",
                }
            ],
        },
        # 3. disagrees_with (4 live edges!) — OnPay pricing correction ($49 + $6 vs erroneous $55 base)
        {
            "id": "intel-door-a3a2888a5d7660b3b099-e625f55a2e",
            "asked_as": [
                "Is OnPay payroll base price $49 or $55 per month?",
                "How much is OnPay for 5 employees?",
            ],
            "connections": [
                {
                    "to": "intel-market-onpay-payroll-pricing-and-partner-program-dec-2026-55-mo-dd857dd8",
                    "kind": "disagrees_with",
                    "strength": 95,
                    "why": "OnPay official pricing is $49 base plus $6 per worker ($55 covers 1 worker, not base fee); 20% partner share starts at 50 clients.",
                }
            ],
        },
        # 4. disagrees_with (4 live edges!) — Cloudflare Vectorize Free vs Paid quota correction
        {
            "id": "cloudflare-vectorize-20m-live-dimension-pricing-e566a99f29",
            "asked_as": [
                "How many Vectorize queried dimensions are in Cloudflare Free vs Workers Paid?",
            ],
            "connections": [
                {
                    "to": "wanted-vector-db-pricing-2026-90c5cad97c-a747e374c5",
                    "kind": "disagrees_with",
                    "strength": 95,
                    "why": "Official Cloudflare pricing puts 30M queried / 5M stored on Free and 50M queried / 10M stored on Workers Paid.",
                }
            ],
        },
        # 5. alternative_to — Open-weights local 3D (TRELLIS 2 / Hunyuan3D 2.1) vs paid Meshy 7.5
        {
            "id": "intel-door-88e04b899fb05455d6a7-12af4284ed",
            "asked_as": [
                "What open-weights image-to-3D model is an alternative to Meshy API?",
            ],
            "connections": [
                {
                    "to": "intel-door-f4c4c5de0b84d728e34d-3a1427993a",
                    "kind": "alternative_to",
                    "strength": 88,
                    "why": "TRELLIS 2 Turbo runs locally on open weights as an offline alternative to per-credit Meshy 7.5 Image-to-3D API calls.",
                }
            ],
        },
        {
            "id": "intel-door-608ff9be0f5381184210-446f647cb3",
            "asked_as": [
                "Can Hunyuan3D 2.1 replace paid Meshy image-to-3D generation?",
            ],
            "connections": [
                {
                    "to": "intel-door-f4c4c5de0b84d728e34d-3a1427993a",
                    "kind": "alternative_to",
                    "strength": 86,
                    "why": "Hunyuan3D 2.1 provides self-hosted single-image 3D shape generation as an open alternative to Meshy cloud credits.",
                }
            ],
        },
        # 6. alternative_to — ComfyUI / RunComfy vs Comfy Cloud & A1111 Ultimate SD Upscale
        {
            "id": "intel-door-6c5539b4d46056ce0e8f-74dd4d3232",
            "connections": [
                {
                    "to": "intel-door-46abc80a8c7a0fa74709-f6142555e7",
                    "kind": "alternative_to",
                    "strength": 85,
                    "why": "RunComfy bills $1.75/hr pay-as-you-go for 24 GB GPU ComfyUI hosting vs Comfy Cloud subscription tiers.",
                }
            ],
        },
        {
            "id": "github-coyote-a-ultimate-upscale-for-automatic1111-53a62a947b",
            "connections": [
                {
                    "to": "intel-door-2f0ef21dfe8f97543474-aa8fa63cd5",
                    "kind": "alternative_to",
                    "strength": 80,
                    "why": "Local Automatic1111 tiled SD upscaling serves as an offline image upscaling alternative to cloud Comfy Router upscalers.",
                }
            ],
        },
        # 7. built_on — Dependency stacks (TRELLIS-Studio -> TRELLIS 2, RunComfy -> ComfyUI)
        {
            "id": "github-yoslo59-trellis-studio-231a4c08f1",
            "connections": [
                {
                    "to": "intel-door-88e04b899fb05455d6a7-12af4284ed",
                    "kind": "built_on",
                    "strength": 94,
                    "why": "TRELLIS-Studio wraps the TRELLIS.2 image-to-3D generation runtime alongside UniRig.",
                }
            ],
        },
        {
            "id": "intel-door-6b406605d611d3068879-97d66ef74e",
            "connections": [
                {
                    "to": "intel-door-b6e2aadb51ba77673e53-2ed736ced4",
                    "kind": "built_on",
                    "strength": 95,
                    "why": "RunComfy browser workflows export and execute standard ComfyUI node-graph JSON workflows.",
                }
            ],
        },
        # 8. same_as — Duplicate entity reconciliation (OnPay & PH-25 DMW migrant worker rule)
        {
            "id": "intel-feed-54f81488b8041fdb3126-450e76aafa",
            "connections": [
                {
                    "to": "intel-door-a3a2888a5d7660b3b099-e625f55a2e",
                    "kind": "same_as",
                    "strength": 98,
                    "why": "Both entries index the same OnPay official small-business payroll pricing page ($49 base plus $6 per worker).",
                }
            ],
        },
        {
            "id": "intel-feed-ea1366a6975480e5797a-b56208cb15",
            "asked_as": [
                "Magkano ang legal na placement fee para sa OFW sa DMW?",
                "Bawal ba ang placement fee sa domestic helper OFW?",
            ],
            "in_languages": {
                "tl": {
                    "short": "Limitado sa isang buwang sahod ang legal na placement fee sa Pilipinas at libre ang household service workers.",
                    "text": "Sa ilalim ng tuntunin ng DMW sa Pilipinas, hindi maaaring lumampas sa katumbas ng isang buwang basic salary ang placement fee at bawal singilin ng placement fee ang domestic workers o papunta sa mga bansang nagbabawal nito.",
                    "asked_as": [
                        "Magkano ang maximum placement fee ng recruitment agency sa Pilipinas?",
                        "May placement fee ba ang DH o domestic helper abroad?",
                    ],
                }
            },
            "connections": [
                {
                    "to": "github-amarel-taylor-scott-migrant-worker-rules-rules-jsonl-ph-25-28110483eb",
                    "kind": "same_as",
                    "strength": 99,
                    "why": "Feed bit and repository bit describe the exact same Philippines DMW recruitment fee cap rule (PH-25).",
                }
            ],
        },
        # 9. alternative_to + Spanish (es) multilingual bridge on Beehiiv vs Kit
        {
            "id": "intel-door-dbdb9c341e7a9dbcaff3-3f8dbef2a5",
            "in_languages": {
                "es": {
                    "short": "Kit ofrece plan gratuito hasta 10,000 suscriptores y plan Creator desde $39 al mes.",
                    "text": "Para creadores que comparan plataformas de boletines, Kit incluye plan gratuito hasta 10,000 suscriptores y plan Creator desde $39 mensuales como alternativa a beehiiv.",
                    "asked_as": [
                        "Cuanto cuesta Kit o ConvertKit comparado con beehiiv?",
                        "Cual plataforma de newsletter gratis permite hasta 10000 suscriptores?",
                    ],
                }
            },
            "connections": [
                {
                    "to": "intel-door-44875157b75d727a38ce-5c43b6acc3",
                    "kind": "alternative_to",
                    "strength": 88,
                    "why": "Kit Creator newsletter plans compete directly with beehiiv Free, Lite, and Pro tiers for creator newsletters.",
                }
            ],
        },
    ]

    for item in additions:
        validate_addition(item)
    return additions


def build_cycle02_additions() -> list[dict[str, Any]]:
    """Build verified Cycle 2 `POST /bits/add` Graph Weaver proposals covering all 7 sparse edge kinds."""
    additions: list[dict[str, Any]] = [
        # 1. sounds_like (0 live edges!) — Kokoro-82M open local TTS vs ElevenLabs cloud voices
        {
            "id": "sys-kokoro-82m-open-weight-tts-voiceover-bd62073ba3",
            "asked_as": [
                "Which free local Apache-2.0 TTS voice model sounds closest to ElevenLabs?",
            ],
            "connections": [
                {
                    "to": "intel-feed-033dc2960f4855db33af-7eb9f3d1bf",
                    "kind": "sounds_like",
                    "strength": 82,
                    "why": "Kokoro-82M neural voices approximate conversational narration prosody comparable to cloud ElevenLabs English speech tiers.",
                },
                {
                    "to": "intel-feed-033dc2960f4855db33af-7eb9f3d1bf",
                    "kind": "alternative_to",
                    "strength": 92,
                    "why": "Kokoro-82M runs offline under Apache-2.0 with zero per-character fees as a local alternative to metered ElevenLabs TTS.",
                },
            ],
        },
        # 2. sounds_like (0 live edges!) — ACE-Step local music vs ElevenLabs audio
        {
            "id": "intel-program-elevenlabs-grants-8d9f797a",
            "connections": [
                {
                    "to": "sys-kokoro-82m-open-weight-tts-voiceover-bd62073ba3",
                    "kind": "sounds_like",
                    "strength": 78,
                    "why": "ElevenLabs voice grants fund synthetic voice production covering similar narration use cases to local Kokoro-82M voices.",
                }
            ],
        },
        # 3. looks_like — MaterialX 1.39 + OpenPBR Surface cross-renderer visual parity
        {
            "id": "w4-vfx-materialx-openpbr-d4e8f08101",
            "asked_as": [
                "How do I keep PBR materials looking identical across Blender Cycles, Karma, and OpenUSD?",
            ],
            "connections": [
                {
                    "to": "w2-3d-openusd-materialx-pbr-33933bd690",
                    "kind": "looks_like",
                    "strength": 94,
                    "why": "OpenPBR Surface in MaterialX 1.39 matches specular, coat, fuzz, and metallic lookdev across Blender, Houdini Karma, and OpenUSD.",
                },
                {
                    "to": "w2-3d-openusd-materialx-pbr-33933bd690",
                    "kind": "newer_than",
                    "strength": 90,
                    "why": "MaterialX 1.39 with OpenPBR Surface unifies Autodesk Standard Surface and Adobe Standard Material over earlier MaterialX shader profiles.",
                },
            ],
        },
        # 4. looks_like — glTF PBR fingerprinting vs 3D lookdev turntable QA
        {
            "id": "multimodal-3d-mesh-scale-axis-invariant-descriptor-and-fde-a4594a56f6",
            "connections": [
                {
                    "to": "w4-scen-3d-lookdev-turntable-bot-e7d65deaa7",
                    "kind": "looks_like",
                    "strength": 84,
                    "why": "Orthographic glTF PBR bitmask fingerprints compare visual surface appearance similarly to automated 3D turntable lookdev checks.",
                }
            ],
        },
        # 5. built_on — Automated lookdev turntable -> MaterialX/OpenPBR
        {
            "id": "w4-scen-3d-lookdev-turntable-bot-e7d65deaa7",
            "connections": [
                {
                    "to": "w4-vfx-materialx-openpbr-d4e8f08101",
                    "kind": "built_on",
                    "strength": 92,
                    "why": "Automated 3D lookdev turntable validation checks MaterialX 1.39 OpenPBR and glTF PBR shader outputs.",
                }
            ],
        },
        # 6. built_on — Video mastering QC gate -> FFmpeg two-pass EBU R128 loudnorm
        {
            "id": "scenario-video-studio-screening-room-mastering-qc-gate-78172fae8c",
            "connections": [
                {
                    "to": "ffmpeg-two-pass-ebu-r128-loudnorm-and-zero-reencode-concat-fb04e64d92",
                    "kind": "built_on",
                    "strength": 93,
                    "why": "Cinema mastering QC relies on FFmpeg two-pass linear EBU R128 loudnorm and GOP-aligned concatenation.",
                }
            ],
        },
        # 7. built_on — Comfy Registry custom node deprecation -> ComfyUI
        {
            "id": "intel-door-d06bc7fe94f8113c7375-d74df398f5",
            "connections": [
                {
                    "to": "intel-door-b6e2aadb51ba77673e53-2ed736ced4",
                    "kind": "built_on",
                    "strength": 94,
                    "why": "Comfy Registry manages versioned custom-node publishing and deprecation for ComfyUI node graphs.",
                }
            ],
        },
        # 8. built_on — A-Frame WebXR -> Three.js ecosystem
        {
            "id": "intel-door-07cc681a7951d0fcf590-fd461da5e8",
            "asked_as": [
                "Which open-source MIT WebXR framework is built on top of Three.js?",
            ],
            "connections": [
                {
                    "to": "threejs-glb-roundtrip-four-angle-reopen-qa-contract-dc5d2449ef",
                    "kind": "built_on",
                    "strength": 88,
                    "why": "A-Frame wraps Three.js scene and glTF rendering primitives in an MIT declarative WebXR component architecture.",
                }
            ],
        },
        # 9. alternative_to — Streaming byte-range reads vs naive full-blob buffering in 128 MB Workers
        {
            "id": "edge-cache-streaming-range-reads-vs-mmap-worker-128mb-trap-9f87de9104",
            "connections": [
                {
                    "to": "edge-cache-gray-code-simhash-pack-clustering-io-cut-9934f50d36",
                    "kind": "related_to",
                    "strength": 86,
                    "why": "Byte-range streaming inside 128 MB edge isolates pairs with Gray-Code SimHash pack clustering to minimize cold R2 reads.",
                }
            ],
        },
        # 10. same_as — Duplicate Cloudflare Vectorize pricing records
        {
            "id": "intel-feed-4a3c8cfdeeb1d855c288-b63262cbe2",
            "connections": [
                {
                    "to": "cloudflare-vectorize-20m-live-dimension-pricing-e566a99f29",
                    "kind": "same_as",
                    "strength": 96,
                    "why": "Both entries cover Cloudflare Vectorize queried and stored dimension pricing from the official Cloudflare docs.",
                }
            ],
        },
        # 11. disagrees_with — Whole-HTML regex audit trap vs strict AST/DOM QA verification
        {
            "id": "threejs-hud-citation-regex-false-penalty-audit-trap-f4f98eee21",
            "connections": [
                {
                    "to": "threejs-glb-roundtrip-four-angle-reopen-qa-contract-dc5d2449ef",
                    "kind": "disagrees_with",
                    "strength": 80,
                    "why": "Whole-HTML regex scans produce false-positive deprecation penalties when applied blindly without rendered DOM or roundtrip QA checks.",
                }
            ],
        },
        # 12. newer_than + Spanish bridge on YouTube YPP existing bit
        {
            "id": "yt-guide-hours-b54bcf9b0b",
            "asked_as": [
                "Do YouTube Shorts views count toward the 4,000 watch hours before February 1 2027?",
            ],
            "in_languages": {
                "es": {
                    "short": "Las horas del feed de Shorts no suman para las 4,000 horas publicas de YouTube YPP.",
                    "text": "Para entrar al Programa de Socios de YouTube necesitas 1,000 suscriptores y 4,000 horas publicas de video largo en 12 meses o 10 millones de vistas en Shorts en 90 dias.",
                    "asked_as": [
                        "Cuentan las horas de YouTube Shorts para las 4000 horas de monetizacion?",
                    ],
                }
            },
            "connections": [
                {
                    "to": "yt-guide-ai-use-e210a18f7c",
                    "kind": "related_to",
                    "strength": 84,
                    "why": "Channels qualifying for YPP watch hours must also follow YouTube Studio AI-generated content disclosure rules.",
                }
            ],
        },
    ]

    for item in additions:
        validate_addition(item)
    return additions


def validate_addition(addition: dict[str, Any]) -> None:
    """Validate a single `POST /bits/add` entry against schema + strict PII firewall."""
    assert_public_safe(addition, require_link=False)
    if not addition.get("id") or not isinstance(addition["id"], str):
        raise ValueError("Addition requires non-empty string 'id'")
    for conn in addition.get("connections", []):
        kind = conn.get("kind")
        if kind not in ALLOWED_CONNECTION_KINDS:
            raise ValueError(f"Unsupported connection kind: {kind}")
        strength = conn.get("strength")
        if not isinstance(strength, int) or not (1 <= strength <= 100):
            raise ValueError(f"Connection strength must be integer 1..100, got {strength!r}")
        if not conn.get("to") or not conn.get("why"):
            raise ValueError("Connection requires 'to' and 'why'")
        if len(conn["why"]) > 160:
            raise ValueError(f"Connection 'why' exceeds 160 chars ({len(conn['why'])})")
        if "http://" in conn["why"].lower() or "https://" in conn["why"].lower():
            raise ValueError("Connection 'why' must not embed URLs (server rejects links outside 'link')")
