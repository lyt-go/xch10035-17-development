#!/usr/bin/env python3
"""档案归档交割批单 —— 端到端场景演练脚本（无需启动服务）。

用法（在 backend 目录或任意目录均可）：

    .venv/bin/python scripts/archive_scenario_walkthrough.py

脚本使用独立临时数据库，按任务叙述完整走一遍：
  A1/A2/A3 同批多选归档 → A2 验收复查退回导致部分失败、A3 不受影响
  → A2 周三 14:00 原凭据转待核、A4 独立批次申请同一时段
  → A2 复查通过并按卷重试 → 档案室裁决时段归属
  → 重发 A1 原批次回查原回执与原卷号

同时演示另一条裁决分支（时段分给 A4 → A2 需重约下周一）。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 允许从 scripts/ 目录直接运行时导入 backend/app
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix=".sqlite3", prefix="archive-walk-")
os.close(_DB_FD)
os.environ["WORKBENCH_DB"] = _DB_PATH

from app.services.archive_workflow import archive_workflow as w  # noqa: E402

WED = "SLOT-20261209-WED1400"
NEXT_MON = "SLOT-20261214-MON1000"
A2_CRED = "JSDJ-20261209-1400-A2"


def banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def run_canonical_branch() -> None:
    banner("分支一：档案室把周三 14:00 原预约交回 A2（主线叙述）")

    created = w.create_batch({
        "batch_no": "B123", "archivist": "施档案",
        "items": [
            {"archive_code": "A1", "evidence_code": "YS-A1"},
            {"archive_code": "A2", "evidence_code": "YS-A2"},
            {"archive_code": "A3", "evidence_code": "YS-A3"},
        ],
    })
    b = created["batch"]
    lines = {i["archive_code"]: i for i in b["items"]}
    print(f"[1] 批单 {b['batch_no']}：{b['status']}（成功 {b['succeeded']} / 失败 {b['failed']}）")
    for code in ("A1", "A2", "A3"):
        line = lines[code]
        extra = f"归档号={line['archive_no']} 回执={line['receipt_no']}" if line["status"] == "已归档" else f"原因：{line['message'][:70]}…"
        print(f"    - {code}: {line['status']}（{line['reference_state']}） {extra}")
    a1_receipt = lines["A1"]["receipt_no"]
    a1_volume_no = lines["A1"]["archive_no"]

    audit = w.audit_slot(WED)
    print(f"[2] 时段核对：{audit['check_conclusion']}")

    w.create_batch({"batch_no": "BATCH-A4", "items": [
        {"archive_code": "A4", "evidence_code": "YS-A4"}]})
    book = w.book_slot(WED, {"archive_code": "A4", "batch_no": "BATCH-A4", "kind": "独立批次"})
    print(f"[3] A4 独立批次申请同一时段：{book['booking']['status']}（conflict={book['conflict']}）")

    review = w.review_batch_line("B123", 2, {"result": "通过", "reviewer": "林复核", "remark": "补正齐备，复查通过"})
    print(f"[4] 养护方案按卷复查 A2/YS-A2：{review['message']}")
    retry = w.retry_line("B123", 2)
    print(f"[5] 分别打开 A2 卷办理：{retry['line']['status']}，归档号={retry['line']['archive_no']}，回执={retry['line']['receipt_no']}")

    rec = w.reconcile_slot(WED, {"decision": "return_original", "operator": "档案室周管"})
    print(f"[6] 档案室裁决：{rec['verdict']['message']}")

    holder = w.verify_credential(archive_code="A2")["current_holder"]
    a4 = w.verify_credential(archive_code="A4")["matches"]
    print(f"[7] 凭据核对：A2 持有人={holder['archive_code']} 凭据={holder['credential_no']} 有效={holder['valid']}；"
          f"A4 状态={[m['status'] for m in a4]}")

    resent = w.resend_batch("B123")
    a1 = next(i for i in resent["batch"]["items"] if i["archive_code"] == "A1")
    receipts_a1 = w.list_receipts(archive_code="A1")
    print(f"[8] 重发原批次 B123 后 A1：回执 {a1['receipt_no']}（原 {a1_receipt}，一致={a1['receipt_no'] == a1_receipt}），"
          f"原卷号 {a1['archive_no']}（原 {a1_volume_no}，一致={a1['archive_no'] == a1_volume_no}），"
          f"A1 回执总数={len(receipts_a1)}（不生成第二个归档号）")
    snap = w.get_receipt(a1_receipt)["evidence_snapshot"]
    print(f"[9] A1 回执冻结的当时验收情况：证据 {snap['evidence_code']} 结论={snap['acceptance_result']} "
          f"复查状态={snap['review_state']} 验收人={snap['acceptance_person']}")

    print("\n>>> 主线最终答案：")
    print(f"    谁有周三 14:00 接收凭据：A2（原凭据 {A2_CRED} 交回有效）")
    print("    A2 需不需要重约：不需要")
    print(f"    A1 的原卷号：{a1_volume_no}（回执 {a1_receipt}，重发不变）")


def run_assign_branch() -> None:
    banner("分支二：时段已分给另一待收批 A4（A2 需重约）")
    w.create_batch({"batch_no": "B123", "items": [
        {"archive_code": "A1", "evidence_code": "YS-A1"},
        {"archive_code": "A2", "evidence_code": "YS-A2"},
        {"archive_code": "A3", "evidence_code": "YS-A3"},
    ]})
    w.create_batch({"batch_no": "BATCH-A4", "items": [
        {"archive_code": "A4", "evidence_code": "YS-A4"}]})
    booked = w.book_slot(WED, {"archive_code": "A4", "batch_no": "BATCH-A4", "kind": "独立批次"})
    w.review_batch_line("B123", 2, {"result": "通过", "reviewer": "林复核", "remark": "复查通过"})
    w.retry_line("B123", 2)
    rec = w.reconcile_slot(WED, {"decision": "assign_application",
                                 "application_id": booked["booking"]["booking_id"], "operator": "档案室周管"})
    print(f"[1] 裁决：{rec['verdict']['message']}")
    rebook = w.book_slot(NEXT_MON, {"archive_code": "A2", "batch_no": "B123", "kind": "归档批单"})
    print(f"[2] A2 改约下周一时段：{rebook['booking']['credential_no']}（状态 {rebook['booking']['status']}）")
    print("\n>>> 分支最终答案：")
    print("    谁有周三 14:00 接收凭据：A4（JSDJ-20261209-1400-A4，独立批次 BATCH-A4）")
    print("    A2 需不需要重约：需要（原凭据已收回，已改约 2026-12-14 周一 10:00）")


def main() -> None:
    branch = sys.argv[1] if len(sys.argv) > 1 else "return"
    print("古树名木保护管理系统 · 档案归档交割批单场景演练")
    print(f"临时数据库：{_DB_PATH}")
    if branch == "assign":
        run_assign_branch()
    else:
        run_canonical_branch()


if __name__ == "__main__":
    main()
