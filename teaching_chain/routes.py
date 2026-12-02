"""关系核验的两条治理通道。

通道 A —— 仲裁席（合法审计席）最少披露会签结论
    仲裁席核验完整申报材料后，只签发与“申报修订号集合 + 关系修订令牌 +
    验收期版本”绑定的最少披露结论（仅含每位复核人是否可计入）。柜端只验
    相关案件的结论（案号归属 + 封签 + 修订绑定）。关系一旦变更，令牌变化，
    旧结论失效，必须由仲裁席复签。

通道 B —— 有审计权的资金柜直接收“本案必要关系见证”
    申报登记处只交付与本案承包商相关的受雇区间（最小必要范围，不含其他
    雇主/其他项目细节）；有审计权的资金柜纳入按时送达的更正后自行重新判定。
    案件移交给无权看关系的柜台时，该柜台不得直判，必须请合法审计席复核
    （回到通道 A）。
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from datetime import datetime

from .model import (
    CaseFile,
    CountersignRequest,
    Decision,
    Reason,
    ReviewerEligibility,
)
from .rules import (
    binding_revisions,
    eligibility_from_scoped_facts,
    evaluate_all,
    relationship_token,
    window_at,
)
from .service import CountersignService
from .util import canonical_json

# 演示级封签密钥（生产环境应替换为仲裁席/登记处的签名私钥体系）
ARBITRATION_SEAL_KEY = b"teaching-chain-arbitration-seat-demo-key"
REGISTRY_SEAL_KEY = b"teaching-chain-declaration-registry-demo-key"


class RouteBlocked(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ArbitrationSeatSuspended(RouteBlocked):
    def __init__(self, seat_id: str):
        super().__init__(
            Reason.ARBITRATION_SEAT_SUSPENDED.value,
            f"仲裁席 {seat_id} 当班停办，无法签发/复签结论。",
        )


class RelationshipAccessDenied(RouteBlocked):
    def __init__(self, counter_id: str):
        super().__init__(
            Reason.RELATION_ACCESS_DENIED.value,
            f"柜台 {counter_id} 无关系材料查看权，须请合法审计席复核。",
        )


def _seal(key: bytes, payload: dict) -> str:
    return hmac.new(key, canonical_json(payload).encode("utf-8"), "sha256").hexdigest()


def _check_seal(key: bytes, payload: dict, seal: str) -> bool:
    return hmac.compare_digest(_seal(key, payload), seal or "")


# ---------------------------------------------------------------------------
# 通道 A：仲裁席最少披露结论
# ---------------------------------------------------------------------------

@dataclass
class MinimalConclusion:
    """与申报修订号绑定的最少披露会签结论（不含任何受雇明细）。"""

    conclusion_id: str
    case_id: str
    seat_id: str
    issued_at: datetime
    binding_token: str
    binding_revisions: dict[str, str]
    acceptance_window_version: int
    eligibility: dict[str, dict]          # reviewer_id -> {eligible, recused, reason_code}
    seal: str = ""
    disclosure: str = (
        "最少披露结论：仅载明各复核人在当前申报修订号与官方验收期版本下能否"
        "参与本案会签；不含受雇对象、服务区间及其他项目信息。"
    )

    def seal_payload(self) -> dict:
        return {
            "conclusion_id": self.conclusion_id,
            "case_id": self.case_id,
            "seat_id": self.seat_id,
            "issued_at": self.issued_at.isoformat(),
            "binding_token": self.binding_token,
            "binding_revisions": dict(self.binding_revisions),
            "acceptance_window_version": self.acceptance_window_version,
            "eligibility": {k: dict(v) for k, v in self.eligibility.items()},
            "disclosure": self.disclosure,
        }

    def verify(self, case: CaseFile, at: datetime) -> list[str]:
        """柜端核验：只认本案结论；验封签、修订绑定与验收期版本。"""
        errors: list[str] = []
        if self.case_id != case.case_id:
            errors.append(Reason.CONCLUSION_WRONG_CASE.value)
        if not _check_seal(ARBITRATION_SEAL_KEY, self.seal_payload(), self.seal):
            errors.append(Reason.CONCLUSION_BAD_SEAL.value)
        token = relationship_token(case, at)
        revisions = binding_revisions(case, at)
        window_version = window_at(case, at).version
        if (
            self.binding_token != token
            or self.binding_revisions != revisions
            or self.acceptance_window_version != window_version
        ):
            errors.append(Reason.CONCLUSION_STALE_BINDING.value)
        return errors


@dataclass
class ArbitrationSeat:
    seat_id: str = "ARB-LEGAL-01"
    name: str = "教学链协会仲裁席（合法审计席）"
    on_duty: bool = True
    suspended_note: str = ""

    def issue_minimal_conclusion(
        self, case: CaseFile, at: datetime
    ) -> MinimalConclusion:
        if not self.on_duty:
            raise ArbitrationSeatSuspended(self.seat_id)
        eligibility = evaluate_all(case, at)
        token = relationship_token(case, at)
        conc = MinimalConclusion(
            conclusion_id=f"CONC-{case.case_id}-{token}",
            case_id=case.case_id,
            seat_id=self.seat_id,
            issued_at=at,
            binding_token=token,
            binding_revisions=binding_revisions(case, at),
            acceptance_window_version=window_at(case, at).version,
            eligibility={
                rid: {
                    "eligible": ev.eligible,
                    "recused": ev.recused,
                    "reason_code": ev.reason_code,
                }
                for rid, ev in sorted(eligibility.items())
            },
        )
        conc.seal = _seal(ARBITRATION_SEAL_KEY, conc.seal_payload())
        return conc


# ---------------------------------------------------------------------------
# 通道 B：本案必要关系见证（最小范围）
# ---------------------------------------------------------------------------

@dataclass
class ScopedRelationshipFact:
    reviewer_id: str
    reviewer_name: str
    record_id: str
    employer_id: str
    employer_name: str
    start: datetime | object  # date
    end: object               # date | None
    revision_id: str


@dataclass
class RelationshipWitnessPackage:
    """交付给有审计权资金柜的本案必要关系见证。

    范围严格限定为“本案承包商”的受雇区间——这是适用回避合取规则所需的
    全部关系事实；其他雇主、其他项目的受雇细节不在包内。
    """

    package_id: str
    case_id: str
    registry: str
    issued_at: datetime
    contractor_id: str
    contractor_name: str
    window_version: int
    binding_token: str
    binding_revisions: dict[str, str]
    facts: list[ScopedRelationshipFact] = field(default_factory=list)
    seal: str = ""
    scope_note: str = (
        "仅含本案承包商相关受雇区间，用于本案回避判定；不含其他项目受雇细节。"
    )

    def seal_payload(self) -> dict:
        return {
            "package_id": self.package_id,
            "case_id": self.case_id,
            "registry": self.registry,
            "issued_at": self.issued_at.isoformat(),
            "contractor_id": self.contractor_id,
            "contractor_name": self.contractor_name,
            "window_version": self.window_version,
            "binding_token": self.binding_token,
            "binding_revisions": dict(self.binding_revisions),
            "facts": [
                {
                    "reviewer_id": f.reviewer_id,
                    "reviewer_name": f.reviewer_name,
                    "record_id": f.record_id,
                    "employer_id": f.employer_id,
                    "employer_name": f.employer_name,
                    "start": f.start.isoformat() if hasattr(f.start, "isoformat") else str(f.start),
                    "end": f.end.isoformat() if hasattr(f.end, "isoformat") and f.end else None,
                    "revision_id": f.revision_id,
                }
                for f in self.facts
            ],
            "scope_note": self.scope_note,
        }

    def verify_seal(self) -> bool:
        return _check_seal(REGISTRY_SEAL_KEY, self.seal_payload(), self.seal)


def build_case_relationship_witness(
    case: CaseFile, at: datetime
) -> RelationshipWitnessPackage:
    """申报登记处按最小必要范围生成关系见证包（纳入 ``at`` 前按时送达的修订）。"""
    from .rules import revision_at

    facts: list[ScopedRelationshipFact] = []
    for rv in case.reviewers:
        rev = revision_at(case, rv.reviewer_id, at)
        for rec in rev.records:
            if rec.employer_id != case.contractor_id:
                continue  # 与本案回避规则无关，不交付
            facts.append(ScopedRelationshipFact(
                reviewer_id=rv.reviewer_id,
                reviewer_name=rv.name,
                record_id=rec.record_id,
                employer_id=rec.employer_id,
                employer_name=rec.employer_name,
                start=rec.start,
                end=rec.end,
                revision_id=rev.revision_id,
            ))

    token = relationship_token(case, at)
    pkg = RelationshipWitnessPackage(
        package_id=f"RWIT-{case.case_id}-{token}",
        case_id=case.case_id,
        registry="教学链协会申报登记处",
        issued_at=at,
        contractor_id=case.contractor_id,
        contractor_name=case.contractor_name,
        window_version=window_at(case, at).version,
        binding_token=token,
        binding_revisions=binding_revisions(case, at),
        facts=facts,
    )
    pkg.seal = _seal(REGISTRY_SEAL_KEY, pkg.seal_payload())
    return pkg


# ---------------------------------------------------------------------------
# 柜台与路由编排
# ---------------------------------------------------------------------------

@dataclass
class FundCounter:
    counter_id: str
    name: str
    can_view_relationships: bool   # 是否具备关系材料审计权

    def verify_conclusion(self, conc: MinimalConclusion, case: CaseFile,
                          at: datetime) -> list[str]:
        """柜端只验相关案件的结论：先核案号归属，再核封签与绑定。"""
        return conc.verify(case, at)


def eligibility_from_conclusion(conc: MinimalConclusion,
                               case: CaseFile) -> dict[str, ReviewerEligibility]:
    """把最少披露结论翻译成引擎可用的 eligibility（无关系明细）。"""
    name_by_id = {rv.reviewer_id: rv.name for rv in case.reviewers}
    out: dict[str, ReviewerEligibility] = {}
    for rid, info in conc.eligibility.items():
        out[rid] = ReviewerEligibility(
            reviewer_id=rid,
            name=name_by_id.get(rid, rid),
            eligible=bool(info["eligible"]),
            recused=bool(info["recused"]),
            reason_code=info.get("reason_code"),
            declaration_revision_id=conc.binding_revisions.get(rid),
        )
    return out


@dataclass
class RouteResult:
    decision: Decision
    route_name: str
    conclusion: MinimalConclusion | None = None
    package: RelationshipWitnessPackage | None = None
    errors: list[str] = field(default_factory=list)


def run_route_a(
    service: CountersignService,
    request: CountersignRequest,
    seat: ArbitrationSeat,
    counter: FundCounter,
) -> RouteResult:
    """通道 A：仲裁席签发最少披露结论 -> 柜端只验本案结论 -> 落账判定。"""
    case = service.get_case(request.case_id)
    at = request.submitted_at
    try:
        conc = seat.issue_minimal_conclusion(case, at)
    except ArbitrationSeatSuspended as exc:
        decision = service.record_gate_decision(
            request,
            codes=[Reason.ARBITRATION_SEAT_SUSPENDED.value],
            messages=[exc.message],
            route="A_arbitration_minimal_conclusion",
        )
        return RouteResult(decision=decision, route_name="A", errors=[exc.code])

    errors = counter.verify_conclusion(conc, case, at)
    if errors:
        messages = [
            f"柜端核验结论 {conc.conclusion_id} 未通过：{code}" for code in errors
        ]
        decision = service.record_gate_decision(
            request, codes=errors, messages=messages,
            route="A_arbitration_minimal_conclusion",
            conclusion_id=conc.conclusion_id, binding_token=conc.binding_token,
        )
        return RouteResult(decision=decision, route_name="A",
                           conclusion=conc, errors=errors)

    eligibility = eligibility_from_conclusion(conc, case)
    decision = service.submit_countersign(
        request,
        eligibility=eligibility,
        route="A_arbitration_minimal_conclusion",
        conclusion_id=conc.conclusion_id,
        binding_token=conc.binding_token,
    )
    return RouteResult(decision=decision, route_name="A", conclusion=conc)


def run_route_b(
    service: CountersignService,
    request: CountersignRequest,
    counter: FundCounter,
    *,
    package: RelationshipWitnessPackage | None = None,
) -> RouteResult:
    """通道 B：有审计权资金柜收本案必要关系见证，纳入按时更正后直接重判。"""
    if not counter.can_view_relationships:
        raise RelationshipAccessDenied(counter.counter_id)

    case = service.get_case(request.case_id)
    at = request.submitted_at
    pkg = package or build_case_relationship_witness(case, at)
    if not pkg.verify_seal() or pkg.case_id != case.case_id:
        decision = service.record_gate_decision(
            request,
            codes=[Reason.PACKAGE_BAD_SEAL.value],
            messages=["关系见证包封签或案号校验失败。"],
            route="B_audit_counter_relationship_witness",
            conclusion_id=pkg.package_id, binding_token=pkg.binding_token,
        )
        return RouteResult(decision=decision, route_name="B", package=pkg,
                           errors=[Reason.PACKAGE_BAD_SEAL.value])

    # 关键：更正是否纳入由 rules.revision_at 按 served_at <= 决策时刻 决定，
    # 即“按时送达的更正”才参与重新判定。
    eligibility = eligibility_from_scoped_facts(case, at, pkg.facts)
    decision = service.submit_countersign(
        request,
        eligibility=eligibility,
        route="B_audit_counter_relationship_witness",
        conclusion_id=pkg.package_id,
        binding_token=pkg.binding_token,
    )
    return RouteResult(decision=decision, route_name="B", package=pkg)


def run_handover(
    service: CountersignService,
    request: CountersignRequest,
    receiving_counter: FundCounter,
    legal_audit_seat: ArbitrationSeat,
    *,
    from_counter_id: str = "ORIG-AUDIT-01",
) -> RouteResult:
    """案件移交给无权看关系的柜台：先尝试直判被拒，再请合法审计席复核（通道 A）。"""
    case = service.get_case(request.case_id)
    service._log(  # noqa: SLF001 - 编排层记录移交事件
        case.case_id, "柜台移交", "handover",
        f"案件由 {from_counter_id} 移交给 {receiving_counter.counter_id}"
        f"（关系查看权={receiving_counter.can_view_relationships}）",
        request.submitted_at,
    )
    try:
        return run_route_b(service, request, receiving_counter)
    except RelationshipAccessDenied as exc:
        if not legal_audit_seat.on_duty:
            # 合法审计席当班停办：无权柜台无法直判，也拿不到复签结论 -> 待复核留账
            decision = service.record_gate_decision(
                request,
                codes=[Reason.RELATION_ACCESS_DENIED.value,
                       Reason.ARBITRATION_SEAT_SUSPENDED.value],
                messages=[
                    exc.message,
                    f"合法审计席 {legal_audit_seat.seat_id} 当班停办，"
                    "案件待其恢复后复核，期间不放款。",
                ],
                route="handover_pending_legal_audit",
            )
            return RouteResult(
                decision=decision, route_name="A_after_handover_legal_audit",
                errors=[Reason.RELATION_ACCESS_DENIED.value,
                        Reason.ARBITRATION_SEAT_SUSPENDED.value])
        result = run_route_a(service, request, legal_audit_seat, receiving_counter)
        result.route_name = "A_after_handover_legal_audit"
        if not result.errors and result.decision.status.value == "released":
            service._log(  # noqa: SLF001
                case.case_id, "合法审计席", "audit_review_after_handover",
                f"移交后经审计席结论 {result.conclusion.conclusion_id} 复核通过并放款",
                request.submitted_at)
        return result
