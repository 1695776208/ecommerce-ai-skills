---
name: ad-compliance-gate
description: >-
  Run a deterministic pre-publish compliance gate on Chinese marketing copy, social
  media posts (Xiaohongshu/Douyin/WeChat), or short-video storyboard JSON against
  China Advertising Law superlatives, promotional date-range rules, price consistency
  with authoritative product facts, and video duration limits. Use when the user asks
  to audit ad copy, check prohibited words, verify prices against product facts, or
  validate video storyboards before rendering or publishing.
---

# Marketing Copy & Storyboard Compliance Gate

Enforce a deterministic **pre-publish compliance gate** before spending compute on video rendering or publishing marketing copy — catching real violations while avoiding naive keyword false positives and false negatives.

## What Makes This Gate Different from Naive Keyword Lists

1. **False-positive protection (Advertising Law Article 9)**: Uses regex negative lookaheads to allow legitimate technical specs (`最大承重`, `最高功率`, `最大容量`) and ordinals (`第一代`, `第一步`, `第一感觉`) while blocking prohibited superlatives (`全网最便宜`, `销量第一`, `顶级`, `国家级`).
2. **False-negative protection (Promo Date Verification)**: Promotional claims (`限时`, `立减`, `半价`, `满减`, `秒杀`) require a real campaign period (`M月D日`, `即日起`). Measurement values like `2.1 公斤` or `1.7 秒` are explicitly excluded so decimals are never mistaken for dates like `2月1日`.
3. **Price-fact strict consistency**: Every price figure (`¥99`, `129元`) in copy or voiceover is cross-checked against authoritative `facts`. Unbacked or mismatched prices trigger a hard `block`.
4. **Video storyboard guardrails**: Checks per-shot duration (`< 0.8s` block, `> 15s` warn), total duration (`> 60s` block, `> 35s` warn), silent videos (missing `narration`), and missing coupon conditions on `priceCard` shots.

## Procedure

### Step 1: Choose Mode & Run the Gate Script

#### Mode A: Plain Marketing Copy / Social Post (`--mode copy`)

```bash
python skills/ad-compliance-gate/scripts/check_compliance.py \
  --mode copy \
  --input skills/ad-compliance-gate/examples/sample_copy.txt \
  --facts "售价 129 元，重量 2.1 公斤，静态承重 150 公斤" \
  --format json
```

You can also pass inline text via `--text "..."` or read from stdin with `--input -`, and pass `--facts-file <path>` if facts are stored in a file.

#### Mode B: Short-Video Storyboard JSON (`--mode storyboard`)

```bash
python skills/ad-compliance-gate/scripts/check_compliance.py \
  --mode storyboard \
  --input skills/ad-compliance-gate/examples/sample_storyboard.json \
  --format json
```

Use `--format md` to emit a ready-to-read Markdown review checklist.

### Step 2: Interpret Exit Codes & Gate Verdict

- **Exit code `2` (`"blocked": true`)**: Contains at least one `block` finding. **Do NOT approve for publishing or rendering.** Report every `block` item first with exact location, matched phrase, and fix instruction.
- **Exit code `0` with `"status": "warn"`**: No hard blockers, but contains `warn` items requiring human confirmation (e.g., missing promo date or duration > 35s).
- **Exit code `0` with `"status": "pass"`**: Zero findings; safe to proceed.

### Step 3: Propose Compliant Rewrites (Strictly Grounded)

When rewriting flagged copy for the user:
- Consult [rules-guide.md](./references/rules-guide.md) for compliant alternatives to prohibited superlatives.
- **Never invent prices, discounts, or promo end dates** that are not present in the user's `facts`. If a date or coupon rule is missing, insert an explicit placeholder like `[请补充活动截止日期]` and ask the user to confirm.
- After rewriting, **re-run `check_compliance.py`** on the revised text/storyboard to verify `"blocked": false` before finalizing.
