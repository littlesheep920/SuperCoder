"""Live end-to-end verification of Stage-1 Requirement Analysis AI Workbench.

Runs against the real Docker Compose stack (MySQL 8.0 + FastAPI + Nginx + DeepSeek):
  1. Verifies `/v1/health` reports `missing_tables == []` (including migration 0004 tables).
  2. Creates a Standard R&D Flow project (no template picker).
  3. Parses a real in-memory `.docx` binary containing paragraphs + table.
  4. Runs real DeepSeek diagnosis (`POST .../requirements/diagnose`) and asserts checklist + ambiguities.
  5. Runs real DeepSeek draft generation (`POST .../requirements/draft`) with clarifications.
  6. Runs real DeepSeek context-aware side chat (`POST .../requirements/chat`).
  7. Confirms the generated requirement document (`POST .../documents/{id}/confirm`).
  8. Creates a second Standard R&D Flow project and verifies it automatically surfaces
     Project 1's confirmed PRD in `available_history_docs` with positive relevance score.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import time
import urllib.request
import zipfile

BASE = "http://localhost:5173/v1"
HEADERS = {
    "Authorization": "Bearer dev-owner-token",
    "Content-Type": "application/json",
}


def _req(method: str, path: str, body: dict | None = None, timeout: float = 120.0) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=HEADERS, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, (json.loads(raw) if raw else {})


def _make_docx(paragraphs: list[str], rows: list[list[str]]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    parts = [f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs]
    tr_xml = [
        "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in r) + "</w:tr>"
        for r in rows
    ]
    parts.append(f"<w:tbl>{''.join(tr_xml)}</w:tbl>")
    xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{ns}"><w:body>{"".join(parts)}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def main() -> int:
    # 1. Health & migration 0004 tables
    status, health = _req("GET", "/health")
    assert status == 200 and health["status"] == "ok", health
    missing = health["components"]["mysql"]["missing_tables"]
    assert not missing, f"missing tables: {missing}"
    print("[PASS] 1. /v1/health ok, missing_tables=[]")

    # 2. Fetch built-in Standard R&D Flow & create Project 1
    _, fixed_res = _req("GET", "/workflow-templates?category=builtin_fixed")
    fixed = fixed_res["items"][0]
    stamp = int(time.time())
    st, proj1 = _req(
        "POST",
        "/projects",
        {
            "template_id": fixed["template_id"],
            "name": f"订单部分退款与售后审批-{stamp}",
            "description": "支持客服发起订单部分退款，大额退款需主管审批并支持财务对账导出",
        },
    )
    assert st == 201, proj1
    p1_id = proj1["project_id"]
    print(f"[PASS] 2. Created Standard R&D project 1: {p1_id}")

    # 3. Parse real .docx file
    docx_bytes = _make_docx(
        [
            "业务背景：目前订单系统仅支持整单全额退款，客诉处理不够灵活，希望支持按商品行发起部分退款。",
            "核心规则：客服在后台发起退款，超过 500 元需要主管审批，审核通过后原路退回支付渠道，财务每月导出对账单。",
        ],
        [["角色", "核心诉求"], ["客服", "提交部分退款申请"], ["主管", "审批超额退款"], ["财务", "导出退款对账单"]],
    )
    st, parsed = _req(
        "POST",
        f"/projects/{p1_id}/requirements/parse-file",
        {"filename": "order-refund-notes.docx", "content_base64": base64.b64encode(docx_bytes).decode("ascii")},
    )
    assert st == 200 and "按商品行发起部分退款" in parsed["content"] and "| 客服 |" in parsed["content"], parsed
    print(f"[PASS] 3. Parsed .docx successfully ({parsed['char_count']} chars, table preserved)")

    # 4. Real DeepSeek Step 1: Diagnose
    st, diag_ws = _req(
        "POST",
        f"/projects/{p1_id}/requirements/diagnose",
        {"raw_input": parsed["content"]},
    )
    assert st == 200, diag_ws
    chk = diag_ws["session"]["checklist_items"]
    ambs = diag_ws["session"]["ambiguities"]
    assert len(chk) >= 5, f"expected >=5 checklist items, got {len(chk)}"
    assert len(ambs) >= 2, f"expected >=2 ambiguities, got {len(ambs)}"
    print(
        f"[PASS] 4. Real DeepSeek diagnose ok (model={diag_ws['session']['last_model_used']}, "
        f"checklist={len(chk)}, ambiguities={len(ambs)})"
    )

    # 5. Real DeepSeek Step 2: Generate Markdown draft with clarifications
    clarifications = {
        ambs[0]["id"]: {
            "answer": ambs[0].get("default_suggestion") or "按同一订单累计退款金额计算是否超过500元",
            "deferred": False,
        }
    }
    if len(ambs) > 1:
        clarifications[ambs[1]["id"]] = {"answer": "", "deferred": True}

    st, draft_ws = _req(
        "POST",
        f"/projects/{p1_id}/requirements/draft",
        {
            "clarifications": clarifications,
            "extra_instruction": "验收标准请使用清晰的清单格式。",
        },
    )
    assert st == 201, draft_ws
    doc_v1 = draft_ws["documents"][0]
    assert doc_v1["version_no"] == 1 and len(doc_v1["content_markdown"]) >= 400 and "#" in doc_v1["content_markdown"]
    print(f"[PASS] 5. Real DeepSeek generated draft v1 ({len(doc_v1['content_markdown'])} chars)")

    # 6. Real DeepSeek side chat
    st, chat_ws = _req(
        "POST",
        f"/projects/{p1_id}/requirements/chat",
        {
            "message": "如果支付渠道退款回调超时，应该怎么保证不重复退款？请简洁给出工程建议。",
            "current_markdown": doc_v1["content_markdown"],
        },
    )
    assert st == 200 and len(chat_ws["messages"]) >= 2, chat_ws
    reply = chat_ws["messages"][-1]["content"]
    assert len(reply) >= 20, reply
    print(f"[PASS] 6. Real DeepSeek side chat ok ({len(reply)} chars)")

    # 7. Confirm document v1
    st, conf_ws = _req(
        "POST",
        f"/projects/{p1_id}/requirements/documents/{doc_v1['doc_id']}/confirm",
    )
    assert st == 200 and conf_ws["confirmed_document"]["status"] == "confirmed", conf_ws
    print(f"[PASS] 7. Confirmed document {doc_v1['doc_id']} (v{doc_v1['version_no']})")

    # 8. Cross-project historical PRD reuse check
    st, proj2 = _req(
        "POST",
        "/projects",
        {
            "template_id": fixed["template_id"],
            "name": f"售后退款对账自动化-{stamp}",
            "description": "基于订单部分退款记录自动生成财务对账单与差异告警",
        },
    )
    assert st == 201, proj2
    p2_id = proj2["project_id"]
    st, ws2 = _req("GET", f"/projects/{p2_id}/requirements/workspace")
    assert st == 200, ws2
    hist_ids = [h["doc_id"] for h in ws2["available_history_docs"]]
    assert doc_v1["doc_id"] in hist_ids, f"confirmed doc not found in history: {hist_ids}"
    matched = next(h for h in ws2["available_history_docs"] if h["doc_id"] == doc_v1["doc_id"])
    assert matched["relevance_score"] > 0, matched
    print(
        f"[PASS] 8. Project 2 automatically discovered Project 1's confirmed PRD "
        f"(relevance={matched['relevance_score']})"
    )

    print("\nALL 8 LIVE REQUIREMENT ASSISTANT E2E CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
