"""教学链协会整改会签 —— 题目全部工况的可执行场景与验收断言。

覆盖：
  D0 模拟案 R 共同正例：甲乙同批、丙未审、无冲突、上限9、合格实收7 → 放7；
     仲裁最少披露结论（通道A）与审计柜关系见证直判（通道B）两路都能付。
  D1 仅把乙的已归档受雇区间照实改为与验收期交叠 → 少一签 → 先留账。
  D2 恢复初始会签，仅把付款处独立实收据换成另一整改批 → 批次错配 → 不得付款。
  D3 业主凭案号查原因与已实付金额；重复提交会签不二次付款。
  D4 新关系更正先到、仲裁席当班停办、原审计柜台仍在 → 通道B实际结论。
  D5 案件移交无权看关系的柜台 → 请合法审计席复核（通道A）；审计停办则待复核。
  D6 换席公告不追溯抹去已生效合格见证。
  D7 正式延长未结案验收期 → 改变新会签可用证据（旧账不追）。
  D8 从 JSON 导入另一案 S 的复核人、日期与独立整改签收，走完付款 + 隐私扫描。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .importer import import_bundle_file, load_bundle
from .model import (
    AcceptanceWindow,
    CaseFile,
    CountersignRequest,
    DeclarationRevision,
    Decision,
    EmploymentRecord,
    PaymentOffice,
    RemediationBatch,
    Reviewer,
    SeatChange,
    WarehouseReceipt,
    Witness,
    WitnessResult,
    WitnessState,
)
from .privacy import scan_forbidden_tokens
from .util import dumps
from .routes import (
    ArbitrationSeat,
    FundCounter,
    RelationshipAccessDenied,
    run_handover,
    run_route_a,
    run_route_b,
)
from .service import CountersignService

FIXTURE_S = Path(__file__).resolve().parent.parent / "fixtures" / "case_s.json"

R_FORBIDDEN_MARKERS = ["SEC-OTHER-R-44X", "P-OTHER-R", "城北实训基地", "博学外包服务公司"]
S_FORBIDDEN_MARKERS = ["SEC-OTHER-S-7Q", "P-OTHER-7", "南方连锁实训营", "远航跨项目人力公司"]


def dt(text: str) -> datetime:
    return datetime.fromisoformat(text)


# ---------------------------------------------------------------------------
# 报告脚手架
# ---------------------------------------------------------------------------

@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    key: str
    title: str
    lines: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)


class Recorder:
    def __init__(self, key: str, title: str):
        self.report = Report(key=key, title=title)

    def line(self, text: str = "") -> None:
        self.report.lines.append(text)

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.report.checks.append(Check(name, bool(ok), detail))
        self.report.lines.append(
            f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else "")
        )

    def kv(self, key: str, value: object) -> None:
        self.report.lines.append(f"      - {key}: {value}")


def describe_decision(d: Decision) -> list[str]:
    lines = [
        f"    结论={d.status.value}  通道={d.route}  本次放款={d.payable_amount}份"
        f"  封顶={d.release_ceiling}  覆盖合格实收={d.covered_qualified_qty}份"
        f"  已冲抵={d.already_offset}  此前已付={d.paid_before}",
    ]
    for msg in d.messages:
        lines.append(f"      · {msg}")
    if d.payment is not None:
        lines.append(f"      >> 付款单 {d.payment.payment_id}：{d.payment.amount} 份"
                     f"（参考号 {d.payment.ref_no}，时间 {d.payment.created_at.isoformat()}）")
    if d.hold is not None:
        lines.append(f"      >> 留账记录 {d.hold.hold_id}：{d.hold.message}")
    if d.duplicate:
        lines.append("      >> 幂等：重复提交，返回首次结论，未产生新付款。")
    return lines


# ---------------------------------------------------------------------------
# 案 R 世界构造
# ---------------------------------------------------------------------------

def make_r_yi_conflict_revision() -> DeclarationRevision:
    """乙的申报修订2：把已归档受雇区间照实改为与 R 验收期交叠。"""
    return DeclarationRevision(
        revision_id="DR-R-YI-002",
        case_id="R",
        reviewer_id="RV-YI",
        rev_no=2,
        seq=4,
        served_at=dt("2024-05-06T09:00:00"),
        amendment_note="照实更正已归档受雇区间：2024-05-02~2024-06-20 改为 2024-04-01~2024-05-15",
        records=[
            EmploymentRecord(
                record_id="E-R-YI-1",
                employer_id="C-R",
                employer_name="恒垒整改工程有限公司",
                project_id="R",
                project_name="R案教学链实训室整改",
                start=date(2024, 4, 1),
                end=date(2024, 5, 15),
                note="照实改为与官方验收期(2024-03-01~2024-04-30)交叠",
            )
        ],
    )


def build_case_r(*, b_conflict: bool = False,
                 receipt_other_batch: bool = False) -> CaseFile:
    from datetime import date

    reviewers = [
        Reviewer("RV-JIA", "甲", 0, dt("2024-02-26T09:10:00")),
        Reviewer("RV-YI", "乙", 1, dt("2024-02-26T09:10:00")),
        Reviewer("RV-BING", "丙", 2, dt("2024-02-26T09:10:00")),
    ]
    windows = [AcceptanceWindow(
        version=1, start=date(2024, 3, 1), end=date(2024, 4, 30),
        issued_at=dt("2024-03-01T09:00:00"), note="R案官方验收期")]
    batches = [
        RemediationBatch("RB-R1", "R案第1整改批（实训室用电安全）", date(2024, 4, 15)),
        RemediationBatch("RB-R2", "R案第2整改批（消防通道畅通）", date(2024, 4, 20)),
    ]
    declarations = [
        DeclarationRevision(
            revision_id="DR-R-JIA-001", case_id="R", reviewer_id="RV-JIA",
            rev_no=1, seq=1, served_at=dt("2024-04-01T10:00:00"),
            amendment_note="开案申报",
            records=[
                EmploymentRecord("E-R-JIA-1", "C-R", "恒垒整改工程有限公司",
                                 "R", "R案教学链实训室整改",
                                 date(2022, 2, 1), date(2023, 11, 30),
                                 "早年受雇于本案承包商，区间不与验收期相交"),
                EmploymentRecord("E-R-JIA-2", "C-OTHER-R",
                                 "博学外包服务公司（其他项目标记 SEC-OTHER-R-44X）",
                                 "P-OTHER-R", "其他项目·城北实训基地",
                                 date(2024, 3, 10), date(2024, 5, 10),
                                 "区间与验收期相交但雇主不是本案承包商，依合取规则不回避；"
                                 "属其他项目受雇细节，业主材料不得出现"),
            ]),
        DeclarationRevision(
            revision_id="DR-R-YI-001", case_id="R", reviewer_id="RV-YI",
            rev_no=1, seq=2, served_at=dt("2024-04-01T10:05:00"),
            amendment_note="开案申报（已归档区间位于验收期之后）",
            records=[
                EmploymentRecord("E-R-YI-1", "C-R", "恒垒整改工程有限公司",
                                 "R", "R案教学链实训室整改",
                                 date(2024, 5, 2), date(2024, 6, 20),
                                 "归档受雇区间：2024-05-02 起，不与 v1 验收期相交"),
            ]),
        DeclarationRevision(
            revision_id="DR-R-BING-001", case_id="R", reviewer_id="RV-BING",
            rev_no=1, seq=3, served_at=dt("2024-04-01T10:10:00"),
            amendment_note="开案申报（丙未审任何批次）",
            records=[
                EmploymentRecord("E-R-BING-1", "C-R", "恒垒整改工程有限公司",
                                 "R", "R案教学链实训室整改",
                                 date(2021, 1, 1), date(2022, 12, 31),
                                 "历史受雇"),
            ]),
    ]
    if b_conflict:
        declarations.append(make_r_yi_conflict_revision())

    witnesses = [
        Witness("W-R-JIA", "R", "RV-JIA", "RB-R1", WitnessResult.PASS,
                date(2024, 4, 18), dt("2024-04-18T15:30:00"),
                "SIG-R-JIA-RB-R1-A1", WitnessState.EFFECTIVE),
        Witness("W-R-YI", "R", "RV-YI", "RB-R1", WitnessResult.PASS,
                date(2024, 4, 19), dt("2024-04-19T11:20:00"),
                "SIG-R-YI-RB-R1-B2", WitnessState.EFFECTIVE),
    ]
    if receipt_other_batch:
        receipts = [WarehouseReceipt(
            receipt_id="WR-R2", source_batch_id="RB-R2",
            warehouse_batch_no="WH1-R-DC-BATCH-20240425-02",
            warehouse="三方仓·东洲交割仓", delivered_at=date(2024, 4, 25),
            received_qty=7, qualified_qty=7, doc_no="WH1-DC-R-0425-B")]
    else:
        receipts = [WarehouseReceipt(
            receipt_id="WR-R1", source_batch_id="RB-R1",
            warehouse_batch_no="WH1-R-DC-BATCH-20240425-01",
            warehouse="三方仓·东洲交割仓", delivered_at=date(2024, 4, 25),
            received_qty=8, qualified_qty=7, doc_no="WH1-DC-R-0425-A")]

    return CaseFile(
        case_id="R",
        title="教学链协会·整改会签模拟案 R",
        owner_name="星链教学管理中心（业主）",
        contractor_id="C-R",
        contractor_name="恒垒整改工程有限公司",
        opened_at=dt("2024-02-26T09:00:00"),
        reviewers=reviewers,
        windows=windows,
        batches=batches,
        declarations=declarations,
        witnesses=witnesses,
        payment_office=PaymentOffice(case_id="R", deposit_cap=9,
                                     already_offset=0, receipts=receipts),
    )


def r_request(*, request_id: str = "CS-R-001", key: str = "CS-R-PACK-001",
              at: str = "2024-04-26T10:00:00",
              witness_ids=("W-R-JIA", "W-R-YI")) -> CountersignRequest:
    return CountersignRequest(
        request_id=request_id, case_id="R", witness_ids=list(witness_ids),
        submitted_at=dt(at), idempotency_key=key)


# ---------------------------------------------------------------------------
# D0 共同正例：两路都能付
# ---------------------------------------------------------------------------

def scenario_d0_golden_two_routes() -> Report:
    rec = Recorder("D0", "D0 模拟案 R 共同正例：甲乙通过同一批，丙未审；两路均放款 7 份")
    rec.line("设定：开案指定复核人 甲(RV-JIA)/乙(RV-YI)/丙(RV-BING)；甲乙各一份独立")
    rec.line("      通过见证并绑定同一整改批 RB-R1；丙无见证。两人对有效验收期")
    rec.line("      (2024-03-01~2024-04-30) 均无本案承包商受雇交叠。")
    rec.line("      付款处：保证金上限 9 份；第三方仓库合格实收 7 份（WR-R1→RB-R1）；已冲抵 0。")

    # 通道 A：仲裁席最少披露结论 + 无关系查看权的标准柜
    case_a = build_case_r()
    svc_a = CountersignService(); svc_a.register_case(case_a)
    seat = ArbitrationSeat(seat_id="ARB-LEGAL-01", on_duty=True)
    std_counter = FundCounter("CNT-STD-01", "付款柜·标准端（无关系查看权）", False)
    req_a = r_request(request_id="CS-R-A1", key="CS-R-PACK-A")
    ra = run_route_a(svc_a, req_a, seat, std_counter)
    dA = ra.decision
    rec.line("【通道 A】仲裁席签发与申报修订号绑定的最少披露结论，标准柜只验本案结论：")
    rec.line("\n".join(describe_decision(dA)))
    conc_json = dumps(ra.conclusion.seal_payload()) if ra.conclusion else ""
    rec.check("A 结论状态=released 且本次放款=7",
              dA.status.value == "released" and dA.payable_amount == 7,
              f"status={dA.status.value}, amount={dA.payable_amount}")
    rec.check("A 已生成 1 张 7 份付款单且台账实付=7",
              dA.payment is not None and dA.payment.amount == 7
              and svc_a.ledger.paid_total("R") == 7)
    rec.check("A 结论绑定关系修订令牌 REL-R-3（三份初始申报）",
              ra.conclusion is not None and ra.conclusion.binding_token == "REL-R-3",
              ra.conclusion.binding_token if ra.conclusion else "无结论")
    rec.check("A 最少披露结论不含任何受雇对象/区间字段",
              "employer" not in conc_json and "start" not in conc_json
              and "interval" not in conc_json.lower())

    # 柜端只验相关案件：拿 S 案结论来验 R 案 -> 案件不符
    case_s = load_bundle(FIXTURE_S)
    conc_s = seat.issue_minimal_conclusion(case_s, dt("2024-07-10T10:00:00"))
    wrong_case_errors = std_counter.verify_conclusion(conc_s, case_a, req_a.submitted_at)
    rec.check("柜端对异案结论直接判 CONCLUSION_WRONG_CASE（只验相关案件）",
              "CONCLUSION_WRONG_CASE" in wrong_case_errors, str(wrong_case_errors))

    # 通道 B：有审计权资金柜收本案必要关系见证，直接重判
    case_b = build_case_r()
    svc_b = CountersignService(); svc_b.register_case(case_b)
    audit_counter = FundCounter("CNT-AUDIT-01", "付款柜·审计权端（持关系见证）", True)
    req_b = r_request(request_id="CS-R-B1", key="CS-R-PACK-B")
    rb = run_route_b(svc_b, req_b, audit_counter)
    dB = rb.decision
    rec.line("【通道 B】申报登记处向审计权资金柜交付本案必要关系见证，柜端自行重新判定：")
    rec.line("\n".join(describe_decision(dB)))
    rec.check("B 结论状态=released 且本次放款=7",
              dB.status.value == "released" and dB.payable_amount == 7,
              f"status={dB.status.value}, amount={dB.payable_amount}")
    rec.check("B 已生成 1 张 7 份付款单且台账实付=7",
              dB.payment is not None and dB.payment.amount == 7
              and svc_b.ledger.paid_total("R") == 7)
    pkg = rb.package
    rec.check("B 关系见证只含本案承包商 C-R 的区间（3 条：甲乙丙各一）",
              pkg is not None and len(pkg.facts) == 3
              and all(f.employer_id == "C-R" for f in pkg.facts),
              f"facts={[(f.reviewer_id, f.employer_id) for f in pkg.facts] if pkg else None}")
    rec.check("B 关系见证排除了其他雇主/其他项目记录（SEC-OTHER-R-44X 不在包内）",
              pkg is not None and "SEC-OTHER-R-44X" not in dumps(pkg.seal_payload())
              and all(f.employer_id != "C-OTHER-R" for f in pkg.facts))
    rec.check("共同正例：两路独立运行结果一致，均释放 7 份",
              dA.payable_amount == dB.payable_amount == 7)
    return rec.report


# ---------------------------------------------------------------------------
# D1 乙的区间照实改为交叠 -> 少一签 -> 留账
# ---------------------------------------------------------------------------

def scenario_d1_conflict_amendment() -> Report:
    rec = Recorder("D1", "D1 工况：乙已归档受雇区间照实改为与验收期交叠 → 两签少一签，先留账")
    case = build_case_r(b_conflict=True)
    svc = CountersignService(); svc.register_case(case)
    counter = FundCounter("CNT-AUDIT-01", "付款柜·审计权端", True)
    req = r_request(at="2024-05-06T15:00:00", request_id="CS-R-CONF",
                    key="CS-R-PACK-CONF")
    rr = run_route_b(svc, req, counter)
    d = rr.decision
    rec.line("变更：乙新增申报修订 DR-R-YI-002(seq=4，2024-05-06 09:00 送达)，")
    rec.line("      将 E-R-YI-1 区间照实改为 2024-04-01~2024-05-15，与验收期")
    rec.line("      2024-03-01~2024-04-30 相交，且雇主正是本案承包商 C-R。")
    rec.line("\n".join(describe_decision(d)))

    yi = d.eligibility.get("RV-YI")
    jia = d.eligibility.get("RV-JIA")
    finding = next(f for f in d.findings if f.batch_id == "RB-R1")
    rec.check("乙被认定回避（recused=True，命中 RECUSED_CONTRACTOR_OVERLAP）",
              yi is not None and yi.recused and yi.reason_code
              == "RECUSED_CONTRACTOR_OVERLAP"
              and yi.conflicts and yi.conflicts[0].overlap_start.isoformat() == "2024-04-01",
              f"conflicts={[(c.overlap_start.isoformat(), c.overlap_end.isoformat()) for c in yi.conflicts] if yi else None}")
    rec.check("甲仍合格（其相交但非本案承包商的受雇不触发回避）",
              jia is not None and jia.eligible and not jia.recused)
    rec.check("RB-R1 可计入独立有效见证仅 1 份（甲），covered=False",
              finding.valid_count == 1 and finding.covered is False
              and finding.recused_reviewer_ids == ["RV-YI"],
              f"valid={finding.valid_reviewer_ids}, recused={finding.recused_reviewer_ids}")
    rec.check("结论=held 且本次放款=0、无付款单、已写留账记录",
              d.status.value == "held" and d.payable_amount == 0 and d.payment is None
              and d.hold is not None and svc.ledger.paid_total("R") == 0,
              f"codes={d.codes}")
    rec.check("原因码包含 INSUFFICIENT_INDEPENDENT_WITNESSES",
              "INSUFFICIENT_INDEPENDENT_WITNESSES" in d.codes)

    view_json = svc.owner_view_json("R")
    rec.line("业主凭案号 R 查询（安全视图）：")
    view = svc.owner_view("R")
    rec.line(f"    实付金额={view.paid_amount} 份；留账 {len(view.holds)} 条；"
             f"最新状态={view.latest['status'] if view.latest else None}")
    for h in view.holds:
        rec.line(f"      · 留账 {h['hold_id']}：{h['reason']}")
    leaks = scan_forbidden_tokens(view_json, R_FORBIDDEN_MARKERS)
    rec.check("业主材料查不到其他项目受雇细节（R 标记零泄漏）", not leaks, f"leaks={leaks}")

    # 通道 A 在同一变更下同样得出留账（仲裁复签新修订后）
    case_a = build_case_r(b_conflict=True)
    svc_a = CountersignService(); svc_a.register_case(case_a)
    seat = ArbitrationSeat(on_duty=True)
    req_a = r_request(at="2024-05-06T15:00:00", request_id="CS-R-CONF-A",
                      key="CS-R-PACK-CONF-A")
    ra = run_route_a(svc_a, req_a, seat, FundCounter("CNT-STD-01", "标准柜", False))
    rec.check("通道 A 依据新修订结论同样判 held/0 放款",
              ra.decision.status.value == "held" and ra.decision.payable_amount == 0,
              f"token={ra.conclusion.binding_token if ra.conclusion else None}")
    return rec.report


# ---------------------------------------------------------------------------
# D2 收据换另一整改批 -> 不得付款
# ---------------------------------------------------------------------------

def scenario_d2_receipt_mismatch() -> Report:
    rec = Recorder("D2", "D2 工况：恢复初始会签，仅付款处独立实收据换成另一整改批 RB-R2 → 不得付款")
    case = build_case_r(receipt_other_batch=True)
    svc = CountersignService(); svc.register_case(case)
    req = r_request(request_id="CS-R-MISMATCH", key="CS-R-PACK-MISMATCH")
    d = svc.submit_countersign(req, route="registry_direct")
    rec.line("恢复初始会签：甲乙对 RB-R1 的两份见证有效、双方均无冲突。")
    rec.line("付款处独立实收据被换为 WR-R2：仓库合格实收 7 份，但交割对应整改批")
    rec.line("是 RB-R2（甲乙从未审过 RB-R2）；甲乙见证绑定的 RB-R1 反而无合格实收。")
    rec.line("\n".join(describe_decision(d)))

    f1 = next(f for f in d.findings if f.batch_id == "RB-R1")
    rec.check("RB-R1 两份见证仍满足 covered=True，但合格实收=0",
              f1.covered is True and f1.valid_count == 2
              and f1.receipt_qualified_qty == 0 and f1.receipt_ids == [])
    rec.check("RB-R2 实收批次被标记 RECEIPT_BATCH_NOT_COUNTERSIGNED",
              "RECEIPT_BATCH_NOT_COUNTERSIGNED" in d.codes)
    rec.check("RB-R1 命中 WITNESSED_BATCH_NO_QUALIFIED_RECEIPT",
              "WITNESSED_BATCH_NO_QUALIFIED_RECEIPT" in d.codes)
    rec.check("汇总原因含 BATCH_EVIDENCE_MISMATCH",
              "BATCH_EVIDENCE_MISMATCH" in d.codes)
    rec.check("结论=held、放款 0、无付款、台账实付 0",
              d.status.value == "held" and d.payable_amount == 0
              and d.payment is None and svc.ledger.paid_total("R") == 0)
    view_json = svc.owner_view_json("R")
    rec.check("业主视图给出批次不一致安全原因且无其他项目细节泄漏",
              "批次不一致" in view_json and not scan_forbidden_tokens(view_json, R_FORBIDDEN_MARKERS))
    return rec.report


# ---------------------------------------------------------------------------
# D3 业主查询 + 重复提交幂等
# ---------------------------------------------------------------------------

def scenario_d3_owner_query_and_idempotency() -> Report:
    rec = Recorder("D3", "D3 业主凭案号查原因/已实付；重复提交会签不二次付款")
    case = build_case_r()
    svc = CountersignService(); svc.register_case(case)
    req1 = r_request(request_id="CS-R-OWN-1", key="CS-R-OWN-PACK")
    d1 = svc.submit_countersign(req1, route="registry_direct")
    rec.line("首次会签提交：")
    rec.line("\n".join(describe_decision(d1)))

    req2 = r_request(request_id="CS-R-OWN-1", key="CS-R-OWN-PACK")  # 同一包重发
    d2 = svc.submit_countersign(req2, route="registry_direct")
    rec.line("同一会签包重复提交（同幂等键）：")
    rec.line("\n".join(describe_decision(d2)))

    req3 = r_request(request_id="CS-R-OWN-2", key=None)  # 换请求号、同见证包
    d3 = svc.submit_countersign(req3, route="registry_direct")
    rec.line("换请求号但同一见证包再次提交（台账封顶兜底）：")
    rec.line("\n".join(describe_decision(d3)))

    rec.check("首次放款 7 并生成付款单", d1.payable_amount == 7 and d1.payment is not None)
    rec.check("第二次返回 duplicate=True 且金额仍为首次结论",
              d2.duplicate is True and d2.payable_amount == 7)
    rec.check("第三次走台账兜底：ALREADY_SETTLED、本次放款 0",
              d3.status.value == "released" and d3.payable_amount == 0
              and "ALREADY_SETTLED" in d3.codes and d3.payment is None)
    rec.check("台账仅 1 张付款单、累计实付=7（绝不二次付款）",
              len(svc.ledger.orders_for("R")) == 1
              and svc.ledger.paid_total("R") == 7,
              f"orders={[o.payment_id for o in svc.ledger.orders_for('R')]}")

    view = svc.owner_view("R")
    view_json = dumps(view)
    rec.line("业主凭案号 R 查询结果（OwnerView 摘要）：")
    rec.kv("案号/标题", f"{view.case_id} / {view.title}")
    rec.kv("业主/本案承包商", f"{view.owner_name} / {view.contractor_name}")
    rec.kv("验收期", f"v{view.acceptance_window['version']} "
                    f"{view.acceptance_window['start']}~{view.acceptance_window['end']}")
    rec.kv("保证金上限/已冲抵/已经实付",
            f"{view.deposit_cap} / {view.already_offset} / {view.paid_amount} 份")
    rec.kv("付款记录", [(p["payment_id"], p["amount"]) for p in view.payments])
    rec.kv("最新结论原因", [r["text"] for r in view.latest["reasons"]])
    rec.check("业主视图 paid_amount=7 且含付款记录",
              view.paid_amount == 7 and len(view.payments) == 1
              and view.payments[0]["amount"] == 7)
    rec.check("业主视图包含可读原因（会签通过/释放）",
              any("释放" in r["text"] for r in view.latest["reasons"]))
    leaks = scan_forbidden_tokens(view_json, R_FORBIDDEN_MARKERS)
    rec.check("业主材料无其他项目受雇细节标记", not leaks, f"leaks={leaks}")

    try:
        svc.owner_view("R-NO-SUCH-CASE")
        rec.check("业主查询不存在案号 -> CaseNotFoundError", False)
    except KeyError:
        rec.check("业主查询不存在案号 -> CaseNotFoundError（由 API 映射为 404）", True)
    return rec.report


# ---------------------------------------------------------------------------
# D6 换席公告不追溯抹去已生效见证
# ---------------------------------------------------------------------------

def scenario_d6_seat_change() -> Report:
    rec = Recorder("D6", "D6 换席公告不追溯抹去已生效的合格见证")
    case = build_case_r()
    svc = CountersignService(); svc.register_case(case)
    req = r_request(request_id="CS-R-SEAT-1", key="CS-R-SEAT-PACK")
    d0 = svc.submit_countersign(req, route="B_audit_counter_relationship_witness")
    rec.line("换席前会签已生效并放款：")
    rec.line("\n".join(describe_decision(d0)))

    ding = Reviewer("RV-DING", "丁", 1, dt("2024-04-28T09:00:00"))
    change = SeatChange(
        event_id="SC-R-001", case_id="R", announced_at=dt("2024-04-28T09:00:00"),
        seat_index=1, old_reviewer_id="RV-YI", new_reviewer_id="RV-DING",
        note="换席公告：乙席位改由丁接任")
    svc.announce_seat_change(change, new_reviewer=ding)
    rec.line("2024-04-28 发布换席公告 SC-R-001：乙(RV-YI) 席位换为 丁(RV-DING)。")

    yi_witness = next(w for w in case.witnesses if w.witness_id == "W-R-YI")
    rec.check("乙的已生效见证 W-R-YI 仍在档且 state=effective（未被公告抹去）",
              yi_witness is not None and yi_witness.state == WitnessState.EFFECTIVE)
    rec.check("案件保留换席公告记录且乙标记为离任席位、丁入席",
              len(case.seat_changes) == 1
              and next(r for r in case.reviewers if r.reviewer_id == "RV-YI").active is False
              and any(r.reviewer_id == "RV-DING" and r.active for r in case.reviewers))
    rec.check("台账实付仍为 7，未因换席冲回", svc.ledger.paid_total("R") == 7)

    d_dup = svc.submit_countersign(req, route="B_audit_counter_relationship_witness")
    rec.check("换席后重复提交原会签 -> 幂等 duplicate，不二次付款",
              d_dup.duplicate is True and len(svc.ledger.orders_for("R")) == 1)

    view = svc.owner_view("R")
    rec.check("业主时间线含换席公告安全说明，且实付仍为 7",
              view.paid_amount == 7
              and any(t["kind"] == "seat_change" and "不追溯" in t["text"]
                      for t in view.timeline))
    return rec.report


# ---------------------------------------------------------------------------
# D7 验收期正式延长改变新会签证据
# ---------------------------------------------------------------------------

def build_case_extension() -> CaseFile:
    from datetime import date
    reviewers = [
        Reviewer("E-JIA", "甲", 0, dt("2024-01-05T09:10:00")),
        Reviewer("E-YI", "乙", 1, dt("2024-01-05T09:10:00")),
        Reviewer("E-BING", "丙", 2, dt("2024-01-05T09:10:00")),
    ]
    windows = [AcceptanceWindow(
        version=1, start=date(2024, 1, 10), end=date(2024, 3, 31),
        issued_at=dt("2024-01-10T09:00:00"), note="E案官方验收期 v1")]
    batches = [RemediationBatch("EB1", "E案第1整改批", date(2024, 3, 15))]
    declarations = [
        DeclarationRevision(
            revision_id="DR-E-JIA-001", case_id="E", reviewer_id="E-JIA",
            rev_no=1, seq=1, served_at=dt("2024-01-08T10:00:00"),
            amendment_note="开案申报",
            records=[EmploymentRecord("E-E-JIA-1", "C-E", "长链工程承建商",
                                      "E", "E案整改",
                                      date(2022, 1, 1), date(2023, 6, 30))]),
        DeclarationRevision(
            revision_id="DR-E-YI-001", case_id="E", reviewer_id="E-YI",
            rev_no=1, seq=2, served_at=dt("2024-01-08T10:05:00"),
            amendment_note="开案申报",
            records=[EmploymentRecord("E-E-YI-1", "C-E", "长链工程承建商",
                                      "E", "E案整改",
                                      date(2024, 4, 1), date(2024, 4, 30),
                                      "v1 验收期 3/31 截止，该区间在验收期之后")]),
        DeclarationRevision(
            revision_id="DR-E-BING-001", case_id="E", reviewer_id="E-BING",
            rev_no=1, seq=3, served_at=dt("2024-01-08T10:10:00"),
            amendment_note="开案申报",
            records=[EmploymentRecord("E-E-BING-1", "C-E", "长链工程承建商",
                                      "E", "E案整改",
                                      date(2020, 1, 1), date(2021, 12, 31))]),
    ]
    witnesses = [
        Witness("W-E-JIA1", "E", "E-JIA", "EB1", WitnessResult.PASS,
                date(2024, 3, 20), dt("2024-03-20T15:00:00"), "SIG-E-JIA-EB1"),
        Witness("W-E-YI1", "E", "E-YI", "EB1", WitnessResult.PASS,
                date(2024, 3, 21), dt("2024-03-21T10:00:00"), "SIG-E-YI-EB1"),
    ]
    receipts = [WarehouseReceipt("WR-E1", "EB1", "WH9-E-B1", "三方仓·南链仓",
                                  date(2024, 3, 25), 4, 4, "DOC-E-1")]
    return CaseFile("E", "教学链协会·验收期延长工况案 E", "南链实训中心（业主）",
                    "C-E", "长链工程承建商", dt("2024-01-05T09:00:00"),
                    reviewers, windows, batches, declarations, witnesses,
                    PaymentOffice("E", deposit_cap=5, already_offset=0, receipts=receipts))


def extend_case_e(case: CaseFile) -> None:
    from datetime import date
    case.windows.append(AcceptanceWindow(
        version=2, start=date(2024, 1, 10), end=date(2024, 4, 30),
        issued_at=dt("2024-04-10T09:00:00"),
        note="正式延长尚未结案 E 案的验收期至 2024-04-30"))
    case.batches.append(RemediationBatch("EB2", "E案第2整改批", date(2024, 4, 12)))
    case.witnesses.extend([
        Witness("W-E-JIA2", "E", "E-JIA", "EB2", WitnessResult.PASS,
                date(2024, 4, 15), dt("2024-04-15T14:00:00"), "SIG-E-JIA-EB2"),
        Witness("W-E-YI2", "E", "E-YI", "EB2", WitnessResult.PASS,
                date(2024, 4, 15), dt("2024-04-15T16:00:00"), "SIG-E-YI-EB2"),
    ])
    case.payment_office.receipts.append(WarehouseReceipt(
        "WR-E2", "EB2", "WH9-E-B2", "三方仓·南链仓", date(2024, 4, 18),
        3, 3, "DOC-E-2"))


def scenario_d7_extension() -> Report:
    rec = Recorder("D7", "D7 正式延长未结案验收期 → 改变新会签可用证据（已放款不追）")
    case = build_case_extension()
    svc = CountersignService(); svc.register_case(case)

    req1 = CountersignRequest("CS-E-1", "E", ["W-E-JIA1", "W-E-YI1"],
                              dt("2024-04-02T10:00:00"), idempotency_key="CS-E-PACK-1")
    d1 = svc.submit_countersign(req1, route="registry_direct")
    rec.line("延长前（验收期 v1 截至 2024-03-31）对 EB1 会签：")
    rec.line("\n".join(describe_decision(d1)))
    rec.check("v1 下乙 4 月的受雇区间在验收期之后 → 不冲突，EB1 两路见证有效，放 4",
              d1.status.value == "released" and d1.payable_amount == 4
              and d1.payment is not None and d1.payment.amount == 4)

    extend_case_e(case)
    rec.line("2024-04-10 正式延长验收期为 v2（2024-01-10~2024-04-30），案件仍 open；")
    rec.line("      新增 EB2 批次及甲乙 2024-04-15 的见证、WR-E2 合格实收 3。")

    # 时间版本语义的直接断言
    from .rules import evaluate_reviewer
    yi_before = evaluate_reviewer(case, "E-YI", dt("2024-04-02T10:00:00"))
    yi_after = evaluate_reviewer(case, "E-YI", dt("2024-04-20T10:00:00"))
    rec.check("同一乙的同一区间：v1 时刻评估合格、v2 时刻评估回避",
              yi_before.eligible and not yi_after.eligible
              and yi_after.recused and bool(yi_after.conflicts))

    # 旧仲裁结论绑定 v1 验收期，在 v2 下核验 -> 绑定失效须复签
    seat = ArbitrationSeat(on_duty=True)
    conc_old = seat.issue_minimal_conclusion(case, dt("2024-04-02T10:00:00"))
    stale_errors = conc_old.verify(case, dt("2024-04-20T10:00:00"))
    rec.check("绑定验收期 v1 的旧结论在延长后核验命中 CONCLUSION_STALE_BINDING",
              "CONCLUSION_STALE_BINDING" in stale_errors, str(stale_errors))

    req2 = CountersignRequest("CS-E-2", "E", ["W-E-JIA2", "W-E-YI2"],
                              dt("2024-04-20T10:00:00"), idempotency_key="CS-E-PACK-2")
    d2 = svc.submit_countersign(req2, route="registry_direct")
    rec.line("延长后对 EB2 发起新会签：")
    rec.line("\n".join(describe_decision(d2)))
    f2 = next(f for f in d2.findings if f.batch_id == "EB2")
    rec.check("v2 下乙对 EB2 的见证因回避失效，EB2 仅甲 1 签 → held/0",
              d2.status.value == "held" and d2.payable_amount == 0
              and f2.valid_count == 1 and f2.recused_reviewer_ids == ["E-YI"])
    rec.check("此前 EB1 已实付 4 份保留不追，台账累计实付=4、付款单仍 1 张",
              svc.ledger.paid_total("E") == 4
              and len(svc.ledger.orders_for("E")) == 1
              and svc.ledger.orders_for("E")[0].amount == 4)
    view = svc.owner_view("E")
    rec.check("业主视图时间线同时保留 v1/v2 验收期与已实付 4",
              view.paid_amount == 4 and len([t for t in view.timeline
                                             if t["kind"] == "acceptance_window"]) == 2)
    return rec.report


# ---------------------------------------------------------------------------
# D4 新关系更正先到 + 仲裁停办 + 原柜台仍在（通道 B 实际结论）
# ---------------------------------------------------------------------------

def scenario_d4_disruption() -> Report:
    rec = Recorder("D4", "D4 工况：新关系更正先到、仲裁席当班停办、原审计柜台仍在 → 本路实际结论")
    case = build_case_r()  # 初始干净正例
    svc = CountersignService(); svc.register_case(case)
    seat = ArbitrationSeat(seat_id="ARB-LEGAL-01", on_duty=True)
    original_counter = FundCounter("CNT-ORIG-AUDIT-01", "原付款柜·审计权端（仍在营业）", True)
    std_counter = FundCounter("CNT-STD-02", "标准柜", False)

    t1 = dt("2024-05-06T09:00:00")
    conc_v1 = seat.issue_minimal_conclusion(case, t1)
    rec.line(f"09:00 仲裁席就初始申报签发结论 {conc_v1.conclusion_id}"
              f"（绑定 {conc_v1.binding_token}，乙合格），柜端当时核验通过。")

    t2 = dt("2024-05-06T09:30:00")
    case.declarations.append(make_r_yi_conflict_revision())
    rec.line("09:30 乙的关系更正 DR-R-YI-002 按时送达（新关系更正先到）："
             "区间改为与验收期交叠 → 关系令牌升至 REL-R-4。")

    t3 = dt("2024-05-06T10:00:00")
    seat.on_duty = False
    seat.suspended_note = "仲裁席当班停办（系统状态：停办）"
    rec.line("10:00 仲裁席当班停办，无法对 REL-R-4 复签；原审计柜台 CNT-ORIG-AUDIT-01 仍在。")

    t4 = dt("2024-05-06T14:00:00")
    stale = conc_v1.verify(case, t4)
    rec.line(f"14:00 会签截止判定：旧结论 {conc_v1.conclusion_id} 核验结果={stale}")
    rec.check("旧结论因修订绑定过期被拒（CONCLUSION_STALE_BINDING）",
              "CONCLUSION_STALE_BINDING" in stale)

    req_a = r_request(request_id="CS-R-D4-A", key="CS-R-D4-ROUTE-A", at="2024-05-06T14:00:00")
    ra = run_route_a(svc, req_a, seat, std_counter)
    rec.line("尝试通道 A（仲裁最少披露）：")
    rec.line("\n".join(describe_decision(ra.decision)))
    rec.check("通道 A 因仲裁停办得到 PENDING_AUDIT（ARBITRATION_SEAT_SUSPENDED），未放款",
              ra.decision.status.value == "pending_audit"
              and "ARBITRATION_SEAT_SUSPENDED" in ra.decision.codes
              and ra.decision.payable_amount == 0)

    req_b = r_request(request_id="CS-R-D4-B", key="CS-R-D4-ROUTE-B", at="2024-05-06T14:00:00")
    rb = run_route_b(svc, req_b, original_counter)
    d = rb.decision
    rec.line("原审计柜台走通道 B：交付/读取本案必要关系见证并直接纳入 09:30 按时更正重新判定：")
    rec.line("\n".join(describe_decision(d)))
    yi = d.eligibility.get("RV-YI")
    pkg_yi = next((f for f in rb.package.facts if f.reviewer_id == "RV-YI"), None)
    rec.check("通道 B 包内已含乙更正后的交叠区间（2024-04-01 起）",
              pkg_yi is not None and pkg_yi.start.isoformat() == "2024-04-01"
              and pkg_yi.revision_id == "DR-R-YI-002")
    rec.check("通道 B 重判：乙回避、RB-R1 仅甲 1 签 → held/0 留账",
              d.status.value == "held" and d.payable_amount == 0
              and yi is not None and yi.recused
              and any(f.batch_id == "RB-R1" and f.valid_count == 1 for f in d.findings))
    rec.check("全程未依赖仲裁复签即得出正确实体结论，台账实付=0",
              svc.ledger.paid_total("R") == 0 and d.payment is None)
    rec.line("本路实际结论：更正先到且仲裁停办时，仍在营业的原审计柜依按时更正重判，")
    rec.line("          认定乙回避、有效见证仅甲一份 → 整改保证金 0 份释放、先留账并可凭案号查因。")
    return rec.report


# ---------------------------------------------------------------------------
# D5 移交无权柜台 -> 合法审计席复核
# ---------------------------------------------------------------------------

def scenario_d5_handover() -> Report:
    rec = Recorder("D5", "D5 移交无权看关系的柜台 → 请合法审计席复核；审计停办则待复核")
    # 正例：移交后审计席在岗 -> 通道 A 复核通过 -> 付 7
    case = build_case_r()
    svc = CountersignService(); svc.register_case(case)
    std = FundCounter("CNT-STD-HO", "移交接收柜·无关系查看权", False)
    seat = ArbitrationSeat(seat_id="ARB-LEGAL-01", on_duty=True)

    req_direct = r_request(request_id="CS-R-HO-DIRECT", key="CS-R-HO-DIRECT")
    denied = None
    try:
        run_route_b(svc, req_direct, std)
    except RelationshipAccessDenied as exc:
        denied = exc
    rec.check("无权柜台直接走关系见证直判被拒 RELATION_ACCESS_DENIED",
              denied is not None and denied.code == "RELATION_ACCESS_DENIED")

    req = r_request(request_id="CS-R-HO-1", key="CS-R-HO-PACK")
    hr = run_handover(svc, req, std, seat, from_counter_id="CNT-AUDIT-01")
    d = hr.decision
    rec.line("移交后由合法审计席签发最少披露结论、接收柜核验并判定：")
    rec.line("\n".join(describe_decision(d)))
    rec.check("移交场景路由标记为 A_after_handover_legal_audit",
              hr.route_name == "A_after_handover_legal_audit")
    rec.check("审计复核后结论 released、放款 7、付款单 1 张",
              d.status.value == "released" and d.payable_amount == 7
              and d.payment is not None and svc.ledger.paid_total("R") == 7
              and hr.conclusion is not None and hr.conclusion.binding_token == "REL-R-3")
    rec.check("接收柜全程未取得关系明细（结论 JSON 无 employer/区间）",
              "employer" not in dumps(hr.conclusion.seal_payload()))

    # 反例：审计席停办 -> 无权柜台只能待合法审计复核
    case2 = build_case_r()
    svc2 = CountersignService(); svc2.register_case(case2)
    std2 = FundCounter("CNT-STD-HO2", "移交接收柜·无关系查看权", False)
    seat2 = ArbitrationSeat(on_duty=False)
    req2 = r_request(request_id="CS-R-HO-2", key="CS-R-HO-PACK-2")
    hr2 = run_handover(svc2, req2, std2, seat2)
    d2 = hr2.decision
    rec.line("审计席停办时的移交工况：")
    rec.line("\n".join(describe_decision(d2)))
    rec.check("无权柜台 + 审计停办 → PENDING_AUDIT 留账、0 放款",
              d2.status.value == "pending_audit" and d2.payable_amount == 0
              and "RELATION_ACCESS_DENIED" in d2.codes
              and "ARBITRATION_SEAT_SUSPENDED" in d2.codes
              and svc2.ledger.paid_total("R") == 0)
    return rec.report


# ---------------------------------------------------------------------------
# D8 导入另一案 S 完整走完付款
# ---------------------------------------------------------------------------

def scenario_d8_import_other_case() -> Report:
    rec = Recorder("D8", "D8 导入另一案 S 的复核人/日期/独立整改签收，实际走完付款")
    svc = CountersignService()
    case_s = import_bundle_file(FIXTURE_S, svc)
    rec.line(f"从 {FIXTURE_S.name} 导入案件 {case_s.case_id}：{case_s.title}")
    rec.line(f"      复核人：{[(r.reviewer_id, r.name) for r in case_s.reviewers]}（开案指定三名，己未审）")
    rec.line(f"      验收期：{case_s.windows[0].start}~{case_s.windows[0].end}；"
             f"申报修订 {len(case_s.declarations)} 份；独立签收见证 "
             f"{[(w.witness_id, w.reviewer_id, w.batch_id, w.signature_id) for w in case_s.witnesses]}")
    rec.line(f"      付款处：上限 {case_s.payment_office.deposit_cap}，"
             f"已冲抵 {case_s.payment_office.already_offset}，"
             f"合格实收 {[r.qualified_qty for r in case_s.payment_office.receipts]}")

    counter = FundCounter("CNT-AUDIT-S", "S案审计权资金柜", True)
    req = CountersignRequest("CS-S-001", "S", ["W-S-DING", "W-S-WU"],
                             dt("2024-07-10T10:00:00"), idempotency_key="CS-S-PACK-001")
    rb = run_route_b(svc, req, counter)
    d = rb.decision
    rec.line("导入数据经通道 B（本案必要关系见证 + 按时更正）判定：")
    rec.line("\n".join(describe_decision(d)))
    rec.check("S 案：丁戊两份独立见证覆盖 RB-S1（己未审），无回避",
              any(f.batch_id == "RB-S1" and f.covered and f.valid_count == 2
                  for f in d.findings)
              and all(not ev.recused for ev in d.eligibility.values()))
    rec.check("S 案金额：min(上限6, 合格实收5)=5，减已冲抵1 → 实放 4",
              d.status.value == "released" and d.payable_amount == 4
              and d.release_ceiling == 5 and d.payment is not None
              and d.payment.amount == 4 and svc.ledger.paid_total("S") == 4,
              f"ceiling={d.release_ceiling}, payable={d.payable_amount}")

    d_dup = run_route_b(svc, CountersignRequest(
        "CS-S-001", "S", ["W-S-DING", "W-S-WU"],
        dt("2024-07-10T10:00:00"), idempotency_key="CS-S-PACK-001"), counter).decision
    rec.check("S 案重复提交不二次付款（duplicate，付款单仍 1 张）",
              d_dup.duplicate is True and len(svc.ledger.orders_for("S")) == 1)

    # 同一导入包走通道 A 也能付（导入数据与两条通道兼容）
    svc_a = CountersignService()
    import_bundle_file(FIXTURE_S, svc_a)
    seat = ArbitrationSeat(on_duty=True)
    req_a = CountersignRequest("CS-S-A1", "S", ["W-S-DING", "W-S-WU"],
                               dt("2024-07-10T10:00:00"), idempotency_key="CS-S-PACK-A")
    ra = run_route_a(svc_a, req_a, seat, FundCounter("CNT-STD-S", "S案标准柜", False))
    rec.check("导入 S 经通道 A 同样实放 4",
              ra.decision.status.value == "released" and ra.decision.payable_amount == 4
              and svc_a.ledger.paid_total("S") == 4)

    # 跨案同库隐私：再登记 R，业主视图互不可见对方项目的受雇细节
    svc.register_case(build_case_r())
    view_s = svc.owner_view_json("S")
    view_r = svc.owner_view_json("R")
    leaks_s = scan_forbidden_tokens(view_s, S_FORBIDDEN_MARKERS + R_FORBIDDEN_MARKERS)
    leaks_r = scan_forbidden_tokens(view_r, R_FORBIDDEN_MARKERS + S_FORBIDDEN_MARKERS)
    rec.check("S 业主材料无其他项目(P-OTHER-7)受雇细节，也无 R 案标记",
              not leaks_s, f"leaks={leaks_s}")
    rec.check("R 业主材料无 S 案其他项目标记", not leaks_r, f"leaks={leaks_r}")
    pkg_text = dumps(rb.package.seal_payload())
    rec.check("S 关系见证包本身也不含其他项目雇主记录",
              not scan_forbidden_tokens(pkg_text, S_FORBIDDEN_MARKERS))
    return rec.report


# ---------------------------------------------------------------------------
# 汇总入口
# ---------------------------------------------------------------------------

SCENARIO_FUNCS = [
    scenario_d0_golden_two_routes,
    scenario_d1_conflict_amendment,
    scenario_d2_receipt_mismatch,
    scenario_d3_owner_query_and_idempotency,
    scenario_d4_disruption,
    scenario_d5_handover,
    scenario_d6_seat_change,
    scenario_d7_extension,
    scenario_d8_import_other_case,
]


def run_demo() -> tuple[list[Report], bool]:
    reports: list[Report] = []
    print("=" * 78)
    print("教学链协会 · 整改保证金会签服务 —— 全工况演示")
    print("规则：开案三名复核人；两份独立有效通过见证方支持放款；")
    print("      受雇于本案承包商且区间与现行官方验收期相交 -> 回避；")
    print("      见证必须绑定实际审过的整改批次；批次实收须闭合。")
    print("=" * 78)
    for func in SCENARIO_FUNCS:
        rep = func()
        reports.append(rep)
        print("\n" + "#" * 78)
        print(f"[{rep.key}] {rep.title}")
        print("#" * 78)
        for line in rep.lines:
            print(line)
        passed = sum(c.ok for c in rep.checks)
        total = len(rep.checks)
        print(f"  --> {rep.key} 断言 {passed}/{total} 通过")
    total_checks = sum(len(r.checks) for r in reports)
    passed_checks = sum(sum(c.ok for c in r.checks) for r in reports)
    all_ok = all(r.ok for r in reports)
    print("\n" + "=" * 78)
    print(f"验收汇总：{passed_checks}/{total_checks} 项断言通过；"
          f"工况报告 {'全部满足' if all_ok else '存在失败'}")
    print("=" * 78)
    return reports, all_ok


def run_acceptance() -> bool:
    _, all_ok = run_demo()
    return all_ok


def build_http_service() -> CountersignService:
    """供 HTTP 服务使用的预置服务：R 正例 + 导入 S。"""
    svc = CountersignService()
    svc.register_case(build_case_r())
    import_bundle_file(FIXTURE_S, svc)
    return svc
