"""档案归档交割批单 —— 端到端业务场景测试。

完整复现任务叙述中的关键链路：
档案员同批送 A1/A2/A3 → A2 养护验收复查退回导致批单部分失败、A3 不受影响；
A2 原获周三 14:00 时段、退回待核期间 A4 独立批次申请同一时段；
养护方案按卷复查通过后分别办理 A2 卷与时段核对；
档案室裁决凭据归属，明确 A2 是否重约；A1 原批次重发仍回查原回执、不再生归档号；
回执冻结当时验收情况；同一养护验收最多一份当前可办理引用；每卷不得越卷引用。
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def fresh_client():
    """每个测试使用独立临时数据库并重新导入 app，保证种子场景可重复。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path
    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]
    from app.main import app

    client = TestClient(app)
    yield client
    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        os.environ.pop("WORKBENCH_DB", None)
    try:
        os.unlink(path)
    except OSError:
        pass


WED_SLOT = "SLOT-20261209-WED1400"
NEXT_MON_SLOT = "SLOT-20261214-MON1000"
A2_CREDENTIAL = "JSDJ-20261209-1400-A2"


def create_batch(client, items, batch_no=None, archivist="施档案", **extra):
    body = {"archivist": archivist, "items": items}
    if batch_no:
        body["batch_no"] = batch_no
    body.update(extra)
    resp = client.post("/api/archive-batches", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def line_of(batch, code):
    return next(item for item in batch["items"] if item["archive_code"] == code)


def drive_first_batch(client, batch_no="B123"):
    """创建 A1/A2/A3 首批，返回响应与各卷行。"""
    result = create_batch(client, [
        {"archive_code": "A1", "evidence_code": "YS-A1"},
        {"archive_code": "A2", "evidence_code": "YS-A2"},
        {"archive_code": "A3", "evidence_code": "YS-A3"},
    ], batch_no=batch_no)
    assert result["ok"] is True
    batch = result["batch"]
    return result, batch, {code: line_of(batch, code) for code in ("A1", "A2", "A3")}


def drive_a4_application(client, batch_no="BATCH-A4"):
    """A4 独立批次归档并申请周三 14:00 同一时段。"""
    created = create_batch(client, [
        {"archive_code": "A4", "evidence_code": "YS-A4"},
    ], batch_no=batch_no, archivist="施档案")
    assert created["batch"]["status"] == "全部成功"
    booked = client.post(f"/api/archive-slots/{WED_SLOT}/book", json={
        "archive_code": "A4", "batch_no": batch_no, "kind": "独立批次",
        "applicant": "施档案", "remark": "另一独立批次申请同一接收时段",
    }).json()
    return created, booked


# ============================================================
# 1. 种子场景
# ============================================================

class TestScenarioSeed:
    def test_scenario_entities_seeded(self, fresh_client):
        ws = fresh_client.get("/api/archive-workspace").json()
        codes = {a["档案编号"]: a for a in ws["scenario_archives"]}
        assert set(codes) == {"A1", "A2", "A3", "A4"}
        assert all(a["status"] == "已审核" for a in ws["scenario_archives"])

        evidences = {e["验收编号"]: e for e in ws["evidences"]}
        assert set(evidences) >= {"YS-A1", "YS-A2", "YS-A3", "YS-A4"}
        assert evidences["YS-A2"]["复查状态"] == "复查退回"
        assert evidences["YS-A1"]["复查状态"] == "复查通过"
        # 每卷证据属于各自古树
        assert evidences["YS-A1"]["古树编号"] == "TREE-0001"
        assert evidences["YS-A2"]["古树编号"] == "TREE-0002"
        assert evidences["YS-A3"]["古树编号"] == "TREE-0003"
        assert evidences["YS-A4"]["古树编号"] == "TREE-0004"

    def test_wednesday_slot_has_a2_original_credential(self, fresh_client):
        audit = fresh_client.get(f"/api/archive-slots/{WED_SLOT}/audit").json()
        assert audit["slot"]["label"] == "周三 14:00"
        holder = audit["current_credential_holder"]
        assert holder["archive_code"] == "A2"
        assert holder["credential_no"] == A2_CREDENTIAL
        assert holder["status"] == "已预约"

    def test_underscore_alias_routes_work(self, fresh_client):
        assert fresh_client.get("/api/archive_batches").status_code == 200
        assert fresh_client.get("/api/archive_slots").status_code == 200
        assert fresh_client.get("/api/acceptance_evidences").status_code == 200
        assert fresh_client.get("/api/archive_receipts").status_code == 200
        assert fresh_client.post("/api/archive_report/batch", json={
            "items": [{"archive_code": "A1", "evidence_code": "YS-A1"}],
        }).json()["ok"] is True


# ============================================================
# 2. 多选批单与部分失败
# ============================================================

class TestBatchPartialFailure:
    def test_batch_partial_failure_and_independent_a3(self, fresh_client):
        _, batch, lines = drive_first_batch(fresh_client)

        assert batch["total"] == 3
        assert batch["succeeded"] == 2
        assert batch["failed"] == 1
        assert batch["status"] == "部分失败"

        # A1、A3 独立成功并生成归档号与回执
        tree_no = {"A1": 1, "A2": 2, "A3": 3}
        for code in ("A1", "A3"):
            line = lines[code]
            assert line["status"] == "已归档"
            assert line["reference_state"] == "已交割"
            assert line["archive_no"] == f"DA-{code}"
            assert line["receipt_no"].startswith("ARC-RCPT-")
            snap = line["evidence_snapshot"]
            assert snap["evidence_code"] == f"YS-{code}"
            assert snap["tree_code"] == f"TREE-{tree_no[code]:04d}"
            assert snap["acceptance_result"] == "验收通过"

        # A2 因复查退回失败，但不阻断同批 A3
        a2 = lines["A2"]
        assert a2["status"] == "办理失败"
        assert a2["reference_state"] == "引用中"
        assert "复查退回" in a2["message"]
        assert "YS-A2" in a2["message"]
        assert a2["archive_no"] == "" and a2["receipt_no"] == ""

    def test_archive_rows_stamped_with_archive_number(self, fresh_client):
        drive_first_batch(fresh_client)
        rows = fresh_client.get("/api/archive_report?size=200").json()["items"]
        by_code = {r["档案编号"]: r for r in rows}
        assert by_code["A1"]["status"] == "已归档"
        assert by_code["A1"]["归档号"] == "DA-A1"
        assert by_code["A1"]["归档回执号"].startswith("ARC-RCPT-")
        assert by_code["A3"]["status"] == "已归档"
        assert by_code["A2"]["status"] == "已审核"  # 失败卷保持待归档

    def test_receipt_records_acceptance_situation_at_formation(self, fresh_client):
        _, _, lines = drive_first_batch(fresh_client)
        receipt_no = lines["A1"]["receipt_no"]
        receipt = fresh_client.get(f"/api/archive-receipts/{receipt_no}").json()
        assert receipt["archive_code"] == "A1"
        assert receipt["archive_no"] == "DA-A1"
        assert receipt["batch_no"] == "B123"
        snap = receipt["evidence_snapshot"]
        assert snap["review_state"] == "复查通过"
        assert any(h["result"] == "通过" for h in snap["review_history"])

        listed = fresh_client.get("/api/archive-receipts?archive_code=A1").json()
        assert len(listed) == 1
        assert listed[0]["receipt_no"] == receipt_no

    def test_empty_items_rejected(self, fresh_client):
        resp = fresh_client.post("/api/archive-batches", json={"items": []})
        data = resp.json()
        assert data["ok"] is False
        assert "至少选择一卷" in data["message"]

    def test_batch_list_and_detail(self, fresh_client):
        _, batch, _ = drive_first_batch(fresh_client)
        listing = fresh_client.get("/api/archive-batches?status=部分失败").json()
        assert listing["total"] == 1
        assert listing["items"][0]["batch_no"] == "B123"
        detail = fresh_client.get(f"/api/archive-batches/{batch['id']}").json()
        assert detail["batch_no"] == "B123"
        missing = fresh_client.get("/api/archive-batches/NO-SUCH-BATCH")
        assert missing.status_code == 404


# ============================================================
# 3. 越卷引用约束
# ============================================================

class TestCitationScope:
    def test_archive_cannot_cite_other_trees_evidence(self, fresh_client):
        result = create_batch(fresh_client, [
            {"archive_code": "A1", "evidence_code": "YS-A2"},  # A1=TREE-0001, YS-A2=TREE-0002
        ], batch_no="B-CROSS")
        line = result["batch"]["items"][0]
        assert line["status"] == "办理失败"
        assert line["reference_state"] == "引用无效"
        assert "越卷引用" in line["message"]
        assert "TREE-0001" in line["message"] and "TREE-0002" in line["message"]

    def test_unknown_evidence_fails_line(self, fresh_client):
        result = create_batch(fresh_client, [
            {"archive_code": "A1", "evidence_code": "YS-NOPE"},
        ], batch_no="B-UNKNOWN-EV")
        line = result["batch"]["items"][0]
        assert line["status"] == "办理失败"
        assert "不存在" in line["message"]

    def test_cross_tree_failure_does_not_block_sibling_line(self, fresh_client):
        result = create_batch(fresh_client, [
            {"archive_code": "A1", "evidence_code": "YS-A2"},
            {"archive_code": "A3", "evidence_code": "YS-A3"},
        ], batch_no="B-MIX")
        batch = result["batch"]
        assert batch["status"] == "部分失败"
        assert line_of(batch, "A1")["reference_state"] == "引用无效"
        assert line_of(batch, "A3")["status"] == "已归档"


# ============================================================
# 4. 同一养护验收最多一份当前可办理引用
# ============================================================

class TestUniqueActiveReference:
    def test_duplicate_open_citation_is_conflict(self, fresh_client):
        _, first, lines = drive_first_batch(fresh_client)
        assert lines["A2"]["reference_state"] == "引用中"

        # 另一个批单再次为 A2 引用同一份 YS-A2（此时仍退回、首卷尚未办结）
        dup = create_batch(fresh_client, [
            {"archive_code": "A2", "evidence_code": "YS-A2"},
        ], batch_no="B-DUP-E2")
        dup_line = dup["batch"]["items"][0]
        assert dup_line["status"] == "办理失败"
        assert dup_line["reference_state"] == "引用冲突"
        assert "最多保留一份当前引用" in dup_line["message"]
        assert "B123" in dup_line["message"]

        # 首卷复查通过后仍可正常重试，冲突副本没有占用引用名额
        review = fresh_client.post(
            f"/api/archive-batches/{first['batch_no']}/lines/2/review",
            json={"result": "通过", "reviewer": "林复核", "remark": "补正齐备"},
        ).json()
        assert review["ok"] is True
        retry = fresh_client.post(
            f"/api/archive-batches/{first['batch_no']}/lines/2/retry").json()
        assert retry["ok"] is True
        assert retry["line"]["status"] == "已归档"
        assert retry["line"]["archive_no"] == "DA-A2"

    def test_two_lines_in_one_batch_cannot_share_active_evidence(self, fresh_client):
        # 新增一卷同属 TREE-0002 的档案 A2X
        created = fresh_client.post("/api/archive_report", json={"values": {
            "档案编号": "A2X", "古树编号": "TREE-0002", "档案类型": "养护验收归档卷",
        }}).json()
        assert created["ok"] is True
        result = create_batch(fresh_client, [
            {"archive_code": "A2", "evidence_code": "YS-A2"},
            {"archive_code": "A2X", "evidence_code": "YS-A2"},
        ], batch_no="B-SAME-EV")
        b = result["batch"]
        l1, l2 = b["items"]
        assert l1["line_id"] == 1 and l1["reference_state"] == "引用中"  # 退回失败但为当前引用
        assert l2["reference_state"] == "引用冲突"
        assert l2["status"] == "办理失败"


# ============================================================
# 5. 接收时段竞争、凭据核对与裁决（交回 A2 分支）
# ============================================================

class TestSlotCompetitionReturnToA2:
    def test_a2_booking_suspends_when_acceptance_returned(self, fresh_client):
        drive_first_batch(fresh_client)
        audit = fresh_client.get(f"/api/archive-slots/{WED_SLOT}/audit").json()
        original = audit["original_appointment"]
        assert original["archive_code"] == "A2"
        assert original["status"] == "待核"
        assert original["credential_no"] == A2_CREDENTIAL
        assert audit["original_can_return_to_a2"] is False  # 验收仍退回

        cred = fresh_client.get("/api/archive-credentials?archive_code=A2").json()
        match = cred["matches"][0]
        assert match["status"] == "待核" and match["valid"] is False

    def test_a4_independent_batch_applies_same_slot(self, fresh_client):
        drive_first_batch(fresh_client)
        _, booked = drive_a4_application(fresh_client)
        assert booked["ok"] is True
        assert booked["conflict"] is True
        assert booked["booking"]["status"] == "申请中"
        assert booked["booking"]["credential_no"] is None

        audit = fresh_client.get(f"/api/archive-slots/{WED_SLOT}/audit").json()
        apps = {a["archive_code"]: a for a in audit["competing_applications"]}
        assert apps["A4"]["status"] == "申请中"
        assert "A4" in audit["check_conclusion"]

        # 重复申请幂等
        again = fresh_client.post(f"/api/archive-slots/{WED_SLOT}/book", json={
            "archive_code": "A4", "batch_no": "BATCH-A4",
        }).json()
        assert again.get("idempotent") is True

    def test_cannot_return_original_before_review_passes(self, fresh_client):
        drive_first_batch(fresh_client)
        resp = fresh_client.post(f"/api/archive-slots/{WED_SLOT}/reconcile", json={
            "decision": "return_original", "operator": "周管",
        }).json()
        assert resp["ok"] is False
        assert "复查" in resp["message"]

    def test_full_resolution_return_to_a2(self, fresh_client):
        _, batch, _ = drive_first_batch(fresh_client)
        _, _ = drive_a4_application(fresh_client)

        # 养护方案按卷复查 A2 通过
        review = fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/review",
            json={"result": "通过", "reviewer": "林复核", "remark": "材料补正完整，复查通过"},
        ).json()
        assert review["ok"] is True
        # 分别打开 A2 卷办理
        retry = fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/retry").json()
        assert retry["ok"] is True
        assert retry["line"]["status"] == "已归档"

        # 档案室核对并裁决：原预约交回 A2
        rec = fresh_client.post(f"/api/archive-slots/{WED_SLOT}/reconcile", json={
            "decision": "return_original", "operator": "档案室周管",
            "remark": "核对原凭据与复查结论",
        }).json()
        assert rec["ok"] is True, rec
        verdict = rec["verdict"]
        assert verdict["decision"] == "return_original"
        assert verdict["credential_holder"] == "A2"
        assert verdict["credential_no"] == A2_CREDENTIAL  # 原凭据不变
        assert verdict["a2_need_rebook"] is False

        # 凭据核对：A2 持有效接收凭据；A4 申请未获分配
        a2cred = fresh_client.get(
            f"/api/archive-credentials?credential_no={A2_CREDENTIAL}").json()
        assert a2cred["current_holder"]["archive_code"] == "A2"
        assert a2cred["current_holder"]["valid"] is True
        a4cred = fresh_client.get("/api/archive-credentials?archive_code=A4").json()
        assert all(m["status"] == "未获分配" for m in a4cred["matches"])

        audit = fresh_client.get(f"/api/archive-slots/{WED_SLOT}/audit").json()
        assert audit["current_credential_holder"]["archive_code"] == "A2"
        assert audit["current_credential_holder"]["status"] == "已预约"


