import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.attendance_engine import calculate as calc_attendance
from engine.commission_engine import (ai_commission, outdoor_commission,
                                      overdue_reduction, performance_factor)
from engine import posting_engine as posting
from engine import employee_filter
from engine.rules_loader import load_rules
import server

RULES = load_rules()


class CommissionTests(unittest.TestCase):
    def test_outdoor_tier2_equals_policy_eight_percent(self):
        result = outdoor_commission(1228464.8205, RULES)
        self.assertAlmostEqual(result["base_commission"], 73707.89, places=2)
        self.assertAlmostEqual(result["tier2_additional"], 4569.30, places=2)
        self.assertAlmostEqual(result["total_commission"], 78277.19, places=2)
        self.assertAlmostEqual(result["effective_rate_on_tier2"], 0.08)

    def test_old_table_only_shows_additional_point(self):
        legacy_final = 4569.29641
        result = outdoor_commission(1228464.8205, RULES)
        self.assertAlmostEqual(result["tier2_additional"], legacy_final, places=2)

    def test_ai_four_rates(self):
        self.assertEqual(ai_commission(10000, "self", "direct", RULES)["rate"], 0.16)
        self.assertEqual(ai_commission(10000, "self", "agent", RULES)["rate"], 0.08)
        self.assertEqual(ai_commission(10000, "assigned", "direct", RULES)["rate"], 0.08)
        self.assertEqual(ai_commission(10000, "assigned", "agent", RULES)["rate"], 0.05)

    def test_performance_threshold_and_cap(self):
        self.assertFalse(performance_factor(60000, 125000, RULES)["eligible"])
        self.assertTrue(performance_factor(70000, 125000, RULES)["eligible"])
        self.assertEqual(performance_factor(200000, 125000, RULES)["performance_factor"], 1.0)

    def test_overdue_reduction(self):
        r = overdue_reduction(10000, 3, RULES)
        self.assertEqual(r["reduction"], 2000.0)
        self.assertEqual(r["net"], 8000.0)

    def test_october_commission_report_uses_monthly_confirmation(self):
        from engine import report_engine
        data = report_engine.build("commission", "2026-10")
        self.assertEqual(data["total"], 10)
        rows = {r[1]: r for r in data["rows"]}
        self.assertEqual(rows["赵荣榕"][3], 17000.0)   # 合同额，非全年累计 1566760
        self.assertEqual(rows["赵荣榕"][4], 0.0)       # 成本
        self.assertEqual(rows["赵荣榕"][7], 2720.0)    # 实发提成
        self.assertEqual(rows["菊成涵"][6], 2500.0)    # 绩效工资
        self.assertEqual(rows["郭永亮"][7], 7808.0)
        self.assertFalse(any("阶梯" in str(r[13]) for r in data["rows"]))
        self.assertIn("签字确认表实际数", data["warnings"][0])

    def test_full_importer_does_not_revert_october_commission(self):
        import csv
        import shutil
        import tempfile
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        sys.path.insert(0, str(scripts))
        import import_workflow as iw
        target = scripts.parent / "data" / "staging" / "commission_legacy.csv"
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            shutil.copy2(target, out / "commission_legacy.csv")
            iw.import_commission_legacy(Path("/Users/aidiya/Desktop/工作流"), out)
            with (out / "commission_legacy.csv").open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
        oct_rows = [r for r in rows if r.get("period") == "2026-10"]
        self.assertEqual(len(oct_rows), 10)
        self.assertTrue(all("阶梯" not in r["rule_mode"] for r in oct_rows))
        self.assertIn("安加沐", {r["sales"] for r in oct_rows})


class AttendanceTests(unittest.TestCase):
    def test_late_within_three_times_no_deduction(self):
        p = {"name": "测试", "late_times": 2, "late_minutes": 4, "missing_times": 2,
             "personal_leave": 0, "sick_leave": 0, "absent_days": 0,
             "required_days": 18, "actual_days": 18, "service_years": 3,
             "entry_date": "2023-02-22"}
        r = calc_attendance(p, RULES)
        self.assertEqual(r["deduction_days"], 0)
        self.assertEqual(r["hour_deductions"], 0)
        self.assertTrue(r["is_full_attendance"])
        self.assertEqual(r["full_attendance_bonus"], 100)

    def test_late_over_three_hours_is_one_absent_day(self):
        p = {"name": "测试", "late_times": 1, "late_minutes": 200, "missing_times": 0,
             "personal_leave": 0, "sick_leave": 0, "absent_days": 0,
             "required_days": 18, "actual_days": 17, "service_years": 3,
             "entry_date": "2023-02-22"}
        r = calc_attendance(p, RULES)
        self.assertEqual(r["absent_days"], 1.0)
        self.assertFalse(r["is_full_attendance"])

    def test_sick_leave_half_pay(self):
        p = {"name": "测试", "late_times": 0, "late_minutes": 0, "missing_times": 0,
             "personal_leave": 0, "sick_leave": 2, "absent_days": 0,
             "required_days": 18, "actual_days": 16, "service_years": 3,
             "entry_date": "2023-02-22"}
        r = calc_attendance(p, RULES)
        self.assertEqual(r["deduction_days"], 1.0)

    def test_annual_leave_proration(self):
        p = {"name": "测试", "late_times": 0, "late_minutes": 0, "missing_times": 0,
             "personal_leave": 0, "sick_leave": 0, "absent_days": 0,
             "required_days": 18, "actual_days": 18, "service_years": 12,
             "entry_date": "2014-05-04"}
        r = calc_attendance(p, RULES)
        self.assertEqual(r["annual_leave_entitlement"], 10.0)


class SalaryTests(unittest.TestCase):
    def test_daily_wage_basis(self):
        self.assertEqual(round(__import__('engine.salary_engine', fromlist=['daily_wage']).daily_wage(5700, RULES), 2), 262.07)

    def test_gross_declared_net(self):
        from engine.salary_engine import recalculate
        row = {
            "name": "测试", "company": "测试公司", "monthly_wage": 5700,
            "full_attendance_bonus": 0, "absent_deduction": 131.03,
            "sick_deduction": 65.52, "late_hour_deduction": 0, "travel_allowance": 0,
            "gross_pay": 5503.45, "other_deduction": 0, "finance_performance": 8000,
            "commission": 2720, "performance_bonus": 0, "social_insurance": 766.35,
            "housing_fund": 189, "individual_tax": 1027.94,
            "declared_wage": 16223.45, "net_pay": 14240.16,
        }
        r = recalculate(row, RULES)
        self.assertEqual(r["expected_gross"], 5503.45)
        self.assertEqual(r["declared_wage"], 16223.45)
        self.assertEqual(r["net_pay"], 14240.16)
        self.assertEqual(r["gross_diff"], 0.0)


class FinalizedRulesTests(unittest.TestCase):
    def test_personal_leave_over_limit_not_absent(self):
        person = {"name": "测试", "required_days": 21.75, "actual_days": 21.75,
                  "personal_leave": 12, "absent_days": 0}
        r = calc_attendance(person, RULES)
        self.assertEqual(r["absent_days"], 0.0)
        self.assertIn("事假超10天", r["notes"])

    def test_performance_reduction_capped(self):
        person = {"name": "测试", "required_days": 21.75, "actual_days": 21.75,
                  "absent_days": 1, "performance_cap": 500}
        r = calc_attendance(person, RULES, monthly_performance=4000)
        self.assertEqual(r["performance_reduction"], 500.0)

    def test_sick_leave_over_ten_days_uses_beijing_floor(self):
        """超10天病假按北京最低工资80%日额为支付下限（2032/21.75=93.43）。"""
        person = {"name": "测试", "required_days": 21.75, "actual_days": 11.75,
                  "sick_leave": 12, "absent_days": 0}
        r = calc_attendance(person, RULES, daily_salary=200.0)
        self.assertEqual(r["sick_pay_floor_daily"], 93.43)
        self.assertEqual(r["sick_excess_days"], 2.0)
        # 前10天按50%扣薪 = 10*100；超2天每天扣 200-93.43 = 106.57
        self.assertEqual(r["sick_excess_deduction"], 213.14)
        self.assertEqual(r["deduction_amount"], 1213.14)
        self.assertIn("北京最低工资80%下限", r["notes"])

    def test_payroll_gate_released(self):
        gate = RULES.get("unconfirmed_parameters", {})
        self.assertEqual(gate.get("gate"), "none")
        self.assertTrue(all(i.get("status") == "confirmed" for i in gate.get("items", [])))
        self.assertEqual(RULES["attendance"]["sick_leave"]["beijing_min_monthly_wage"], 2540)


