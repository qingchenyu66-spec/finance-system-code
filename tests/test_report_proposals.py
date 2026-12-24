#!/usr/bin/env python3
"""P0 改口径：系统生成 → 会计确认 → 最终结果 闭环单测。"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from engine import report_engine, report_proposal_engine as pe


class ProposalLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="proposal-test-"))
        self.orig_dir, self.orig_ov = pe.PROPOSAL_DIR, pe.OVERRIDE_FILE
        pe.PROPOSAL_DIR = self.tmp / "proposals"
        pe.OVERRIDE_FILE = self.tmp / "overrides.json"
        pe.PROPOSAL_DIR.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        pe.PROPOSAL_DIR, pe.OVERRIDE_FILE = self.orig_dir, self.orig_ov

    def test_cutover_rejects_legacy_period(self):
        with self.assertRaises(ValueError):
            pe.generate("2026-09")

    def test_generate_confirm_reject_and_override(self):
        # 用 2026-10 真实 CRM + 钉钉快照生成
        doc = pe.generate("2026-10")
        for kind in pe.KINDS:
            self.assertEqual(doc["reports"][kind]["status"], "generated")
            self.assertTrue(doc["reports"][kind]["rows"])
            self.assertTrue(doc["reports"][kind]["columns"])
        # 人工兜底：项目经营第一行写入签约公司
        first = doc["reports"]["project"]["rows"][0]
        rid = pe.row_key("project", first, doc["reports"]["project"]["columns"])
        pe.set_override("2026-10", "project", rid, {"签约公司": "会计补录公司"}, "孙霞")
        self.assertEqual(pe.get("2026-10")["reports"]["project"]["rows"][0][5], "会计补录公司")
        # 重新生成应保留覆盖值
        pe.generate("2026-10", force=True)
        self.assertEqual(pe.get("2026-10")["reports"]["project"]["rows"][0][5], "会计补录公司")
        # 报表在 auto 下：未确认时为系统试算（11/12 月线下无数据）
        pe.generate("2026-11")
        r11 = report_engine.build("project", "2026-11")
        self.assertEqual(r11["view"], "proposal")
        self.assertEqual(r11["proposal_status"], "generated")
        # 确认 → 最终结果
        pe.confirm("2026-10", "project", "孙霞", "核对无误")
        rec = report_engine.build("project", "2026-10", "final")
        self.assertEqual(rec["view"], "final")
        self.assertEqual(rec["proposal_status"], "confirmed")
        self.assertEqual(rec["confirmed_by"], "孙霞")
        # 已确认默认不覆盖；force 才重新生成
        pe.generate("2026-10")
        self.assertEqual(pe.get("2026-10")["reports"]["project"]["status"], "confirmed")
        pe.generate("2026-10", force=True)
        self.assertEqual(pe.get("2026-10")["reports"]["project"]["status"], "generated")
        # 退回
        pe.reject("2026-10", "salary", "孙霞", "考勤待核对")
        self.assertEqual(pe.get("2026-10")["reports"]["salary"]["status"], "rejected")
        with self.assertRaises(ValueError):
            pe.confirm("2026-10", "salary", "孙霞")

    def test_period_visibility(self):
        for m in ("2026-10", "2026-11", "2026-12"):
            pe.generate(m)
        periods = report_engine.available_periods()
        for m in ("2026-10", "2026-11", "2026-12"):
            self.assertIn(m, periods)
            p = report_engine.build("project", m, "proposal")
            self.assertEqual(p["period"], m)
            self.assertGreater(p["total"], 0)


if __name__ == "__main__":
    unittest.main()
