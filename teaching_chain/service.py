"""CountersignService：教学链协会整改会签服务的应用入口。

负责案件聚合的登记、会签提交的幂等处理、调用规则引擎、写付款/留账台账，
以及业主按案号查询。两条关系核验通道（仲裁最少披露结论 / 审计柜关系见证）
在 ``routes.py`` 中编排，最终都回到本服务落账。
"""

from __future__ import annotations

from datetime import datetime

from .ledger import PaymentLedger
from .model import (
    AuditEntry,
    CaseFile,
    CountersignRequest,
    Decision,
    DecisionStatus,
    HoldRecord,
    Reason,
    Reviewer,
    SeatChange,
)
from .privacy import OwnerView, build_owner_view
from .rules import compute_decision, evaluate_all
from .util import dumps


class CaseNotFoundError(KeyError):
    pass


class CountersignService:
    def __init__(self) -> None:
        self.cases: dict[str, CaseFile] = {}
        self.ledger = PaymentLedger()
        self.audit: list[AuditEntry] = []
        self._decisions: dict[str, Decision] = {}

    # -- 案件与数据登记 -----------------------------------------------------

    def register_case(self, case: CaseFile) -> CaseFile:
        if case.case_id in self.cases:
            raise ValueError(f"案件已存在: {case.case_id}")
        self.cases[case.case_id] = case
        self._log(case.case_id, "协会", "open_case",
                  f"开案：{case.title}；指定复核人 "
                  f"{[rv.name for rv in case.reviewers]}")
        return case

    def get_case(self, case_id: str) -> CaseFile:
        case = self.cases.get(case_id)
        if case is None:
            raise CaseNotFoundError(case_id)
        return case

    def has_case(self, case_id: str) -> bool:
        return case_id in self.cases

    def announce_seat_change(
        self, event: SeatChange, new_reviewer: Reviewer | None = None
    ) -> None:
        """登记换席公告：更新当前席位，但绝不删除/作废已生效见证。"""
        case = self.get_case(event.case_id)
        case.seat_changes.append(event)
        if event.old_reviewer_id:
            for rv in case.reviewers:
                if rv.reviewer_id == event.old_reviewer_id:
                    rv.active = False
        if new_reviewer is not None:
            case.reviewers.append(new_reviewer)
        self._log(
            case.case_id, "协会", "seat_change",
            f"换席公告 {event.event_id}：席位 {event.seat_index + 1} "
            f"{event.old_reviewer_id} -> {event.new_reviewer_id}；已生效见证保留",
            event.announced_at,
        )

    def _log(self, case_id: str, actor: str, action: str, detail: str,
             at: datetime | None = None) -> None:
        self.audit.append(AuditEntry(
            at=at or datetime.now(), actor=actor, action=action,
            detail=detail, case_id=case_id))

    # -- 会签提交 -----------------------------------------------------------

    def submit_countersign(
        self,
        request: CountersignRequest,
        *,
        eligibility: dict | None = None,
        route: str = "registry_direct",
        conclusion_id: str | None = None,
        binding_token: str | None = None,
        at: datetime | None = None,
    ) -> Decision:
        """提交会签包并给出放款/留账结论。同幂等键重复提交只返回首次结论。"""
        case = self.get_case(request.case_id)
        now = at or request.submitted_at
        key = request.dedup_key()

        if key in self._decisions:
            first = self._decisions[key]
            duplicate = Decision(**{**first.__dict__, "duplicate": True})
            self._log(case.case_id, request.actor, "duplicate_submit",
                      f"幂等键 {key} 重复提交，返回首次结论 {first.status.value}", now)
            return duplicate

        if eligibility is None:
            eligibility = evaluate_all(case, request.submitted_at)

        paid_before = self.ledger.paid_total(case.case_id)
        decision = compute_decision(
            request=request,
            case=case,
            eligibility=eligibility,
            paid_total=paid_before,
            route=route,
            created_at=request.submitted_at,
            conclusion_id=conclusion_id,
            binding_token=binding_token,
        )

        if decision.status == DecisionStatus.RELEASED and decision.payable_amount > 0:
            order = self.ledger.register_payment(
                case_id=case.case_id,
                request_id=request.request_id,
                amount=decision.payable_amount,
                at=request.submitted_at,
            )
            decision.payment = order
            self._log(
                case.case_id, "付款处", "release_deposit",
                f"会签 {request.request_id} 放行 {order.amount} 份（{order.payment_id}）；"
                f"码 {decision.codes}", request.submitted_at)
        elif decision.status == DecisionStatus.HELD:
            hold = self.ledger.register_hold(
                case_id=case.case_id,
                request_id=request.request_id,
                codes=decision.codes,
                message="；".join(decision.messages),
                at=request.submitted_at,
            )
            decision.hold = hold
            self._log(
                case.case_id, "付款处", "hold_deposit",
                f"会签 {request.request_id} 留账：{decision.codes}", request.submitted_at)
        else:
            self._log(
                case.case_id, "付款处", "decision",
                f"会签 {request.request_id} 结论 {decision.status.value}：{decision.codes}",
                request.submitted_at)

        self._decisions[key] = decision
        return decision

    def record_gate_decision(
        self,
        request: CountersignRequest,
        codes: list[str],
        messages: list[str],
        *,
        route: str,
        conclusion_id: str | None = None,
        binding_token: str | None = None,
    ) -> Decision:
        """通道级阻断（无权看关系 / 结论失效 / 仲裁停办）：登记待审计留账。"""
        case = self.get_case(request.case_id)
        key = request.dedup_key()
        if key in self._decisions:
            first = self._decisions[key]
            return Decision(**{**first.__dict__, "duplicate": True})

        decision = Decision(
            request_id=request.request_id,
            case_id=case.case_id,
            status=DecisionStatus.PENDING_AUDIT,
            route=route,
            created_at=request.submitted_at,
            payable_amount=0,
            release_ceiling=0,
            covered_qualified_qty=0,
            already_offset=case.payment_office.already_offset,
            paid_before=self.ledger.paid_total(case.case_id),
            codes=codes,
            messages=messages,
            findings=[],
            eligibility={},
            conclusion_id=conclusion_id,
            binding_token=binding_token,
        )
        hold: HoldRecord = self.ledger.register_hold(
            case_id=case.case_id,
            request_id=request.request_id,
            codes=codes,
            message="；".join(messages),
            at=request.submitted_at,
        )
        decision.hold = hold
        self._decisions[key] = decision
        self._log(case.case_id, "治理通道", "pending_legal_audit",
                  f"会签 {request.request_id} 转合法审计复核：{codes}",
                  request.submitted_at)
        return decision

    # -- 业主查询 -----------------------------------------------------------

    def owner_view(self, case_id: str) -> OwnerView:
        case = self.get_case(case_id)
        latest = self.latest_decision(case_id)
        return build_owner_view(case, self.ledger, latest)

    def owner_view_json(self, case_id: str) -> str:
        return dumps(self.owner_view(case_id))

    def latest_decision(self, case_id: str) -> Decision | None:
        decisions = [d for d in self._decisions.values() if d.case_id == case_id]
        if not decisions:
            return None
        return max(decisions, key=lambda d: d.created_at)

    def audit_trail(self, case_id: str | None = None) -> list[AuditEntry]:
        if case_id is None:
            return list(self.audit)
        return [a for a in self.audit if a.case_id == case_id]