class PostingTests(unittest.TestCase):
    def test_business_line_normalization(self):
        self.assertEqual(posting.norm_biz("AI"), "ai")
        self.assertEqual(posting.norm_biz("线上"), "online")
        self.assertEqual(posting.norm_biz("户外"), "outdoor")

    def test_period_fallback(self):
        self.assertEqual(posting.period_of("工资表", {"period": "2026-11"}), "2026-11")
        self.assertEqual(posting.period_of("合同大表", {"completed_month": "2026/11/03"}), "2026-11")

    def test_ledger_mapping_income_and_expense(self):
        entry = {"id": "T1", "kind": "银行流水"}
        income = posting._ledger_row(entry, {"date": "2026-11-05", "company": "测试公司",
                                             "income": "100", "expense": ""})
        self.assertEqual(income["income"], "100")
        self.assertEqual(income["expense"], "")
        cash = posting._ledger_row({"id": "T2", "kind": "现金收支"},
                                   {"date": "2026-11-06", "direction": "支", "amount": "50"})
        self.assertEqual(cash["expense"], "50")
        self.assertEqual(cash["income"], "")

    def test_contract_gross_auto_calculation(self):
        entry = {"id": "T3", "kind": "合同大表"}
        row = posting._contract_row(entry, {"contract_id": "X1", "total_amount": "100000",
                                            "cost_amount": "60000", "gross_profit": ""})
        self.assertEqual(row["gross_profit"], 40000.0)
        self.assertEqual(row["replace"], "是")

    def test_contract_row_derives_id_without_contract_no(self):
        """新模板无「合同编号」字段，id 不能为空串（否则波及替换逻辑）。"""
        entry = {"id": "T3b", "kind": "合同大表"}
        row = posting._contract_row(entry, {"project_name": "测试项目", "payee": "甲乙方",
                                            "received_month": "2026-11", "total_amount": "100"})
        self.assertTrue(row["id"])
        self.assertIn("测试项目", row["id"])
        self.assertEqual(row["source_ref"], "系统录入:T3b")

    def test_contract_id_unique_for_same_project_month(self):
        """同一项目同月多笔（媒体成本分批付款）必须各自成行，不能共用替换键。

        2026-12-11 实测：只用「项目|收款方|月份」时，「养固健在地化项目」一个月
        70 笔成本共用一个 id，过账按同键替换后只剩 1 行、丢 69 笔。
        """
        vals = {"project_name": "养固健在地化项目", "payee": "", "received_month": "2026-11",
                "cost_vendor": "资源方A", "cost_amount": "7000"}
        a = posting._contract_row({"id": "20261211-合同大表-0119", "kind": "合同大表"}, dict(vals))
        b = posting._contract_row({"id": "20261211-合同大表-0120", "kind": "合同大表"}, dict(vals))
        self.assertNotEqual(a["id"], b["id"])
        self.assertIn("20261211-合同大表-0119", a["id"])
        self.assertIn("20261211-合同大表-0120", b["id"])
        # 有合同编号时仍以合同编号为准（重复导入同一合同不会重复成行）
        c = posting._contract_row({"id": "X1", "kind": "合同大表"},
                                  {**vals, "contract_id": "20260105-1304A"})
        d = posting._contract_row({"id": "X2", "kind": "合同大表"},
                                  {**vals, "contract_id": "20260105-1304A"})
        self.assertEqual(c["id"], d["id"])
        self.assertEqual(c["id"], "20260105-1304A")

    def test_contract_derivations_follow_form_columns(self):
        """未回款/未付款/利润留空时按新表结构自动计算。"""
        entry = {"id": "T3c", "kind": "合同大表"}
        row = posting._contract_row(entry, {
            "project_name": "P1", "cost_vendor": "供应商A",
            "total_amount": "100000", "received": "30000",
            "cost_amount": "60000", "cost_paid": "20000",
            "unpaid": "", "unpaid_pay": "", "gross_profit": ""})
        self.assertEqual(row["unpaid"], 70000.0)
        self.assertEqual(row["unpaid_pay"], 40000.0)
        self.assertEqual(row["gross_profit"], 40000.0)
        self.assertEqual(row["cost_total"], 60000.0)
        self.assertEqual(row["cost_vendor"], "供应商A")

    def test_empty_replace_key_never_wipes_base_rows(self):
        """派生文件里出现空 id 时，原始大表不得被整体过滤掉。"""
        from pathlib import Path
        import shutil
        tmp = Path(tempfile.mkdtemp())
        try:
            staging = tmp / "staging"; derived = tmp / "derived"
            staging.mkdir(); derived.mkdir()
            # 原始大表：有数据、无 id 列（与真实 contract.csv 一致）
            # base_dir 传入时 contract.csv 会映射到 contract_draft.csv
            with (staging / "contract_draft.csv").open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["project_name", "total_amount"])
                w.writeheader()
                for i in range(5):
                    w.writerow({"project_name": f"P{i}", "total_amount": "100"})
            # 派生文件：一条 id 为空、replace=是 的补录行
            with (derived / "contract_entries.csv").open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["id", "replace", "project_name"])
                w.writeheader()
                w.writerow({"id": "", "replace": "是", "project_name": "补录"})
            old_derived = posting.DERIVED
            posting.DERIVED = derived
            try:
                rows = posting.combined_rows("contract.csv", base_dir=staging, all_years=True)
            finally:
                posting.DERIVED = old_derived
            names = [r["project_name"] for r in rows]
            for i in range(5):
                self.assertIn(f"P{i}", names)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_salary_declared_reversed_from_net(self):
        entry = {"id": "T4", "kind": "工资表"}
        row = posting._salary_row(entry, {"period": "2026-11", "name": "测试",
                                          "monthly_wage": "10000", "performance": "2000",
                                          "social_insurance": "1000", "net_pay": "11000"})
        self.assertEqual(row["declared_wage"], 12000.0)
        self.assertEqual(row["net_pay"], 11000.0)

    def test_required_template_fields_upgraded(self):
        manifest = posting.load_manifest() if hasattr(posting, "load_manifest") else None
        from engine.entry_engine import load_manifest
        data = manifest or load_manifest()
        contract_keys = {c["key"] for c in data["合同大表"]["columns"]}
        salary_keys = {c["key"] for c in data["工资表"]["columns"]}
        self.assertTrue({"total_amount", "gross_profit", "biz_line"}.issubset(contract_keys))
        self.assertIn("period", salary_keys)


class EmployeeFilterTests(unittest.TestCase):
    def test_resigned_marker_is_excluded(self):
        self.assertTrue(employee_filter.is_inactive({"name": "丁晖远（离职）"}))
        self.assertFalse(employee_filter.is_inactive({"name": "董事长"}))

    def test_salary_name_without_marker_is_excluded(self):
        active, excluded = employee_filter.split_rows([
            {"name": "丁晖远"}, {"name": "孙霞"}, {"name": "张宇宁"},
            {"name": "韩鑫焱"}, {"name": "韩鑫炎"},
        ])
        self.assertEqual([r["name"] for r in active], ["孙霞"])
        self.assertEqual(len(excluded), 4)

    def test_attendance_has_both_day_fields(self):
        path = Path(__file__).resolve().parent.parent / "data/staging/dingtalk_api_2026-10.csv"
        with path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            row = next(reader)
        self.assertIn("attendance_days", row)
        self.assertIn("actual_days", row)
        self.assertTrue(row["attendance_days"])
        self.assertTrue(row["actual_days"])

    def test_status_by_month(self):
        row = {"name": "丁晖远（离职）"}
        self.assertEqual(employee_filter.employee_status(row, "2026-09"), "active")
        self.assertEqual(employee_filter.employee_status(row, "2026-10"), "last_month")
        self.assertEqual(employee_filter.employee_status(row, "2026-11"), "inactive")

    def test_commission_sales_alias_is_same_person(self):
        # 工资表用「安忠厚」，提成确认表用「安加沐」，用户确认同一人。
        self.assertEqual(employee_filter.canonical_name("安加沐"), "安忠厚")
        row = {"sales": "安加沐"}
        self.assertEqual(employee_filter.employee_status(row, "2026-10"), "active")
        self.assertEqual(employee_filter.employee_status(row, "2026-11"), "last_month")
        self.assertEqual(employee_filter.employee_status(row, "2026-12"), "inactive")
        # 提成表只有 sales 字段时，离职状态也能识别。
        self.assertEqual(employee_filter.employee_status({"sales": "韩鑫炎"}, "2026-10"), "last_month")


class DingtalkDifferenceTests(unittest.TestCase):
    def test_october_keeps_last_month_and_marks_it(self):
        data = server.dingtalk_differences("2026-10")
        self.assertEqual(data["status"], "ok")
        # 应出勤口径统一后，原9条应出勤差异消除，剩3条加班差异 + 1条请假异常
        self.assertEqual(data["difference_count"], 3)
        self.assertEqual(data["excluded_count"], 0)
        self.assertEqual(data["last_month_count"], 3)
        # 差异项均为加班字段，不含已签认的应出勤口径差异
        fields = {x.get("field") for x in data["items"] if x.get("type") == "差异"}
        self.assertTrue(fields <= {"overtime_weekend", "overtime_workday"})

    def test_october_unified_workdays_and_department_mark(self):
        """10月月表应出勤全公司统一为18，离职当月3人标红。"""
        data = server.dingtalk_month("2026-10") if hasattr(server, "dingtalk_month") else None
        # 通过底层CSV验证统一工作日
        path = Path(__file__).resolve().parent.parent / "data/staging/att_dingtalk.csv"
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual({r["attendance_days"] for r in rows}, {"18"})
        for r in rows:
            if r["name"] in ("丁晖远（离职）", "张宇宁（离职）", "韩鑫焱"):
                self.assertEqual(employee_filter.employee_status(r, "2026-10"), "last_month")

    def test_november_resigned_five_marked(self):
        """11月5名离职人员标红，10月3人已剔除。"""
        for name in ("范迪", "安忠厚", "李宇辉", "赵荣榕", "辛光华"):
            self.assertEqual(employee_filter.employee_status({"name": name}, "2026-11"), "last_month")
        for name in ("丁晖远", "张宇宁", "韩鑫焱"):
            self.assertEqual(employee_filter.employee_status({"name": name}, "2026-11"), "inactive")

    def test_months_without_issue_are_empty(self):
        for period in ("2026-05", "2026-09", "2026-11"):
            data = server.dingtalk_differences(period)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["items"], [])

    def test_november_raw_is_complete_but_display_excludes_resigned(self):
        path = Path(__file__).resolve().parent.parent / "data/staging/dingtalk_api_2026-11.csv"
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 26)  # 原始抓取完整留档：签字版24人 + 2名11月新入职
        shown = employee_filter.annotate_rows(employee_filter.active_rows(rows, "2026-11"), "2026-11")
        self.assertEqual(len(shown), 23)  # 18在职(含2名新员工) + 5名离职当月标红
        names = [r["name"] for r in shown]
        self.assertTrue({"孙柯楠", "董彬彬"}.issubset(set(names)))  # 新员工必须被抓到
        self.assertFalse(any(n in ("丁晖远", "张宇宁", "韩鑫焱", "韩鑫炎") for n in names))

    def test_new_employees_not_present_before_join_month(self):
        root = Path(__file__).resolve().parent.parent
        with (root / "data/staging/dingtalk_api_2026-10.csv").open(
                encoding="utf-8-sig", newline="") as fh:
            oct_rows = list(csv.DictReader(fh))
        self.assertFalse(any(r["name"] in ("孙柯楠", "董彬彬") for r in oct_rows))
        for name in ("孙柯楠", "董彬彬"):
            self.assertEqual(employee_filter.employee_status({"name": name}, "2026-11"), "active")

    def test_status_column_uses_actual_status(self):
        from engine import report_engine
        data = report_engine.payroll_detail("2026-10")
        idx = data["salary"]["columns"].index("在职状态")
        values = {row[idx] for row in data["salary"]["rows"]}
        self.assertEqual(values, {"在职", "离职"})

    def test_january_attendance_imported_from_offline_export(self):
        """1–4 月已从钉钉后台导出离线导入，状态应为可查而非 unavailable。"""
        import csv
        root = Path(__file__).resolve().parent.parent
        for m in (1, 2, 3, 4):
            path = root / f"data/staging/dingtalk_api_2026-{m:02d}.csv"
            self.assertTrue(path.exists(), f"缺少 {path.name}")
            with path.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertGreater(len(rows), 0)
            self.assertTrue(all(r.get("attendance_days") for r in rows))
        data = server.dingtalk_differences("2026-01")
        self.assertEqual(data["status"], "ok")


