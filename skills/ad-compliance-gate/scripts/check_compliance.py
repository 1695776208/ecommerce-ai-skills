#!/usr/bin/env python3
"""Deterministic China Advertising Law, promo-period, price-fact, and storyboard compliance gate.

100% Python 3.9+ standard library (zero third-party dependencies).
Exit codes:
  0 -> pass or warn (no blocking findings)
  2 -> blocked (one or more level='block' findings)
  1 -> invalid input / runtime error
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Promotional triggers: require an explicit campaign date range
PROMO_RE = re.compile(
    r"限时|半价|第二[杯件份]|\d(?:\.\d)?折|买.送|满\d+减|立减|直降|秒杀|活动价|特价"
    r"|今日(?!精选|推荐|更新|头条|话题|看点|新闻|快讯|歌单|书单|概览|新增|转化|待办|任务|日程|数据)"
    r"|倒计时|手慢无|秒空|抢完即止|最后\d+[件个份套]"
)

# China Advertising Law Art. 9 prohibited superlatives
LIMIT_WORDS = sorted(
    [
        "国家级", "最高级", "最佳", "最好", "最优", "最强", "唯一", "独家", "首创", "首个",
        "顶级", "极致", "绝无仅有", "史无前例",
        "万能", "全国第一", "世界第一", "销量第一", "第一品牌", "全网最低", "全网第一", "全网最便宜",
        "最轻", "最稳", "最省", "最便宜", "最划算", "最实惠", "最值得", "最推荐",
        "最耐用", "最舒服", "最舒适", "最省心", "最惊喜", "最受欢迎", "最热销",
    ],
    key=len,
    reverse=True,
)

# False-positive guard 1: legitimate physical/technical spec nouns after 最大/最高/最低/最小/最快
_SPEC_NOUN = (
    r"(?:音量|承重|功率|容量|尺寸|速度|续航|输出|亮度|温度|深度|长度|宽度|高度|"
    r"负载|压力|转速|帧率|码率|水流|风量|转速|重量|厚度|倍率)"
)
_LIMIT_WITH_SPEC = r"(?:最大|最高|最低|最小|最快)(?!(?:" + _SPEC_NOUN + r"))"

# False-positive guard 2: legitimate ordinals after 第一 (第一步 / 第一代 / 第一感觉 / 第一时间)
_ORDINAL_TAIL = (
    "步次批名轮个章节天周月年季届期页排行段句字位张条只片集幕场秒分"
    "感印眼时反口回层手线件款代部"
)

LIMIT_RE = re.compile(
    "|".join(re.escape(w) for w in LIMIT_WORDS)
    + r"|"
    + _LIMIT_WITH_SPEC
    + r"|第一(?!["
    + _ORDINAL_TAIL
    + r"])"
)

PRICE_RE = re.compile(r"(?:¥|￥)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*元")

# False-negative guard: exclude physical units so "2.1 公斤" / "1.7 秒" are never treated as dates
_MEASURE_UNIT = (
    r"(?:公斤|千克|kg|KG|克|g|米|m|厘米|cm|毫米|mm|寸|英寸|小时|分钟|秒|s|升|毫升|ml|mL|元|件|个|包|条|支|瓶|瓦|W|V|斤|度|℃)"
)
DATE_RANGE_RE = re.compile(
    r"\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号]?)?"
    r"|(?<!\d)(\d{1,2})\s*[/-]\s*(\d{1,2})(?!\s*" + _MEASURE_UNIT + r")"
    r"|(?<!\d)(\d{1,2})\s*\.\s*(\d{1,2})(?!\s*" + _MEASURE_UNIT + r")"
    r"|即日起|长期有效|活动期间"
)


def _finding(level: str, where: str, problem: str, fix: str, field: str = "", match: str = "") -> dict[str, str]:
    return {
        "level": level,
        "where": where,
        "field": field,
        "match": match,
        "problem": problem,
        "fix": fix,
    }


def _extract_prices(text: str) -> list[float]:
    values: list[float] = []
    for m in PRICE_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        if raw:
            values.append(float(raw))
    return values


def _shot_texts(shot: dict[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key in ("caption", "narration", "visual"):
        val = str(shot.get(key) or "").strip()
        if val:
            out.append((key, val))
    return out


def normalize_shots(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    cursor = 0.0
    for i, s in enumerate(sorted(shots, key=lambda x: int(x.get("seq", 0)))):
        duration = max(float(s.get("duration") or 0), 0.1)
        start = s.get("start")
        start = float(start) if start is not None else cursor
        result.append(
            {
                **s,
                "seq": int(s.get("seq", i)),
                "start": round(start, 1),
                "duration": round(duration, 1),
                "type": s.get("type") or s.get("shot_type") or "image",
                "params": s.get("params") or {},
            }
        )
        cursor = start + duration
    return result


def _check_text_block(
    where: str,
    field: str,
    text: str,
    fact_prices: set[float],
    fact_has_period: bool,
    emit,
) -> None:
    # 1. Advertising Law superlatives (find all occurrences)
    for m in LIMIT_RE.finditer(text):
        word = m.group(0)
        emit(
            "block",
            where,
            f"「{word}」属广告法极限词，禁止直接使用",
            "改为可证明的客观数据或温和表述（如「店内热销」「实测承重 150kg」），或删除该词",
            field,
            word,
        )

    # 2. Promo words must be paired with an explicit activity date range
    pm = PROMO_RE.search(text)
    if pm and not fact_has_period and not DATE_RANGE_RE.search(text) and "活动期" not in text:
        emit(
            "warn",
            where,
            f"命中促销词「{pm.group(0)}」，但文案和事实依据中均未写明活动起止日期",
            "补充明确活动期（如「即日起至 12 月 31 日」），或删去促销措辞",
            field,
            pm.group(0),
        )

    # 3. Price strict consistency against authoritative facts
    for price in _extract_prices(text):
        rp = round(price, 2)
        if not fact_prices:
            emit(
                "block",
                where,
                f"文案出现价格 {price:g} 元，但 facts 中未提供任何价格依据",
                "先在 facts 中补充真实价格原话，或删除未经核实的价格数字",
                field,
                f"{price:g}元",
            )
        elif rp not in fact_prices:
            emit(
                "block",
                where,
                f"文案价格 {price:g} 元与 facts 核定价格不一致（核定价格：{sorted(fact_prices)}）",
                "改为 facts 中的真实核定价格，严禁虚构原价或到手价",
                field,
                f"{price:g}元",
            )


def validate_copy(text: str, facts_text: str = "") -> dict[str, Any]:
    fact_prices = {round(v, 2) for v in _extract_prices(facts_text)}
    fact_has_period = bool(DATE_RANGE_RE.search(facts_text or ""))
    findings: list[dict[str, str]] = []
    seen: set[str] = set()

    def emit(level: str, where: str, problem: str, fix: str, field: str = "", match: str = "") -> None:
        key = f"{where}|{problem}"
        if key in seen:
            return
        seen.add(key)
        findings.append(_finding(level, where, problem, fix, field, match))

    lines = (text or "").splitlines()
    if not any(line.strip() for line in lines):
        emit("block", "整篇文案", "文案内容为空，无法校验", "请提供待检查的营销文案")
    else:
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            _check_text_block(f"第{idx}行", "copy", stripped, fact_prices, fact_has_period, emit)

    return _build_report("copy", findings, sorted(fact_prices), fact_has_period)


def validate_storyboard(storyboard: dict[str, Any]) -> dict[str, Any]:
    raw_facts = storyboard.get("facts") or []
    fact_chunks: list[str] = []
    for f in raw_facts:
        if isinstance(f, dict):
            fact_chunks.append(str(f.get("text", "")))
        elif isinstance(f, str):
            fact_chunks.append(f)
    fact_text = " ".join(fact_chunks)
    fact_prices = {round(v, 2) for v in _extract_prices(fact_text)}
    fact_has_period = bool(DATE_RANGE_RE.search(fact_text))

    shots = normalize_shots(storyboard.get("shots") or [])
    findings: list[dict[str, str]] = []
    seen: set[str] = set()

    def emit(level: str, where: str, problem: str, fix: str, field: str = "", match: str = "") -> None:
        key = f"{where}|{problem}"
        if key in seen:
            return
        seen.add(key)
        findings.append(_finding(level, where, problem, fix, field, match))

    for idx, shot in enumerate(shots):
        where = f"镜{idx + 1}({shot['type']})"

        # Duration bounds
        if shot["duration"] < 0.8:
            emit("block", where, f"时长 {shot['duration']}s 过短，无法容纳正常口播", "将 duration 调至 ≥1.5s 或合并镜头", "duration")
        elif shot["duration"] > 15:
            emit("warn", where, f"时长 {shot['duration']}s 过长，观众易流失", "拆分为 2–3 个镜头，单镜建议 2–6s", "duration")

        # Missing narration
        if not str(shot.get("narration") or "").strip():
            emit("warn", where, "该镜缺少口播文案，出片时该段无配音", "补写一句简洁口播文案", "narration")

        # Text compliance checks
        for field, text in _shot_texts(shot):
            _check_text_block(where, field, text, fact_prices, fact_has_period, emit)

        # Price card coupon condition guard
        if shot["type"] == "priceCard":
            items = (shot.get("params") or {}).get("items") or []
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and not item.get("conditions") and "券" in fact_text:
                        emit(
                            "block",
                            where,
                            f"价格卡「{item.get('name', '')}」未写明领券条件，但 facts 注明价格需领券",
                            "在 params.items[].conditions 中写明领券门槛与条件",
                            "params",
                        )

    if not shots:
        emit("block", "整片", "分镜为空，没有任何镜头", "至少添加 1 个有效镜头")
    else:
        total = round(sum(s["duration"] for s in shots), 1)
        if total > 60:
            emit("block", "整片", f"总时长 {total}s 超过 60s 上限", "精简镜头或压缩口播至 35s–60s 内", "duration")
        elif total > 35:
            emit("warn", "整片", f"总时长 {total}s 超过 35s，短视频完播率易下滑", "建议精简非核心镜头，将总时长压至 35s 内", "duration")

        if not any(str(s.get("narration") or "").strip() for s in shots):
            emit("warn", "整片", "所有镜头均无口播文案，成片将完全静音", "至少为核心镜头补充口播文案", "narration")

    return _build_report("storyboard", findings, sorted(fact_prices), fact_has_period)


def _build_report(
    mode: str,
    findings: list[dict[str, str]],
    fact_prices: list[float],
    fact_has_period: bool,
) -> dict[str, Any]:
    block_count = sum(1 for f in findings if f["level"] == "block")
    warn_count = sum(1 for f in findings if f["level"] == "warn")
    blocked = block_count > 0
    status = "block" if blocked else ("warn" if warn_count > 0 else "pass")
    return {
        "mode": mode,
        "status": status,
        "blocked": blocked,
        "summary": {
            "block": block_count,
            "warn": warn_count,
            "total": len(findings),
            "fact_prices": fact_prices,
            "fact_has_period": fact_has_period,
        },
        "findings": findings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    badge = {"block": "🚫 拦截（禁止发布/出片）", "warn": "⚠️ 警告（需人工确认）", "pass": "✅ 通过"}[report["status"]]
    lines = [
        f"# 合规门禁检查报告 — {badge}",
        "",
        f"- 模式：`{report['mode']}` | 拦截项（block）：**{s['block']}** | 提醒项（warn）：**{s['warn']}**",
        f"- 已识别事实价格：`{s['fact_prices']}` | 事实含活动期：`{'是' if s['fact_has_period'] else '否'}`",
        "",
    ]
    if not report["findings"]:
        lines.append("未发现违规或提醒项，可以进入下一步发布或渲染。")
        return "\n".join(lines)

    lines.append("| 级别 | 位置 | 问题说明 | 修改建议 |")
    lines.append("| :---: | :--- | :--- | :--- |")
    for f in report["findings"]:
        lv = "🚫 BLOCK" if f["level"] == "block" else "⚠️ WARN"
        lines.append(f"| {lv} | {f['where']} | {f['problem']} | {f['fix']} |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic China Advertising Law & price-fact compliance gate."
    )
    parser.add_argument("--mode", "-m", choices=("copy", "storyboard"), default="copy")
    parser.add_argument("--input", "-i", help="Input file path (.txt or .json), or '-' for stdin")
    parser.add_argument("--text", "-t", help="Inline copy text (for --mode copy)")
    parser.add_argument("--facts", default="", help="Inline authoritative product facts (for --mode copy)")
    parser.add_argument("--facts-file", default="", help="File containing authoritative facts (for --mode copy)")
    parser.add_argument("--format", "-f", choices=("json", "md"), default="json")
    args = parser.parse_args()

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        if args.mode == "storyboard":
            if not args.input:
                raise ValueError("--mode storyboard 需要通过 --input 指定分镜 JSON 文件或 '-'。")
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
            data = json.loads(raw)
            report = validate_storyboard(data)
        else:
            if args.text is not None:
                copy_text = args.text
            elif args.input == "-":
                copy_text = sys.stdin.read()
            elif args.input:
                copy_text = Path(args.input).read_text(encoding="utf-8-sig")
            else:
                raise ValueError("--mode copy 需要指定 --input 或 --text。")

            facts_text = args.facts
            if args.facts_file:
                facts_text += "\n" + Path(args.facts_file).read_text(encoding="utf-8-sig")
            report = validate_copy(copy_text, facts_text)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1

    if args.format == "md":
        print(render_markdown(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))

    return 2 if report["blocked"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