# ============================================================
# 6. 裁决分给 A4 分支：A2 需重约
# ============================================================

class TestSlotAssignToApplicantBranch:
    def test_assign_to_a4_and_a2_rebooks(self, fresh_client):
        _, batch, _ = drive_first_batch(fresh_client)
        _, booked = drive_a4_application(fresh_client)
        a4_booking_id = booked["booking"]["booking_id"]

        # A2 也通过复查并办结本卷
        fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/review",
            json={"result": "通过", "reviewer": "林复核", "remark": "复查通过"},
        )
        fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/retry")

        rec = fresh_client.post(f"/api/archive-slots/{WED_SLOT}/reconcile", json={
            "decision": "assign_application", "application_id": a4_booking_id,
            "operator": "档案室周管",
        }).json()
        assert rec["ok"] is True, rec
        verdict = rec["verdict"]
        assert verdict["credential_holder"] == "A4"
        assert verdict["credential_no"] == "JSDJ-20261209-1400-A4"
        assert verdict["a2_need_rebook"] is True

        a4cred = fresh_client.get(
            "/api/archive-credentials?credential_no=JSDJ-20261209-1400-A4").json()
        assert a4cred["current_holder"]["status"] == "已分配"
        a2cred = fresh_client.get("/api/archive-credentials?archive_code=A2").json()
        a2_wed = next(m for m in a2cred["matches"] if m["slot_id"] == WED_SLOT)
        assert a2_wed["status"] == "已收回" and a2_wed["valid"] is False

        # A2 改约下周一时段，获得新凭据
        rebook = fresh_client.post(f"/api/archive-slots/{NEXT_MON_SLOT}/book", json={
            "archive_code": "A2", "batch_no": "B123", "kind": "归档批单",
        }).json()
        assert rebook["ok"] is True
        assert rebook["booking"]["status"] == "已预约"
        assert rebook["booking"]["credential_no"] == "JSDJ-20261214-1000-A2"

    def test_reconcile_requires_known_decision(self, fresh_client):
        drive_first_batch(fresh_client)
        resp = fresh_client.post(f"/api/archive-slots/{WED_SLOT}/reconcile",
                                 json={"decision": "whatever"}).json()
        assert resp["ok"] is False