class AttendanceOverrideTests(unittest.TestCase):
    """财务拍板的特殊口径：原始钉钉数据不动，只在生效层覆盖。"""

    def test_sunkenan_november_counts_as_full_attendance(self):
        from engine.attendance_override import apply, summary
        root = Path(__file__).resolve().parent.parent
        with (root / "data/staging/dingtalk_api_2026-11.csv").open(
                encoding="utf-8-sig", newline="") as fh:
            raw = [r for r in csv.DictReader(fh) if r["name"] == "孙柯楠"]
        self.assertEqual(len(raw), 1)
        self.assertEqual(float(raw[0]["absent_days"]), 16.0)  # 原始值保留
        applied = apply(raw, "2026-11")[0]
        self.assertEqual(applied["absent_days"], 0)
        self.assertEqual(applied["actual_days"], 21)
        self.assertEqual(applied["attendance_days"], 21)
        self.assertEqual(applied["_override_tag"], "居家办公·按全勤")
        result = calc_attendance(applied, load_rules(), daily_salary=300, monthly_performance=1000)
        self.assertTrue(result["is_full_attendance"])
        self.assertEqual(result["deduction_amount"], 0.0)
        self.assertEqual(result["full_attendance_bonus"], 100)
        self.assertIn("居家办公", summary("2026-11")[0]["reason"])

    def test_override_does_not_leak_to_other_months_or_people(self):
        from engine.attendance_override import apply
        row = {"name": "孙柯楠", "absent_days": 16, "actual_days": 0}
        self.assertEqual(apply([row], "2026-10")[0]["absent_days"], 16)
        other = apply([{"name": "董彬彬", "absent_days": 0}], "2026-11")[0]
        self.assertNotIn("_override_tag", other)
        self.assertEqual(row["absent_days"], 16)  # 原字典未被修改


class LeaveTypeTests(unittest.TestCase):
    """2026-12-02 用户拍板：郑巍巍10月1天其它假=换休丧假，不扣薪。"""

    def test_bereavement_leave_is_mapped_and_not_deducted(self):
        root = Path(__file__).resolve().parent.parent
        cfg = json.loads((root / "config/dingtalk.json").read_text(encoding="utf-8"))
        code = "0ced4e29-6019-4b40-a077-d09aa7db8234"
        self.assertEqual(cfg["modes"]["api"]["leave_type_map"][code], "bereavement_leave")
        row = {"name": "郑巍巍", "required_days": 18, "actual_days": 17,
               "bereavement_leave": 1, "personal_leave": 0, "sick_leave": 0}
        result = calc_attendance(row, load_rules(), daily_salary=300, monthly_performance=1000)
        self.assertEqual(result["deduction_amount"], 0.0)
        self.assertTrue(result["is_full_attendance"])

    def test_october_difference_has_no_leave_warning(self):
        """以 2026-10 签认文件为准，不受后续月份 API 差异刷新影响。"""
        root = Path(__file__).resolve().parent.parent
        signoff = json.loads((root / "data/staging/dingtalk_diff_signoff.json").read_text(encoding="utf-8"))
        self.assertEqual(signoff.get("period"), "2026-10")
        self.assertEqual(len(signoff.get("records", [])), 3)
        self.assertFalse(any("请假" in str(r.get("field_cn") or r.get("field") or "")
                             for r in signoff.get("records", [])))


class DataRangeTests(unittest.TestCase):
    """系统只展示 2026-01 起的数据；原始文件保留，配置可调回。"""

    def test_start_period_is_2026_01(self):
        from engine import data_range
        self.assertEqual(data_range.start_period(), "2026-01")

    def test_periods_before_start_are_hidden(self):
        from engine import data_range
        self.assertFalse(data_range.in_range("2025-12"))
        self.assertFalse(data_range.in_range("2022-01"))
        self.assertTrue(data_range.in_range("2026-01"))
        self.assertTrue(data_range.in_range("2026-11"))
        self.assertTrue(data_range.in_range(""))  # 空期间保留，避免误删

    def test_contract_rows_before_start_are_filtered(self):
        from engine import posting_engine
        rows = posting.combined_rows("contract.csv")
        import re
        periods = {str(r.get("completed_month") or "")[:7] for r in rows}
        early = {p for p in periods if re.match(r"^\d{4}-\d{2}$", p) and p < "2026-01"}
        self.assertEqual(early, set())
        self.assertIn("2026-10", periods)

    def test_reports_have_no_periods_before_start(self):
        from engine import report_engine
        periods = report_engine.available_periods()
        self.assertFalse([p for p in periods if p < "2026-01"])
        self.assertIn("2026-01", periods)
        self.assertIn("2026-10", periods)

    def test_crm_single_number_date_is_parsed(self):
        from engine import data_range
        self.assertEqual(data_range.parse_period("CRM:SalesOrder:20220411-27A"), "2022-04")
        self.assertEqual(data_range.parse_period("CRM:SalesOrder:20260115-03A"), "2026-01")

    def test_linked_date_spec_configured_for_drafts(self):
        from engine import data_range
        self.assertEqual(data_range.linked_date_spec("invoice_draft.csv").get("source"), "crm_invoice.csv")
        self.assertEqual(data_range.linked_date_spec("expense_claim_draft.csv").get("source"), "crm_expense.csv")
        self.assertEqual(data_range.linked_date_spec("contract_draft.csv"), {})

    def test_draft_refs_all_resolve_via_crm_index(self):
        """两类草稿的每条 source_ref 都能在 CRM 索引中关联到创建日期。"""
        import csv
        from pathlib import Path
        from engine import data_range
        drafts = Path(__file__).resolve().parent.parent / "data" / "drafts"
        for name in ("invoice_draft.csv", "expense_claim_draft.csv"):
            idx = data_range.linked_date_index(name)
            self.assertGreater(len(idx), 0)
            with (drafts / name).open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertGreater(len(rows), 0)
            unmatched = [r["source_ref"] for r in rows
                         if r["source_ref"].split(":")[-1].strip() not in idx]
            self.assertEqual(unmatched, [], f"{name} 存在无法关联 CRM 创建日期的草稿")

    def test_kept_draft_rows_are_all_2026(self):
        import csv
        from pathlib import Path
        from engine import data_range
        drafts = Path(__file__).resolve().parent.parent / "data" / "drafts"
        for name in ("invoice_draft.csv", "expense_claim_draft.csv"):
            with (drafts / name).open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            kept = data_range.filter_rows(rows, name)
            self.assertGreater(len(kept), 0)
            # 显示范围内的行必须全部是 2026（无论原始草稿是否已按起始期过滤）
            periods = {data_range.linked_period(r, name)[:4] for r in kept}
            self.assertEqual(periods, {"2026"})


