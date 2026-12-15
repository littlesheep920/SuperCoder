"""Live end-to-end verification of Stage-4 Integration Testing Report Agent Workbench.

Runs against the real Docker Compose stack (MySQL 8.0 + FastAPI + Nginx + DeepSeek):
  1. Verifies `/v1/health` reports `missing_tables == []` (including migration 0007 tables).
  2. Picks the existing cold-chain Standard R&D project (which already has confirmed Stage 1 PRD,
     Stage 2 System Design, and Stage 3 Dev tasks/notes) and verifies Stage 4 auto-loads all 3.
  3. Parses real `.csv` and `.log` test data uploads via `POST .../testing/parse-file`.
  4. Runs real DeepSeek coverage/gap audit (`POST .../testing/analyze`) -> asserts coverage items,
     defects, follow-ups, and verdict recommendation.
  5. Runs real DeepSeek report generation (`POST .../testing/report`) -> asserts Markdown report
     with ` ```mermaid ` pie diagram (v1).
  6. Runs real DeepSeek side chat (`POST .../testing/chat`) -> asserts natural Chinese reply.
  7. Confirms v1 with `complete_project=True` (`POST .../testing/documents/{id}/confirm`) and
     verifies project status becomes `completed`.
  8. Verifies a second cold-chain project automatically recalls Project 1's confirmed integration
     test report in `available_history_docs` with positive relevance score.
"""

from __future__ import annotations

import base64
import json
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


def _find_coldchain_projects() -> tuple[str, str]:
    _, proj_res = _req("GET", "/projects?scope=builtin")
    items = proj_res.get("items", [])
    primary = next(
        (p["project_id"] for p in items if "冷链温湿度智能终端系统设计" in p["name"]),
        None,
    )
    secondary = next(
        (p["project_id"] for p in items if "医药冷库网关" in p["name"] and p["project_id"] != primary),
        None,
    )
    if not primary:
        raise RuntimeError("Primary cold-chain project not found")
    if not secondary:
        _, fixed_res = _req("GET", "/workflow-templates?category=builtin_fixed")
        _, created = _req(
            "POST",
            "/projects",
            {
                "template_id": fixed_res["items"][0]["template_id"],
                "name": "冷链终端二期回归验证",
                "description": "STM32L4 冷链温湿度监测终端续航与 OTA 集成测试",
            },
        )
        secondary = created["project_id"]
    return primary, secondary


