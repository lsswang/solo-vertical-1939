"""原因码 -> 中文文案。

``internal_text`` 可供审计柜/仲裁席的判定明细使用（只含本案必要信息）；
``owner_text`` 是业主凭案号可见的安全文案，绝不携带其他项目受雇细节。
"""

from __future__ import annotations

from .model import Reason

# 面向审计/会签端的明细文案（可带复核人名、批次号、数量）
INTERNAL_TEXT: dict[str, str] = {
    Reason.OK.value: "两份独立有效通过见证齐备，且见证批次与仓库合格实收批次一致。",
    Reason.RECUSED_CONTRACTOR_OVERLAP.value: (
        "复核人 {name} 的受雇区间与本案官方验收期相交，且受雇于本案承包商，依规则回避，其见证不计入。"
    ),
    Reason.INSUFFICIENT_INDEPENDENT_WITNESSES.value: (
        "整改批 {batch} 仅有 {count} 份可计入的独立有效通过见证，需至少两份。"
    ),
    Reason.REVIEWER_NOT_DESIGNATED.value: "见证 {witness} 的签署人 {reviewer} 不是本案开案指定复核人。",
    Reason.WITNESS_BATCH_UNKNOWN.value: "见证 {witness} 绑定的整改批次 {batch} 不在本案批次清单内。",
    Reason.WITNESS_NOT_PASS.value: "见证 {witness} 不是通过见证。",
    Reason.WITNESS_NOT_EFFECTIVE.value: "见证 {witness} 非已生效状态。",
    Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value: (
        "见证绑定的整改批 {batch} 没有付款处合格实收记录（或合格数量为 0）。"
    ),
    Reason.RECEIPT_BATCH_NOT_COUNTERSIGNED.value: (
        "付款处实收批次 {receipt} 对应整改批 {batch} 未取得两份独立有效见证。"
    ),
    Reason.BATCH_EVIDENCE_MISMATCH.value: "见证批次与付款处实收批次不是同一整改批，批次证据不闭合。",
    Reason.RELATION_ACCESS_DENIED.value: "当前柜台无权查看关系见证材料，须移交合法审计席复核。",
    Reason.CONCLUSION_WRONG_CASE.value: "结论归属案件与当前案件不一致，柜端只验相关案件的结论。",
    Reason.CONCLUSION_BAD_SEAL.value: "仲裁席结论封签校验失败，不予采信。",
    Reason.CONCLUSION_STALE_BINDING.value: (
        "结论绑定的申报修订号/验收期版本已过期；关系变更后须由仲裁席复签。"
    ),
    Reason.ARBITRATION_SEAT_SUSPENDED.value: "仲裁席当班停办，无法复签最少披露结论。",
    Reason.PACKAGE_BAD_SEAL.value: "关系见证包封签校验失败。",
    Reason.ALREADY_SETTLED.value: "本会签证据对应的保证金已足额释放，本次无需重复放款。",
    Reason.DUPLICATE_SUBMISSION.value: "重复提交同一会签，已返回首次结论，不二次付款。",
    Reason.CASE_NOT_FOUND.value: "案号 {case_id} 不存在。",
}

# 面向业主的安全文案（最小披露；不出现任何受雇对象/区间/其他项目名）
OWNER_TEXT: dict[str, str] = {
    Reason.OK.value: "会签通过：两份独立有效见证齐备，见证批次与合格实收一致，保证金已按规则释放。",
    Reason.RECUSED_CONTRACTOR_OVERLAP.value: (
        "复核人{name}与本案承包商在官方验收期内存在受雇交叠，依法回避，其见证未计入。"
    ),
    Reason.INSUFFICIENT_INDEPENDENT_WITNESSES.value: (
        "有效通过见证不足两份，整改保证金暂留账，待补正后重新会签。"
    ),
    Reason.WITNESSED_BATCH_NO_QUALIFIED_RECEIPT.value: "见证批次缺少对应的合格仓库实收，暂不放款。",
    Reason.RECEIPT_BATCH_NOT_COUNTERSIGNED.value: "付款处实收批次未通过两份独立会签，暂不放款。",
    Reason.BATCH_EVIDENCE_MISMATCH.value: "会签绑定批次与付款处实收批次不一致，暂不放款。",
    Reason.RELATION_ACCESS_DENIED.value: "关系核验通道需合法审计席复核，案件已转审计复核流程。",
    Reason.CONCLUSION_WRONG_CASE.value: "会签结论案件归属不符，已拒绝采信。",
    Reason.CONCLUSION_BAD_SEAL.value: "会签结论校验未通过，已拒绝放款。",
    Reason.CONCLUSION_STALE_BINDING.value: "关系申报已变更，原会签结论失效，须由仲裁席复签后再议。",
    Reason.ARBITRATION_SEAT_SUSPENDED.value: "仲裁席当前停办，审计复核待其恢复后办理。",
    Reason.ALREADY_SETTLED.value: "对应保证金已完成释放，无重复付款。",
    Reason.DUPLICATE_SUBMISSION.value: "该会签已处理过，未重复付款。",
    Reason.CASE_NOT_FOUND.value: "未查询到该案号。",
}


def internal_text(code: str, **kwargs: object) -> str:
    template = INTERNAL_TEXT.get(code, code)
    try:
        return template.format(**kwargs)
    except KeyError:
        return template


def owner_text(code: str, **kwargs: object) -> str:
    template = OWNER_TEXT.get(code, INTERNAL_TEXT.get(code, code))
    try:
        return template.format(**kwargs)
    except KeyError:
        return template