class ForecastTests(unittest.TestCase):
    """年度成本预估的人员固定成本口径：取最近签字月的单月，不是多月累加。"""

    def test_monthly_labor_is_single_recent_month(self):
        import server
        f = server.annual_forecast(2026)
        c = f["fixed_base_cost"]
        self.assertEqual(c["base_period"], "2026-10")
        # 10 月签字表 24 人固定部分：基本 87,420 + 岗位 31,280 + 补助 55,400
        self.assertEqual(c["monthly_labor"], 174100.0)
        self.assertEqual(c["headcount"], 24)
        self.assertEqual(c["annual_labor"], round(174100.0 * 12, 2))
        # 旧 bug：把 1-10 月全部累加成 1,792,698 当月
        self.assertLess(c["monthly_labor"], 500000.0)

    def test_monthly_cost_estimate_uses_baseline_until_personnel_changes(self):
        import server
        f = server.annual_forecast(2026)
        c = f["fixed_base_cost"]
        by_month = {m["month"]: m for m in f["monthly_cost"]}
        # 基准月及之前仍用单月固定基准；之后按人员变动调整，不再全年前后一致
        self.assertEqual(by_month["2026-10"]["estimated_total"], c["monthly_total"])
        self.assertNotEqual(by_month["2026-11"]["estimated_total"], c["monthly_total"])
        self.assertNotEqual(by_month["2026-12"]["estimated_total"], c["monthly_total"])
        # 旧字段兼容：estimated 仍等于四项合计
        self.assertTrue(all(m["estimated"] == m["estimated_total"] for m in f["monthly_cost"]))

    def test_monthly_cost_actual_uses_same_four_items(self):
        """实际成本与预估成本项目组成一致：四项固定成本逐月可比。"""
        import server
        f = server.annual_forecast(2026)
        by_month = {m["month"]: m for m in f["monthly_cost"]}
        c = f["fixed_base_cost"]
        required = (
            "actual_labor", "actual_social", "actual_fund", "actual_rent", "actual_total",
            "estimated_labor", "estimated_social", "estimated_fund", "estimated_rent",
            "estimated_total",
        )
        for row in f["monthly_cost"]:
            for key in required:
                self.assertIn(key, row)
        # 基准月 2026-10：四项实际应与预估完全一致
        oct_row = by_month["2026-10"]
        self.assertEqual(oct_row["actual_labor"], c["monthly_labor"])
        self.assertEqual(oct_row["actual_social"], c["monthly_social"])
        self.assertEqual(oct_row["actual_fund"], c["monthly_fund"])
        self.assertEqual(oct_row["actual_rent"], c["monthly_rent"])
        self.assertEqual(oct_row["actual_total"], c["monthly_total"])
        self.assertEqual(oct_row["actual_total"], oct_row["estimated_total"])
        # 1 月实际按签字工资/内账明细归集，房租仍按固定月租平均值
        jan = by_month["2026-01"]
        self.assertEqual(jan["actual_labor"], 210900.0)
        self.assertEqual(jan["actual_social"], 53953.17)
        self.assertEqual(jan["actual_fund"], 5857.0)
        self.assertEqual(jan["actual_rent"], c["monthly_rent"])
        self.assertEqual(jan["actual_total"],
                         round(210900.0 + 53953.17 + 5857.0 + c["monthly_rent"], 2))
        # 旧字段兼容：actual 指四项实际合计；日记账支出移到核对字段
        self.assertTrue(all(m["actual"] == m["actual_total"] for m in f["monthly_cost"]))
        self.assertIn("actual_operation", jan)
        self.assertIn("actual_operation_all", jan)
        self.assertNotEqual(jan["actual_operation"], jan["actual_total"])
        # 11/12 月工资表未确认，四项数据不齐：实际成本不显示，仍显示预估
        for month in ("2026-11", "2026-12"):
            row = by_month[month]
            self.assertFalse(row["actual_ready"])
            self.assertEqual(row["actual_status"], "未确定")
            self.assertEqual(row["actual_total"], 0.0)
            self.assertEqual(row["actual_labor"], 0.0)
            self.assertGreater(row["estimated_total"], 0.0)
        for month in ("2026-01", "2026-10"):
            self.assertTrue(by_month[month]["actual_ready"])
            self.assertEqual(by_month[month]["actual_status"], "已确定")

    def test_fixed_cost_includes_company_social_fund_rent(self):
        """三项取工资签字月、房租取场地固定月租，口径一致。"""
        import server
        f = server.annual_forecast(2026)
        c = f["fixed_base_cost"]
        self.assertEqual(c["cost_period"], "2026-10")
        # 10 月：公司社保 42,915.01 + 公积金 4,180；房租固定月租 35,385.88
        self.assertEqual(c["monthly_social"], 42915.01)
        self.assertEqual(c["monthly_fund"], 4180.0)
        self.assertEqual(c["monthly_rent"], 35385.88)
        expected = round(174100.0 + 42915.01 + 4180.0 + 35385.88, 2)
        self.assertEqual(c["monthly_total"], expected)
        self.assertEqual(c["annual_total"], round(expected * 12, 2))
        self.assertEqual(f["coverage_gap"],
                         round(f["revenue"]["total_confirmed"]
                               - f["forecast_adjustment"]["annual_estimated_total"], 2))

    def test_forecast_adjusts_for_personnel_changes(self):
        """人员变动自下月起调整预估成本：10月离职影响11月，11月变动影响12月。"""
        import server
        f = server.annual_forecast(2026)
        fa = f["forecast_adjustment"]
        by_month = {m["month"]: m for m in f["monthly_cost"]}
        self.assertTrue(fa["enabled"])
        self.assertEqual(fa["base_period"], "2026-10")
        nov = by_month["2026-11"]
        self.assertEqual(nov["estimated_labor"], 169200.0)
        self.assertEqual(nov["estimated_social"], 40973.92)
        self.assertEqual(nov["estimated_fund"], 3988.0)
        self.assertEqual(nov["estimated_total"], 249547.80)
        dec = by_month["2026-12"]
        self.assertEqual(dec["estimated_labor"], 148360.0)
        self.assertEqual(dec["estimated_social"], 35179.73)
        self.assertEqual(dec["estimated_fund"], 3417.0)
        self.assertEqual(dec["estimated_total"], 222342.61)
        types = {(c["effective_month"], c["type"], c["name"]) for c in fa["changes"]}
        self.assertIn(("2026-11", "离职", "丁晖远"), types)
        self.assertIn(("2026-12", "离职", "范迪"), types)
        self.assertIn(("2026-12", "入职", "孙柯楠"), types)
        self.assertIn(("2026-12", "入职", "董彬彬"), types)

    def test_trend_excludes_internal_transfers(self):
        """经营口径剔除科目=往来的内部调拨，全口径保留供核对。"""
        from engine import dashboard_engine as d
        rows = d.monthly_trend()
        self.assertTrue(rows)
        self.assertTrue(all("income_all" in r and "expense_all" in r for r in rows))
        inc = round(sum(r["income"] for r in rows), 2)
        exp = round(sum(r["expense"] for r in rows), 2)
        inc_all = round(sum(r["income_all"] for r in rows), 2)
        exp_all = round(sum(r["expense_all"] for r in rows), 2)
        # 期望值随原始流水/已过账录入动态计算，避免真实录入后硬编码过期
        from engine.posting_engine import combined_rows
        def n(v):
            try:
                return float(str(v or "").replace(",", "").strip() or 0)
            except (TypeError, ValueError):
                return 0.0
        src = combined_rows("ledger.csv")
        expected_inc = round(sum(n(r.get("income")) for r in src
                                 if (r.get("subject") or "").strip() != "往来"), 2)
        expected_exp = round(sum(n(r.get("expense")) for r in src
                                 if (r.get("subject") or "").strip() != "往来"), 2)
        self.assertEqual(inc, expected_inc)
        self.assertEqual(exp, expected_exp)
        self.assertEqual(inc_all, round(sum(n(r.get("income")) for r in src), 2))
        self.assertEqual(exp_all, round(sum(n(r.get("expense")) for r in src), 2))
        self.assertLess(inc, inc_all)
        self.assertLess(exp, exp_all)

    def test_receivables_payables_from_contract(self):
        """应收/应付按 2026-12-07 会计拍板规则：年份>=2026、应收不排除未执行、应付排除坏账处理、AI sheet 并入。"""
        from engine import dashboard_engine as d
        r = d.receivables_payables(2026)
        # 规则口径合计：排除年份<2026 应收 374,676 / 应付 433,746.49；AI sheet 并入 135,387
        self.assertEqual(r["grand_total"]["ar"], 4280536.92)
        self.assertEqual(r["grand_total"]["ap"], 1473281.08)
        self.assertEqual(r["contract_count"], 1178)
        self.assertEqual(r["ai_sheet_included"]["count"], 10)
        self.assertEqual(r["ai_sheet_included"]["ar"], 135387.0)
        self.assertEqual(r["excluded"]["ar"], 374676.0)
        self.assertEqual(r["excluded"]["ap"], 433746.49)
        # 未执行单列：44 份 2,158,700.92 / 403,916.67
        self.assertEqual(r["not_executed"]["count"], 44)
        self.assertEqual(r["not_executed"]["ar"], 2158700.92)
        self.assertEqual(r["not_executed"]["ap"], 403916.67)
        self.assertEqual(r["cumulative"]["ar"], 2121836.0)
        self.assertEqual(r["cumulative"]["ap"], 1069364.41)
        self.assertEqual(round(r["cumulative"]["ar"] + r["not_executed"]["ar"], 2), 4280536.92)
        self.assertEqual(round(r["cumulative"]["ap"] + r["not_executed"]["ap"], 2), 1473281.08)
        # 9 月按执行月份归集
        sep = next(m for m in r["months"] if m["month"] == "2026-09")
        self.assertEqual(sep["ar"], 1383749.0)
        self.assertEqual(sep["ap"], 889454.41)
        self.assertEqual(sep["cum_ar"], 2121836.0)
        self.assertEqual(len(r["months"]), 12)

    def test_contract_csv_has_unpaid_pay_column(self):
        """导入器必须补入原始表「未付款」列（Excel 第32列）。"""
        import csv
        p = Path(__file__).resolve().parent.parent / "data/staging/contract.csv"
        with p.open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        self.assertIn("unpaid_pay", rows[0])

        def num(v):
            try:
                return float(str(v or "").replace(",", "").strip() or 0)
            except (TypeError, ValueError):
                return 0.0

        self.assertEqual(round(sum(num(r["unpaid"]) for r in rows), 2), 4519825.92)
        self.assertEqual(round(sum(num(r["unpaid_pay"]) for r in rows), 2), 1907027.57)

    def test_raw_arap_totals_ignore_execution_month(self):
        """2026-12-08：余额函数直接汇总原合同表两列，不按执行月份过滤。"""
        from engine.dashboard_engine import raw_arap_totals
        d = raw_arap_totals()
        self.assertEqual(d["ar"], 4519825.92)
        self.assertEqual(d["ap"], 1907027.57)
        self.assertGreater(d["ar_count"], 0)
        self.assertGreater(d["ap_count"], 0)
        self.assertIn("与执行月份无关", d["note"])

    def test_operation_report_has_ar_ap_columns(self):
        """2026-12-08：应收/应付取原合同表两列余额，与执行月份无关。"""
        from engine import report_engine as r
        o = r.build("operation", "2026-09")
        for col in ("当月应收", "当月应付", "累计应收", "累计应付"):
            self.assertNotIn(col, o["columns"])
        for col in ("应收（未回款）", "应付（未付款）"):
            self.assertIn(col, o["columns"])
        cur = next(x for x in o["rows"] if x[0] == "当月")
        ytd = next(x for x in o["rows"] if x[0] == "年度累计")
        for row in (cur, ytd):
            self.assertEqual(row[o["columns"].index("应收（未回款）")], 4519825.92)
            self.assertEqual(row[o["columns"].index("应付（未付款）")], 1907027.57)
        self.assertTrue(any("与执行月份无关" in w for w in o["warnings"]))
        self.assertEqual(o["source"], "合同大表（合同项目明细表 + AI 明细表框架）")
        self.assertIn("甲方合同数", o["columns"])
        self.assertIn("乙方合同数", o["columns"])
        self.assertTrue(any("仅取合同大表原始文件" in w for w in o["warnings"]))
        self.assertTrue(any("合同所属年份" in w and "合同收到月份" in w for w in o["warnings"]))
        self.assertFalse(any("系统录入已过账" in w for w in o["warnings"]))
        # 应收应付已与执行月份解耦，不再出现「未执行合同单列」口径提示
        self.assertFalse(any("未执行合同" in w for w in o["warnings"]))

    def test_operation_contract_count_uses_received_month_rule(self):
        """2026-12-04 定稿：甲方合同数=合同所属年份2026 + 合同收到月份；AI 限框架；乙方合同数=有成本方/成本金额。"""
        from engine import report_engine as r
        rows = r._received_contract_rows()
        self.assertTrue(rows)
        oct_outdoor = [x for x in rows if x["contract_received_month"] == "2026-10"
                       and x["source_sheet"] == "合同项目明细表"]
        oct_ai = [x for x in rows if x["contract_received_month"] == "2026-10"
                  and "AI" in x["source_sheet"]]
        self.assertEqual(len(oct_outdoor), 8)
        self.assertEqual(len(oct_ai), 5)
        self.assertTrue(all(x["accounting_type"] == "框架" for x in oct_ai))
        o = r.build("operation", "2026-10")
        cur = next(x for x in o["rows"] if x[0] == "当月")
        self.assertEqual(cur[o["columns"].index("甲方合同数")], 13)
        self.assertEqual(cur[o["columns"].index("乙方合同数")], 3)
        ytd = next(x for x in o["rows"] if x[0] == "年度累计")
        # 1–10 月累计 429；全年 456（11 月 23、12 月 4 尚未到期间）
        self.assertEqual(ytd[o["columns"].index("甲方合同数")], 429)
        self.assertEqual(ytd[o["columns"].index("乙方合同数")], 270)

    def test_project_report_aggregates_cost_by_project(self):
        from engine import report_engine as r
        d = r.build("project", "2026-10")
        row = next(x for x in d["rows"] if x[1] == "2026年养固健项目")
        self.assertEqual(row[5], 1130647.53)
        self.assertEqual(row[9], 726211.26)
        self.assertEqual(row[10], 404436.27)
        self.assertTrue(any("按项目名+销售+项目区域汇总" in w for w in d["warnings"]))

    def test_supplement_agreement_merges_without_double_counting_cost(self):
        from engine import report_engine as r
        d = r.build("project", "2026-09")
        row = next(x for x in d["rows"] if x[1] == "成都石油展")
        # 原始三行：868合同额20800/成本0、869合同额1460/成本16640、870合同额0/成本730
        self.assertEqual(row[5], 22260.0)
        self.assertEqual(row[9], 17370.0)
        self.assertEqual(row[10], 4890.0)
        self.assertEqual(row[11], "21.97%")
        self.assertFalse(any("成都石油展补充协议" == str(x[1]) for x in d["rows"]))
        self.assertTrue(any("补充协议已归并" in w and "不重复计算" in w for w in d["warnings"]))

    def test_online_contracts_from_business_summary_are_included(self):
        from engine import report_engine as r
        online = r._online_contract_rows()
        self.assertEqual(len(online), 6)
        self.assertTrue(any("王府井" in x.get("project_name", "") for x in online))
        aug = r.build("project", "2026-08")
        self.assertTrue(any("线上业务汇总补录" in w for w in aug["warnings"]))
        self.assertTrue(any("王府井" in str(row) for row in aug["rows"]))

    def test_rent_from_ledger_actual_paid(self):
        """房租口径：场地固定月租 = 上海2,200 + 深圳2,100 + 北京701季度摊月31,085.88。"""
        import server
        r = server.ledger_rent_expenses(2026)
        self.assertEqual(r["monthly_fixed_rent"], 35385.88)
        self.assertEqual(r["monthly_avg"], 35385.88)  # 兼容旧字段
        self.assertEqual(r["annual_fixed"], 424630.56)
        # 房租实付(纯房租) + 拆出的电费 = 日记账原始实付总额
        self.assertEqual(r["total_paid"], 286423.15)
        self.assertEqual(r["total_power"], 456.0)
        self.assertEqual(round(r["total_paid"] + r["total_power"], 2), 286879.15)
        # 三场地固定月租
        sites = {s["key"]: s["monthly_rent"] for s in r["sites"]}
        self.assertEqual(sites["shanghai"], 2200.0)
        self.assertEqual(sites["shenzhen"], 2100.0)
        self.assertEqual(sites["beijing701"], 31085.88)
        # 混合电费拆解
        self.assertEqual(len(r["electricity_split"]), 2)
        self.assertEqual(sum(x["power"] for x in r["electricity_split"]), 456.0)
        # 季度摊月：正常季度 93,257.64÷3，优惠季度 61,833.87÷3 不算固定月租
        quarters = r["quarterly_amortization"]
        self.assertEqual(len(quarters), 3)
        normal = [q for q in quarters if q["is_normal"]]
        self.assertEqual(len(normal), 2)
        self.assertEqual({q["per_month"] for q in normal}, {31085.88})
        self.assertIn([4, 5, 6], [q["months"] for q in quarters])
        # 被排除的四类都要存在
        self.assertIn("内部关联往来(对冲)", r["excluded"])
        self.assertIn("业务项目款", r["excluded"])
        self.assertIn("电费/其他", r["excluded"])
        self.assertIn("押金/收款", r["excluded"])
        # 异常金额要在 included 明细中标注待核查
        anomalies = [x for x in r["included"] if "待财务核查" in x["note"]]
        self.assertEqual(len(anomalies), 3)


