"""隐私最小披露：业主凭案号可见的查询视图与泄漏扫描。

业主材料只含案件级结论、安全原因文案与实付金额；**不含**任何受雇对象、
服务区间、其他项目名称等关系明细。关系明细只出现在仲裁席全量核验材料与
有审计权资金柜收到的“本案必要关系见证”中。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .messages import owner_text
from .model import CaseFile, Decision, Reason
from .ledger import PaymentLedger


@dataclass
class OwnerView:
    case_id: str
    title: str
    owner_name: str
    contractor_name: str
    case_status: str
    acceptance_window: dict
    deposit_cap: int
    already_offset: int
    paid_amount: int
    payments: list[dict] = field(default_factory=list)
    holds: list[dict] = field(default_factory=list)
    latest: dict | None = None
    recusal_notices: list[dict] = field(default_factory=list)
    timeline: list[dict] = field(default_factory=list)


def _safe_codes(codes: list[str], name_by_id: dict[str, str]) -> list[dict]:
    out: list[dict] = []
    for code in codes:
        kwargs: dict[str, object] = {}
        if code == Reason.RECUSED_CONTRACTOR_OVERLAP.value:
            # 决策码层面不携带具体姓名/区间；具名回避通知在 recusal_notices 中给出
            kwargs["name"] = ""
        out.append({"code": code, "text": owner_text(code, **kwargs)})
    return out


def build_owner_view(
    case: CaseFile,
    ledger: PaymentLedger,
    latest_decision: Decision | None = None,
) -> OwnerView:
    """构造业主凭案号可查的安全视图。"""
    current_window = max(case.windows, key=lambda w: w.version)
    paid = ledger.paid_total(case.case_id)

    payments = [
        {
            "payment_id": o.payment_id,
            "amount": o.amount,
            "created_at": o.created_at.isoformat(),
            "ref_no": o.ref_no,
            "note": o.note,
        }
        for o in ledger.orders_for(case.case_id)
    ]
    holds = [
        {
            "hold_id": h.hold_id,
            "created_at": h.created_at.isoformat(),
            "codes": h.codes,
            "reason": "；".join(
                item["text"] for item in _safe_codes(h.codes, {})
                if item["code"] != Reason.OK.value),
            "amount_held": h.amount_held,
        }
        for h in ledger.holds_for(case.case_id)
    ]

    recusal_notices: list[dict] = []
    if latest_decision is not None:
        for rid, ev in latest_decision.eligibility.items():
            if ev.recused:
                recusal_notices.append({
                    "reviewer_id": rid,
                    "reviewer_name": ev.name,
                    "code": Reason.RECUSED_CONTRACTOR_OVERLAP.value,
                    "text": owner_text(
                        Reason.RECUSED_CONTRACTOR_OVERLAP.value, name=ev.name),
                })

    timeline: list[dict] = []
    for sc in case.seat_changes:
        timeline.append({
            "at": sc.announced_at.isoformat(),
            "kind": "seat_change",
            "text": f"换席公告：席位 {sc.seat_index + 1} 变更（已生效见证不追溯抹去）",
        })
    for w in case.windows:
        timeline.append({
            "at": w.issued_at.isoformat(),
            "kind": "acceptance_window",
            "text": f"官方验收期 v{w.version}：{w.start.isoformat()} ~ {w.end.isoformat()}（{w.note}）",
        })

    latest = None
    if latest_decision is not None:
        latest = {
            "request_id": latest_decision.request_id,
            "status": latest_decision.status.value,
            "duplicate": latest_decision.duplicate,
            "payable_amount": latest_decision.payable_amount,
            "binding_token": latest_decision.binding_token,
            "reasons": _safe_codes(latest_decision.codes, {}),
            "batch_summary": [
                {
                    "batch_id": f.batch_id,
                    "batch_name": f.batch_name,
                    "valid_reviewer_count": f.valid_count,
                    "covered": f.covered,
                    "receipt_qualified_qty": f.receipt_qualified_qty,
                }
                for f in latest_decision.findings
            ],
        }

    return OwnerView(
        case_id=case.case_id,
        title=case.title,
        owner_name=case.owner_name,
        contractor_name=case.contractor_name,
        case_status=case.status.value,
        acceptance_window={
            "version": current_window.version,
            "start": current_window.start.isoformat(),
            "end": current_window.end.isoformat(),
        },
        deposit_cap=case.payment_office.deposit_cap,
        already_offset=case.payment_office.already_offset,
        paid_amount=paid,
        payments=payments,
        holds=holds,
        latest=latest,
        recusal_notices=recusal_notices,
        timeline=sorted(timeline, key=lambda x: x["at"]),
    )


def scan_forbidden_tokens(text: str, forbidden: list[str]) -> list[str]:
    """返回文本中出现的违禁标记（用于“业主材料不得查到其他项目受雇细节”的自动校验）。"""
    return [tok for tok in forbidden if tok and tok in text]
