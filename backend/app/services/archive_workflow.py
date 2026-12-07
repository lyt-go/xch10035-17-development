"""档案归档交割批单领域服务。

覆盖任务要求的完整链路：

* 档案员在保护档案页多选卷宗，生成「档案归档交割批单」，每一行包含档案编号
  与该卷自己经办事项所用的养护验收证据；
* 批单按卷独立办理：A1/A3 成功交割并生成唯一归档号（原卷号）与归档回执，
  A2 因其养护验收被复查退回而该行失败，批单呈“部分失败”，且不阻断 A3；
* 每卷只能引用同古树编号（本卷经办事项）的养护验收；同一养护验收在任意时刻
  最多有一份「当前可办理」的引用（开放批单行）；
* 已形成的交割在回执中冻结当时的验收情况快照，后续复查/退回不改写历史；
* 原批次重发/单行重试幂等：已归档卷沿用原回执与原归档号，绝不二次生成；
* 外部档案室接收时段与接收凭据：A2 原预约在退回后转「待核」，A4 独立批次
  可申请同一时段；档案室可核对归属并裁决「交回原预约 A2」或「分配给申请方 A4」，
  从而明确 A2 是否需要重约。

所有写操作都在 Store.atomic() 的单个 BEGIN IMMEDIATE 事务内完成，
校验与落库之间不会被并发写插入。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import WriteScope, store

ARCHIVE_MODULE = "archive_report"
PLAN_MODULE = "conserve_plan"

BATCHES_COLLECTION = "archive_batches"
RECEIPTS_COLLECTION = "archive_receipts"
SLOTS_COLLECTION = "archive_slots"

REVIEW_PASS = "通过"
REVIEW_RETURN = "退回"
VALID_REVIEW_RESULTS = (REVIEW_PASS, REVIEW_RETURN)

# 批单行办理状态
LINE_PENDING = "待办理"
LINE_ARCHIVED = "已归档"
LINE_FAILED = "办理失败"

# 引用状态：同一养护验收最多一份 REF_ACTIVE
REF_ACTIVE = "引用中"        # 未形成交割、仍可办理（含退回后待复查重试）
REF_DELIVERED = "已交割"     # 已随回执形成档案交割，成为历史引用
REF_CONFLICT = "引用冲突"    # 与另一份当前引用冲突，未建立有效引用
REF_INVALID = "引用无效"     # 档案/证据不存在或越卷引用等结构性错误

# 批单整体状态
BATCH_DRAFT = "待办理"
BATCH_ALL_OK = "全部成功"
BATCH_PARTIAL = "部分失败"
BATCH_ALL_FAIL = "全部失败"

# 接收时段预约/凭据状态
BOOK_CONFIRMED = "已预约"      # 持有有效接收凭据
BOOK_PENDING_RECHECK = "待核"  # 关联验收退回，原凭据暂缓、待复查结论
BOOK_APPLYING = "申请中"       # 竞争同一时段的独立批次申请，待档案室裁决
BOOK_ALLOCATED = "已分配"      # 裁决分配给申请方并签发凭据
BOOK_REJECTED = "未获分配"     # 竞争失败
BOOK_REVOKED = "已收回"        # 原预约被收回，需重新预约

DECISION_RETURN_ORIGINAL = "return_original"
DECISION_ASSIGN_APPLICANT = "assign_application"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def date_compact() -> str:
    return datetime.now().strftime("%Y%m%d")


class ArchiveWorkflowService:
    """档案交割批单、验收复查、回执快照与接收时段核对。"""

    # ------------------------------------------------------------------ #
    # 只读查询
    # ------------------------------------------------------------------ #

    def list_batches(
        self, *, keyword: str | None = None, status: str | None = None,
        page: int = 1, size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.collection_rows(BATCHES_COLLECTION))
        if status:
            rows = [b for b in rows if b.get("status") == status]
        if keyword:
            kw = keyword.casefold()
            rows = [
                b for b in rows
                if kw in str(b.get("batch_no", "")).casefold()
                or kw in str(b.get("title", "")).casefold()
                or any(kw in str(i.get("archive_code", "")).casefold() for i in b.get("items", []))
            ]
        rows.sort(key=lambda b: int(b.get("id", 0)), reverse=True)
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_batch(self, ref: str | int) -> dict[str, Any] | None:
        return self._find_batch(store.collection_rows(BATCHES_COLLECTION), ref)

    def list_receipts(
        self, *, archive_code: str | None = None, keyword: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = list(store.collection_rows(RECEIPTS_COLLECTION))
        if archive_code:
            code = archive_code.strip().casefold()
            rows = [r for r in rows if str(r.get("archive_code", "")).casefold() == code]
        if keyword:
            kw = keyword.casefold()
            rows = [
                r for r in rows
                if kw in str(r.get("receipt_no", "")).casefold()
                or kw in str(r.get("archive_no", "")).casefold()
                or kw in str(r.get("archive_code", "")).casefold()
                or kw in str(r.get("batch_no", "")).casefold()
            ]
        rows.sort(key=lambda r: int(r.get("id", 0)), reverse=True)
        return rows

    def get_receipt(self, ref: str) -> dict[str, Any] | None:
        rows = store.collection_rows(RECEIPTS_COLLECTION)
        return next(
            (r for r in rows
             if str(r.get("receipt_no")) == str(ref) or str(r.get("id")) == str(ref)),
            None,
        )

    def list_evidences(
        self, *, tree_code: str | None = None, review_state: str | None = None,
    ) -> list[dict[str, Any]]:
        plans = store.rows(PLAN_MODULE)
        batches = store.collection_rows(BATCHES_COLLECTION)
        evidences = [
            dict(p) for p in plans
            if p.get("status") == "已验收" or p.get("验收编号")
        ]
        if tree_code:
            evidences = [e for e in evidences if e.get("古树编号") == tree_code]
        if review_state:
            evidences = [e for e in evidences if (e.get("复查状态") or "未复查") == review_state]
        for ev in evidences:
            active = self._active_citations(batches, int(ev["id"]))
            ev["active_reference_count"] = len(active)
            ev["current_reference"] = active[0] if active else None
        evidences.sort(key=lambda e: int(e.get("id", 0)))
        return evidences

    def list_slots(self) -> list[dict[str, Any]]:
        return [self._slot_view(s) for s in store.collection_rows(SLOTS_COLLECTION)]

    def get_slot(self, ref: str) -> dict[str, Any] | None:
        slot = self._find_slot(store.collection_rows(SLOTS_COLLECTION), ref)
        return self._slot_view(slot) if slot else None

    def audit_slot(self, ref: str) -> dict[str, Any] | None:
        slots = store.collection_rows(SLOTS_COLLECTION)
        slot = self._find_slot(slots, ref)
        if slot is None:
            return None
        plans = store.rows(PLAN_MODULE)
        batches = store.collection_rows(BATCHES_COLLECTION)
        return self._build_slot_audit(slot, plans, batches)

    def verify_credential(
        self, *, credential_no: str | None = None, archive_code: str | None = None,
    ) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        for slot in store.collection_rows(SLOTS_COLLECTION):
            for bk in slot.get("bookings", []):
                hit = False
                if credential_no and bk.get("credential_no") == credential_no:
                    hit = True
                if archive_code and bk.get("archive_code") == archive_code:
                    hit = True
                if hit:
                    matches.append({
                        "credential_no": bk.get("credential_no"),
                        "booking_id": bk.get("booking_id"),
                        "slot_id": slot["slot_id"],
                        "slot_label": slot.get("label"),
                        "slot_date": slot.get("date"),
                        "slot_time": slot.get("time"),
                        "archive_code": bk.get("archive_code"),
                        "tree_code": bk.get("tree_code"),
                        "batch_no": bk.get("batch_no"),
                        "kind": bk.get("kind"),
                        "applicant": bk.get("applicant"),
                        "status": bk.get("status"),
                        "valid": bk.get("status") in (BOOK_CONFIRMED, BOOK_ALLOCATED),
                        "reason": bk.get("reason", ""),
                        "updated_at": bk.get("updated_at"),
                    })
        holder = next((m for m in matches if m["valid"]), None)
        return {
            "query": {"credential_no": credential_no, "archive_code": archive_code},
            "current_holder": holder,
            "matches": matches,
        }

    def workspace_summary(self) -> dict[str, Any]:
        archives = store.rows(ARCHIVE_MODULE)
        scenario_codes = {"A1", "A2", "A3", "A4"}
        return {
            "scenario_archives": [
                {k: a.get(k) for k in (
                    "id", "档案编号", "古树编号", "档案类型", "status",
                    "归档号", "归档回执号", "归档批单号", "归档时间", "备注说明",
                )}
                for a in archives if a.get("档案编号") in scenario_codes
            ],
            "evidences": self.list_evidences(),
            "batches": self.list_batches(page=1, size=200)[0],
            "receipts": self.list_receipts(),
            "slots": self.list_slots(),
        }

    # ------------------------------------------------------------------ #
    # 批单创建（多选办理归档，逐卷独立结算 → 允许部分失败）
    # ------------------------------------------------------------------ #

    def create_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return {"ok": False, "message": "请至少选择一卷档案，并为每卷指定所用养护验收证据"}

        with store.atomic() as scope:
            batches = scope.collection_rows(BATCHES_COLLECTION)
            requested_no = str(payload.get("batch_no") or "").strip()
            if requested_no:
                existing = self._find_batch(batches, requested_no)
                if existing is not None:
                    return {
                        "ok": True, "idempotent": True,
                        "message": f"批单 {requested_no} 已存在，返回原档案归档交割批单（不重复办理）",
                        "batch": existing,
                    }

            archives = scope.module_rows(ARCHIVE_MODULE)
            plans = scope.module_rows(PLAN_MODULE)
            receipts = scope.collection_rows(RECEIPTS_COLLECTION)

            batch_id = max((int(b.get("id", 0)) for b in batches), default=0) + 1
            batch_no = requested_no or f"JBPD-{date_compact()}-{batch_id:03d}"
            archivist = str(payload.get("archivist") or "档案员").strip()
            batch: dict[str, Any] = {
                "id": batch_id,
                "batch_no": batch_no,
                "title": str(payload.get("title") or f"{batch_no} 档案归档交割批单"),
                "archivist": archivist,
                "remark": str(payload.get("remark") or ""),
                "slot_id": str(payload.get("slot_id") or ""),
                "created_at": now_text(),
                "updated_at": now_text(),
                "status": BATCH_DRAFT,
                "total": len(raw_items),
                "succeeded": 0,
                "failed": 0,
                "items": [],
                "events": [
                    {"at": now_text(), "action": "批单创建",
                     "detail": f"档案员 {archivist} 多选送归档 {len(raw_items)} 卷，逐卷核对档案编号与养护验收证据"}
                ],
            }
            batches.append(batch)  # 使同批内的引用唯一性检查可见

            for index, req in enumerate(raw_items, start=1):
                line = self._new_line(batch_id, index, req)
                batch["items"].append(line)
                self._settle_line(scope, batch, line, archives, plans, receipts, batches)

            self._recompute(batch)
            slots = scope.collection_rows(SLOTS_COLLECTION)
            if self._apply_slot_side_effects(batch, slots):
                scope.put_collection(SLOTS_COLLECTION, slots)

            scope.put_collection(BATCHES_COLLECTION, batches)
            scope.put_collection(RECEIPTS_COLLECTION, receipts)
            scope.put_module(ARCHIVE_MODULE, archives)

        summary = self._batch_summary(batch)
        return {"ok": True, "message": summary, "batch": batch}

    # ------------------------------------------------------------------ #
    # 重发原批次 / 按卷重试（幂等）
    # ------------------------------------------------------------------ #

    def resend_batch(self, batch_ref: str | int) -> dict[str, Any]:
        with store.atomic() as scope:
            batches = scope.collection_rows(BATCHES_COLLECTION)
            batch = self._find_batch(batches, batch_ref)
            if batch is None:
                return {"ok": False, "message": f"档案归档交割批单 {batch_ref} 不存在"}
            archives = scope.module_rows(ARCHIVE_MODULE)
            plans = scope.module_rows(PLAN_MODULE)
            receipts = scope.collection_rows(RECEIPTS_COLLECTION)

            batch.setdefault("events", []).append(
                {"at": now_text(), "action": "重新发送原批次",
                 "detail": "按原批单逐卷回查：已交割卷沿用原归档回执，未成功卷按当前验收情况重新办理"}
            )
            for line in batch.get("items", []):
                if line.get("status") == LINE_ARCHIVED:
                    line.setdefault("events", []).append({
                        "at": now_text(), "action": "重发回查",
                        "detail": f"原归档回执 {line.get('receipt_no')} 仍可查，原卷号 {line.get('archive_no')} 保持不变，不重复生成归档号",
                    })
                    continue
                self._settle_line(scope, batch, line, archives, plans, receipts, batches)

            self._recompute(batch)
            slots = scope.collection_rows(SLOTS_COLLECTION)
            if self._apply_slot_side_effects(batch, slots):
                scope.put_collection(SLOTS_COLLECTION, slots)
            batch["updated_at"] = now_text()

            scope.put_collection(BATCHES_COLLECTION, batches)
            scope.put_collection(RECEIPTS_COLLECTION, receipts)
            scope.put_module(ARCHIVE_MODULE, archives)

        return {"ok": True, "message": f"原批次 {batch['batch_no']} 已重新发送：{self._batch_summary(batch)}", "batch": batch}

    def retry_line(self, batch_ref: str | int, line_id: int) -> dict[str, Any]:
        with store.atomic() as scope:
            batches = scope.collection_rows(BATCHES_COLLECTION)
            batch = self._find_batch(batches, batch_ref)
            if batch is None:
                return {"ok": False, "message": f"档案归档交割批单 {batch_ref} 不存在"}
            line = next((i for i in batch.get("items", []) if int(i.get("line_id", -1)) == int(line_id)), None)
            if line is None:
                return {"ok": False, "message": f"批单 {batch['batch_no']} 中没有第 {line_id} 卷"}
            if line.get("status") == LINE_ARCHIVED:
                return {
                    "ok": True, "message": f"第 {line_id} 卷 {line.get('archive_code')} 已归档，沿用原回执 {line.get('receipt_no')}",
                    "batch": batch, "line": line,
                }

            archives = scope.module_rows(ARCHIVE_MODULE)
            plans = scope.module_rows(PLAN_MODULE)
            receipts = scope.collection_rows(RECEIPTS_COLLECTION)
            line.setdefault("events", []).append(
                {"at": now_text(), "action": "按卷重新办理", "detail": "档案室/档案员对该卷单独打开办理，重新核对验收证据与引用约束"}
            )
            self._settle_line(scope, batch, line, archives, plans, receipts, batches)
            self._recompute(batch)
            slots = scope.collection_rows(SLOTS_COLLECTION)
            if self._apply_slot_side_effects(batch, slots):
                scope.put_collection(SLOTS_COLLECTION, slots)
            batch["updated_at"] = now_text()

            scope.put_collection(BATCHES_COLLECTION, batches)
            scope.put_collection(RECEIPTS_COLLECTION, receipts)
            scope.put_module(ARCHIVE_MODULE, archives)

        return {"ok": line.get("status") == LINE_ARCHIVED,
                "message": line.get("message", ""), "batch": batch, "line": line}

    # ------------------------------------------------------------------ #
    # 养护方案侧：按卷办理验收复查
    # ------------------------------------------------------------------ #

    def review_evidence(
        self, evidence_ref: str | int, result: str,
        *, reviewer: str | None = None, remark: str | None = None,
        batch_ref: str | int | None = None, line_id: int | None = None,
    ) -> dict[str, Any]:
        if result not in VALID_REVIEW_RESULTS:
            return {"ok": False, "message": f"复查结论只允许：{'、'.join(VALID_REVIEW_RESULTS)}"}
        with store.atomic() as scope:
            plans = scope.module_rows(PLAN_MODULE)
            evidence = self._find_evidence(plans, evidence_ref)
            if evidence is None:
                return {"ok": False, "message": f"养护验收证据 {evidence_ref} 不存在"}

            context_batch = None
            context_line = None
            batches = scope.collection_rows(BATCHES_COLLECTION)
            if batch_ref is not None:
                context_batch = self._find_batch(batches, batch_ref)
                if context_batch is not None and line_id is not None:
                    context_line = next(
                        (i for i in context_batch.get("items", [])
                         if int(i.get("line_id", -1)) == int(line_id)), None,
                    )

            self._apply_review(
                scope, evidence, result, reviewer or "复查人", remark or "",
                batches, context_batch, context_line,
            )
            scope.put_module(PLAN_MODULE, plans)
            scope.put_collection(BATCHES_COLLECTION, batches)

        return {
            "ok": True,
            "message": f"养护验收证据 {evidence.get('验收编号') or evidence.get('方案编号')} 复查结论：{result}",
            "evidence": evidence,
        }

    def review_batch_line(
        self, batch_ref: str | int, line_id: int, payload: dict[str, Any],
    ) -> dict[str, Any]:
        result = str(payload.get("result") or "").strip()
        if result not in VALID_REVIEW_RESULTS:
            return {"ok": False, "message": f"复查结论只允许：{'、'.join(VALID_REVIEW_RESULTS)}"}
        with store.atomic() as scope:
            batches = scope.collection_rows(BATCHES_COLLECTION)
            batch = self._find_batch(batches, batch_ref)
            if batch is None:
                return {"ok": False, "message": f"档案归档交割批单 {batch_ref} 不存在"}
            line = next((i for i in batch.get("items", []) if int(i.get("line_id", -1)) == int(line_id)), None)
            if line is None:
                return {"ok": False, "message": f"批单 {batch['batch_no']} 中没有第 {line_id} 卷"}

            plans = scope.module_rows(PLAN_MODULE)
            evidence = self._find_evidence(plans, line.get("evidence_id") or line.get("evidence_code"))
            if evidence is None:
                return {"ok": False, "message": f"第 {line_id} 卷引用的养护验收证据已不存在"}

            self._apply_review(
                scope, evidence, result,
                str(payload.get("reviewer") or "复查人"),
                str(payload.get("remark") or ""),
                batches, batch, line,
            )
            scope.put_module(PLAN_MODULE, plans)
            scope.put_collection(BATCHES_COLLECTION, batches)

        return {
            "ok": True,
            "message": f"第 {line_id} 卷 {line.get('archive_code')} 的养护验收复查完成：{result}",
            "batch": batch, "line": line, "evidence": evidence,
        }

    def _apply_review(
        self, scope: WriteScope, evidence: dict[str, Any], result: str,
        reviewer: str, remark: str, batches: list[dict[str, Any]],
        context_batch: dict[str, Any] | None, context_line: dict[str, Any] | None,
    ) -> None:
        at = now_text()
        history = evidence.setdefault("review_history", [])
        entry = {"at": at, "result": result, "reviewer": reviewer, "remark": remark}
        if context_batch is not None:
            entry["batch_no"] = context_batch.get("batch_no")
        if context_line is not None:
            entry["line_id"] = context_line.get("line_id")
            entry["archive_code"] = context_line.get("archive_code")
        history.append(entry)

        evidence["复查状态"] = f"复查{result}"
        evidence["复查人"] = reviewer
        evidence["复查时间"] = at
        evidence["复查意见"] = remark or evidence.get("复查意见", "")
        # 复查通过即解除异常标记；复查退回保持/置为异常
        evidence["abnormal"] = (result == REVIEW_RETURN)

        detail = f"养护方案按卷办理验收复查：结论「{result}」（{reviewer}）{('：' + remark) if remark else ''}"
        if context_line is not None:
            context_line.setdefault("events", []).append({"at": at, "action": "验收复查", "detail": detail})
            if result == REVIEW_RETURN and context_line.get("status") == LINE_PENDING:
                context_line["status"] = LINE_FAILED
                context_line["reference_state"] = REF_ACTIVE
                context_line["message"] = f"养护验收证据 {evidence.get('验收编号')} 复查退回，暂不能归档"

        # 退回/归档重叠保护：把该证据名下所有仍开放（当前可办理）的引用标记为失败，
        # 已交割的历史引用与回执快照保持不变。
        for batch in batches:
            for line in batch.get("items", []):
                if int(line.get("evidence_id") or -1) != int(evidence["id"]):
                    continue
                if line.get("status") == LINE_ARCHIVED:
                    continue
                line.setdefault("events", []).append({"at": at, "action": "验收复查", "detail": detail})
                if result == REVIEW_RETURN and line.get("status") != LINE_FAILED:
                    line["status"] = LINE_FAILED
                    line["reference_state"] = REF_ACTIVE
                    line["evidence_returned"] = True
                    line["message"] = f"养护验收证据 {evidence.get('验收编号') or evidence.get('方案编号')} 被复查退回，复查通过前不能归档"
            self._recompute(batch)

    # ------------------------------------------------------------------ #
    # 外部档案室接收时段：申请、核对、裁决交回/分配
    # ------------------------------------------------------------------ #

    def book_slot(self, slot_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.atomic() as scope:
            slots = scope.collection_rows(SLOTS_COLLECTION)
            slot = self._find_slot(slots, slot_ref)
            if slot is None:
                return {"ok": False, "message": f"接收时段 {slot_ref} 不存在"}

            archives = scope.module_rows(ARCHIVE_MODULE)
            archive = None
            if payload.get("archive_id") is not None:
                archive = next((a for a in archives if int(a.get("id", 0)) == int(payload["archive_id"])), None)
            if archive is None and payload.get("archive_code"):
                code = str(payload["archive_code"]).strip()
                archive = next((a for a in archives if a.get("档案编号") == code), None)
            archive_code = str(payload.get("archive_code") or (archive or {}).get("档案编号") or "").strip()
            if not archive_code:
                return {"ok": False, "message": "申请接收时段必须提供档案编号 archive_code"}

            bookings = slot.setdefault("bookings", [])
            active_statuses = (BOOK_CONFIRMED, BOOK_PENDING_RECHECK, BOOK_APPLYING, BOOK_ALLOCATED)
            duplicate = next(
                (b for b in bookings
                 if b.get("archive_code") == archive_code and b.get("status") in active_statuses),
                None,
            )
            if duplicate is not None:
                scope.put_collection(SLOTS_COLLECTION, slots)
                return {
                    "ok": True, "idempotent": True,
                    "message": f"档案 {archive_code} 在 {slot.get('label')} 已有 {duplicate.get('status')} 的预约/申请（{duplicate.get('credential_no') or duplicate.get('booking_id')}）",
                    "slot": self._slot_view(slot), "booking": duplicate, "conflict": True,
                }

            confirmed = [b for b in bookings if b.get("status") in (BOOK_CONFIRMED, BOOK_ALLOCATED)]
            suspended = [b for b in bookings if b.get("status") == BOOK_PENDING_RECHECK]
            capacity = int(slot.get("capacity", 1))
            at = now_text()
            booking_index = len(bookings) + 1
            booking_id = f"BK-{slot['id']}-{archive_code}-{booking_index}"
            base = {
                "booking_id": booking_id,
                "credential_no": None,
                "archive_code": archive_code,
                "archive_id": int(archive["id"]) if archive else payload.get("archive_id"),
                "tree_code": (archive or {}).get("古树编号") or payload.get("tree_code"),
                "batch_id": payload.get("batch_id"),
                "batch_no": str(payload.get("batch_no") or ""),
                "line_id": payload.get("line_id"),
                "applicant": str(payload.get("applicant") or (payload.get("operator") or "档案员")),
                "kind": str(payload.get("kind") or "独立批次"),
                "created_at": at,
                "updated_at": at,
                "reason": str(payload.get("remark") or payload.get("reason") or f"{archive_code} 申请 {slot.get('label')} 接收时段"),
                "events": [],
            }

            if len(confirmed) >= capacity:
                # 时段已被有效凭据持有人占用：新申请只能排队等待裁决
                base["status"] = BOOK_APPLYING
                base["events"].append({"at": at, "action": "时段申请",
                                       "detail": f"申请 {slot.get('label')}；该时段已有有效接收凭据持有人 {confirmed[0].get('archive_code')}，申请登记待档案室裁决"})
                message = f"{slot.get('label')} 已被 {confirmed[0].get('archive_code')} 持有有效凭据，{archive_code} 的申请登记为「申请中」"
                conflict = True
            elif suspended:
                # 原预约因验收退回转待核：不自动顶替，竞争申请同样待裁决
                original = suspended[0]
                base["status"] = BOOK_APPLYING
                base["events"].append({"at": at, "action": "时段申请",
                                       "detail": f"申请 {slot.get('label')}；原预约 {original.get('archive_code')}（凭据 {original.get('credential_no')}）处于待核，申请登记待核对"})
                message = f"{slot.get('label')} 原预约 {original.get('archive_code')} 正在待核，{archive_code} 从另一批次申请同一时段，等待档案室核对裁决"
                conflict = True
            else:
                credential = self._credential_no(slot, archive_code)
                base["status"] = BOOK_CONFIRMED
                base["credential_no"] = credential
                base["events"].append({"at": at, "action": "预约成功",
                                       "detail": f"外部档案室签发接收凭据 {credential}"})
                message = f"{archive_code} 已获得 {slot.get('label')} 接收时段，接收凭据 {credential}"
                conflict = False

            bookings.append(base)
            slot["state"] = "已预约" if any(b.get("status") in (BOOK_CONFIRMED, BOOK_ALLOCATED) for b in bookings) else slot.get("state", "可预约")
            scope.put_collection(SLOTS_COLLECTION, slots)

        return {"ok": True, "message": message, "slot": self._slot_view(slot), "booking": base, "conflict": conflict}

    def reconcile_slot(self, slot_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        decision = str(payload.get("decision") or "").strip()
        if decision not in (DECISION_RETURN_ORIGINAL, DECISION_ASSIGN_APPLICANT):
            return {"ok": False,
                    "message": f"裁决 decision 只允许：{DECISION_RETURN_ORIGINAL}（交回原预约）或 {DECISION_ASSIGN_APPLICANT}（分配给申请方）"}
        operator = str(payload.get("operator") or "档案室管理员")
        remark = str(payload.get("remark") or "")
        with store.atomic() as scope:
            slots = scope.collection_rows(SLOTS_COLLECTION)
            slot = self._find_slot(slots, slot_ref)
            if slot is None:
                return {"ok": False, "message": f"接收时段 {slot_ref} 不存在"}
            plans = scope.module_rows(PLAN_MODULE)
            batches = scope.collection_rows(BATCHES_COLLECTION)
            bookings = slot.setdefault("bookings", [])
            at = now_text()

            if decision == DECISION_RETURN_ORIGINAL:
                original = next((b for b in bookings if b.get("status") == BOOK_PENDING_RECHECK), None)
                if original is None:
                    original = next(
                        (b for b in bookings if b.get("credential_no") and b.get("status") in (BOOK_CONFIRMED,)),
                        None,
                    )
                if original is None:
                    return {"ok": False, "message": f"{slot.get('label')} 没有可交回的原预约"}
                gate = self._review_gate_for_booking(original, plans, batches)
                if gate and gate["blocked"]:
                    return {"ok": False,
                            "message": f"原预约 {original.get('archive_code')} 的养护验收仍为「{gate['state']}」，需先在养护方案完成复查通过，档案室才能交回 {slot.get('label')}"}
                original["status"] = BOOK_CONFIRMED
                original["updated_at"] = at
                original["events"].append({
                    "at": at, "action": "核对交回原预约",
                    "detail": f"档案室核对原接收凭据 {original.get('credential_no')} 有效，交回 {original.get('archive_code')}；{operator} {remark}".strip(),
                })
                for bk in bookings:
                    if bk is original:
                        continue
                    if bk.get("status") == BOOK_APPLYING:
                        bk["status"] = BOOK_REJECTED
                        bk["updated_at"] = at
                        bk["events"].append({"at": at, "action": "申请未获分配",
                                             "detail": f"同一时段原预约已交回 {original.get('archive_code')}，竞争申请不予分配；{operator}"})
                verdict = {
                    "decision": DECISION_RETURN_ORIGINAL,
                    "credential_holder": original.get("archive_code"),
                    "credential_no": original.get("credential_no"),
                    "a2_need_rebook": False,
                    "message": f"接收凭据 {original.get('credential_no')} 仍归 {original.get('archive_code')} 持有，原预约交回有效，A2 不需要重约",
                }
            else:
                target = None
                wanted = payload.get("application_id") or payload.get("booking_id")
                if wanted:
                    target = next((b for b in bookings if b.get("booking_id") == str(wanted)), None)
                if target is None:
                    target = next((b for b in bookings if b.get("status") == BOOK_APPLYING), None)
                if target is None:
                    return {"ok": False, "message": f"{slot.get('label')} 没有待分配的竞争申请"}
                credential = target.get("credential_no") or self._credential_no(slot, target["archive_code"])
                target["status"] = BOOK_ALLOCATED
                target["credential_no"] = credential
                target["updated_at"] = at
                target["events"].append({"at": at, "action": "裁决分配时段",
                                         "detail": f"档案室将 {slot.get('label')} 分配给另一待收批 {target.get('batch_no') or target.get('booking_id')}（{target.get('archive_code')}），签发凭据 {credential}；{operator} {remark}".strip()})
                for bk in bookings:
                    if bk is target:
                        continue
                    if bk.get("status") in (BOOK_CONFIRMED, BOOK_PENDING_RECHECK):
                        bk["status"] = BOOK_REVOKED
                        bk["updated_at"] = at
                        bk["events"].append({"at": at, "action": "原预约收回",
                                             "detail": f"该时段已分给另一待收批 {target.get('archive_code')}（凭据 {credential}），原预约 {bk.get('credential_no') or bk.get('booking_id')} 收回，需重新预约；{operator}"})
                    elif bk.get("status") == BOOK_APPLYING:
                        bk["status"] = BOOK_REJECTED
                        bk["updated_at"] = at
                        bk["events"].append({"at": at, "action": "申请未获分配", "detail": "时段已分配给另一申请方"})
                original_a2 = next((b for b in bookings if b.get("archive_code") == "A2" and b is not target), None)
                verdict = {
                    "decision": DECISION_ASSIGN_APPLICANT,
                    "credential_holder": target.get("archive_code"),
                    "credential_no": credential,
                    "a2_need_rebook": bool(original_a2 and original_a2.get("status") == BOOK_REVOKED),
                    "message": f"接收凭据 {credential} 归 {target.get('archive_code')}（独立批次 {target.get('batch_no') or '未登记批号'}）；A2 原预约已收回，需要重新预约时段",
                }

            slot["state"] = "已预约"
            scope.put_collection(SLOTS_COLLECTION, slots)
            audit = self._build_slot_audit(slot, plans, batches)

        return {"ok": True, "message": verdict["message"], "verdict": verdict,
                "slot": self._slot_view(slot), "audit": audit}

    # ------------------------------------------------------------------ #
    # 内部：批单行结算
    # ------------------------------------------------------------------ #

    def _new_line(self, batch_id: int, index: int, req: dict[str, Any]) -> dict[str, Any]:
        return {
            "line_id": index,
            "uid": f"{batch_id}-L{index}",
            "archive_id": req.get("archive_id"),
            "archive_code": str(req.get("archive_code") or "").strip(),
            "tree_code": "",
            "archive_type": "",
            "evidence_id": req.get("evidence_id"),
            "evidence_code": str(req.get("evidence_code") or "").strip(),
            "plan_no": "",
            "status": LINE_PENDING,
            "reference_state": REF_ACTIVE,
            "message": "",
            "archive_no": "",
            "receipt_no": "",
            "archived_at": "",
            "evidence_snapshot": None,
            "reused_receipt": False,
            "evidence_returned": False,
            "slot_booking": None,
            "events": [],
        }

    def _settle_line(
        self,
        scope: WriteScope,
        batch: dict[str, Any],
        line: dict[str, Any],
        archives: list[dict[str, Any]],
        plans: list[dict[str, Any]],
        receipts: list[dict[str, Any]],
        batches: list[dict[str, Any]],
    ) -> None:
        at = now_text()

        def fail(message: str, *, reference_state: str = REF_ACTIVE, returned: bool = False) -> None:
            line["status"] = LINE_FAILED
            line["reference_state"] = reference_state
            line["message"] = message
            line["evidence_returned"] = returned
            line["events"].append({"at": at, "action": "办理失败", "detail": message})

        archive = self._find_archive(archives, line.get("archive_id"), line.get("archive_code"))
        if archive is None:
            code = line.get("archive_code") or line.get("archive_id")
            fail(f"档案编号 {code} 不存在，无法办理归档", reference_state=REF_INVALID)
            return
        line["archive_id"] = int(archive["id"])
        line["archive_code"] = archive.get("档案编号")
        line["tree_code"] = archive.get("古树编号")
        line["archive_type"] = archive.get("档案类型", "")

        evidence = self._find_evidence(plans, line.get("evidence_id"), line.get("evidence_code"))
        if evidence is None:
            ev_ref = line.get("evidence_code") or line.get("evidence_id")
            fail(f"档案 {line['archive_code']} 指定的养护验收证据 {ev_ref} 不存在", reference_state=REF_INVALID)
            return
        line["evidence_id"] = int(evidence["id"])
        line["evidence_code"] = evidence.get("验收编号") or evidence.get("方案编号")
        line["plan_no"] = evidence.get("方案编号")

        # 规则1：每卷只能引用自己经办事项（同一古树编号）的养护验收
        if str(evidence.get("古树编号", "")) != str(archive.get("古树编号", "")):
            fail(
                f"越卷引用：档案 {line['archive_code']} 属于 {archive.get('古树编号')}，"
                f"只能引用本卷经办事项的养护验收证据 {line['evidence_code']}（属于 {evidence.get('古树编号')}），"
                f"该引用不予办理且不影响同批其他卷",
                reference_state=REF_INVALID,
            )
            return

        # 规则4（先于一切“开放引用”落态）：同一养护验收最多一份当前可办理的引用。
        # 冲突行直接记为 REF_CONFLICT，不占据该证据的当前引用名额。
        conflict = self._find_active_citation(
            batches, int(evidence["id"]),
            exclude_batch_id=int(batch["id"]), exclude_line_id=int(line["line_id"]),
        )
        if conflict is not None:
            fail(
                f"证据 {line['evidence_code']} 已有一份当前可办理的引用：批单 {conflict['batch_no']} "
                f"第 {conflict['line_id']} 卷 {conflict.get('archive_code')}；"
                f"同一养护验收最多保留一份当前引用，本卷引用冲突",
                reference_state=REF_CONFLICT,
            )
            return

        # 规则2：证据必须已完成验收
        if evidence.get("status") != "已验收":
            fail(
                f"养护方案 {evidence.get('方案编号')} 当前状态为「{evidence.get('status')}」，"
                f"尚未完成养护验收，不能作为 {line['archive_code']} 的归档证据",
            )
            return

        # 规则3：复查退回的证据不可办理（批单部分失败的直接原因）
        review_state = evidence.get("复查状态") or "未复查"
        if review_state == f"复查{REVIEW_RETURN}" or review_state == REVIEW_RETURN:
            history = evidence.get("review_history") or []
            last_return = next((h for h in reversed(history) if h.get("result") == REVIEW_RETURN), None)
            reason = (last_return or {}).get("remark") or evidence.get("复查意见") or "养护验收被复查退回"
            fail(
                f"养护验收证据 {line['evidence_code']} 已被复查退回：{reason}；"
                f"复查通过前 {line['archive_code']} 本卷不能归档（同批 A1/A3 等无关联卷不受影响）",
                returned=True,
            )
            return

        # 规则5：已归档卷幂等复用原回执与原归档号，绝不二次生成
        if archive.get("status") == "已归档" and archive.get("归档号"):
            receipt = next(
                (r for r in receipts
                 if int(r.get("archive_id", -1)) == int(archive["id"])
                 or r.get("archive_code") == archive.get("档案编号")),
                None,
            )
            if receipt is not None:
                line["status"] = LINE_ARCHIVED
                line["reference_state"] = REF_DELIVERED
                line["archive_no"] = receipt["archive_no"]
                line["receipt_no"] = receipt["receipt_no"]
                line["archived_at"] = receipt["archived_at"]
                line["evidence_snapshot"] = receipt.get("evidence_snapshot")
                line["reused_receipt"] = True
                line["message"] = (
                    f"{line['archive_code']} 已归档，重新办理只回查原归档回执 {receipt['receipt_no']}，"
                    f"原卷号（归档号）{receipt['archive_no']} 保持不变，未再生成归档号"
                )
                line["events"].append({"at": at, "action": "沿用原回执", "detail": line["message"]})
                return
            archive_no = str(archive["归档号"])
        else:
            archive_no = str(archive.get("归档号") or f"DA-{archive.get('档案编号') or archive['id']}")
            archive["归档号"] = archive_no

        # 成功：冻结当时验收情况快照 → 形成归档回执 → 回写档案卷状态与归档号
        snapshot = self._evidence_snapshot(evidence)
        receipt_id = max((int(r.get("id", 0)) for r in receipts), default=0) + 1
        receipt_no = f"ARC-RCPT-{date_compact()}-{receipt_id:04d}"
        slot_brief = None
        if batch.get("slot_id"):
            slot = self._find_slot(scope.collection_rows(SLOTS_COLLECTION), batch["slot_id"])
            if slot is not None:
                cred = next(
                    (b.get("credential_no") for b in slot.get("bookings", [])
                     if b.get("archive_code") == archive.get("档案编号") and b.get("credential_no")),
                    None,
                )
                slot_brief = {"slot_id": slot["slot_id"], "slot_label": slot.get("label"),
                              "credential_no": cred}

        receipt = {
            "id": receipt_id,
            "receipt_no": receipt_no,
            "batch_id": int(batch["id"]),
            "batch_no": batch["batch_no"],
            "line_id": int(line["line_id"]),
            "archive_id": int(archive["id"]),
            "archive_code": archive.get("档案编号"),
            "tree_code": archive.get("古树编号"),
            "archive_no": archive_no,
            "archivist": batch.get("archivist"),
            "archived_at": at,
            "evidence_snapshot": snapshot,
            "slot": slot_brief,
            "created_at": at,
        }
        receipts.append(receipt)

        archive["status"] = "已归档"
        archive["pending"] = False
        archive["abnormal"] = False
        archive["归档号"] = archive_no
        archive["归档回执号"] = receipt_no
        archive["归档批单号"] = batch["batch_no"]
        archive["归档时间"] = at

        line["status"] = LINE_ARCHIVED
        line["reference_state"] = REF_DELIVERED
        line["archive_no"] = archive_no
        line["receipt_no"] = receipt_no
        line["archived_at"] = at
        line["evidence_snapshot"] = snapshot
        line["reused_receipt"] = False
        line["message"] = (
            f"{line['archive_code']} 交割归档完成：归档号（原卷号）{archive_no}，"
            f"归档回执 {receipt_no}；所用养护验收证据 {line['evidence_code']} 当时结论「{snapshot['acceptance_result']}」、"
            f"复查状态「{snapshot['review_state']}」已随回执冻结"
        )
        line["events"].append({"at": at, "action": "归档交割", "detail": line["message"]})

    # ------------------------------------------------------------------ #
    # 内部：时段级联与核对视图
    # ------------------------------------------------------------------ #

    def _apply_slot_side_effects(self, batch: dict[str, Any], slots: list[dict[str, Any]]) -> bool:
        """验收退回导致的失败卷，把其已确认的原接收预约转为「待核」。"""
        changed = False
        for line in batch.get("items", []):
            if line.get("status") != LINE_FAILED or not line.get("evidence_returned"):
                continue
            code = line.get("archive_code")
            for slot in slots:
                for bk in slot.get("bookings", []):
                    if bk.get("archive_code") != code:
                        continue
                    if bk.get("status") == BOOK_CONFIRMED:
                        bk["status"] = BOOK_PENDING_RECHECK
                        bk["batch_id"] = batch.get("id")
                        bk["batch_no"] = batch.get("batch_no")
                        bk["line_id"] = line.get("line_id")
                        bk["updated_at"] = now_text()
                        bk.setdefault("events", []).append({
                            "at": now_text(), "action": "原预约转待核",
                            "detail": f"关联批单 {batch.get('batch_no')} 第 {line.get('line_id')} 卷养护验收复查退回；"
                                      f"原接收凭据 {bk.get('credential_no')} 暂挂待核，待复查通过后由档案室核对交回",
                        })
                        changed = True
                    if bk.get("status") in (BOOK_PENDING_RECHECK, BOOK_CONFIRMED, BOOK_ALLOCATED):
                        line["slot_booking"] = {
                            "slot_id": slot["slot_id"],
                            "slot_label": slot.get("label"),
                            "booking_id": bk.get("booking_id"),
                            "credential_no": bk.get("credential_no"),
                            "status": bk.get("status"),
                        }
        return changed

    def _build_slot_audit(
        self, slot: dict[str, Any], plans: list[dict[str, Any]], batches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        bookings = slot.get("bookings", [])
        holder = next(
            (b for b in bookings if b.get("status") in (BOOK_CONFIRMED, BOOK_ALLOCATED) and b.get("credential_no")),
            None,
        )
        original = next((b for b in bookings if b.get("status") == BOOK_PENDING_RECHECK), None)
        if original is None:
            original = next(
                (b for b in bookings if b.get("credential_no") and str(b.get("archive_code", "")).startswith("A")),
                None,
            )
        applications = [b for b in bookings if b.get("status") in (BOOK_APPLYING, BOOK_ALLOCATED, BOOK_REJECTED)]
        gate = self._review_gate_for_booking(original, plans, batches) if original else None
        can_return = bool(original and original.get("status") == BOOK_PENDING_RECHECK and not (gate and gate["blocked"]))
        return {
            "slot": self._slot_view(slot),
            "current_credential_holder": self._booking_brief(holder) if holder else None,
            "original_appointment": self._booking_brief(original) if original else None,
            "original_can_return_to_a2": can_return,
            "original_blocked_reason": (gate or {}).get("reason") if gate and gate["blocked"] else None,
            "competing_applications": [self._booking_brief(b) for b in applications],
            "all_bookings": [self._booking_brief(b) for b in bookings],
            "check_conclusion": self._audit_conclusion(slot, holder, original, applications, can_return),
        }

    def _audit_conclusion(
        self, slot: dict[str, Any], holder: dict[str, Any] | None,
        original: dict[str, Any] | None, applications: list[dict[str, Any]], can_return: bool,
    ) -> str:
        if holder and holder.get("archive_code") == "A4" and holder.get("status") == BOOK_ALLOCATED:
            return (f"{slot.get('label')} 接收凭据 {holder.get('credential_no')} 已分给另一待收批 A4；"
                    f"A2 原预约已收回，A2 需要重新预约时段")
        if original and original.get("status") == BOOK_PENDING_RECHECK:
            if can_return:
                return (f"A2 原预约凭据 {original.get('credential_no')} 仍在档案室登记且验收已具备通过条件，"
                        f"可裁决交回 A2；交回后 A2 无需重约，A4 竞争申请不予分配")
            return "A2 验收尚未复查通过，原预约继续待核；A4 的同时段申请已登记"
        if holder and holder.get("archive_code") == "A2" and holder.get("status") == BOOK_CONFIRMED:
            return f"A2 持有 {slot.get('label')} 有效接收凭据 {holder.get('credential_no')}，无需重约"
        applying = [b for b in applications if b.get("status") == BOOK_APPLYING]
        if applying:
            return f"时段存在 {len(applying)} 份待裁决竞争申请，档案室可核对原预约后选择交回或分配"
        return "时段当前无有效接收凭据持有人"

    def _review_gate_for_booking(
        self, booking: dict[str, Any], plans: list[dict[str, Any]], batches: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """交回原预约前，核对该卷引用的养护验收当前复查状态。"""
        evidence_id = None
        if booking.get("batch_id") and booking.get("line_id") is not None:
            batch = self._find_batch(batches, booking["batch_id"])
            if batch:
                line = next((i for i in batch.get("items", []) if int(i.get("line_id", -1)) == int(booking["line_id"])), None)
                if line:
                    evidence_id = line.get("evidence_id")
        if evidence_id is None:
            ev = next((p for p in plans if p.get("古树编号") == booking.get("tree_code") and p.get("验收编号", "").endswith(str(booking.get("archive_code", "")))), None)
            evidence_id = ev.get("id") if ev else None
        if evidence_id is None:
            return None
        evidence = self._find_evidence(plans, evidence_id)
        if evidence is None:
            return {"blocked": True, "state": "证据缺失", "reason": "原预约关联的养护验收证据已不存在"}
        state = evidence.get("复查状态") or "未复查"
        blocked = state == f"复查{REVIEW_RETURN}" or state == REVIEW_RETURN
        return {"blocked": blocked, "state": state,
                "reason": f"养护验收证据 {evidence.get('验收编号')} 当前为「{state}」"}

    # ------------------------------------------------------------------ #
    # 内部：查找与视图辅助
    # ------------------------------------------------------------------ #

    @staticmethod
    def _find_batch(batches: list[dict[str, Any]], ref: str | int) -> dict[str, Any] | None:
        text = str(ref)
        return next(
            (b for b in batches
             if str(b.get("id")) == text or str(b.get("batch_no")) == text),
            None,
        )

    @staticmethod
    def _find_slot(slots: list[dict[str, Any]], ref: str | int) -> dict[str, Any] | None:
        text = str(ref)
        return next(
            (s for s in slots
             if str(s.get("id")) == text or str(s.get("slot_id")) == text or str(s.get("label")) == text),
            None,
        )

    @staticmethod
    def _find_archive(
        archives: list[dict[str, Any]], archive_id: Any, archive_code: Any,
    ) -> dict[str, Any] | None:
        if archive_id is not None and str(archive_id) != "":
            found = next((a for a in archives if int(a.get("id", 0)) == int(archive_id)), None)
            if found:
                return found
        if archive_code:
            return next((a for a in archives if a.get("档案编号") == str(archive_code)), None)
        return None

    @staticmethod
    def _find_evidence(
        plans: list[dict[str, Any]], evidence_ref: Any, evidence_code: Any = None,
    ) -> dict[str, Any] | None:
        if evidence_ref is not None and str(evidence_ref) != "":
            text = str(evidence_ref)
            by_id = next((p for p in plans if str(p.get("id")) == text), None)
            if by_id:
                return by_id
            by_code = next(
                (p for p in plans
                 if p.get("验收编号") == text or p.get("方案编号") == text),
                None,
            )
            if by_code:
                return by_code
        if evidence_code:
            code = str(evidence_code)
            return next(
                (p for p in plans if p.get("验收编号") == code or p.get("方案编号") == code),
                None,
            )
        return None

    @staticmethod
    def _active_citations(batches: list[dict[str, Any]], evidence_id: int) -> list[dict[str, Any]]:
        active = []
        for batch in batches:
            for line in batch.get("items", []):
                if int(line.get("evidence_id") or -1) != int(evidence_id):
                    continue
                if line.get("reference_state") == REF_ACTIVE:
                    active.append({
                        "batch_id": batch.get("id"),
                        "batch_no": batch.get("batch_no"),
                        "line_id": line.get("line_id"),
                        "archive_code": line.get("archive_code"),
                        "status": line.get("status"),
                    })
        return active

    def _find_active_citation(
        self, batches: list[dict[str, Any]], evidence_id: int,
        *, exclude_batch_id: int, exclude_line_id: int,
    ) -> dict[str, Any] | None:
        for batch in batches:
            if int(batch.get("id", -1)) == int(exclude_batch_id):
                for line in batch.get("items", []):
                    if int(line.get("line_id", -1)) == int(exclude_line_id):
                        continue
                    if int(line.get("evidence_id") or -1) != int(evidence_id):
                        continue
                    if line.get("reference_state") == REF_ACTIVE:
                        return {"batch_no": batch.get("batch_no"), "line_id": line.get("line_id"),
                                "archive_code": line.get("archive_code")}
            else:
                for line in batch.get("items", []):
                    if int(line.get("evidence_id") or -1) != int(evidence_id):
                        continue
                    if line.get("reference_state") == REF_ACTIVE:
                        return {"batch_no": batch.get("batch_no"), "line_id": line.get("line_id"),
                                "archive_code": line.get("archive_code")}
        return None

    @staticmethod
    def _evidence_snapshot(evidence: dict[str, Any]) -> dict[str, Any]:
        history = evidence.get("review_history") or []
        return {
            "snapshot_at": now_text(),
            "evidence_id": evidence.get("id"),
            "evidence_code": evidence.get("验收编号") or evidence.get("方案编号"),
            "plan_no": evidence.get("方案编号"),
            "tree_code": evidence.get("古树编号"),
            "conserve_type": evidence.get("养护类型", ""),
            "acceptance_status": evidence.get("status"),
            "acceptance_result": evidence.get("验收结论") or ("验收通过" if evidence.get("status") == "已验收" else ""),
            "acceptance_date": evidence.get("验收日期", ""),
            "acceptance_person": evidence.get("验收人", ""),
            "review_state": evidence.get("复查状态") or "未复查",
            "review_person": evidence.get("复查人", ""),
            "review_time": evidence.get("复查时间", ""),
            "review_opinion": evidence.get("复查意见", ""),
            "review_history": [dict(h) for h in history],
        }

    @staticmethod
    def _credential_no(slot: dict[str, Any], archive_code: str) -> str:
        date_part = str(slot.get("date", "")).replace("-", "") or date_compact()
        time_part = str(slot.get("time", "")).replace(":", "") or "0000"
        return f"JSDJ-{date_part}-{time_part}-{archive_code}"

    @staticmethod
    def _booking_brief(bk: dict[str, Any] | None) -> dict[str, Any] | None:
        if bk is None:
            return None
        return {
            "booking_id": bk.get("booking_id"),
            "credential_no": bk.get("credential_no"),
            "archive_code": bk.get("archive_code"),
            "tree_code": bk.get("tree_code"),
            "batch_id": bk.get("batch_id"),
            "batch_no": bk.get("batch_no"),
            "kind": bk.get("kind"),
            "applicant": bk.get("applicant"),
            "status": bk.get("status"),
            "reason": bk.get("reason"),
            "created_at": bk.get("created_at"),
            "updated_at": bk.get("updated_at"),
        }

    @classmethod
    def _slot_view(cls, slot: dict[str, Any]) -> dict[str, Any]:
        view = {k: v for k, v in slot.items() if k != "bookings"}
        view["bookings"] = [cls._booking_brief(b) for b in slot.get("bookings", [])]
        view["booking_count"] = len(slot.get("bookings", []))
        view["credential_holder"] = cls._booking_brief(
            next((b for b in slot.get("bookings", [])
                  if b.get("status") in (BOOK_CONFIRMED, BOOK_ALLOCATED) and b.get("credential_no")), None)
        )
        return view

    @staticmethod
    def _recompute(batch: dict[str, Any]) -> None:
        items = batch.get("items", [])
        succeeded = sum(1 for i in items if i.get("status") == LINE_ARCHIVED)
        failed = len(items) - succeeded
        batch["succeeded"] = succeeded
        batch["failed"] = failed
        if failed == 0:
            batch["status"] = BATCH_ALL_OK
        elif succeeded == 0:
            batch["status"] = BATCH_ALL_FAIL
        else:
            batch["status"] = BATCH_PARTIAL
        batch["updated_at"] = now_text()

    @staticmethod
    def _batch_summary(batch: dict[str, Any]) -> str:
        return (f"批单 {batch['batch_no']} 共 {batch['total']} 卷："
                f"成功归档 {batch['succeeded']} 卷，失败 {batch['failed']} 卷，"
                f"整体状态「{batch['status']}」")


archive_workflow = ArchiveWorkflowService()