class CashierTests(unittest.TestCase):
    """出纳页面改造：固定账户、科目级联、余额与报表。"""

    def test_cashier_options_accounts_and_subjects(self):
        from engine import entry_engine
        opts = entry_engine.load_cashier_options()
        self.assertEqual(len(opts["accounts"]), 20)
        self.assertIn("传媒广告工行", [a["name"] for a in opts["accounts"]])
        self.assertIn("现金", [a["name"] for a in opts["accounts"]])
        self.assertEqual(list(opts["subjects"]), ["业务", "费用", "往来"])
        self.assertIn("AI业务", opts["subjects"]["业务"])
        self.assertIn("房租", opts["subjects"]["费用"]["办公费"])
        self.assertEqual(list(opts["subjects"]["往来"]), ["其他应收款", "其他应付款", "内部往来", "入资款"])
        self.assertEqual(opts["subjects"]["往来"]["其他应收款"], [])
        self.assertEqual(entry_engine.normalize_subject({
            "bank_account": "传媒广告工行", "subject_level1": "费用",
            "subject_level2": "办公费", "subject_detail": "房租"})["subject"],
            "费用/办公费/房租")
        self.assertEqual(entry_engine.validate("银行流水", {
            "date": "2026-11-30", "bank_account": "控股集团工行", "summary": "往来测试",
            "subject_level1": "往来", "subject_level2": "其他应收款",
            "company": "艾迪亚控股集团有限公司"}), [])

    def test_bank_form_removes_three_columns(self):
        from engine import entry_engine
        keys = {c["key"] for c in entry_engine.load_manifest()["银行流水"]["columns"]}
        self.assertNotIn("payment_request_no", keys)
        self.assertNotIn("subject", keys)
        self.assertNotIn("voucher_no", keys)

    def test_cashier_validation_rejects_unknown_account_and_subject(self):
        from engine import entry_engine
        errs = entry_engine.validate("银行流水", {"bank_account": "不存在的银行",
                                                  "subject_level1": "费用",
                                                  "subject_level2": "办公费",
                                                  "subject_detail": "房租"})
        self.assertTrue(any("固定账户列表" in e for e in errs))
        errs2 = entry_engine.validate("银行流水", {"bank_account": "传媒广告工行",
                                                   "subject_level1": "费用",
                                                   "subject_level2": "业务",
                                                   "subject_detail": "房租"})
        self.assertTrue(any("应与一级科目匹配" in e for e in errs2))

    def test_cashier_journal_auto_approved(self):
        from unittest.mock import patch
        from engine import entry_engine
        values = {
            "date": "2026-12-03", "bank_account": "传媒广告工行", "summary": "自动入账测试",
            "subject_level1": "业务", "company": "艾迪亚（北京）传媒广告有限公司",
            "income": 100,
        }
        with patch.object(entry_engine, "load_entries", return_value={"entries": []}), \
             patch.object(entry_engine, "save_entries"), \
             patch.object(entry_engine, "new_id", return_value="auto-1"):
            entry, errs = entry_engine.create_entry("银行流水", values, "出纳")
        self.assertEqual(errs, [])
        self.assertEqual(entry["status"], "approved")
        self.assertEqual(entry["approval_level"], "auto")
        self.assertTrue(entry["auto_approved"])
        self.assertIn("系统规则", entry["approved_by"])

    def test_posted_entry_can_be_edited_and_reindexed(self):
        """已入账单据可修改，修改后 posted 清零，reindex 重算派生数据。"""
        from unittest.mock import patch
        from engine import entry_engine, posting_engine
        base_values = {
            "date": "2026-12-03", "bank_account": "传媒广告工行", "summary": "修改测试",
            "subject_level1": "费用", "subject_level2": "办公费", "subject_detail": "办公用品",
            "company": "艾迪亚（北京）传媒广告有限公司", "expense": 100,
        }
        doc = {"entries": [{
            "id": "posted-1", "kind": "银行流水", "values": dict(base_values),
            "status": "approved", "approval_level": "auto", "posted": True,
            "postings": [{"file": "ledger_entries.csv"}], "history": [],
        }]}
        with patch.object(entry_engine, "load_entries", return_value=doc), \
             patch.object(entry_engine, "save_entries"):
            updated, errs = entry_engine.update_entry(
                "posted-1", {**base_values, "expense": 250}, "出纳")
            self.assertEqual(errs, [])
            self.assertEqual(updated["status"], "approved")
            self.assertFalse(updated["posted"])
            self.assertEqual(updated["values"]["expense"], 250)
            self.assertTrue(updated["history"][-1]["was_posted"])
            self.assertEqual(updated["history"][-1]["old_values"]["expense"], 100)
        # reindex 会把 posted=False 的 approved 单据重新过账
        with patch.object(posting_engine, "load_entries", return_value=doc), \
             patch.object(posting_engine, "save_entries"), \
             patch.object(posting_engine, "post_approved_entries",
                          return_value={"posted_count": 1}) as post:
            result = posting_engine.reindex()
            self.assertEqual(result["posted_count"], 1)
            post.assert_called_once()

    def test_posted_entry_can_be_deleted_with_log(self):
        """已入账单据可删除，删除留痕，关联数据由 reindex 重算。"""
        from unittest.mock import patch
        from engine import entry_engine
        doc = {"entries": [{
            "id": "posted-2", "kind": "银行流水", "values": {"date": "2026-12-03"},
            "status": "approved", "posted": True,
        }]}
        with patch.object(entry_engine, "load_entries", return_value=doc), \
             patch.object(entry_engine, "save_entries"):
            ok, msg = entry_engine.delete_entry("posted-2", "出纳")
            self.assertTrue(ok)
            self.assertIn("自动重算", msg)
            self.assertEqual(doc["entries"], [])
            self.assertEqual(doc["deleted_log"][0]["id"], "posted-2")
            self.assertTrue(doc["deleted_log"][0]["was_posted"])

    def test_grid_import_creates_drafts_and_keeps_failed_rows(self):
        from unittest.mock import patch
        from engine import entry_engine
        rows = [
            {"日期": "2026-12-03", "账户名称": "传媒广告工行", "收入金额": "100"},
            {"日期": "2026-12-03", "账户名称": "不存在的银行"},
        ]
        with patch.object(entry_engine, "create_entry",
                          side_effect=[({"id": "grid-1"}, []), (None, ["「账户名称」应从固定账户列表选择"])]):
            res = entry_engine.import_grid("银行流水", rows, "测试用户")
        self.assertEqual(res["created"], 1)
        self.assertEqual(res["failed"], 1)
        self.assertEqual(res["created_rows"], [0])
        self.assertEqual(res["errors"][0]["row"], 2)
        self.assertEqual(res["source"], "表格录入")

    def test_balances_and_expense_report_only_use_approved(self):
        from unittest.mock import patch
        from engine import cashier_engine
        entries = {"entries": [
            {"kind": "账户期初余额", "status": "approved",
             "values": {"bank_account": "传媒广告工行", "opening_date": "2026-01-01",
                        "opening_balance": 1000}},
            {"kind": "银行流水", "status": "approved",
             "values": {"bank_account": "传媒广告工行", "date": "2026-01-05", "income": 500,
                        "subject_level1": "业务", "subject_level2": "广告业务"}},
            {"kind": "银行流水", "status": "approved",
             "values": {"bank_account": "传媒广告工行", "date": "2026-01-06", "expense": 200,
                        "subject_level1": "费用", "subject_level2": "办公费",
                        "subject_detail": "房租"}},
            {"kind": "现金收支", "status": "approved",
             "values": {"date": "2026-01-08", "direction": "收", "amount": 300}},
            {"kind": "银行流水", "status": "draft",
             "values": {"bank_account": "传媒广告工行", "date": "2026-01-07", "expense": 9999,
                        "subject_level1": "费用"}},
        ]}
        with patch.object(cashier_engine.entry_engine, "load_entries", return_value=entries):
            b = cashier_engine.balances("2026-01-01", "2026-01-31")
            row = next(r for r in b["rows"] if r["account"] == "传媒广告工行")
            self.assertEqual(row["opening"], 1000.0)
            self.assertEqual(row["income"], 500.0)
            self.assertEqual(row["expense"], 200.0)
            self.assertEqual(row["closing"], 1300.0)
            cash = next(r for r in b["rows"] if r["account"] == "现金")
            self.assertEqual(cash["income"], 300.0)
            self.assertEqual(cash["expense"], 0.0)
            self.assertEqual(cash["closing"], 300.0)
            self.assertEqual(b["totals"]["flow_count"], 3)
            self.assertEqual(b["alignment"]["cash_account"], "现金")
            self.assertIn("付款登记", b["alignment"]["excluded_kinds"])
            er = cashier_engine.expense_report("2026-01-01", "2026-01-31", 2026, 1)
            self.assertEqual(er["total"], 200.0)
            self.assertEqual(er["summary"][0]["subject"], "费用/办公费/房租")
            self.assertEqual(len(er["detail"]), 1)

    def test_company_is_selectable_and_alias_is_canonical(self):
        from engine import entry_engine
        opts = entry_engine.load_cashier_options()
        self.assertIn("北京亦智汇传媒科技有限公司", opts["companies"])
        # 2026-12-11 用户拍板：嘉恒星聚为独立主体，不再并入亦智汇
        self.assertIn("北京嘉恒星聚管理咨询中心（有限合伙）", opts["companies"])
        self.assertEqual(entry_engine.canonical_company("嘉恒星聚"),
                         "北京嘉恒星聚管理咨询中心（有限合伙）")
        self.assertEqual(entry_engine.canonical_company("北京亦智广告有限公司"),
                         "北京亦智汇传媒科技有限公司")
        errs = entry_engine.validate("银行流水", {
            "date": "2026-12-04", "bank_account": "嘉恒星聚中信银行", "summary": "房租",
            "subject_level1": "费用", "subject_level2": "办公费", "subject_detail": "房租",
            "company": "北京亦智汇传媒科技有限公司"})
        self.assertFalse(any("公司" in e for e in errs))
        bad = entry_engine.validate("银行流水", {
            "date": "2026-12-04", "bank_account": "嘉恒星聚中信银行", "summary": "房租",
            "subject_level1": "费用", "company": "不存在的公司"})
        self.assertTrue(any("可选公司列表" in e for e in bad))

    def test_payment_registration_is_retired(self):
        from unittest.mock import patch
        from engine import entry_engine
        with patch.object(entry_engine, "save_entries") as save:
            entry, errs = entry_engine.create_entry("付款登记", {"amount": 100}, "出纳")
        self.assertIsNone(entry)
        self.assertTrue(any("已停用" in e for e in errs))
        save.assert_not_called()

    def test_annual_expense_matrix_matches_screenshot_format(self):
        from unittest.mock import patch
        from engine import cashier_engine
        entries = {"entries": [
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2026-01-06", "expense": 200, "subject_level1": "费用",
                "subject_level2": "办公费", "subject_detail": "房租",
                "company": "嘉恒星聚", "bank_account": "嘉恒星聚中信银行"}},
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2026-03-08", "expense": 50, "subject_level1": "费用",
                "subject_level2": "职工薪酬", "subject_detail": "福利费",
                "company": "北京亦智广告有限公司"}},
        ]}
        with patch.object(cashier_engine.entry_engine, "load_entries", return_value=entries):
            m = cashier_engine.annual_expense_matrix(2026)
            er = cashier_engine.expense_report("2026-01-01", "2026-12-31", 2026)
        self.assertEqual(m["title"], "2026 艾迪亚费用汇总表（净额）")
        self.assertEqual(len(m["months"]), 12)
        groups = {g["name"]: g for g in m["groups"]}
        rent = next(i for i in groups["办公费"]["items"] if i["name"] == "房租")
        self.assertEqual(rent["months"][0], 200.0)
        self.assertEqual(rent["total"], 200.0)
        self.assertEqual(m["total"], 250.0)
        self.assertEqual(er["detail"][0]["company"], "北京嘉恒星聚管理咨询中心（有限合伙）")

    def test_expense_matrix_uses_net_expense_minus_income(self):
        """费用汇总表按用户 2026-12-07 口径：支出−收入，正数=费用支出。"""
        from unittest.mock import patch
        from engine import cashier_engine
        entries = {"entries": [
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2026-02-05", "expense": 300, "income": 80,
                "subject_level1": "费用", "subject_level2": "办公费",
                "subject_detail": "房租", "bank_account": "嘉恒星聚中信银行"}},
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2026-02-08", "income": 50,
                "subject_level1": "费用", "subject_level2": "办公费",
                "subject_detail": "房租", "bank_account": "嘉恒星聚中信银行"}},
        ]}
        with patch.object(cashier_engine.entry_engine, "load_entries", return_value=entries):
            m = cashier_engine.annual_expense_matrix(2026)
            er = cashier_engine.expense_report("2026-02-01", "2026-02-28", 2026, 2)
        groups = {g["name"]: g for g in m["groups"]}
        rent = next(i for i in groups["办公费"]["items"] if i["name"] == "房租")
        # 300−80−50 = 170
        self.assertEqual(rent["months"][1], 170.0)
        self.assertEqual(m["total"], 170.0)
        self.assertEqual(er["total"], 170.0)
        self.assertEqual(er["expense_total"], 300.0)
        self.assertEqual(er["income_total"], 130.0)
        self.assertEqual(er["detail"][0]["net"], 220.0)
        self.assertEqual(er["detail"][1]["net"], -50.0)

    def test_expense_detail_exposes_department(self):
        """费用月度明细需带部门分类列（2026-12-11 出纳要求）。"""
        from unittest.mock import patch
        from engine import cashier_engine
        entries = {"entries": [
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2026-03-05", "expense": 500, "income": 0,
                "subject_level1": "费用", "subject_level2": "办公费",
                "subject_detail": "办公用品", "bank_account": "控股集团工行",
                "dept_category": "总部", "counterparty": "供应商甲"}},
        ]}
        with patch.object(cashier_engine.entry_engine, "load_entries", return_value=entries):
            er = cashier_engine.expense_report("2026-03-01", "2026-03-31", 2026, 3)
        self.assertEqual(er["detail"][0]["dept_category"], "总部")
        self.assertEqual(er["detail"][0]["counterparty"], "供应商甲")

    def test_expense_report_year_is_optional(self):
        """年份留空时按 start/end 生成汇总矩阵。"""
        from unittest.mock import patch
        from engine import cashier_engine
        entries = {"entries": [
            {"kind": "银行流水", "status": "approved", "values": {
                "date": "2025-11-12", "expense": 100,
                "subject_level1": "费用", "subject_level2": "办公费",
                "subject_detail": "办公用品", "bank_account": "嘉恒星聚中信银行"}},
        ]}
        with patch.object(cashier_engine.entry_engine, "load_entries", return_value=entries):
            er = cashier_engine.expense_report("2025-11-01", "2025-11-30", None, None)
        self.assertIsNotNone(er["annual_matrix"])
        self.assertEqual(er["annual_matrix"]["year"], 2025)
        self.assertIn("2025-11", er["annual_matrix"]["title"])
        self.assertEqual(er["annual_matrix"]["total"], 100.0)
        self.assertEqual(er["total"], 100.0)


