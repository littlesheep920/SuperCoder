"""Live end-to-end verification of Stage-2 System Design AI Workbench.

Runs against the real Docker Compose stack (MySQL 8.0 + FastAPI + Nginx + DeepSeek):
  1. Verifies `/v1/health` reports `missing_tables == []` (including migration 0005 tables).
  2. Creates a Standard R&D Flow project with a confirmed Stage-1 PRD and verifies Stage 2
     automatically loads it via `upstream_requirement.source == "confirmed"`.
  3. Runs real DeepSeek option analysis (`POST .../design/options`) and asserts >= 3 decisions.
  4. Runs real DeepSeek design generation (`POST .../design/draft`) and asserts Markdown with
     ` ```mermaid ` diagrams (v1).
  5. Runs real DeepSeek design review (`POST .../design/review`) and asserts coverage matrix
     + P0/P1/P2 findings.
  6. Runs real DeepSeek one-click revision (`POST .../design/revise`) -> v2.
  7. Runs real DeepSeek plain-text side chat (`POST .../design/chat`) -> natural Chinese reply.
  8. Confirms v2 (`POST .../design/documents/{id}/confirm`).
  9. Verifies a second Standard R&D project automatically recalls Project 1's confirmed System
     Design document in `available_history_docs` with positive relevance score.
"""

from __future__ import annotations

import json
import time
import urllib.request

BASE = "http://localhost:5173/v1"
HEADERS = {
    "Authorization": "Bearer dev-owner-token",
    "Content-Type": "application/json",
}


def _req(method: str, path: str, body: dict | None = None, timeout: float = 180.0) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=HEADERS, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, (json.loads(raw) if raw else {})


