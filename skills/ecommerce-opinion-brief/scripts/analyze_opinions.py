#!/usr/bin/env python3
"""Deterministic customer review cleaner, deduplicator, sentiment classifier, and risk clusterer.

Zero third-party dependencies for .txt / .csv / .tsv (Python 3.9+ stdlib only).
Optional openpyxl support for .xlsx workbooks.

Design principles:
1. Never invent or pad numbers; report skipped and duplicate rows honestly.
2. Longest-match-first lexicon + negation window flipping + star-rating veto.
3. Idempotent SHA-1 deduplication by (product_name, normalized_content).
4. Deterministic issue-dimension bucketing with verbatim row-number citations.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

MIN_CONTENT_LEN = 4
MAX_CONTENT_LEN = 500

# Leading list markers (keep "5分 包装破损" intact by requiring punctuation after digits)
_LEADING_MARK = re.compile(
    r"^\s*(?:\d+[.、)）]|[①②③④⑤⑥⑦⑧⑨⑩]+[.、)）]?|[•·\-*]+|\(\d+\))\s*"
)
_RATING_PREFIX = re.compile(r"^([1-5])\s*[分星]\s*[:：]?\s*(.+)$")

# Column header aliases for CSV / XLSX (case-insensitive)
ALIASES: dict[str, tuple[str, ...]] = {
    "content": (
        "评论内容", "评价内容", "内容", "评论", "评价", "买家评论", "评论正文",
        "content", "comment", "review", "text",
    ),
    "nickname": ("昵称", "用户昵称", "买家昵称", "买家", "用户", "用户名", "nickname", "user"),
    "rating": ("评分", "星级", "打分", "分数", "评分(1-5)", "评分（1-5）", "rating", "score", "star"),
    "product": ("商品名称", "商品", "宝贝", "宝贝名称", "产品名称", "产品", "sku", "product", "title", "goods"),
    "spec": ("规格", "款式", "型号", "尺码", "spec"),
    "created": ("评论时间", "评价时间", "时间", "日期", "下单时间", "created", "date", "time"),
    "channel": ("来源渠道", "渠道", "来源", "平台", "channel", "source"),
    "remark": ("备注", "说明", "remark", "note"),
}
IGNORED_FIELDS = ("spec", "created", "channel", "remark")

# Sentiment lexicon: longest match first prevents "不好" from also triggering "好"
POSITIVE_WORDS = {
    "好", "喜欢", "满意", "不错", "棒", "赞", "快", "划算", "便宜", "值",
    "推荐", "回购", "惊喜", "漂亮", "实用", "给力", "优秀", "舒服",
    "耐用", "精致", "靠谱", "及时", "新鲜", "香浓", "丝滑", "方便",
    "结实", "稳固", "轻便", "保温", "好用", "性价比高", "物超所值",
}
NEGATIVE_WORDS = {
    "差", "烂", "慢", "贵", "假", "退", "骗", "失望", "垃圾", "坑",
    "破损", "色差", "难用", "不好", "投诉", "退款", "瑕疵", "异味", "翻车",
    "漏发", "少发", "描述不符", "质量差", "太慢", "压扁", "漏水", "漏液",
    "涨袋", "变质", "临期", "过期", "划痕", "掉漆", "晃动", "发错",
    "联系不上", "推诿", "不理人", "太差", "很差", "不好喝", "不好用",
}
# Note: avoid bare "非" because "非常" is an intensifier ("非常划算/非常好"), not a negator.
NEGATORS = {"不", "没", "无", "别", "未", "并非", "毫无", "并不"}

_LEXICON: list[tuple[str, str]] = sorted(
    [(w, "pos") for w in POSITIVE_WORDS] + [(w, "neg") for w in NEGATIVE_WORDS],
    key=lambda x: -len(x[0]),
)

# Issue clusters for negative risk extraction
RISK_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "包装与物流履约": (
        "包装", "破损", "压扁", "漏发", "少发", "发错", "快递", "物流", "太慢", "发货慢", "漏液", "外箱",
    ),
    "质量与做工缺陷": (
        "质量", "瑕疵", "坏", "漏水", "掉漆", "划痕", "晃动", "断", "开胶", "变形", "松动", "翻车",
    ),
    "口感/气味与效期安全": (
        "异味", "臭", "变质", "涨袋", "临期", "过期", "日期", "不好喝", "难喝", "拉肚子", "发酸", "腥",
    ),
    "图文描述与预期落差": (
        "色差", "描述不符", "货不对板", "太小", "太大", "太薄", "缩水", "假", "骗", "差距",
    ),
    "客服与售后响应": (
        "客服", "售后", "退款", "退货", "投诉", "不理人", "推诿", "态度", "联系不上",
    ),
    "价格与性价比感知": (
        "贵", "不值", "降价", "买贵", "坑", "性价比",
    ),
}

OPPORTUNITY_SIGNALS: dict[str, tuple[str, ...]] = {
    "高频复购与口碑推荐": ("回购", "复购", "推荐", "买了好几次", "一直买", "给朋友", "送人"),
    "核心卖点获认可": ("保温", "轻便", "稳固", "新鲜", "香浓", "性价比高", "划算", "好用", "耐用", "方便"),
    "功能/规格升级诉求": ("如果能", "建议", "希望", "要是", "能不能出", "小包装", "大容量", "再大点", "再轻点"),
}


def normalize(text: str) -> str:
    s = (text or "").replace("\u3000", " ").strip()
    s = _LEADING_MARK.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return re.sub(r"\s+", " ", str(value).replace("\u3000", " ")).strip()


def _effective_len(text: str) -> int:
    return len(re.sub(r"[^\w\u4e00-\u9fff]", "", text or ""))


def parse_rating(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        n = int(round(float(value)))
        return n if 1 <= n <= 5 else 0
    s = _clean_cell(value)
    if not s:
        return 0
    m = re.match(r"^\s*(\d+(?:\.\d+)?)", s)
    if m:
        n = int(round(float(m.group(1))))
        return n if 1 <= n <= 5 else 0
    m = re.search(r"[1-5]", s)
    return int(m.group(0)) if m else 0


def classify_text(text: str) -> str:
    """Longest-match lexicon scan with 2-char negation window flipping."""
    t = (text or "").strip()
    if not t:
        return "中性"
    pos = neg = 0
    i = 0
    n = len(t)
    while i < n:
        hit = None
        for word, kind in _LEXICON:
            if t.startswith(word, i):
                hit = (word, kind)
                break
        if hit is None:
            i += 1
            continue
        word, kind = hit
        prev = t[max(0, i - 2) : i]
        negated = any(nw in prev for nw in NEGATORS)
        if kind == "pos":
            if negated:
                neg += 1
            else:
                pos += 1
        else:
            if negated:
                pos += 1
            else:
                neg += 1
        i += len(word)
    if neg > pos:
        return "负向"
    if pos > neg:
        return "正向"
    return "中性"


def judge(content: str, rating: int = 0) -> tuple[str, str, bool]:
    """Return (final_sentiment, text_sentiment, has_rating_conflict)."""
    text_sent = classify_text(content)
    conflict = False
    if rating and rating <= 2:
        conflict = text_sent == "正向"
        return "负向", text_sent, conflict
    if rating and rating >= 4:
        if text_sent == "负向":
            # High star but negative text: keep negative so hidden complaints aren't buried!
            return "负向", text_sent, True
        if text_sent == "中性":
            return "正向", text_sent, False
    return text_sent, text_sent, conflict


def dedup_key(product: str, content: str) -> str:
    raw = f"{(product or '').strip().lower()}|{normalize(content)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:32]


def build_mapping(headers: list[str]) -> tuple[dict[str, str], list[str], list[str]]:
    normalized = {h: _clean_cell(h).lower() for h in headers}
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for field_name, names in ALIASES.items():
        for alias in names:
            hit = next(
                (h for h, low in normalized.items() if low == alias.lower() and h not in used),
                None,
            )
            if hit:
                mapping[field_name] = hit
                used.add(hit)
                break
    unknown = [h for h in headers if _clean_cell(h) and h not in used]
    ignored = [mapping[f] for f in IGNORED_FIELDS if f in mapping]
    return mapping, ignored, unknown


def _parse_plain_text(raw_text: str, default_product: str) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    total_rows = 0
    blank_rows = 0
    skipped = 0
    for row_no, raw in enumerate((raw_text or "").splitlines(), start=1):
        line = normalize(raw)
        if not line:
            blank_rows += 1
            continue
        total_rows += 1
        nickname, rating, content, product = "", 0, line, default_product
        parts = [p.strip() for p in re.split(r"[|｜]", line)]
        if len(parts) >= 4:
            nickname = parts[0][:64]
            rating = parse_rating(parts[1])
            product = parts[2][:120] or default_product
            content = " ".join(p for p in parts[3:] if p)
        elif len(parts) == 3:
            nickname = parts[0][:64]
            rating = parse_rating(parts[1])
            content = parts[2]
        else:
            m = _RATING_PREFIX.match(line)
            if m:
                rating = int(m.group(1))
                content = m.group(2).strip()
        content = content[:MAX_CONTENT_LEN]
        if _effective_len(content) < MIN_CONTENT_LEN:
            skipped += 1
            continue
        items.append(
            {
                "row_no": row_no,
                "nickname": nickname,
                "rating": rating,
                "product": product,
                "content": content,
            }
        )
    return {
        "source_type": "text",
        "headers": [],
        "mapping": {},
        "ignored_columns": [],
        "unknown_columns": [],
        "total_rows": total_rows,
        "blank_rows": blank_rows,
        "skipped_short": skipped,
        "items": items,
        "warnings": [],
    }


def _parse_table_rows(
    all_rows: list[list[Any]], source_type: str, default_product: str
) -> dict[str, Any]:
    if not all_rows:
        raise ValueError("表格为空，没有任何数据行。")
    headers = [_clean_cell(c) for c in all_rows[0]]
    if not any(headers):
        raise ValueError("第 1 行没有检测到有效表头，请确认表头位于第 1 行。")

    mapping, ignored, unknown = build_mapping(headers)
    if "content" not in mapping:
        raise ValueError(
            "未找到「评论内容」列（支持表头：评论内容 / 评价内容 / 内容 / 评论 / content / comment）；"
            f"当前第 1 行表头为：{'、'.join(h for h in headers if h) or '（空）'}"
        )

    items: list[dict[str, Any]] = []
    total_rows = 0
    blank_rows = 0
    skipped = 0
    for row_no, raw_row in enumerate(all_rows[1:], start=2):
        record = {
            headers[i]: (raw_row[i] if i < len(raw_row) else None)
            for i in range(len(headers))
        }
        if not any(_clean_cell(v) for v in record.values()):
            blank_rows += 1
            continue
        total_rows += 1
        content = _clean_cell(record.get(mapping["content"]))[:MAX_CONTENT_LEN]
        if _effective_len(content) < MIN_CONTENT_LEN:
            skipped += 1
            continue
        nickname = _clean_cell(record.get(mapping["nickname"]))[:64] if "nickname" in mapping else ""
        rating = parse_rating(record.get(mapping["rating"])) if "rating" in mapping else 0
        product = (
            _clean_cell(record.get(mapping["product"]))[:120]
            if "product" in mapping
            else default_product
        ) or default_product
        channel = _clean_cell(record.get(mapping["channel"]))[:40] if "channel" in mapping else ""
        items.append(
            {
                "row_no": row_no,
                "nickname": nickname,
                "rating": rating,
                "product": product,
                "channel": channel,
                "content": content,
            }
        )

    warnings: list[str] = []
    if not items:
        warnings.append("未解析出任何有效评论（均为空或少于 4 个有效字）。")
    if ignored:
        warnings.append("已忽略不参与情感判定的列：" + "、".join(ignored))
    if unknown:
        warnings.append("未识别的列（不影响分析）：" + "、".join(unknown))

    return {
        "source_type": source_type,
        "headers": [h for h in headers if h],
        "mapping": mapping,
        "ignored_columns": ignored,
        "unknown_columns": unknown,
        "total_rows": total_rows,
        "blank_rows": blank_rows,
        "skipped_short": skipped,
        "items": items,
        "warnings": warnings,
    }


def load_input(input_path: str, default_product: str) -> dict[str, Any]:
    if input_path == "-":
        raw_text = sys.stdin.read()
        return _parse_plain_text(raw_text, default_product)

    p = Path(input_path)
    if not p.exists():
        raise FileNotFoundError(f"输入文件不存在：{p}")

    ext = p.suffix.lower()
    if ext in (".csv", ".tsv"):
        raw = p.read_text(encoding="utf-8-sig")
        delimiter = "\t" if ext == ".tsv" else ","
        rows = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
        return _parse_table_rows(rows, ext.lstrip("."), default_product)

    if ext == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError(
                "读取 .xlsx 需要 openpyxl：请运行 `pip install openpyxl`，或在 Excel 中另存为 UTF-8 .csv 后重试。"
            ) from exc
        book = load_workbook(p, read_only=True, data_only=True)
        try:
            sheet = book[book.sheetnames[0]]
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
        finally:
            book.close()
        return _parse_table_rows(rows, "xlsx", default_product)

    raw_text = p.read_text(encoding="utf-8-sig")
    return _parse_plain_text(raw_text, default_product)


def analyze(parsed: dict[str, Any], top_quotes: int = 5) -> dict[str, Any]:
    seen_keys: set[str] = set()
    unique_items: list[dict[str, Any]] = []
    duplicated = 0

    for item in parsed["items"]:
        key = dedup_key(item.get("product", ""), item["content"])
        if key in seen_keys:
            duplicated += 1
            continue
        seen_keys.add(key)
        final_sent, text_sent, conflict = judge(item["content"], item.get("rating", 0))
        enriched = {
            **item,
            "dedup_key": key,
            "sentiment": final_sent,
            "text_sentiment": text_sent,
            "rating_text_conflict": conflict,
        }
        unique_items.append(enriched)

    total_valid = len(unique_items)
    sent_counter = Counter(it["sentiment"] for it in unique_items)
    by_product: dict[str, Counter] = defaultdict(Counter)
    risk_hits: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unclassified_negatives: list[dict[str, Any]] = []
    opportunity_hits: dict[str, list[dict[str, Any]]] = defaultdict(list)
    conflicts: list[dict[str, Any]] = []

    for it in unique_items:
        prod = it.get("product") or "未指定商品"
        by_product[prod][it["sentiment"]] += 1

        if it["rating_text_conflict"]:
            conflicts.append(
                {
                    "row_no": it["row_no"],
                    "rating": it["rating"],
                    "text_sentiment": it["text_sentiment"],
                    "final_sentiment": it["sentiment"],
                    "content": it["content"],
                }
            )

        if it["sentiment"] == "负向":
            matched_any = False
            for dim, keywords in RISK_DIMENSIONS.items():
                if any(kw in it["content"] for kw in keywords):
                    risk_hits[dim].append(it)
                    matched_any = True
            if not matched_any:
                unclassified_negatives.append(it)

        for sig, keywords in OPPORTUNITY_SIGNALS.items():
            if any(kw in it["content"] for kw in keywords):
                opportunity_hits[sig].append(it)

    def _pct(n: int) -> float:
        return round((n / total_valid) * 100, 1) if total_valid else 0.0

    def _quote(it: dict[str, Any]) -> dict[str, Any]:
        return {
            "row_no": it["row_no"],
            "rating": it["rating"],
            "product": it.get("product") or "",
            "content": it["content"],
        }

    risk_clusters = sorted(
        [
            {
                "dimension": dim,
                "count": len(rows),
                "share_of_negative_pct": round(len(rows) / max(sent_counter["负向"], 1) * 100, 1),
                "quotes": [_quote(r) for r in rows[:top_quotes]],
            }
            for dim, rows in risk_hits.items()
        ],
        key=lambda x: -x["count"],
    )

    opportunities = sorted(
        [
            {
                "signal": sig,
                "count": len(rows),
                "quotes": [_quote(r) for r in rows[:top_quotes]],
            }
            for sig, rows in opportunity_hits.items()
        ],
        key=lambda x: -x["count"],
    )

    product_breakdown = [
        {
            "product": prod,
            "total": sum(c.values()),
            "positive": c["正向"],
            "neutral": c["中性"],
            "negative": c["负向"],
            "negative_rate_pct": round(c["负向"] / max(sum(c.values()), 1) * 100, 1),
        }
        for prod, c in sorted(by_product.items(), key=lambda kv: -sum(kv[1].values()))
    ]

    return {
        "status": "ok",
        "source_type": parsed["source_type"],
        "data_quality": {
            "total_rows": parsed["total_rows"],
            "blank_rows": parsed["blank_rows"],
            "skipped_short": parsed["skipped_short"],
            "duplicated_removed": duplicated,
            "valid_unique": total_valid,
            "mapping": parsed["mapping"],
            "warnings": parsed["warnings"],
        },
        "sentiment_summary": {
            "positive": sent_counter["正向"],
            "positive_pct": _pct(sent_counter["正向"]),
            "neutral": sent_counter["中性"],
            "neutral_pct": _pct(sent_counter["中性"]),
            "negative": sent_counter["负向"],
            "negative_pct": _pct(sent_counter["负向"]),
        },
        "product_breakdown": product_breakdown,
        "risk_clusters": risk_clusters,
        "unclassified_negatives": [_quote(r) for r in unclassified_negatives[:top_quotes]],
        "opportunity_signals": opportunities,
        "rating_text_conflicts": conflicts[:top_quotes],
    }


def render_markdown(report: dict[str, Any]) -> str:
    dq = report["data_quality"]
    ss = report["sentiment_summary"]
    lines = [
        "# 电商评论舆情与商机风险简报（脚本精确统计）",
        "",
        "## 1. 数据清洗与口径说明",
        f"- 原始非空行数：**{dq['total_rows']}**（有效去重后：**{dq['valid_unique']}**，幂等去重移除：**{dq['duplicated_removed']}**，少于 4 字跳过：**{dq['skipped_short']}**）",
    ]
    for w in dq.get("warnings", []):
        lines.append(f"- 提示：{w}")

    lines += [
        "",
        "## 2. 情感分布概览",
        f"- 正向：**{ss['positive']} 条（{ss['positive_pct']}%）** | 中性：**{ss['neutral']} 条（{ss['neutral_pct']}%）** | 负向：**{ss['negative']} 条（{ss['negative_pct']}%）**",
        "",
        "## 3. 核心风险信号（负向痛点聚类）",
    ]
    if not report["risk_clusters"]:
        lines.append("- 未命中预设负向风险维度。")
    else:
        for rc in report["risk_clusters"]:
            lines.append(f"### {rc['dimension']}（{rc['count']} 条，占负向 {rc['share_of_negative_pct']}%）")
            for q in rc["quotes"]:
                star = f"{q['rating']}星" if q["rating"] else "未评分"
                lines.append(f"- `[#行{q['row_no']} | {star}]` {q['content']}")

    lines += ["", "## 4. 潜在商机与正面口碑信号"]
    if not report["opportunity_signals"]:
        lines.append("- 暂无显著商机关键词命中。")
    else:
        for op in report["opportunity_signals"]:
            lines.append(f"### {op['signal']}（{op['count']} 条）")
            for q in op["quotes"]:
                lines.append(f"- `[#行{q['row_no']}]` {q['content']}")

    if report["rating_text_conflicts"]:
        lines += ["", "## 5. 待人工复核（星级与正文情绪矛盾）"]
        for c in report["rating_text_conflicts"]:
            lines.append(
                f"- `[#行{c['row_no']} | {c['rating']}星但正文偏{c['text_sentiment']}]` {c['content']}"
            )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic e-commerce review cleaner & opinion intelligence analyzer."
    )
    parser.add_argument(
        "--input", "-i", required=True, help="Path to .txt/.csv/.tsv/.xlsx file, or '-' for stdin"
    )
    parser.add_argument("--product", "-p", default="", help="Default product name if column is absent")
    parser.add_argument("--format", "-f", choices=("json", "md"), default="json", help="Output format")
    parser.add_argument("--top-quotes", type=int, default=5, help="Max verbatim quotes per cluster")
    args = parser.parse_args()

    # Ensure UTF-8 stdin/stdout on Windows consoles and pipes
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        parsed = load_input(args.input, args.product)
        report = analyze(parsed, top_quotes=args.top_quotes)
    except Exception as exc:  # noqa: BLE001
        err = {"status": "error", "error": str(exc)}
        print(json.dumps(err, ensure_ascii=False, indent=2))
        return 1

    if args.format == "md":
        print(render_markdown(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
