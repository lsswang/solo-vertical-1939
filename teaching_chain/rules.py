"""纯领域规则：受雇区间相交、回避、见证批次覆盖、放款金额计算。

所有函数不依赖 Web/存储，便于单测与两条治理通道（仲裁结论 / 审计柜直判）共用。
"""

from __future__ import annotations

from datetime import date, datetime

from .messages import internal_text
from .model import (
    AcceptanceWindow,
    BatchFinding,
    CaseFile,
    ConflictFact,
    CountersignRequest,
    Decision,
    DecisionStatus,
    EmploymentRecord,
    Reason,
    ReviewerEligibility,
    Witness,
    WitnessResult,
    WitnessState,
)


# ---------------------------------------------------------------------------
# 时间区间
# ---------------------------------------------------------------------------

def overlap_interval(
    a_start: date, a_end: date | None, b_start: date, b_end: date
) -> tuple[date, date] | None:
    """两个闭区间是否相交；``a_end=None`` 表示受雇至今。返回交集区间。"""
    a_end_eff = a_end or date.max
    start = max(a_start, b_start)
    end = min(a_end_eff, b_end)
    if start <= end:
        return start, end
    return None


def window_at(case: CaseFile, at: datetime) -> AcceptanceWindow:
    """决策时刻应采用的官方验收期版本：已正式签发且不晚于 ``at`` 的最新版本。"""
    issued = [w for w in case.windows if w.issued_at <= at]
    if issued:
        return max(issued, key=lambda w: (w.version, w.issued_at))
    return max(case.windows, key=lambda w: w.version)


def revisions_for_reviewer(case: CaseFile, reviewer_id: str):
    return sorted(
        [r for r in case.declarations if r.reviewer_id == reviewer_id],
        key=lambda r: (r.seq, r.rev_no),
    )


def revision_at(case: CaseFile, reviewer_id: str, at: datetime):
    """``at`` 时刻已按时送达的最新申报修订；若无则取最早一版（数据均预先送达）。"""
    revs = revisions_for_reviewer(case, reviewer_id)
    timely = [r for r in revs if r.served_at <= at]
    if timely:
        return max(timely, key=lambda r: (r.seq, r.rev_no))
    return revs[0]


def binding_revisions(case: CaseFile, at: datetime) -> dict[str, str]:
    """当前关系状态下每位复核人绑定的申报修订号。"""
    return {rv.reviewer_id: revision_at(case, rv.reviewer_id, at).revision_id
            for rv in case.reviewers}


def relationship_token(case: CaseFile, at: datetime) -> str:
    """关系修订号令牌：等于 ``at`` 之前已送达的最高全局修订序号。

    仲裁席最少披露结论必须与该令牌（及逐人修订号）绑定；关系一变令牌即变，
    旧结论随即失效、须复签。
    """
    served = [r.seq for r in case.declarations if r.served_at <= at]
    seq = max(served) if served else 0
    return f"REL-{case.case_id}-{seq}"


def reviewer_name(case: CaseFile, reviewer_id: str) -> str:
    for rv in case.reviewers:
        if rv.reviewer_id == reviewer_id:
            return rv.name
    return reviewer_id


# ---------------------------------------------------------------------------
# 回避评估
# ---------------------------------------------------------------------------