def main() -> int:
    # 1. Health & migration 0005 tables
    status, health = _req("GET", "/health")
    assert status == 200 and health["status"] == "ok", health
    missing = health["components"]["mysql"]["missing_tables"]
    assert not missing, f"missing tables: {missing}"
    print("[PASS] 1. /v1/health ok, missing_tables=[]")

    # 2. Create Standard R&D project + confirm a Stage-1 PRD so Stage 2 auto-loads it
    _, fixed_res = _req("GET", "/workflow-templates?category=builtin_fixed")
    fixed = fixed_res["items"][0]
    stamp = int(time.time())
    st, proj1 = _req(
        "POST",
        "/projects",
        {
            "template_id": fixed["template_id"],
            "name": f"冷链温湿度智能终端系统设计-{stamp}",
            "description": "STM32L4 电池供电冷链温湿度采集终端，支持断网本地缓存 30 天、4G MQTT 上报与安全 OTA 升级",
        },
    )
    assert st == 201, proj1
    p1_id = proj1["project_id"]

    prd_md = (
        "# 冷链温湿度智能终端 · 需求规格说明书\n\n"
        "## 1. 业务目标\n"
        "用于医药冷链车厢温湿度连续监测，单次充电续航不少于 90 天，断网不丢数据。\n\n"
        "## 2. 核心功能需求\n"
        "- 每 5 分钟采集一次高精度温湿度（±0.2℃），支持超阈值即时声光及云端告警。\n"
        "- 4G 信号中断时，本地 SPI Flash 环形队列可缓存不少于 30 天历史采样记录，联网后断点续传。\n"
        "- 支持通过 4G MQTT 下发配置与远程 OTA 固件升级，升级断电必须自动回滚到旧版本。\n\n"
        "## 3. 非功能与约束\n"
        "- MCU：STM32L476（1MB Flash / 128KB RAM），外置 8MB W25Q64 SPI Flash，Cat.1 4G 模组。\n"
        "- 安全：TLS 双向认证上报，OTA 固件必须做 ECDSA 签名校验。\n"
    )
    st, saved_req = _req(
        "POST",
        f"/projects/{p1_id}/requirements/documents",
        {"title": "冷链温湿度智能终端 · 需求规格说明书", "content_markdown": prd_md, "note": "E2E 阶段 1 定稿"},
    )
    assert st == 201, saved_req
    req_doc_id = saved_req["documents"][0]["doc_id"]
    st, _ = _req("POST", f"/projects/{p1_id}/requirements/documents/{req_doc_id}/confirm")
    assert st == 200

    st, ws0 = _req("GET", f"/projects/{p1_id}/design/workspace")
    assert st == 200 and ws0["upstream_requirement"]["source"] == "confirmed", ws0
    print(f"[PASS] 2. Stage 2 workspace auto-loaded confirmed Stage 1 PRD on project {p1_id}")

    # 3. Real DeepSeek Step 1 -> Step 2: Analyze key architecture decisions
    st, opt_ws = _req(
        "POST",
        f"/projects/{p1_id}/design/options",
        {"constraints_input": "MCU STM32L476 (1MB Flash / 128KB RAM), 外置 8MB W25Q64 SPI Flash, FreeRTOS + 4G Cat.1"},
    )
    assert st == 200, opt_ws
    decisions = opt_ws["session"]["decisions"]
    assert len(decisions) >= 3, f"expected >=3 decisions, got {len(decisions)}"
    print(f"[PASS] 3. Real DeepSeek analyze_options ok ({len(decisions)} decisions)")

    # 4. Real DeepSeek Step 2 -> Step 3: Generate System Design Markdown with Mermaid
    st, draft_ws = _req(
        "POST",
        f"/projects/{p1_id}/design/draft",
        {"extra_instruction": "请包含清晰的总体架构 flowchart TD 图和低功耗/OTA 状态机 stateDiagram-v2 图。"},
    )
    assert st == 201, draft_ws
    doc_v1 = draft_ws["documents"][0]
    assert doc_v1["version_no"] == 1 and len(doc_v1["content_markdown"]) >= 600, len(doc_v1["content_markdown"])
    assert "```mermaid" in doc_v1["content_markdown"].lower(), "missing mermaid diagram block in v1"
    print(
        f"[PASS] 4. Real DeepSeek generated design v1 ({len(doc_v1['content_markdown'])} chars, "
        f"mermaid blocks={doc_v1['content_markdown'].lower().count('```mermaid')})"
    )

    # 5. Real DeepSeek Design Review (coverage + P0/P1/P2 findings)
    st, rev_ws = _req("POST", f"/projects/{p1_id}/design/review", {})
    assert st == 200, rev_ws
    cov = rev_ws["session"]["coverage_items"]
    findings = rev_ws["session"]["review_findings"]
    assert len(cov) >= 3, f"expected >=3 coverage items, got {len(cov)}"
    assert len(findings) >= 2, f"expected >=2 findings, got {len(findings)}"
    print(f"[PASS] 5. Real DeepSeek review_design ok (coverage={len(cov)}, findings={len(findings)})")

    # 6. Real DeepSeek One-Click Revision -> v2
    target_ids = [f["id"] for f in findings[:2]]
    st, revise_ws = _req(
        "POST",
        f"/projects/{p1_id}/design/revise",
        {"finding_ids": target_ids, "extra_instruction": "保留并完善所有 Mermaid 图表语法。"},
    )
    assert st == 201, revise_ws
    doc_v2 = revise_ws["documents"][0]
    assert doc_v2["version_no"] == 2 and len(doc_v2["content_markdown"]) >= 600
    print(f"[PASS] 6. Real DeepSeek revise_design ok -> v{doc_v2['version_no']} ({len(doc_v2['content_markdown'])} chars)")

    # 7. Real DeepSeek plain-text side chat
    st, chat_ws = _req(
        "POST",
        f"/projects/{p1_id}/design/chat",
        {"message": "如果 W25Q64 写满 30 天后出现异常掉电，如何避免环形队列索引损坏？请简洁给出方案。"},
    )
    assert st == 200 and len(chat_ws["messages"]) >= 2, chat_ws
    reply = chat_ws["messages"][-1]["content"]
    assert len(reply) >= 25, reply
    print(f"[PASS] 7. Real DeepSeek side chat ok ({len(reply)} chars)")

    # 8. Confirm v2
    st, conf_ws = _req(
        "POST",
        f"/projects/{p1_id}/design/documents/{doc_v2['doc_id']}/confirm",
    )
    assert st == 200 and conf_ws["confirmed_document"]["status"] == "confirmed", conf_ws
    print(f"[PASS] 8. Confirmed system design v{doc_v2['version_no']} ({doc_v2['doc_id']})")

    # 9. Cross-project confirmed design recall check
    st, proj2 = _req(
        "POST",
        "/projects",
        {
            "template_id": fixed["template_id"],
            "name": f"医药冷库网关固件设计-{stamp}",
            "description": "基于 STM32 与 SPI Flash 的冷链温湿度监测终端及 OTA 升级方案",
        },
    )
    assert st == 201, proj2
    p2_id = proj2["project_id"]
    st, ws2 = _req("GET", f"/projects/{p2_id}/design/workspace")
    assert st == 200, ws2
    hist_ids = [h["doc_id"] for h in ws2["available_history_docs"]]
    assert doc_v2["doc_id"] in hist_ids, f"confirmed design doc not found in history: {hist_ids}"
    matched = next(h for h in ws2["available_history_docs"] if h["doc_id"] == doc_v2["doc_id"])
    assert matched["relevance_score"] > 0, matched
    print(
        f"[PASS] 9. Project 2 automatically discovered Project 1's confirmed System Design "
        f"(relevance={matched['relevance_score']})"
    )

    print(f"\nALL 9 LIVE DESIGN ASSISTANT E2E CHECKS PASSED! (demo_project_id={p1_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