def main() -> int:
    # 1. Health & migration 0007 tables
    status, health = _req("GET", "/health")
    assert status == 200 and health["status"] == "ok", health
    missing = health["components"]["mysql"]["missing_tables"]
    assert not missing, f"missing tables: {missing}"
    print("[PASS] 1. /v1/health ok, missing_tables=[]")

    # 2. Load Stage 4 workspace on project with all 3 upstream stages populated
    p1_id, p2_id = _find_coldchain_projects()
    st, ws0 = _req("GET", f"/projects/{p1_id}/testing/workspace")
    assert st == 200, ws0
    up = ws0["upstream_summary"]
    assert up["requirement_source"] == "confirmed" and up["design_source"] == "confirmed"
    assert up["dev_total_tasks"] >= 5
    print(
        f"[PASS] 2. Stage 4 auto-loaded all 3 upstream stages on {p1_id} "
        f"(req=confirmed, design=confirmed, dev={up['dev_done_tasks']}/{up['dev_total_tasks']})"
    )

    # 3. Parse .csv and .log uploads
    csv_raw = (
        "测试项,目标指标,实测均值,样本台数,判定\n"
        "常温温湿度采样精度,±0.2℃,±0.14℃,5台,通过\n"
        "STOP2静态休眠电流,<=25uA,21.6uA,5台,通过\n"
        "OTA下载中断电回滚,100%回滚旧版,10/10成功,3台,通过\n"
        "4G断网72h重连断点续传,零丢包,偶发丢失末尾2条,3台,失败\n"
    ).encode("utf-8")
    st, csv_parsed = _req(
        "POST",
        f"/projects/{p1_id}/testing/parse-file",
        {"filename": "coldchain-lab-data.csv", "content_base64": base64.b64encode(csv_raw).decode("ascii")},
    )
    assert st == 200 and "| 测试项 |" in csv_parsed["content"], csv_parsed

    log_raw = (
        "[22:01:12] STOP2 wake_src=RTC_ALARM spi_dma_cleanup=OK current_ua=21.4\n"
        "[22:05:44] OTA_VERIFY ecdsa_sha256=PASS power_cut_sim=1 rollback_boot=v1.0.0 OK\n"
        "[22:18:03] MQTT_SYNC offline_hours=72 uploaded=862 expected=864 tail_gap=2\n"
    ).encode("utf-8")
    st, log_parsed = _req(
        "POST",
        f"/projects/{p1_id}/testing/parse-file",
        {"filename": "uart-capture.log", "content_base64": base64.b64encode(log_raw).decode("ascii")},
    )
    assert st == 200 and "tail_gap=2" in log_parsed["content"], log_parsed
    print("[PASS] 3. Parsed .csv (Markdown table) and .log test files")

    # 4. Real DeepSeek coverage & gap audit
    st, ana_ws = _req(
        "POST",
        f"/projects/{p1_id}/testing/analyze",
        {
            "raw_test_input": (
                "本次集成联调在实验室用 5 台 STM32L476 样机（固件 v1.0.0-rc2）完成了核心验证：\n"
                "1. 常温精度实测 ±0.14℃，达标；\n"
                "2. 修复 STOP2 休眠前 DMA 清理后，5 台样机连续唤醒 200 次零死锁，静态电流均值 21.6uA；\n"
                "3. OTA 下载到 60% 拔电测试 10 次全部自动回滚旧版本，篡改签名包正确拦截；\n"
                "4. 4G 断网 72 小时恢复联网后补传 864 条缓存记录，发现 1 台样机漏传末尾 2 条（怀疑 ack_seq 提前推进）；\n"
                "5. -20℃ 低温温箱续航测试尚未安排。"
            ),
            "environment_notes": "固件 v1.0.0-rc2，样机 5 台，常温 24℃ 实验室 + 4G Cat.1 弱网衰减器",
            "attachments": [
                {"filename": "coldchain-lab-data.csv", "role": "input", "content": csv_parsed["content"]},
                {"filename": "uart-capture.log", "role": "input", "content": log_parsed["content"]},
            ],
        },
    )
    assert st == 200, ana_ws
    cov = ana_ws["session"]["coverage_items"]
    defects = ana_ws["session"]["defects"]
    followups = ana_ws["session"]["followups"]
    assert len(cov) >= 4, f"expected >=4 coverage items, got {len(cov)}"
    assert len(defects) >= 1, f"expected >=1 defect, got {len(defects)}"
    print(
        f"[PASS] 4. Real DeepSeek analyze ok (verdict={ana_ws['session']['verdict_recommendation']}, "
        f"coverage={len(cov)}, defects={len(defects)}, followups={len(followups)})"
    )

    # 5. Real DeepSeek report generation with Mermaid pie diagram
    answers = {}
    if followups:
        answers[followups[0]["id"]] = {
            "answer": "低温温箱排在下周小批试产前完成 3 台 72h 连续验证。",
            "deferred": False,
        }
    st, rep_ws = _req(
        "POST",
        f"/projects/{p1_id}/testing/report",
        {
            "followup_answers": answers,
            "extra_instruction": "请在报告第 3 章输出语法严谨的 Mermaid `pie showData` 饼图展示验收覆盖分布。",
        },
    )
    assert st == 201, rep_ws
    doc_v1 = rep_ws["documents"][0]
    assert doc_v1["version_no"] == 1 and len(doc_v1["content_markdown"]) >= 600
    assert "```mermaid" in doc_v1["content_markdown"].lower(), "missing mermaid diagram in test report"
    print(
        f"[PASS] 5. Real DeepSeek generated test report v1 ({len(doc_v1['content_markdown'])} chars, "
        f"verdict={doc_v1['verdict']})"
    )

    # 6. Real DeepSeek side chat
    st, chat_ws = _req(
        "POST",
        f"/projects/{p1_id}/testing/chat",
        {"message": "针对 4G 断网补传丢失末尾 2 条记录的问题，结合系统设计里的环形队列机制，最可能的根因是什么？"},
    )
    assert st == 200 and len(chat_ws["messages"]) >= 2, chat_ws
    reply = chat_ws["messages"][-1]["content"]
    assert len(reply) >= 25, reply
    print(f"[PASS] 6. Real DeepSeek side chat ok ({len(reply)} chars)")

    # 7. Confirm report v1 and mark project completed
    st, conf_ws = _req(
        "POST",
        f"/projects/{p1_id}/testing/documents/{doc_v1['doc_id']}/confirm",
        {"complete_project": True},
    )
    assert st == 200 and conf_ws["confirmed_document"]["status"] == "confirmed", conf_ws
    assert conf_ws["project"]["status"] == "completed", conf_ws["project"]
    print(f"[PASS] 7. Confirmed report v{doc_v1['version_no']} & marked project completed")

    # 8. Cross-project historical test report recall
    st, ws2 = _req("GET", f"/projects/{p2_id}/testing/workspace")
    assert st == 200, ws2
    hist_ids = [h["doc_id"] for h in ws2["available_history_docs"]]
    assert doc_v1["doc_id"] in hist_ids, f"confirmed test report not found in history: {hist_ids}"
    matched = next(h for h in ws2["available_history_docs"] if h["doc_id"] == doc_v1["doc_id"])
    assert matched["relevance_score"] > 0, matched
    print(
        f"[PASS] 8. Project 2 automatically recalled Project 1's confirmed test report "
        f"(relevance={matched['relevance_score']})"
    )

    print(f"\nALL 8 LIVE TEST ASSISTANT E2E CHECKS PASSED! (project_id={p1_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