def evaluate_reviewer(
    case: CaseFile,
    reviewer_id: str,
    at: datetime,
    window: AcceptanceWindow | None = None,
    records_override: list[EmploymentRecord] | None = None,
) -> ReviewerEligibility:
    """评估一名复核人在 ``at`` 决策时刻的回避状态。

    回避的充要条件（两条同时满足）：
      1. 某段受雇区间与本案**现行有效官方验收期**相交；
      2. 该段受雇的雇主就是**本案承包商**。
    仅与验收期相交但雇主不是本案承包商的，不回避（合取规则）。
    """
    window = window or window_at(case, at)
    rev = revision_at(case, reviewer_id, at)
    records = records_override if records_override is not None else rev.records

    conflicts: list[ConflictFact] = []
    for rec in records:
        if rec.employer_id != case.contractor_id:
            continue
        hit = overlap_interval(rec.start, rec.end, window.start, window.end)
        if hit is not None:
            conflicts.append(
                ConflictFact(
                    record_id=rec.record_id,
                    employer_id=rec.employer_id,
                    employer_name=rec.employer_name,
                    start=rec.start,
                    end=rec.end,
                    overlap_start=hit[0],
                    overlap_end=hit[1],
                )
            )

    recused = bool(conflicts)
    return ReviewerEligibility(
        reviewer_id=reviewer_id,
        name=reviewer_name(case, reviewer_id),
        eligible=not recused,
        recused=recused,
        reason_code=Reason.RECUSED_CONTRACTOR_OVERLAP.value if recused else None,
        declaration_revision_id=rev.revision_id,
        conflicts=conflicts,
    )


def evaluate_all(
    case: CaseFile,
    at: datetime,
    reviewer_ids: set[str] | list[str] | None = None,
) -> dict[str, ReviewerEligibility]:
    if reviewer_ids is None:
        reviewer_ids = {rv.reviewer_id for rv in case.reviewers}
    else:
        reviewer_ids = set(reviewer_ids)
    # 见证/申报中出现、但换席后不在当前席位列表的人也要能被评估（旧见证不抹去）
    reviewer_ids |= {r.reviewer_id for r in case.declarations}
    reviewer_ids |= {w.reviewer_id for w in case.witnesses}
    return {rid: evaluate_reviewer(case, rid, at) for rid in sorted(reviewer_ids)}


def eligibility_from_scoped_facts(
    case: CaseFile,
    at: datetime,
    facts: list,  # list[ScopedRelationshipFact]，鸭子类型
) -> dict[str, ReviewerEligibility]:
    """有审计权的资金柜依据“本案必要关系见证”自行重新判定（不依赖仲裁结论）。"""
    window = window_at(case, at)
    by_reviewer: dict[str, list[EmploymentRecord]] = {}
    rev_ref: dict[str, str] = {}
    for f in facts:
        by_reviewer.setdefault(f.reviewer_id, []).append(
            EmploymentRecord(
                record_id=f.record_id,
                employer_id=f.employer_id,
                employer_name=f.employer_name,
                project_id=case.case_id,  # 作用域已限定本案承包商
                project_name=case.title,
                start=f.start,
                end=f.end,
                note="来自本案必要关系见证",
            )
        )
        rev_ref[f.reviewer_id] = f.revision_id

    result: dict[str, ReviewerEligibility] = {}
    for rid, records in by_reviewer.items():
        ev = evaluate_reviewer(case, rid, at, window=window, records_override=records)
        ev.declaration_revision_id = rev_ref.get(rid)
        result[rid] = ev
    # 没有任何关系事实的指定复核人（例如从未有本案承包商受雇记录）视为合格
    for rv in case.reviewers:
        if rv.reviewer_id not in result:
            result[rv.reviewer_id] = ReviewerEligibility(
                reviewer_id=rv.reviewer_id,
                name=rv.name,
                eligible=True,
                recused=False,
                reason_code=None,
                declaration_revision_id=revision_at(case, rv.reviewer_id, at).revision_id,
            )
    return result


# ---------------------------------------------------------------------------
# 会签判定
# ---------------------------------------------------------------------------

def _basic_witness_valid(case: CaseFile, w: Witness) -> str | None:
    """见证自身的形式有效性；返回原因码或 None。"""
    if w.result != WitnessResult.PASS:
        return Reason.WITNESS_NOT_PASS.value
    if w.state != WitnessState.EFFECTIVE:
        return Reason.WITNESS_NOT_EFFECTIVE.value
    if not any(rv.reviewer_id == w.reviewer_id for rv in case.reviewers):
        return Reason.REVIEWER_NOT_DESIGNATED.value
    if not any(b.batch_id == w.batch_id for b in case.batches):
        return Reason.WITNESS_BATCH_UNKNOWN.value
    return None


