"""领域模型：教学链协会整改会签服务的全部实体与枚举。

业务主线
--------
开案指定三名复核人；复核人申报历次受雇对象与服务区间（带申报修订号）。
每份通过见证绑定实际审过的整改批次。两份**独立、有效**的通过见证（且复核人
未因“受雇于本案承包商且受雇区间与官方验收期相交”而回避）才支持放款。
付款处独立持有第三方仓库交割形成的实收批次、保证金上限与已冲抵金额。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum


# ---------------------------------------------------------------------------
# 枚举与原因码
# ---------------------------------------------------------------------------

class Quality(str, Enum):
    QUALIFIED = "qualified"        # 合格实收
    UNQUALIFIED = "unqualified"    # 不合格（不计入合格实收）


class WitnessResult(str, Enum):
    PASS = "pass"
    FAIL = "fail"


class WitnessState(str, Enum):
    EFFECTIVE = "effective"        # 已生效的合格见证；换席公告不得抹去
    REVOKED = "revoked"            # 仅用于显式作废（本服务的换席不会产生此状态）


class CaseStatus(str, Enum):
    OPEN = "open"                  # 尚未结案（验收期可被正式延长）
    CLOSED = "closed"


class DecisionStatus(str, Enum):
    RELEASED = "released"              # 证据支持，本次产生（或已足额产生）放款
    HELD = "held"                      # 先留账：见证/回避/批次不满足，不予放款
    PENDING_AUDIT = "pending_audit"    # 关系证据通道受限，待合法审计席复核
    DENIED = "denied"


class Reason(str, Enum):
    OK = "OK"

    # 回避 / 见证有效性
    RECUSED_CONTRACTOR_OVERLAP = "RECUSED_CONTRACTOR_OVERLAP"
    INSUFFICIENT_INDEPENDENT_WITNESSES = "INSUFFICIENT_INDEPENDENT_WITNESSES"
    REVIEWER_NOT_DESIGNATED = "REVIEWER_NOT_DESIGNATED"
    WITNESS_BATCH_UNKNOWN = "WITNESS_BATCH_UNKNOWN"
    WITNESS_NOT_PASS = "WITNESS_NOT_PASS"
    WITNESS_NOT_EFFECTIVE = "WITNESS_NOT_EFFECTIVE"

    # 批次 / 实收匹配
    WITNESSED_BATCH_NO_QUALIFIED_RECEIPT = "WITNESSED_BATCH_NO_QUALIFIED_RECEIPT"
    RECEIPT_BATCH_NOT_COUNTERSIGNED = "RECEIPT_BATCH_NOT_COUNTERSIGNED"
    BATCH_EVIDENCE_MISMATCH = "BATCH_EVIDENCE_MISMATCH"

    # 治理通道（仲裁席最少披露结论 / 审计柜关系见证 / 移交）
    RELATION_ACCESS_DENIED = "RELATION_ACCESS_DENIED"
    CONCLUSION_WRONG_CASE = "CONCLUSION_WRONG_CASE"
    CONCLUSION_BAD_SEAL = "CONCLUSION_BAD_SEAL"
    CONCLUSION_STALE_BINDING = "CONCLUSION_STALE_BINDING"
    ARBITRATION_SEAT_SUSPENDED = "ARBITRATION_SEAT_SUSPENDED"
    PACKAGE_BAD_SEAL = "PACKAGE_BAD_SEAL"

    # 台账
    ALREADY_SETTLED = "ALREADY_SETTLED"
    DUPLICATE_SUBMISSION = "DUPLICATE_SUBMISSION"
    CASE_NOT_FOUND = "CASE_NOT_FOUND"


# ---------------------------------------------------------------------------
# 关系申报
# ---------------------------------------------------------------------------

@dataclass
class EmploymentRecord:
    """一条历次受雇记录（对象 + 服务区间 + 所属项目，用于隐私边界）。"""

    record_id: str
    employer_id: str
    employer_name: str
    project_id: str                 # 该段受雇对应的项目/案；其他项目细节不得向业主暴露
    project_name: str
    start: date
    end: date | None                # None 表示至今
    note: str = ""


@dataclass
class DeclarationRevision:
    """复核人申报的一个修订版本（申报修订号绑定对象）。

    同一 reviewer 的修订为全量快照；``seq`` 是案内全局递增序号，
    仲裁结论绑定的“关系修订号”即当前已送达修订的最大 seq。
    """

    revision_id: str               # 申报修订号，如 DR-R-YI-002
    case_id: str
    reviewer_id: str
    rev_no: int
    seq: int
    served_at: datetime            # 送达时间（是否“按时送达”据此判定）
    records: list[EmploymentRecord]
    amendment_note: str = ""


@dataclass
class Reviewer:
    reviewer_id: str
    name: str                       # 甲 / 乙 / 丙 …
    seat_index: int                 # 开案指定的席位 0/1/2
    designated_at: datetime
    active: bool = True             # 换席后旧席可置 False，但人物与见证仍留档
    title: str = "复核人"


@dataclass
class AcceptanceWindow:
    """官方验收期的一个正式版本；未结案时可正式延长（产生新版本）。"""

    version: int
    start: date
    end: date
    issued_at: datetime
    note: str = "官方验收期"


# ---------------------------------------------------------------------------
# 整改批次与见证
# ---------------------------------------------------------------------------

@dataclass
class RemediationBatch:
    batch_id: str                   # 整改批次号，如 RB-R1
    name: str
    rectified_at: date | None = None
    note: str = ""


@dataclass
class Witness:
    """一份通过见证：必须绑定复核人实际审过的整改批次。"""

    witness_id: str
    case_id: str
    reviewer_id: str
    batch_id: str
    result: WitnessResult
    reviewed_at: date                # 实际审批日期
    signed_at: datetime             # 独立签收时间
    signature_id: str               # 独立签收凭证（不同复核人各自一份）
    state: WitnessState = WitnessState.EFFECTIVE


# ---------------------------------------------------------------------------
# 付款处数据
# ---------------------------------------------------------------------------

@dataclass
class WarehouseReceipt:
    """第三方仓库交割形成的实收批次（付款处独立持有）。"""

    receipt_id: str
    source_batch_id: str            # 交割对应的整改批次
    warehouse_batch_no: str         # 仓库实收批次号
    warehouse: str
    delivered_at: date
    received_qty: int               # 实收数量（份）
    qualified_qty: int              # 其中合格数量（份）
    doc_no: str = ""


@dataclass
class PaymentOffice:
    case_id: str
    deposit_cap: int                # 保证金上限（份）
    already_offset: int             # 实际已冲抵金额（份）
    receipts: list[WarehouseReceipt] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------

@dataclass
class SeatChange:
    """换席公告：只面向未来，不追溯抹去已生效合格见证。"""

    event_id: str
    case_id: str
    announced_at: datetime
    seat_index: int
    old_reviewer_id: str | None
    new_reviewer_id: str | None
    note: str = "换席公告"


@dataclass
class AuditEntry:
    at: datetime
    actor: str
    action: str
    detail: str = ""
    case_id: str | None = None


# ---------------------------------------------------------------------------
# 案件聚合
# ---------------------------------------------------------------------------

@dataclass
class CaseFile:
    case_id: str
    title: str
    owner_name: str                 # 业主（凭案号查询）
    contractor_id: str              # 本案承包商
    contractor_name: str
    opened_at: datetime
    reviewers: list[Reviewer]
    windows: list[AcceptanceWindow]
    batches: list[RemediationBatch]
    declarations: list[DeclarationRevision]
    witnesses: list[Witness]
    payment_office: PaymentOffice
    seat_changes: list[SeatChange] = field(default_factory=list)
    status: CaseStatus = CaseStatus.OPEN


# ---------------------------------------------------------------------------
# 会签请求与判定结果
# ---------------------------------------------------------------------------

@dataclass
class CountersignRequest:
    request_id: str
    case_id: str
    witness_ids: list[str]          # 本次会签包包含的见证（独立签收）
    submitted_at: datetime
    idempotency_key: str | None = None
    actor: str = "会签端"

    def dedup_key(self) -> str:
        if self.idempotency_key:
            return self.idempotency_key
        return f"{self.case_id}:{self.request_id}"


@dataclass
class ConflictFact:
    """触发回避的具体关系事实（仅授权通道可见，不进入业主材料）。"""

    record_id: str
    employer_id: str
    employer_name: str
    start: date
    end: date | None
    overlap_start: date
    overlap_end: date


@dataclass
class ReviewerEligibility:
    reviewer_id: str
    name: str
    eligible: bool                  # 本次会签中其见证是否可计入
    recused: bool
    reason_code: str | None
    declaration_revision_id: str | None = None
    conflicts: list[ConflictFact] = field(default_factory=list)


@dataclass
class BatchFinding:
    batch_id: str
    batch_name: str
    witness_reviewer_ids: list[str]     # 包内该批全部有效状态通过见证的复核人
    valid_reviewer_ids: list[str]       # 回避评估后仍可计入的独立复核人
    recused_reviewer_ids: list[str]
    valid_count: int
    covered: bool                       # 是否满足“两份独立有效见证”
    receipt_qualified_qty: int          # 付款处对该整改批的合格实收
    receipt_ids: list[str]
    codes: list[str]


@dataclass
class PaymentOrder:
    payment_id: str
    case_id: str
    request_id: str
    amount: int
    created_at: datetime
    ref_no: str
    note: str = "整改保证金释放"


@dataclass
class HoldRecord:
    hold_id: str
    case_id: str
    request_id: str
    created_at: datetime
    codes: list[str]
    message: str
    amount_held: int = 0


@dataclass
class Decision:
    request_id: str
    case_id: str
    status: DecisionStatus
    route: str
    created_at: datetime
    payable_amount: int
    release_ceiling: int
    covered_qualified_qty: int
    already_offset: int
    paid_before: int
    codes: list[str]
    messages: list[str]
    findings: list[BatchFinding]
    eligibility: dict[str, ReviewerEligibility]
    duplicate: bool = False
    payment: PaymentOrder | None = None
    hold: HoldRecord | None = None
    conclusion_id: str | None = None
    binding_token: str | None = None