# ============================================================
# 7. 原批次重发幂等：A1 原回执与原卷号
# ============================================================

class TestResendIdempotency:
    def test_resend_returns_original_receipt_and_no_new_archive_number(self, fresh_client):
        _, batch, lines = drive_first_batch(fresh_client)
        a1_receipt_no = lines["A1"]["receipt_no"]
        a1_archive_no = lines["A1"]["archive_no"]

        # A2 复查通过并重试成功，使整批最终全部成功
        fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/review",
            json={"result": "通过", "reviewer": "林复核", "remark": "通过"},
        )
        fresh_client.post(
            f"/api/archive-batches/{batch['batch_no']}/lines/2/retry")

        # 重新发送 A1 原批次（按批单号重发）
        resent = fresh_client.post(f"/api/archive-batches/{batch['id']}/resend").json()
        assert resent["ok"] is True
        resent_a1 = line_of(resent["batch"], "A1")
        assert resent_a1["receipt_no"] == a1_receipt_no
        assert resent_a1["archive_no"] == a1_archive_no
        assert any("原归档回执" in e.get("detail", "") for e in resent_a1.get("events", []))

        # A1 在回执集合中只有一份；档案卷上归档号不变
        receipts = fresh_client.get("/api/archive-receipts?archive_code=A1").json()
        assert len(receipts) == 1
        assert receipts[0]["receipt_no"] == a1_receipt_no
        rows = fresh_client.get("/api/archive_report?size=200").json()["items"]
        a1_row = next(r for r in rows if r["档案编号"] == "A1")
        assert a1_row["归档号"] == "DA-A1"
        assert a1_row["归档回执号"] == a1_receipt_no

        # 用同一 batch_no 再次创建 → 幂等返回原批单，不新增
        again = create_batch(fresh_client, [
            {"archive_code": "A1", "evidence_code": "YS-A1"},
        ], batch_no="B123")
        assert again.get("idempotent") is True
        assert again["batch"]["id"] == batch["id"]
        assert len(fresh_client.get("/api/archive-batches").json()["items"]) == 1

    def test_archived_archive_in_new_batch_reuses_receipt(self, fresh_client):
        drive_first_batch(fresh_client)
        # 另起一个新批单再次勾选已归档的 A1
        result = create_batch(fresh_client, [
            {"archive_code": "A1", "evidence_code": "YS-A1"},
        ], batch_no="B-A1-AGAIN")
        line = result["batch"]["items"][0]
        assert line["status"] == "已归档"
        assert line["reused_receipt"] is True
        assert line["archive_no"] == "DA-A1"
        assert line["receipt_no"].startswith("ARC-RCPT-")
        # 没有为 A1 产生第二份回执
        assert len(fresh_client.get("/api/archive-receipts?archive_code=A1").json()) == 1