class AccountCompanyCheckTests(unittest.TestCase):
    """账户-公司映射自检：账户名关键词推主体，跨主体映射必须告警。"""

    def test_jiaxingjiju_account_maps_to_own_entity(self):
        from engine import cashier_engine, entry_engine
        opts = entry_engine.load_cashier_options()
        row = next(a for a in opts["accounts"] if a["name"] == "嘉恒星聚中信银行")
        self.assertEqual(row["company"], "北京嘉恒星聚管理咨询中心（有限合伙）")
        res = cashier_engine.account_company_check()
        chk = next(r for r in res["rows"] if r["account"] == "嘉恒星聚中信银行")
        self.assertEqual(chk["expected"], "北京嘉恒星聚管理咨询中心（有限合伙）")
        self.assertEqual(chk["level"], "confirmed")
        self.assertTrue(chk["note"])

    def test_current_config_has_no_mapping_warning(self):
        from engine import cashier_engine
        res = cashier_engine.account_company_check()
        self.assertEqual(res["warn_accounts"], [],
                         f"账户-公司映射存在跨主体错误：{res['warn_accounts']}")
        self.assertEqual(res["summary"]["warn"], 0)

    def test_cross_entity_mapping_is_flagged(self):
        """还原旧配置（嘉恒星聚中信银行 → 亦智汇），必须判为 warn。"""
        from unittest.mock import patch
        from engine import cashier_engine, entry_engine
        opts = json.loads(json.dumps(entry_engine.load_cashier_options()))
        for a in opts["accounts"]:
            if a["name"] == "嘉恒星聚中信银行":
                a["company"] = "北京亦智汇传媒科技有限公司"
        opts.pop("confirmed_mismatch", None)
        with patch.object(entry_engine, "load_cashier_options", return_value=opts):
            res = cashier_engine.account_company_check()
        chk = next(r for r in res["rows"] if r["account"] == "嘉恒星聚中信银行")
        self.assertEqual(chk["level"], "warn")
        self.assertIn("嘉恒星聚中信银行", res["warn_accounts"])

    def test_ledger_only_and_retired_accounts(self):
        """亦智广告（北京银行）已补入下拉；海南主体已注销，只作提示不补。"""
        from engine import cashier_engine, entry_engine
        res = cashier_engine.account_company_check()
        opts = entry_engine.load_cashier_options()
        names = {a["name"] for a in opts["accounts"]}
        banks = {x["bank"] for x in res["ledger_only"]}
        retired = {x["bank"] for x in res["retired_accounts"]}
        self.assertFalse(banks & names, "待补清单不应包含已配置账户")
        self.assertIn("亦智广告（北京银行）", names)
        self.assertEqual(next(a["company"] for a in opts["accounts"]
                              if a["name"] == "亦智广告（北京银行）"),
                         "北京亦智汇传媒科技有限公司")
        self.assertNotIn("亦智广告（北京银行）", banks)
        self.assertIn("海南", retired)
        self.assertNotIn("海南", banks)

    def test_no_stale_jiaxingjiju_rename_alias(self):
        """「嘉恒星聚更名亦智汇」是错误口径，别名表里不得残留。"""
        from engine import entry_engine
        aliases = entry_engine.load_cashier_options()["company_aliases"]
        self.assertNotIn("北京亦智汇传媒科技有限公司（原嘉恒星聚）", aliases)
        self.assertEqual(entry_engine.canonical_company("嘉恒星聚"),
                         "北京嘉恒星聚管理咨询中心（有限合伙）")
        self.assertEqual(entry_engine.canonical_company("北京亦智广告有限公司"),
                         "北京亦智汇传媒科技有限公司")

    def test_balances_carry_company_flag(self):
        from unittest.mock import patch
        from engine import cashier_engine
        with patch.object(cashier_engine.entry_engine, "load_entries",
                          return_value={"entries": []}):
            b = cashier_engine.balances("2026-01-01", "2026-01-31")
        row = next(r for r in b["rows"] if r["account"] == "嘉恒星聚中信银行")
        self.assertEqual(row["company_flag"], "confirmed")
        media = next(r for r in b["rows"] if r["account"] == "传媒广告北京银行")
        self.assertEqual(media["company_flag"], "ok")


