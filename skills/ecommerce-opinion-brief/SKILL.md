---
name: ecommerce-opinion-brief
description: >-
  Clean, deduplicate, and analyze e-commerce or consumer product customer reviews
  (plain text, CSV, or Excel .xlsx) using a deterministic Python script, then produce
  a source-cited commercial intelligence briefing highlighting sentiment breakdown,
  negative risk signals, and product/channel opportunities. Use when the user asks to
  analyze customer reviews, summarize competitor feedback, detect product complaints,
  or generate an opinion/VOC briefing from review files or pasted review text.
---

# E-Commerce Opinion & VOC Intelligence Brief

Turn messy, raw customer reviews (pasted text, `.csv`, `.tsv`, or `.xlsx`) into an accurate, source-cited commercial intelligence briefing — **without letting the LLM count, guess, or fabricate statistics**.

## Core Discipline (Anti-Hallucination Rules)

1. **Code calculates, LLM synthesizes**: Every number (total rows, duplicates removed, skipped lines, sentiment counts/percentages, issue cluster counts) MUST come verbatim from [analyze_opinions.py](./scripts/analyze_opinions.py). Never recalculate or round away discrepancies by hand.
2. **No silent dropping**: Always report skipped short rows (`< 4` effective characters), duplicate rows removed, and ignored/unknown spreadsheet columns honestly.
3. **Traceable evidence**: Every risk signal or product opportunity in the final briefing MUST cite at least one original review quote with its line/row number (`#行号`) from the script output.
4. **Cross-check star vs. text conflicts**: Highlight reviews where a high rating (4–5 stars) still contains negative feedback or vice versa, as these often reveal hidden product defects.

## Procedure

### Step 1: Identify Input Source

- If the user provided a file path (`.txt`, `.csv`, `.tsv`, `.xlsx`), pass it via `--input <path>`.
- If the user pasted raw reviews directly in chat, save them to a temporary UTF-8 `.txt` file or pipe them into stdin (`--input -`).
- To test or demonstrate the skill without user data, run against [sample_reviews.txt](./examples/sample_reviews.txt) or [sample_reviews.csv](./examples/sample_reviews.csv).

### Step 2: Run Deterministic Analysis Script

Run [analyze_opinions.py](./scripts/analyze_opinions.py) to parse, normalize, deduplicate, classify sentiment (longest-match lexicon + negation flipping + star-rating veto), and cluster negative pain points:

```bash
python skills/ecommerce-opinion-brief/scripts/analyze_opinions.py --input <path_or_dash> --format json
```

Useful optional flags:
- `--product "商品名称"` — Default product label when the source file has no product column.
- `--format md` — Output a quick standalone Markdown summary directly from the script.
- `--top-quotes 5` — Number of verbatim quotes per risk cluster (default `5`).

> Note: `.txt`, `.csv`, and `.tsv` require **zero third-party packages** (Python 3.9+ stdlib only). `.xlsx` files use `openpyxl` if installed; if `openpyxl` is missing, the script reports a clear message advising `pip install openpyxl` or exporting to CSV.

### Step 3: Verify Script Output Before Drafting

Check the JSON output fields before writing the briefing:
- `status`: Must be `"ok"`. If `"error"` (e.g., missing review content column in Excel/CSV), relay the exact error and detected headers to the user without guessing.
- `data_quality`: Note `total_rows`, `valid_unique`, `duplicated`, `skipped_short`, and any `warnings`.
- `sentiment_summary`: Use the exact `positive`, `neutral`, `negative` counts and ratios.
- `risk_clusters` & `rating_text_conflicts`: Inspect top negative clusters and rating/text mismatches.

### Step 4: Write the Commercial Briefing

Read [brief-template.md](./references/brief-template.md) and populate every section strictly from the JSON facts:
1. **数据口径与清洗说明**（总行数、去重数、无效跳过数、表头映射告警）
2. **情感分布概览**（正向 / 中性 / 负向精确数量与占比）
3. **高优风险信号（Top 差评痛点）**（按频次排序，每条附原始行号与原话引用）
4. **潜在商机与改进建议**（从真实正负向反馈提炼，标注对应依据，不凭空脑补）
5. **待人工复核项**（星级与文本矛盾、无法归类的零散负向样本）