def compute_decision(
    *,
    request: CountersignRequest,
    case: CaseFile,
    eligibility: dict[str, ReviewerEligibility],
    paid_total: int,
    route: str,
    created_at: datetime,
    conclusion_id: str | None = None,
    binding_token: str | None = None,
) -> Decision:
    """根据会签包、回避评估、付款处数据与台账计算放款结论（纯函数）。"""
    po = case.payment_office
    codes: list[str] = []
    messages: list[str] = []
    findings: list[BatchFinding] = []

    registry = {w.witness_id: w for w in case.witnesses}
    package: list[Witness] = []
    for wid in request.witness_ids:
        w = registry.get(wid)
        if w is None:
            codes.append(Reason.WITNESS_BATCH_UNKNOWN.value)
            messages.append(internal_text(
                Reason.WITNESS_BATCH_UNKNOWN.value, witness=wid, batch="?"))
            continue
        bad = _basic_witness_valid(case, w)
        if bad is not None:
            codes.append(bad)
            messages.append(internal_text(
                bad, witness=wid, reviewer=w.reviewer_id, batch=w.batch_id))
            continue
        package.append(w)

    # 按整改批次归组会签包内见证（同一复核人同批只计一份独立见证）
    batch_order: list[str] = []
    by_batch: dict[str, list[Witness]] = {}
    for w in package:
        if w.batch_id not in by_batch:
            by_batch[w.batch_id] = []
            batch_order.append(w.batch_id)
        by_batch[w.batch_id].append(w)

    covered_batches: set[str] = set()
    covered_qualified_qty = 0

    for bid in batch_order:
        batch = next((b for b in case.batches if b.batch_id == bid), None)
        batch_name = batch.name if batch else bid
        ws = by_batch[bid]

        # 同一复核人在同一批若有多条签收，以最晚签收为准，保证“独立人”计数
        latest_by_reviewer: dict[str, Witness] = {}
        for w in ws:
            old = latest_by_reviewer.get(w.reviewer_id)
            if old is None or w.signed_at >= old.signed_at:
                latest_by_reviewer[w.reviewer_id] = w

        all_rev_ids = sorted(latest_by_reviewer)
        valid_rev_ids: list[str] = []
        recused_rev_ids: list[str] = []
        for rid in all_rev_ids:
            ev = eligibility.get(rid)
            if ev is not None and ev.recused:
                recused_rev_ids.append(rid)
            else:
                valid_rev_ids.append(rid)

        receipts = [r for r in po.receipts if r.source_batch_id == bid]
        receipt_qty = sum(r.qualified_qty for r in receipts)
        receipt_ids = [r.receipt_id for r in receipts]

        batch_codes: list[str] = []
        covered = len(set(valid_rev_ids)) >= 2
        if covered:
            covered_batches.add(bid)
            covered_qualified_qty += receipt_qty
        else:
            batch_codes.append(Reason.INSUFFICIENT_INDEPENDENT_WITNESSES.value)
            names = "、".join(
                eligibility[rid].name if rid in eligibility else rid
                for rid in valid_rev_ids + recused_rev_ids
            )
            messages.append(internal_text(
                Reason.INSUFFICIENT_INDEPENDENT_WITNESSES.value,
                batch=batch_name, count=len(set(valid_rev_ids)),
            ))
            for rid in recused_rev_ids:
                ev = eligibility.get(rid)
                nm = ev.name if ev else rid
                batch_codes.append(Reason.RECUSED_CONTRACTOR_OVERLAP.value)
                messages.append(internal_text(
                    Reason.RECUSED_CONTRACTOR_OVERLAP.value, name=nm))

        if covered and receipt_qty <= 0:
            batch_codes.append(Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value)
            codes.append(Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value)
            messages.append(internal_text(
                Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value, batch=batch_name))

        findings.append(BatchFinding(
            batch_id=bid,
            batch_name=batch_name,
            witness_reviewer_ids=all_rev_ids,
            valid_reviewer_ids=sorted(set(valid_rev_ids)),
            recused_reviewer_ids=recused_rev_ids,
            valid_count=len(set(valid_rev_ids)),
            covered=covered,
            receipt_qualified_qty=receipt_qty,
            receipt_ids=receipt_ids,
            codes=batch_codes,
        ))
        codes.extend(batch_codes)

    # 付款处实收批次中，没有被本次会签覆盖的整改批 -> 批次错配。
    # 若该整改批在案件中已有任意有效通过见证（例如上一轮已会签/已放款的批次），
    # 则属于历史轮次范围，不在本次新会签中重复报 mismatch。
    package_batch_set = set(batch_order)
    witnessed_batch_ids = {w.batch_id for w in case.witnesses
                           if w.state == WitnessState.EFFECTIVE
                           and w.result == WitnessResult.PASS}
    for r in po.receipts:
        if r.source_batch_id in covered_batches:
            continue
        if r.source_batch_id in package_batch_set:
            # 该批在会签包内但未达两份有效见证，已在 finding 中记录
            continue
        if r.source_batch_id in witnessed_batch_ids:
            # 历史已会签批次（可能已在先前轮次放款），不纳入本次错配
            continue
        codes.append(Reason.RECEIPT_BATCH_NOT_COUNTERSIGNED.value)
        batch = next((b for b in case.batches if b.batch_id == r.source_batch_id), None)
        messages.append(internal_text(
            Reason.RECEIPT_BATCH_NOT_COUNTERSIGNED.value,
            receipt=r.receipt_id,
            batch=batch.name if batch else r.source_batch_id,
        ))

    if any(c in codes for c in (
        Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value,
        Reason.RECEIPT_BATCH_NOT_COUNTERSIGNED.value,
    )):
        codes.append(Reason.BATCH_EVIDENCE_MISMATCH.value)
        messages.append(internal_text(Reason.BATCH_EVIDENCE_MISMATCH.value))

    # 金额：上限封顶；合格实收按被覆盖批次汇总；减去付款处已冲抵与本会签已实付
    release_ceiling = min(po.deposit_cap, covered_qualified_qty)
    payable = max(0, release_ceiling - po.already_offset - paid_total)

    hard_hold = covered_qualified_qty <= 0 or not any(
        f.covered and f.receipt_qualified_qty > 0 for f in findings
    )
    if hard_hold:
        status = DecisionStatus.HELD
        if not codes:
            codes.append(Reason.INSUFFICIENT_INDEPENDENT_WITNESSES.value)
        messages.append("结论：证据不闭合，整改保证金先留账，不予放款。")
    elif payable > 0:
        status = DecisionStatus.RELEASED
        if not codes:
            codes.append(Reason.OK.value)
            messages.append(internal_text(Reason.OK.value))
        messages.append(
            f"计算：保证金上限 {po.deposit_cap} 份，覆盖批次合格实收 "
            f"{covered_qualified_qty} 份，已冲抵 {po.already_offset} 份，"
            f"本案此前已付 {paid_total} 份 → 本次释放 {payable} 份。"
        )
    else:
        status = DecisionStatus.RELEASED
        codes.append(Reason.ALREADY_SETTLED.value)
        messages.append(internal_text(Reason.ALREADY_SETTLED.value))

    # 去重保序
    seen: set[str] = set()
    codes = [c for c in codes if not (c in seen or seen.add(c))]

    return Decision(
        request_id=request.request_id,
        case_id=case.case_id,
        status=status,
        route=route,
        created_at=created_at,
        payable_amount=payable if status == DecisionStatus.RELEASED else 0,
        release_ceiling=release_ceiling,
        covered_qualified_qty=covered_qualified_qty,
        already_offset=po.already_offset,
        paid_before=paid_total,
        codes=codes,
        messages=messages,
        findings=findings,
        eligibility=eligibility,
        conclusion_id=conclusion_id,
        binding_token=binding_token,
    )
