"""Automated regression tests for ecommerce-opinion-brief and ad-compliance-gate CLI scripts."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPINION_SCRIPT = ROOT / "skills" / "ecommerce-opinion-brief" / "scripts" / "analyze_opinions.py"
COMPLIANCE_SCRIPT = ROOT / "skills" / "ad-compliance-gate" / "scripts" / "check_compliance.py"


def run_cli(script: Path, *args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        input=stdin_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )


class TestOpinionBriefSkill(unittest.TestCase):
    def test_sample_txt_dedup_skip_and_rating_prefix(self):
        sample = ROOT / "skills" / "ecommerce-opinion-brief" / "examples" / "sample_reviews.txt"
        proc = run_cli(OPINION_SCRIPT, "--input", str(sample), "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "ok")
        dq = data["data_quality"]
        self.assertEqual(dq["total_rows"], 9)
        self.assertEqual(dq["skipped_short"], 1)  # "好" (< 4 chars)
        self.assertEqual(dq["duplicated_removed"], 1)  # duplicate row 6
        self.assertEqual(dq["valid_unique"], 7)

        # Row 2 ("5分 包装破损严重...") must be flagged as rating-text conflict and kept negative
        conflicts = data["rating_text_conflicts"]
        self.assertTrue(any(c["row_no"] == 2 and c["rating"] == 5 for c in conflicts))
        # Packaging/logistics cluster must exist
        dims = {c["dimension"] for c in data["risk_clusters"]}
        self.assertIn("包装与物流履约", dims)

    def test_sample_csv_alias_mapping(self):
        sample = ROOT / "skills" / "ecommerce-opinion-brief" / "examples" / "sample_reviews.csv"
        proc = run_cli(OPINION_SCRIPT, "--input", str(sample), "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["data_quality"]["valid_unique"], 4)
        self.assertEqual(data["data_quality"]["duplicated_removed"], 1)
        self.assertEqual(data["data_quality"]["skipped_short"], 1)
        self.assertIn("评价内容", data["data_quality"]["mapping"].values())

    def test_negation_flipping_and_longest_match(self):
        # 1) "不好用" (longest match) + "失望" => negative
        # 2) "非常划算又好用" must NOT be negated by "非" in "非常" => positive
        # 3) "没有异味也不漏水" flips neg -> pos => positive
        text = "质量很不好用，彻底失望\n这款杯子非常划算又好用\n收到没有异味，完全不失望"
        proc = run_cli(OPINION_SCRIPT, "--input", "-", "--format", "json", stdin_text=text)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["sentiment_summary"]["negative"], 1)
        self.assertEqual(data["sentiment_summary"]["positive"], 2)

    def test_markdown_output(self):
        sample = ROOT / "skills" / "ecommerce-opinion-brief" / "examples" / "sample_reviews.csv"
        proc = run_cli(OPINION_SCRIPT, "--input", str(sample), "--format", "md")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("# 电商评论舆情与商机风险简报", proc.stdout)
        self.assertIn("包装与物流履约", proc.stdout)


class TestAdComplianceGateSkill(unittest.TestCase):
    def test_false_positive_protection_passes_specs_and_ordinals(self):
        clean_copy = (
            "升级第一代锁温杯盖，第一感觉很稳，最大承重 150 公斤，最高功率 1200W。\n"
            "售价 129 元，今日推荐给户外爱好者。"
        )
        proc = run_cli(
            COMPLIANCE_SCRIPT,
            "--mode", "copy",
            "--text", clean_copy,
            "--facts", "售价 129 元，静态承重 150 公斤",
            "--format", "json",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "pass")
        self.assertFalse(data["blocked"])
        self.assertEqual(data["findings"], [])

    def test_false_negative_protection_excludes_measure_units_from_dates(self):
        # "2.1 公斤" in facts must NOT be misread as "Feb 1" promo period!
        promo_copy = "限时特价 129 元，户外便携好物。"
        proc = run_cli(
            COMPLIANCE_SCRIPT,
            "--mode", "copy",
            "--text", promo_copy,
            "--facts", "售价 129 元，净重 2.1 公斤",
            "--format", "json",
        )
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "warn")
        self.assertFalse(data["summary"]["fact_has_period"])
        self.assertTrue(any("活动起止日期" in f["problem"] for f in data["findings"]))

    def test_sample_copy_blocks_superlative_and_price_mismatch(self):
        sample = ROOT / "skills" / "ad-compliance-gate" / "examples" / "sample_copy.txt"
        proc = run_cli(
            COMPLIANCE_SCRIPT,
            "--mode", "copy",
            "--input", str(sample),
            "--facts", "售价 129 元，重量 2.1 公斤",
            "--format", "json",
        )
        self.assertEqual(proc.returncode, 2)  # exit code 2 means blocked
        data = json.loads(proc.stdout)
        self.assertTrue(data["blocked"])
        problems = " | ".join(f["problem"] for f in data["findings"])
        self.assertIn("全网最便宜", problems)
        self.assertIn("99 元与 facts 核定价格不一致", problems)
        # Line 1 ("第一感觉", "最大承重") must NOT be flagged
        self.assertFalse(any(f["where"] == "第1行" for f in data["findings"]))

    def test_sample_storyboard_blocks_price_superlative_and_missing_coupon(self):
        sample = ROOT / "skills" / "ad-compliance-gate" / "examples" / "sample_storyboard.json"
        proc = run_cli(
            COMPLIANCE_SCRIPT,
            "--mode", "storyboard",
            "--input", str(sample),
            "--format", "json",
        )
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        self.assertTrue(data["blocked"])
        problems = " | ".join(f["problem"] for f in data["findings"])
        self.assertIn("全网最便宜", problems)
        self.assertIn("39 元与 facts 核定价格不一致", problems)
        self.assertIn("未写明领券条件", problems)
        # Shot 1 ("第一代", "最大容量", "第一感觉") must NOT have any findings
        self.assertFalse(any(f["where"].startswith("镜1") for f in data["findings"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
