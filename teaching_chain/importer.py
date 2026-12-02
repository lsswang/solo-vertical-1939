"""案件包导入导出：把“另一案”的复核人、日期与独立整改签收完整迁入本服务。

包格式为纯 JSON（schema ``teaching-chain.case-bundle/1``），可由
``export_bundle`` 生成，也可手工编写（见 ``fixtures/case_s.json``）。
导入后得到完整 ``CaseFile`` 并登记进 ``CountersignService``，即可走两条通道
实际走完付款。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import (
    AcceptanceWindow,
    CaseFile,
    CaseStatus,
    DeclarationRevision,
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
from .service import CountersignService
from .util import as_date, as_dt, jsonable

BUNDLE_SCHEMA = "teaching-chain.case-bundle/1"


def export_bundle(case: CaseFile) -> dict[str, Any]:
    return {"schema": BUNDLE_SCHEMA, "case": jsonable(case)}


def write_bundle(case: CaseFile, path: str | Path) -> Path:
    path = Path(path)
    path.write_text(
        json.dumps(export_bundle(case), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def _employment(d: dict) -> EmploymentRecord:
    return EmploymentRecord(
        record_id=d["record_id"],
        employer_id=d["employer_id"],
        employer_name=d["employer_name"],
        project_id=d["project_id"],
        project_name=d["project_name"],
        start=as_date(d["start"]),
        end=as_date(d["end"]) if d.get("end") else None,
        note=d.get("note", ""),
    )


def parse_case(data: dict[str, Any]) -> CaseFile:
    """从 bundle 的 ``case`` 字典构造 CaseFile。"""
    reviewers = [
        Reviewer(
            reviewer_id=r["reviewer_id"],
            name=r["name"],
            seat_index=int(r.get("seat_index", 0)),
            designated_at=as_dt(r["designated_at"]),
            active=bool(r.get("active", True)),
            title=r.get("title", "复核人"),
        )
        for r in data["reviewers"]
    ]
    windows = [
        AcceptanceWindow(
            version=int(w["version"]),
            start=as_date(w["start"]),
            end=as_date(w["end"]),
            issued_at=as_dt(w["issued_at"]),
            note=w.get("note", "官方验收期"),
        )
        for w in data["windows"]
    ]
    batches = [
        RemediationBatch(
            batch_id=b["batch_id"],
            name=b["name"],
            rectified_at=as_date(b["rectified_at"]) if b.get("rectified_at") else None,
            note=b.get("note", ""),
        )
        for b in data["batches"]
    ]
    declarations = [
        DeclarationRevision(
            revision_id=d["revision_id"],
            case_id=d["case_id"],
            reviewer_id=d["reviewer_id"],
            rev_no=int(d["rev_no"]),
            seq=int(d["seq"]),
            served_at=as_dt(d["served_at"]),
            records=[_employment(e) for e in d.get("records", [])],
            amendment_note=d.get("amendment_note", ""),
        )
        for d in data["declarations"]
    ]
    witnesses = [
        Witness(
            witness_id=w["witness_id"],
            case_id=w["case_id"],
            reviewer_id=w["reviewer_id"],
            batch_id=w["batch_id"],
            result=WitnessResult(w.get("result", "pass")),
            reviewed_at=as_date(w["reviewed_at"]),
            signed_at=as_dt(w["signed_at"]),
            signature_id=w["signature_id"],
            state=WitnessState(w.get("state", "effective")),
        )
        for w in data["witnesses"]
    ]
    po_data = data["payment_office"]
    payment_office = PaymentOffice(
        case_id=po_data["case_id"],
        deposit_cap=int(po_data["deposit_cap"]),
        already_offset=int(po_data["already_offset"]),
        receipts=[
            WarehouseReceipt(
                receipt_id=r["receipt_id"],
                source_batch_id=r["source_batch_id"],
                warehouse_batch_no=r["warehouse_batch_no"],
                warehouse=r.get("warehouse", "第三方仓库"),
                delivered_at=as_date(r["delivered_at"]),
                received_qty=int(r["received_qty"]),
                qualified_qty=int(r["qualified_qty"]),
                doc_no=r.get("doc_no", ""),
            )
            for r in po_data.get("receipts", [])
        ],
    )
    seat_changes = [
        SeatChange(
            event_id=s["event_id"],
            case_id=s["case_id"],
            announced_at=as_dt(s["announced_at"]),
            seat_index=int(s["seat_index"]),
            old_reviewer_id=s.get("old_reviewer_id"),
            new_reviewer_id=s.get("new_reviewer_id"),
            note=s.get("note", "换席公告"),
        )
        for s in data.get("seat_changes", [])
    ]
    return CaseFile(
        case_id=data["case_id"],
        title=data["title"],
        owner_name=data["owner_name"],
        contractor_id=data["contractor_id"],
        contractor_name=data["contractor_name"],
        opened_at=as_dt(data["opened_at"]),
        reviewers=reviewers,
        windows=windows,
        batches=batches,
        declarations=declarations,
        witnesses=witnesses,
        payment_office=payment_office,
        seat_changes=seat_changes,
        status=CaseStatus(data.get("status", "open")),
    )


def load_bundle(path: str | Path) -> CaseFile:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_case(raw.get("case", raw))


def import_bundle_file(path: str | Path, service: CountersignService) -> CaseFile:
    case = load_bundle(path)
    service.register_case(case)
    return case


def import_bundle_dict(data: dict[str, Any], service: CountersignService) -> CaseFile:
    case = parse_case(data.get("case", data))
    service.register_case(case)
    return case