class SalesRankingTests(unittest.TestCase):
    """销售业绩排名：各项目业绩加总（2026-12-11 口径：扣 15% 整体税费，
    不扣策划费与客户相关费用，AI 按合同签约额）。"""

    def test_ranking_sums_project_performance_not_contract_amount(self):
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            # 销售甲：同项目拆行（1行收入+N行成本），须合并后算业绩
            {"sales": "甲", "project_name": "项目A", "total_amount": "1000000", "cost_total": "", "project_status": "进行中", "contract_type": "常规合同-户外"},
            {"sales": "甲", "project_name": "项目A", "total_amount": "0", "cost_total": "950000", "project_status": "进行中", "contract_type": "常规合同-户外"},
            {"sales": "甲", "project_name": "项目B", "total_amount": "100000", "cost_total": "20000", "project_status": "进行中", "contract_type": "常规合同-户外"},
            # 销售乙：另一项目
            {"sales": "乙", "project_name": "项目C", "total_amount": "200000", "cost_total": "50000", "project_status": "已完成", "contract_type": "常规合同-户外"},
            {"sales": "", "project_name": "无销售", "total_amount": "999999", "cost_total": "0", "project_status": "进行中"},
            {"sales": "乙", "project_name": "取消项目", "total_amount": "999999", "cost_total": "0", "project_status": "已取消"},
        ]
        with patch.object(de, "combined_rows", return_value=rows):
            out = de.sales_ranking()
        self.assertEqual(out[0]["sales"], "乙")
        self.assertEqual(out[0]["performance"], 127500.0)   # (200000-50000)*0.85
        self.assertEqual(out[1]["sales"], "甲")
        self.assertEqual(out[1]["performance"], 110500.0)   # (130000)*0.85
        self.assertEqual(out[1]["amount"], 1100000.0)        # 合同额仍保留供参考
        self.assertEqual(len(out), 2)

    def test_ranking_uses_amount_minus_cost_not_row_gross(self):
        """拆行里原表毛利列不可靠（合同额=0但有毛利行），统一用合同额−成本。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "丙", "project_name": "项目X", "total_amount": "300000", "cost_total": "", "gross_profit": "300000", "project_status": "进行中", "contract_type": "常规合同-户外"},
            {"sales": "丙", "project_name": "项目X", "total_amount": "0", "cost_total": "-9400", "gross_profit": "9400", "project_status": "进行中", "contract_type": "常规合同-户外"},
        ]
        with patch.object(de, "combined_rows", return_value=rows):
            out = de.sales_ranking()
        # 合同额300000 − 成本(−9400) = 309400，再扣 15% 整体税费
        self.assertEqual(out[0]["performance"], 262990.0)

    def test_ai_line_uses_contract_amount_without_cost(self):
        """AI 政策口径=合同签约额，不扣成本；但扣客户相关费用（差旅/策划等）。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "丁", "project_name": "AI项目", "total_amount": "100000", "cost_total": "60000",
             "project_status": "进行中", "contract_type": "常规合同-AI", "region": "AI合同"},
        ]
        with patch.object(de, "combined_rows", return_value=rows), \
             patch.object(de, "customer_cost_for", return_value=(0.0, "")):
            out = de.sales_ranking()
        self.assertEqual(out[0]["performance"], 100000.0)   # 成本 6 万不扣
        self.assertEqual(out[0]["by_line"], {"AI": 100000.0})

    def test_ai_line_deducts_customer_related_cost(self):
        """客户相关费用=关联该项目的差旅费/策划费等，从 AI 业绩里扣掉。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "丁", "project_name": "AI项目", "total_amount": "100000", "cost_total": "0",
             "project_status": "进行中", "contract_type": "常规合同-AI", "region": "AI合同"},
        ]
        with patch.object(de, "combined_rows", return_value=rows), \
             patch.object(de, "customer_cost_for", return_value=(12000.0, "合同关联")):
            detail = de.performance_detail()
        self.assertEqual(detail["items"][0]["performance"], 88000.0)
        self.assertEqual(detail["coverage"]["ai_customer_cost"], 12000.0)
        self.assertEqual(detail["coverage"]["ai_customer_cost_matched"], 1)

    def test_non_ai_line_does_not_deduct_customer_cost(self):
        """户外/线上按要求不扣客户相关费用。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "庚", "project_name": "户外项目", "total_amount": "100000", "cost_total": "20000",
             "project_status": "进行中", "contract_type": "常规合同-户外", "region": "户外合同"},
        ]
        with patch.object(de, "combined_rows", return_value=rows), \
             patch.object(de, "customer_cost_for", return_value=(30000.0, "名称匹配")):
            out = de.sales_ranking()
        self.assertEqual(out[0]["performance"], 68000.0)   # 仍为 (100000-20000)*0.85

    def test_not_executed_rows_excluded(self):
        """「未执行」是成本挂账行（只有成本没有收入），不得计入业绩。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "戊", "project_name": "已执行项目", "total_amount": "100000", "cost_total": "20000",
             "project_status": "已执行", "accounting_type": "算绩效-常规", "contract_type": "常规合同-户外"},
            {"sales": "戊", "project_name": "未执行项目", "total_amount": "0", "cost_total": "50000",
             "project_status": "未执行", "accounting_type": "未执行", "contract_type": "常规合同-户外"},
        ]
        with patch.object(de, "combined_rows", return_value=rows):
            out = de.sales_ranking()
        self.assertEqual(out[0]["performance"], 68000.0)   # (100000-20000)*0.85
        self.assertEqual(len(out), 1)

    def test_crm_fills_missing_business_line(self):
        """业务线缺失时用 CRM 同名合同的业务单元补齐（线上=扣成本后 85%）。"""
        from unittest.mock import patch
        from engine import dashboard_engine as de
        rows = [
            {"sales": "己", "project_name": "无限极（中国）有限公司", "total_amount": "200000",
             "cost_total": "100000", "project_status": "进行中", "contract_type": "", "region": ""},
        ]
        crm = {"无限极(中国)有限公司": {"amount": 0.0, "gross": 0.0, "line": "online", "sales": "己"}}
        with patch.object(de, "combined_rows", return_value=rows), \
             patch.object(de, "crm_contract_index", return_value=crm):
            detail = de.performance_detail()
        self.assertEqual(detail["coverage"]["filled_line"], 1)
        self.assertEqual(detail["items"][0]["performance"], 85000.0)
        self.assertEqual(detail["items"][0]["by_line"], {"线上": 85000.0})


class ProfitPanelsTests(unittest.TestCase):
    """驾驶舱月度三图：口径与空值处理。"""

    def test_three_panels_shape_and_formula(self):
        from engine import dashboard_engine as de
        fixed = [
            {"month": "2026-01", "estimated_total": 1000.0, "actual_total": 900.0,
             "actual_ready": True, "actual_status": "已确定"},
            {"month": "2026-02", "estimated_total": 1000.0, "actual_total": 0.0,
             "actual_ready": False, "actual_status": "未确定"},
        ]
        with mock.patch("engine.report_engine._received_contract_rows", return_value=[
            {"contract_received_month": "2026-01", "project_status": "进行中",
             "total_amount": "5000", "cost_total": "2000", "gross_profit": "3000"},
            {"contract_received_month": "2026-01", "project_status": "进行中",
             "total_amount": "1000", "cost_total": "400", "gross_profit": ""},
        ]):
            d = de.monthly_profit_panels(2026, fixed)
        rows = {r["month"]: r for r in d["rows"]}
        jan = rows["2026-01"]
        # 毛利=3000 + (1000-400)=3600；盈亏=3600-900=2700
        self.assertEqual(jan["project_gross"], 3600.0)
        self.assertEqual(jan["project_count"], 2)
        self.assertEqual(jan["fixed_estimated"], 1000.0)
        self.assertEqual(jan["fixed_actual"], 900.0)
        self.assertEqual(jan["business_profit"], 2700.0)
        # 固定成本未确定：实际与盈亏都不显示，不用 0 冒充
        feb = rows["2026-02"]
        self.assertIsNone(feb["fixed_actual"])
        self.assertIsNone(feb["business_profit"])
        self.assertEqual(feb["fixed_estimated"], 1000.0)
        self.assertEqual(feb["fixed_status"], "未确定")
        # 未来月份无预计数据
        self.assertIsNone(rows["2026-12"]["fixed_estimated"])

    def test_cancelled_contracts_excluded(self):
        from engine import dashboard_engine as de
        with mock.patch("engine.report_engine._received_contract_rows", return_value=[
            {"contract_received_month": "2026-03", "project_status": "已取消",
             "total_amount": "9000", "cost_total": "1000", "gross_profit": "8000"},
            {"contract_received_month": "2026-03", "project_status": "已完成",
             "total_amount": "2000", "cost_total": "500", "gross_profit": "1500"},
        ]):
            d = de.monthly_profit_panels(2026, [])
        mar = next(r for r in d["rows"] if r["month"] == "2026-03")
        self.assertEqual(mar["project_gross"], 1500.0)
        self.assertEqual(mar["project_count"], 1)


class ContractExpiryTests(unittest.TestCase):
    """合同到期提醒：固定日期注入，验证 60 天提醒边界。"""

    def test_status_boundaries(self):
        from datetime import date
        from engine import contract_expiry_engine as ce
        self.assertEqual(ce._status(None), "unfilled")
        self.assertEqual(ce._status(-1), "expired")
        self.assertEqual(ce._status(0), "urgent")
        self.assertEqual(ce._status(30), "urgent")
        self.assertEqual(ce._status(31), "soon")
        self.assertEqual(ce._status(60), "soon")
        self.assertEqual(ce._status(61), "later")

    def test_reminder_counts_with_frozen_roster(self):
        from datetime import date
        from unittest.mock import patch
        from engine import contract_expiry_engine as ce
        today = date(2026, 12, 8)
        roster = {
            "version": "test", "generated_at": "2026-12-08 09:00:00",
            "contract_field": {"available": True, "note": ""},
            "employees": [
                {"name": "甲", "dept": "A", "contract_end_date": "2026-12-01"},  # 已过期
                {"name": "乙", "dept": "A", "contract_end_date": "2026-12-20"},  # 12天 urgent
                {"name": "丙", "dept": "B", "contract_end_date": "2027-01-20"},  # 43天 soon
                {"name": "丁", "dept": "B", "contract_end_date": "2027-03-01"},  # 83天 later
                {"name": "戊", "dept": "C", "contract_end_date": ""},            # 未填
            ],
        }
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as fh:
            json.dump(roster, fh, ensure_ascii=False)
            tmp = Path(fh.name)
        try:
            with patch.object(ce, "ROSTER", tmp):
                d = ce.contract_expiry(today)
        finally:
            tmp.unlink(missing_ok=True)
        self.assertEqual(d["today"], "2026-12-08")
        self.assertEqual(d["counts"]["expired"], 1)
        self.assertEqual(d["counts"]["urgent"], 1)
        self.assertEqual(d["counts"]["soon"], 1)
        self.assertEqual(d["counts"]["later"], 1)
        self.assertEqual(d["counts"]["unfilled"], 1)
        self.assertEqual(d["remind_count"], 3)
        self.assertEqual(d["items"][0]["name"], "甲")  # 已过期排最前

    def test_live_roster_is_empty_but_structure_ok(self):
        from engine.contract_expiry_engine import contract_expiry
        d = contract_expiry()
        self.assertIn("items", d)
        self.assertIn("counts", d)
        self.assertIn("field_note", d)
        self.assertEqual(d["total"], len(d["items"]))


class InvoiceReportTests(unittest.TestCase):
    """出纳发票明细/汇总报表：2026-12-01 起、字段映射、汇总全年列。"""

    def test_start_from_december(self):
        from engine.invoice_report_engine import detail_rows, report_start
        self.assertEqual(report_start(), "2026-12-01")
        rows = detail_rows()
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(r["财务实际开票日期"] >= "2026-12-01" for r in rows))

    def test_field_mapping(self):
        from engine.invoice_report_engine import detail_rows
        r = next(x for x in detail_rows() if x["发票号"])
        for k in ("财务实际开票日期", "开票公司", "客户开票公司", "开票类型",
                  "开票内容", "发票号", "销售金额", "税额", "价税合计", "领票销售名称"):
            self.assertIn(k, r)
        self.assertTrue(r["开票公司"])  # orderId 关联销售合同成功
        self.assertAlmostEqual(r["税额"], round(r["价税合计"] - r["销售金额"], 2), places=2)

    def test_summary_full_year_ignores_filter(self):
        from engine.invoice_report_engine import build
        d = build(year="2026", month="12")
        self.assertEqual(d["detail_columns"][0], "财务实际开票日期")
        self.assertEqual(d["summary_columns"][0], "开票公司")
        for s in d["summary_rows"]:
            self.assertGreaterEqual(s["全年销售金额"], s["销售金额"])
        self.assertEqual(d["total"]["gross"],
                         round(sum(r["价税合计"] for r in d["detail_rows"]), 2))

    def test_final_field_mapping_real_invoices(self):
        from engine.invoice_report_engine import detail_rows
        by_no = {r["发票号"]: r for r in detail_rows()}
        kingdee = by_no.get("26112000005382744271")
        self.assertIsNotNone(kingdee, "金蝶石家庄发票应已按财务实际开票日期抓到")
        self.assertEqual(kingdee["财务实际开票日期"], "2026-12-09")
        self.assertEqual(kingdee["开票公司"], "艾迪亚（北京）传媒广告有限公司")
        self.assertEqual(kingdee["客户开票公司"], "金蝶软件(中国)有限公司石家庄分公司")
        self.assertEqual(kingdee["开票内容"], "广告发布费")
        self.assertAlmostEqual(kingdee["销售金额"], 94338.68, places=2)
        self.assertAlmostEqual(kingdee["税额"], 5660.32, places=2)
        self.assertAlmostEqual(kingdee["价税合计"], 99999.00, places=2)

        aieou = by_no.get("26112000005239518586")
        self.assertIsNotNone(aieou, "艾亿欧发票不能因按申请日期过滤而漏抓")
        self.assertEqual(aieou["财务实际开票日期"], "2026-12-02")
        self.assertEqual(aieou["开票公司"], "北京艾亿欧科技有限公司")
        self.assertEqual(aieou["客户开票公司"], "成都闪鲸文化传媒有限公司")
        self.assertEqual(aieou["开票内容"], "技术服务费")

    def test_same_invoice_number_multiple_manual_rows_are_kept(self):
        from engine import invoice_manual_engine as manual
        from engine import invoice_report_engine as report
        base = {"财务实际开票日期": "2026-12-09", "开票公司": "同号测试公司",
                "客户开票公司": "同号测试客户", "开票类型": "增值税普通发票",
                "开票内容": "技术服务费", "发票号": "TEST-DUP-001",
                "销售金额": "10.00", "税额": "1.00", "价税合计": "11.00",
                "领票销售名称": "测试"}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with mock.patch.object(manual, "DATA", tmp / "manual.csv"), \
                 mock.patch.object(manual, "LOG", tmp / "log.csv"):
                self.assertTrue(manual.save_manual(base, "tester")[0])
                second = dict(base, 销售金额="20.00", 税额="2.00", 价税合计="22.00")
                self.assertTrue(manual.save_manual(second, "tester")[0])
                found = [x for x in report.detail_rows() if x["发票号"] == "TEST-DUP-001"]
                self.assertEqual(len(found), 2, "同发票号两行必须都保留，不能互相覆盖")
                self.assertEqual(sorted(x["销售金额"] for x in found), [10.0, 20.0])

    def test_edit_one_row_does_not_touch_same_number_sibling(self):
        from engine import invoice_manual_engine as manual
        from engine import invoice_report_engine as report
        base = {"财务实际开票日期": "2026-12-09", "开票公司": "同号编辑测试",
                "客户开票公司": "同号编辑客户", "开票类型": "增值税普通发票",
                "开票内容": "技术服务费", "发票号": "TEST-EDIT-001",
                "销售金额": "10.00", "税额": "1.00", "价税合计": "11.00",
                "领票销售名称": "测试"}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with mock.patch.object(manual, "DATA", tmp / "manual.csv"), \
                 mock.patch.object(manual, "LOG", tmp / "log.csv"):
                manual.save_manual(base, "tester")
                manual.save_manual(dict(base, 销售金额="20.00", 税额="2.00",
                                        价税合计="22.00"), "tester")
                rows = manual.list_manual()
                target = next(r for r in rows if r["销售金额"] == "10.00")
                edited = dict(target, 销售金额="12.00", 税额="1.20", 价税合计="13.20")
                self.assertTrue(manual.save_manual(edited, "tester")[0])
                found = [x for x in report.detail_rows() if x["发票号"] == "TEST-EDIT-001"]
                self.assertEqual(len(found), 2)
                self.assertEqual(sorted(x["销售金额"] for x in found), [12.0, 20.0])

    def test_manual_override_targets_only_one_crm_row(self):
        from engine import invoice_manual_engine as manual
        from engine import invoice_report_engine as report
        crm_id = "063-724e53be-bb29-4452-9116-de71b9b107e4"
        row = {"财务实际开票日期": "2026-12-04", "开票公司": "艾迪亚（北京）传媒广告有限公司",
               "客户开票公司": "金蝶蝶金云计算有限公司（修正）", "开票类型": "增值税专用发票",
               "开票内容": "广告发布费", "发票号": "26112000005290415206",
               "销售金额": "18679.25", "税额": "1120.75", "价税合计": "19800.00",
               "领票销售名称": "芦赓尧", "关联CRM记录": crm_id}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with mock.patch.object(manual, "DATA", tmp / "manual.csv"), \
                 mock.patch.object(manual, "LOG", tmp / "log.csv"):
                self.assertTrue(manual.save_manual(row, "tester")[0])
                found = [x for x in report.detail_rows()
                         if x["发票号"] == "26112000005290415206"]
                self.assertEqual(len(found), 2, "覆盖一条 CRM 行不能带走同号另一行")
                self.assertEqual(sum(1 for x in found
                                     if x["客户开票公司"].endswith("（修正）")), 1)
                record_id = manual.list_manual()[0]["记录ID"]
                self.assertTrue(manual.delete_manual(record_id, "tester"))
                restored = [x for x in report.detail_rows()
                            if x["发票号"] == "26112000005290415206"]
                self.assertEqual(len(restored), 2)
                self.assertFalse(any(x["客户开票公司"].endswith("（修正）")
                                     for x in restored))

    def test_same_invoice_tail_adjusts_last_row(self):
        from engine import invoice_manual_engine as manual
        from engine import invoice_report_engine as report
        row = {"财务实际开票日期": "2026-12-09", "开票公司": "尾差测试公司",
               "客户开票公司": "尾差测试客户", "开票类型": "增值税普通发票",
               "开票内容": "技术服务费", "发票号": "TEST-TAIL-001",
               "销售金额": "49.99", "税额": "50.00", "价税合计": "100.00",
               "领票销售名称": "测试"}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with mock.patch.object(manual, "DATA", tmp / "manual.csv"), \
                 mock.patch.object(manual, "LOG", tmp / "log.csv"):
                manual.save_manual(row, "tester")
                manual.save_manual(dict(row), "tester")
                found = [x for x in report.detail_rows() if x["发票号"] == "TEST-TAIL-001"]
                self.assertEqual(len(found), 2)
                gross = round(sum(x["价税合计"] for x in found), 2)
                sale = round(sum(x["销售金额"] for x in found), 2)
                tax = round(sum(x["税额"] for x in found), 2)
                self.assertAlmostEqual(tax, round(gross - sale, 2), places=2)

    def test_build_exposes_manual_rows(self):
        from engine.invoice_report_engine import build
        d = build()
        self.assertIsInstance(d["manual_rows"], list)
        self.assertGreaterEqual(d["total"]["gross"], 0)


class RoleConfigTests(unittest.TestCase):
    def test_contract_expiry_tab_is_role_scoped(self):
        cfg = json.loads((Path(__file__).resolve().parent.parent / "config" / "roles.json")
                         .read_text(encoding="utf-8"))
        self.assertIn("contractExpiry", cfg["roles"]["admin"]["tabs"])
        self.assertNotIn("contractExpiry", cfg["roles"]["cashier"]["tabs"],
                         "出纳默认不显示合同到期提醒")


if __name__ == "__main__":
    unittest.main(verbosity=2)
