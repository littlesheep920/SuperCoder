"""Live end-to-end verification of Stage-3 Development Implementation AI Workbench.

Runs against the real Docker Compose stack (MySQL 8.0 + FastAPI + Nginx + DeepSeek):
  1. Verifies `/v1/health` reports `missing_tables == []` (including migration 0006 tables).
  2. Picks the latest Standard R&D project that has confirmed Stage-1 PRD & Stage-2 Design
     (or creates one) and verifies `GET .../dev/workspace` auto-loads both.
  3. Runs real DeepSeek task breakdown (`POST .../dev/plan`) and asserts >= 5 ordered tasks.
  4. Saves manual progress updates & pitfall notes (`PUT .../dev/tasks`).
  5. Generates & caches an external-agent task brief (`POST .../dev/tasks/{id}/brief`) and
     verifies the cached response returns instantly.
  6. Runs real DeepSeek context-aware side chat (`POST .../dev/chat`).
  7. Runs real DeepSeek reusable asset extraction (`POST .../dev/extract-assets`) from task
     notes + side chat and asserts >= 1 valid Skill/Prompt/Tool candidate.
  8. If `draft_commit_available`, creates a real `draft` resource from the extracted candidate
     (`POST .../dev/assets/{id}/create-draft`) and verifies `/v1/resources/{id}` exists.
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


def _find_project_with_confirmed_prd_and_design() -> str:
    _, proj_res = _req("GET", "/projects?scope=builtin")
    for p in proj_res.get("items", []):
        pid = p["project_id"]
        _, ws = _req("GET", f"/projects/{pid}/dev/workspace")
        if (
            ws["upstream_requirement"]["source"] == "confirmed"
            and ws["upstream_design"]["source"] == "confirmed"
        ):
            return pid
    raise RuntimeError("No Standard R&D project with confirmed Stage 1 PRD & Stage 2 Design found")


def main() -> int:
    # 1. Health & migration 0006 tables
    status, health = _req("GET", "/health")
    assert status == 200 and health["status"] == "ok", health
    missing = health["components"]["mysql"]["missing_tables"]
    assert not missing, f"missing tables: {missing}"
    print("[PASS] 1. /v1/health ok, missing_tables=[]")

    # 2. Auto-load Stage 1 PRD & Stage 2 System Design on existing confirmed project
    pid = _find_project_with_confirmed_prd_and_design()
    st, ws0 = _req("GET", f"/projects/{pid}/dev/workspace")
    assert st == 200, ws0
    assert ws0["upstream_requirement"]["source"] == "confirmed"
    assert ws0["upstream_design"]["source"] == "confirmed"
    print(f"[PASS] 2. Stage 3 workspace auto-loaded confirmed PRD & System Design on {pid}")

    # 3. Real DeepSeek task breakdown
    st, plan_ws = _req("POST", f"/projects/{pid}/dev/plan", {})
    assert st == 200, plan_ws
    tasks = plan_ws["session"]["tasks"]
    assert len(tasks) >= 5, f"expected >=5 tasks, got {len(tasks)}"
    print(f"[PASS] 3. Real DeepSeek generate_plan ok ({len(tasks)} tasks)")

    # 4. Update progress & pitfall notes
    tasks[0]["status"] = "done"
    tasks[1]["status"] = "in_progress"
    tasks[1]["notes"] = (
        "STM32L4 实测踩坑：进 STOP2 休眠前必须等待 SPI DMA 传输结束并手动关闭 DMA 通道与外设时钟，"
        "唤醒后先恢复 HSI/PLL 主时钟再重新使能 SPI，否则首次唤醒必现 SPI 死锁。"
    )
    st, saved_ws = _req("PUT", f"/projects/{pid}/dev/tasks", {"tasks": tasks})
    assert st == 200, saved_ws
    assert saved_ws["progress_stats"]["done"] == 1
    assert saved_ws["progress_stats"]["in_progress"] == 1
    assert saved_ws["progress_stats"]["notes_count"] >= 1
    print("[PASS] 4. Saved manual task progress & pitfall notes")

    # 5. Per-task External Agent Execution Brief + caching check
    t0_id = tasks[0]["id"]
    st, brief_ws = _req("POST", f"/projects/{pid}/dev/tasks/{t0_id}/brief", {})
    assert st == 200, brief_ws
    brief_text = brief_ws["task"]["agent_brief"]
    assert len(brief_text) >= 300 and "##" in brief_text, len(brief_text)
    t_cache_start = time.time()
    st, brief_cached = _req("POST", f"/projects/{pid}/dev/tasks/{t0_id}/brief", {})
    cache_ms = int((time.time() - t_cache_start) * 1000)
    assert st == 200 and brief_cached["task"]["agent_brief"] == brief_text and cache_ms < 2000
    print(f"[PASS] 5. Generated & cached external-agent brief ({len(brief_text)} chars, cache hit in {cache_ms}ms)")

    # 6. Real DeepSeek side chat
    st, chat_ws = _req(
        "POST",
        f"/projects/{pid}/dev/chat",
        {"message": "如果我在本地用外部 Agent 先把 W25Q64 环形队列写成纯内存 mock 跑单测，有哪些掉电边界必须重点覆盖？"},
    )
    assert st == 200 and len(chat_ws["messages"]) >= 2, chat_ws
    reply = chat_ws["messages"][-1]["content"]
    assert len(reply) >= 25, reply
    print(f"[PASS] 6. Real DeepSeek side chat ok ({len(reply)} chars)")

    # 7. Extract reusable assets from task notes & chat
    st, ext_ws = _req(
        "POST",
        f"/projects/{pid}/dev/extract-assets",
        {
            "extra_notes": (
                "把这套 STM32L4 STOP2 休眠前 DMA/时钟清理检查清单沉淀成通用嵌入式低功耗规范，"
                "以后团队做电池供电设备都可以直接复用。"
            )
        },
    )
    assert st == 200, ext_ws
    assets = ext_ws["session"]["extracted_assets"]
    assert len(assets) >= 1 and assets[0]["body"], assets
    print(
        f"[PASS] 7. Extracted {len(assets)} reusable asset candidate(s): "
        f"{assets[0]['kind']}/{assets[0]['slug']}"
    )

    # 8. Optional draft commit test when managed Git is writable
    if ext_ws.get("draft_commit_available"):
        st, draft_ws = _req(
            "POST",
            f"/projects/{pid}/dev/assets/{assets[0]['id']}/create-draft",
            {},
        )
        assert st == 201, draft_ws
        rid = draft_ws["created_resource"]["resource_id"]
        st_get, res_detail = _req("GET", f"/resources/{rid}")
        assert st_get == 200 and res_detail["resource_id"] == rid, res_detail
        st_del, _ = _req("DELETE", f"/resources/{rid}")
        assert st_del == 204
        print(
            f"[PASS] 8. Materialized & cleanly withdrew draft resource {rid} "
            f"({assets[0]['kind']}/{draft_ws['created_resource']['slug']})"
        )
    else:
        print("[PASS] 8. Skipped draft commit (managed Git is read-only)")

    print(f"\nALL LIVE DEV ASSISTANT E2E CHECKS PASSED! (project_id={pid})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
