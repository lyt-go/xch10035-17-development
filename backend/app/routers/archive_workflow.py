"""档案归档交割批单接口：多选批单、按卷复查/重试、回执查询与接收时段核对。

路由在资源路由（/api/{module}）之前注册，固定路径不会被动态模块路由抢先匹配。
同时提供下划线别名（/api/archive_batches 等），与连字符路径指向同一处理函数。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.archive_workflow import archive_workflow

router = APIRouter(prefix="/api", tags=["档案归档交割"])


class BatchItemPayload(BaseModel):
    archive_id: int | None = None
    archive_code: str | None = None
    evidence_id: int | None = None
    evidence_code: str | None = None


class CreateBatchPayload(BaseModel):
    batch_no: str | None = None
    title: str | None = None
    archivist: str | None = None
    remark: str | None = None
    slot_id: str | None = None
    items: list[BatchItemPayload] = Field(default_factory=list)


class ReviewPayload(BaseModel):
    result: str
    reviewer: str | None = None
    remark: str | None = None
    batch_id: str | int | None = None
    line_id: int | None = None


class BookSlotPayload(BaseModel):
    archive_id: int | None = None
    archive_code: str | None = None
    batch_id: int | str | None = None
    batch_no: str | None = None
    line_id: int | None = None
    applicant: str | None = None
    operator: str | None = None
    kind: str | None = None
    remark: str | None = None
    reason: str | None = None


class ReconcilePayload(BaseModel):
    decision: str
    booking_id: str | None = None
    application_id: str | None = None
    operator: str | None = None
    remark: str | None = None


def _payload_dict(payload: BaseModel) -> dict[str, Any]:
    return payload.model_dump(exclude_none=True)


# --------------------------------------------------------------------------- #
# 工作区总览
# --------------------------------------------------------------------------- #

@router.get("/archive-workspace")
def archive_workspace() -> dict[str, Any]:
    """一次性返回 A1-A4 演练卷、验收证据、批单、回执与接收时段。"""
    return archive_workflow.workspace_summary()


# --------------------------------------------------------------------------- #
# 档案归档交割批单
# --------------------------------------------------------------------------- #

@router.get("/archive-batches")
@router.get("/archive_batches")
def list_archive_batches(
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    items, total = archive_workflow.list_batches(
        keyword=keyword, status=status, page=page, size=size)
    return {"items": items, "total": total, "page": page, "size": size}


@router.post("/archive-batches")
@router.post("/archive_batches")
def create_archive_batch(payload: CreateBatchPayload) -> dict[str, Any]:
    result = archive_workflow.create_batch(_payload_dict(payload))
    return result


@router.get("/archive-batches/{batch_ref}")
@router.get("/archive_batches/{batch_ref}")
def get_archive_batch(batch_ref: str) -> dict[str, Any]:
    batch = archive_workflow.get_batch(batch_ref)
    if batch is None:
        raise HTTPException(status_code=404, detail=f"档案归档交割批单 {batch_ref} 不存在")
    return batch


@router.post("/archive-batches/{batch_ref}/resend")
@router.post("/archive_batches/{batch_ref}/resend")
def resend_archive_batch(batch_ref: str) -> dict[str, Any]:
    return archive_workflow.resend_batch(batch_ref)


@router.post("/archive-batches/{batch_ref}/lines/{line_id}/retry")
@router.post("/archive_batches/{batch_ref}/lines/{line_id}/retry")
def retry_batch_line(batch_ref: str, line_id: int) -> dict[str, Any]:
    return archive_workflow.retry_line(batch_ref, line_id)


@router.post("/archive-batches/{batch_ref}/lines/{line_id}/review")
@router.post("/archive_batches/{batch_ref}/lines/{line_id}/review")
def review_batch_line(batch_ref: str, line_id: int, payload: ReviewPayload) -> dict[str, Any]:
    return archive_workflow.review_batch_line(batch_ref, line_id, _payload_dict(payload))


# --------------------------------------------------------------------------- #
# 养护验收证据与按卷复查（养护方案侧）
# --------------------------------------------------------------------------- #

@router.get("/acceptance-evidences")
@router.get("/acceptance_evidences")
def list_acceptance_evidences(
    tree_code: str | None = Query(default=None),
    review_state: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    return archive_workflow.list_evidences(tree_code=tree_code, review_state=review_state)


@router.post("/acceptance-evidences/{evidence_ref}/review")
@router.post("/acceptance_evidences/{evidence_ref}/review")
def review_acceptance_evidence(evidence_ref: str, payload: ReviewPayload) -> dict[str, Any]:
    data = _payload_dict(payload)
    return archive_workflow.review_evidence(
        evidence_ref,
        data.get("result", ""),
        reviewer=data.get("reviewer"),
        remark=data.get("remark"),
        batch_ref=data.get("batch_id"),
        line_id=data.get("line_id"),
    )


# --------------------------------------------------------------------------- #
# 归档回执（交割时冻结的验收情况）
# --------------------------------------------------------------------------- #

@router.get("/archive-receipts")
@router.get("/archive_receipts")
def list_archive_receipts(
    archive_code: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    return archive_workflow.list_receipts(archive_code=archive_code, keyword=keyword)


@router.get("/archive-receipts/{receipt_ref}")
@router.get("/archive_receipts/{receipt_ref}")
def get_archive_receipt(receipt_ref: str) -> dict[str, Any]:
    receipt = archive_workflow.get_receipt(receipt_ref)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"归档回执 {receipt_ref} 不存在")
    return receipt


# --------------------------------------------------------------------------- #
# 外部档案室接收时段与接收凭据
# --------------------------------------------------------------------------- #

@router.get("/archive-slots")
@router.get("/archive_slots")
def list_archive_slots() -> list[dict[str, Any]]:
    return archive_workflow.list_slots()


@router.get("/archive-slots/{slot_ref}/audit")
@router.get("/archive_slots/{slot_ref}/audit")
def audit_archive_slot(slot_ref: str) -> dict[str, Any]:
    audit = archive_workflow.audit_slot(slot_ref)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"接收时段 {slot_ref} 不存在")
    return audit


@router.get("/archive-slots/{slot_ref}")
@router.get("/archive_slots/{slot_ref}")
def get_archive_slot(slot_ref: str) -> dict[str, Any]:
    slot = archive_workflow.get_slot(slot_ref)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"接收时段 {slot_ref} 不存在")
    return slot


@router.post("/archive-slots/{slot_ref}/book")
@router.post("/archive_slots/{slot_ref}/book")
def book_archive_slot(slot_ref: str, payload: BookSlotPayload) -> dict[str, Any]:
    return archive_workflow.book_slot(slot_ref, _payload_dict(payload))


@router.post("/archive-slots/{slot_ref}/reconcile")
@router.post("/archive_slots/{slot_ref}/reconcile")
def reconcile_archive_slot(slot_ref: str, payload: ReconcilePayload) -> dict[str, Any]:
    return archive_workflow.reconcile_slot(slot_ref, _payload_dict(payload))


@router.get("/archive-credentials")
@router.get("/archive_credentials")
def verify_archive_credential(
    credential_no: str | None = Query(default=None),
    archive_code: str | None = Query(default=None),
) -> dict[str, Any]:
    return archive_workflow.verify_credential(
        credential_no=credential_no, archive_code=archive_code)


# --------------------------------------------------------------------------- #
# 模块路径别名：POST /api/archive_report/batch 与批单创建同契约
# --------------------------------------------------------------------------- #

@router.post("/archive_report/batch")
def create_batch_under_archive_module(payload: CreateBatchPayload) -> dict[str, Any]:
    return archive_workflow.create_batch(_payload_dict(payload))