# ============================================================
# 8. 回执快照不可被后续复查改写
# ============================================================

class TestReceiptSnapshotImmutable:
    def test_later_return_review_keeps_original_acceptance_snapshot(self, fresh_client):
        _, _, lines = drive_first_batch(fresh_client)
        receipt_no = lines["A1"]["receipt_no"]
        before = fresh_client.get(f"/api/archive-receipts/{receipt_no}").json()
        history_len = len(before["evidence_snapshot"]["review_history"])

        # 交割之后，养护方案侧对 YS-A1 再做一次退回复查（历史会追加，但回执快照冻结）
        review = fresh_client.post("/api/acceptance-evidences/YS-A1/review", json={
            "result": "退回", "reviewer": "事后复核", "remark": "交割后补充质疑",
        }).json()
        assert review["ok"] is True
        assert review["evidence"]["复查状态"] == "复查退回"

        after = fresh_client.get(f"/api/archive-receipts/{receipt_no}").json()
        snap = after["evidence_snapshot"]
        assert snap["review_state"] == "复查通过"
        assert len(snap["review_history"]) == history_len
        assert after["archived_at"] == before["archived_at"]

    def test_evidence_review_api_validation_and_filter(self, fresh_client):
        bad = fresh_client.post("/api/acceptance-evidences/YS-A2/review",
                                json={"result": "待定"}).json()
        assert bad["ok"] is False
        ret = fresh_client.get("/api/acceptance-evidences?review_state=复查退回").json()
        assert any(e["验收编号"] == "YS-A2" for e in ret)
        ok = fresh_client.post("/api/acceptance-evidences/5/review", json={
            "result": "通过", "reviewer": "林复核", "remark": "按卷复查通过",
        }).json()
        assert ok["ok"] is True
        ret2 = fresh_client.get("/api/acceptance-evidences?review_state=复查通过").json()
        assert any(e["验收编号"] == "YS-A2" for e in ret2)


# ============================================================
# 9. 通用档案动作与新批单共存
# ============================================================

class TestArchiveModuleCoexistence:
    def test_generic_archive_action_still_works(self, fresh_client):
        # ARCH-0001 种子为已审核，通用“归档档案”动作仍可流转
        resp = fresh_client.post("/api/archive_report/1/actions",
                                 json={"action": "归档档案"})
        data = resp.json()
        assert data["ok"] is True
        assert data["entry"]["status"] == "已归档"
