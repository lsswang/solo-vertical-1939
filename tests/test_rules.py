"""规则引擎与治理通道的细粒度单元测试。"""

import unittest
from datetime import date, datetime

from teaching_chain.model import CountersignRequest, Reason
from teaching_chain.routes import (
    ArbitrationSeat,
    FundCounter,
    run_route_a,
    run_route_b,
)
from teaching_chain.scenarios import (
    build_case_r,
    build_case_extension,
    extend_case_e,
    make_r_yi_conflict_revision,
    r_request,
)
from teaching_chain.service import CountersignService
from teaching_chain.rules import evaluate_reviewer, overlap_interval


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


class TestInterval(unittest.TestCase):
    def test_closed_intervals_overlap(self):
        self.assertEqual(
            overlap_interval(date(2024, 4, 1), date(2024, 5, 15),
                             date(2024, 3, 1), date(2024, 4, 30)),
            (date(2024, 4, 1), date(2024, 4, 30)),
        )

    def test_adjacent_no_overlap(self):
        self.assertIsNone(
            overlap_interval(date(2024, 5, 2), date(2024, 6, 20),
                             date(2024, 3, 1), date(2024, 4, 30)))

    def test_open_ended_employment(self):
        hit = overlap_interval(date(2024, 1, 1), None,
                               date(2024, 3, 1), date(2024, 4, 30))
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], date(2024, 4, 30))


class TestRecusalRule(unittest.TestCase):
    def test_golden_r_no_conflict(self):
        case = build_case_r()
        at = dt("2024-04-26T10:00:00")
        for rid in ("RV-JIA", "RV-YI", "RV-BING"):
            ev = evaluate_reviewer(case, rid, at)
            self.assertTrue(ev.eligible, f"{rid} 应合格：{ev.conflicts}")

    def test_conjunctive_rule_unrelated_employer_does_not_recuse(self):
        case = build_case_r()
        jia = evaluate_reviewer(case, "RV-JIA", dt("2024-04-26T10:00:00"))
        # 甲有一段与验收期相交、但雇主是 C-OTHER-R 的记录
        self.assertTrue(any(
            r.employer_id == "C-OTHER-R" for r in case.declarations[0].records))
        self.assertFalse(jia.recused)

    def test_truthful_amendment_creates_recusal(self):
        case = build_case_r(b_conflict=True)
        yi = evaluate_reviewer(case, "RV-YI", dt("2024-05-06T15:00:00"))
        self.assertTrue(yi.recused)
        self.assertEqual(yi.reason_code, Reason.RECUSED_CONTRACTOR_OVERLAP.value)
        self.assertEqual(yi.declaration_revision_id, "DR-R-YI-002")
        self.assertEqual(yi.conflicts[0].overlap_start, date(2024, 4, 1))

    def test_timely_vs_late_correction(self):
        case = build_case_r()
        case.declarations.append(make_r_yi_conflict_revision())  # 送达 09:00
        # 决策时刻早于送达 -> 仍按旧版合格
        early = evaluate_reviewer(case, "RV-YI", dt("2024-05-06T08:00:00"))
        self.assertTrue(early.eligible)
        # 决策时刻晚于送达 -> 回避
        late = evaluate_reviewer(case, "RV-YI", dt("2024-05-06T15:00:00"))
        self.assertTrue(late.recused)


class TestPayment(unittest.TestCase):
    def test_r_golden_releases_seven(self):
        svc = CountersignService()
        svc.register_case(build_case_r())
        d = svc.submit_countersign(r_request())
        self.assertEqual(d.status.value, "released")
        self.assertEqual(d.payable_amount, 7)
        self.assertEqual(svc.ledger.paid_total("R"), 7)
        self.assertEqual(len(svc.ledger.orders_for("R")), 1)

    def test_r_conflict_holds(self):
        svc = CountersignService()
        svc.register_case(build_case_r(b_conflict=True))
        d = svc.submit_countersign(r_request(
            at="2024-05-06T15:00:00", key="K-CONF"))
        self.assertEqual(d.status.value, "held")
        self.assertEqual(d.payable_amount, 0)
        self.assertIn("INSUFFICIENT_INDEPENDENT_WITNESSES", d.codes)
        self.assertIn("RECUSED_CONTRACTOR_OVERLAP", d.codes)

    def test_r_receipt_swap_mismatch_holds(self):
        svc = CountersignService()
        svc.register_case(build_case_r(receipt_other_batch=True))
        d = svc.submit_countersign(r_request(key="K-MM"))
        self.assertEqual(d.status.value, "held")
        self.assertEqual(d.payable_amount, 0)
        self.assertIn("BATCH_EVIDENCE_MISMATCH", d.codes)

    def test_offset_reduces_release(self):
        case = build_case_r()
        case.payment_office.already_offset = 2
        svc = CountersignService()
        svc.register_case(case)
        d = svc.submit_countersign(r_request(key="K-OFF"))
        # min(9,7)=7 - 已冲抵2 = 5
        self.assertEqual(d.payable_amount, 5)
        self.assertEqual(svc.ledger.paid_total("R"), 5)

    def test_duplicate_submission_pays_once(self):
        svc = CountersignService()
        svc.register_case(build_case_r())
        req = r_request(key="K-DUP")
        d1 = svc.submit_countersign(req)
        d2 = svc.submit_countersign(req)
        self.assertFalse(d1.duplicate)
        self.assertTrue(d2.duplicate)
        self.assertEqual(len(svc.ledger.orders_for("R")), 1)
        self.assertEqual(svc.ledger.paid_total("R"), 7)


class TestExtension(unittest.TestCase):
    def test_extension_changes_new_countersign_but_old_payment_stands(self):
        case = build_case_extension()
        svc = CountersignService()
        svc.register_case(case)
        d1 = svc.submit_countersign(CountersignRequest(
            "E1", "E", ["W-E-JIA1", "W-E-YI1"], dt("2024-04-02T10:00:00"),
            idempotency_key="KE1"))
        self.assertEqual(d1.payable_amount, 4)
        extend_case_e(case)
        d2 = svc.submit_countersign(CountersignRequest(
            "E2", "E", ["W-E-JIA2", "W-E-YI2"], dt("2024-04-20T10:00:00"),
            idempotency_key="KE2"))
        self.assertEqual(d2.status.value, "held")
        self.assertEqual(
            next(f for f in d2.findings if f.batch_id == "EB2").valid_count, 1)
        self.assertEqual(svc.ledger.paid_total("E"), 4)


class TestRoutes(unittest.TestCase):
    def test_route_a_golden_pays_and_conclusion_minimal(self):
        svc = CountersignService()
        svc.register_case(build_case_r())
        seat = ArbitrationSeat(on_duty=True)
        counter = FundCounter("C-STD", "标准柜", False)
        result = run_route_a(svc, r_request(key="KA"), seat, counter)
        self.assertEqual(result.decision.status.value, "released")
        self.assertEqual(result.decision.payable_amount, 7)
        self.assertIsNotNone(result.conclusion)
        self.assertEqual(result.conclusion.binding_token, "REL-R-3")
        # 最少披露：结论载荷不含关系明细字段
        payload = str(result.conclusion.seal_payload())
        self.assertNotIn("employer", payload)
        self.assertNotIn("2024-05-02", payload)

    def test_stale_conclusion_requires_resign(self):
        case = build_case_r()
        seat = ArbitrationSeat(on_duty=True)
        old = seat.issue_minimal_conclusion(case, dt("2024-04-26T10:00:00"))
        case.declarations.append(make_r_yi_conflict_revision())
        errors = old.verify(case, dt("2024-05-06T15:00:00"))
        self.assertIn("CONCLUSION_STALE_BINDING", errors)
        # 复签后的新结论绑定 REL-R-4 且乙被标记回避
        new = seat.issue_minimal_conclusion(case, dt("2024-05-06T15:00:00"))
        self.assertEqual(new.binding_token, "REL-R-4")
        self.assertFalse(new.eligibility["RV-YI"]["eligible"])

    def test_route_b_pays_with_resolving_correction_while_seat_suspended(self):
        """新关系更正在先且为“解除冲突”的更正；仲裁停办，原审计柜仍可付。"""
        from teaching_chain.model import EmploymentRecord, DeclarationRevision

        case = build_case_r(b_conflict=True)  # 乙当前冲突
        resolving = DeclarationRevision(
            revision_id="DR-R-YI-003", case_id="R", reviewer_id="RV-YI",
            rev_no=3, seq=5, served_at=dt("2024-05-07T09:00:00"),
            amendment_note="再次照实更正：区间确认为验收期之后",
            records=[EmploymentRecord(
                record_id="E-R-YI-1", employer_id="C-R",
                employer_name="恒垒整改工程有限公司", project_id="R",
                project_name="R案", start=date(2024, 5, 2), end=date(2024, 6, 20))])
        case.declarations.append(resolving)

        svc = CountersignService()
        svc.register_case(case)
        seat = ArbitrationSeat(on_duty=False)  # 仲裁当班停办
        counter = FundCounter("CNT-ORIG-AUDIT-01", "原审计柜", True)
        d = run_route_b(svc, r_request(
            at="2024-05-07T14:00:00", key="KB-RESOLVE"), counter).decision
        self.assertEqual(d.status.value, "released")
        self.assertEqual(d.payable_amount, 7)
        self.assertTrue(all(
            not ev.recused for ev in d.eligibility.values() if ev.reviewer_id == "RV-YI"))
        self.assertEqual(svc.ledger.paid_total("R"), 7)


if __name__ == "__main__":
    unittest.main()
