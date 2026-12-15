"""Unit and API tests for the Stage-2 System Design AI Workbench."""

from __future__ import annotations

import base64
import io
import json
import unittest
import zipfile
from dataclasses import replace
from typing import Mapping, Sequence

from fastapi.testclient import TestClient

from apps.api.application.design_assistant import DesignAssistantService
from apps.api.application.requirement_assistant import RequirementAssistantService
from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.config import get_settings
from apps.api.main import create_app
from apps.api.providers.llm import LlmResult
from apps.api.repositories.sql_design_assistant import MemoryDesignAssistantRepository
from apps.api.repositories.sql_requirement_assistant import MemoryRequirementAssistantRepository
from apps.api.repositories.sql_stage_workflows import MemoryStageWorkflowRepository
from tests.support.memory import MemoryStore
from tests.test_stage1_api import build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}
_MEMBER = {"Authorization": "Bearer dev-member-token"}


def _make_minimal_docx(paragraphs: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body_parts = [f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs]
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{ns}"><w:body>{"".join(body_parts)}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


class FakeDesignLlm:
    available = True
    name = "fake:deepseek-chat"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def complete(self, *, system: str, user: str, json_mode: bool = False) -> LlmResult:
        return self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=json_mode,
        )

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> LlmResult:
        self.calls.append({"messages": list(messages), "json_mode": json_mode, "max_tokens": max_tokens})
        system_text = messages[0]["content"]
        if "AI 架构设计搭档" in system_text:
            return LlmResult(
                text=(
                    "建议在接口层统一引入退款幂等表与分布式锁，避免并发回调重复入账；我已帮你同步更新到修订稿。\n\n"
                    "<<<UPDATED_DRAFT>>>\n"
                    "# 订单部分退款 · 系统设计说明书（对话修订版）\n\n"
                    "## 1. 架构总览\n"
                    "```mermaid\n"
                    "flowchart TD\n"
                    '  A["客服控制台"] --> B["退款网关 (幂等校验)"]\n'
                    '  B --> C["审批引擎"]\n'
                    "```\n\n"
                    "## 2. 幂等锁策略\n- 使用 `(order_id, refund_req_no)` 唯一约束。\n"
                    "<<<END_UPDATED_DRAFT>>>"
                ),
                model=self.name,
            )
        if "系统设计评审" in system_text and json_mode:
            payload = {
                "review_summary": "整体架构清晰，但需补齐支付回调验签与并发退款幂等锁。",
                "coverage_items": [
                    {
                        "id": "cov-1",
                        "requirement": "客服发起部分退款与累计金额校验",
                        "status": "covered",
                        "design_ref": "第 4 章 核心流程",
                        "note": "已在状态机与服务层覆盖累计金额判定。",
                    },
                    {
                        "id": "cov-2",
                        "requirement": "审批超时自动提醒与升级",
                        "status": "missing",
                        "design_ref": "未覆盖",
                        "note": "缺少定时扫描与升级通知机制。",
                    },
                ],
                "findings": [
                    {
                        "id": "rev-1",
                        "severity": "P0",
                        "category": "一致性与幂等",
                        "title": "并发退款缺少行级锁与幂等键",
                        "detail": "同一订单并发提交两笔退款可能绕过 500 元累计审批阈值。",
                        "suggestion": "在退款主表按 order_id 加悲观锁并校验 Idempotency-Key。",
                    },
                    {
                        "id": "rev-2",
                        "severity": "P1",
                        "category": "异常容错",
                        "title": "未定义审批超时补偿任务",
                        "detail": "超过 24 小时未审批的退款单缺少自动催办或降级策略。",
                        "suggestion": "增加延迟队列或定时任务扫描超时审批单并推送告警。",
                    },
                ],
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        if "技术选型决策点" in system_text and json_mode:
            payload = {
                "summary": "该系统核心挑战在于高并发部分退款的资金一致性与分级审批编排。",
                "decisions": [
                    {
                        "id": "dec-1",
                        "topic": "并发退款金额防超退与幂等控制",
                        "context": "防止同一订单被并发拆分多笔退款绕过累计阈值或超退。",
                        "severity": "high",
                        "default_choice": "数据库悲观锁 + 幂等唯一键",
                        "options": [
                            {
                                "label": "数据库悲观锁 + 幂等唯一键",
                                "pros": "强一致，零外部依赖，实现简单可靠",
                                "cons": "单订单极端高频并发下存在行锁等待",
                                "recommended": True,
                            },
                            {
                                "label": "Redis 分布式锁 + 异步对账",
                                "pros": "吞吐高，对数据库锁竞争小",
                                "cons": "锁续期与主从切换存在极端脑裂风险",
                                "recommended": False,
                            },
                        ],
                    },
                    {
                        "id": "dec-2",
                        "topic": "审批状态流转编排方式",
                        "context": "需支持自动放行、主管审批与财务复核多级流转。",
                        "severity": "medium",
                        "default_choice": "轻量状态机表驱动",
                        "options": [
                            {
                                "label": "轻量状态机表驱动",
                                "pros": "易审计、易扩展，开发成本低",
                                "cons": "复杂会签需手动编排",
                                "recommended": True,
                            },
                            {
                                "label": "引入独立 BPMN 工作流引擎",
                                "pros": "支持可视化编排复杂审批树",
                                "cons": "运维重、学习与部署成本高",
                                "recommended": False,
                            },
                        ],
                    },
                ],
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        if "逐条吸收并修复" in system_text:
            return LlmResult(
                text=(
                    "# 订单部分退款 · 系统设计说明书（评审修订版）\n\n"
                    "## 1. 总体架构\n"
                    "```mermaid\n"
                    "flowchart TD\n"
                    '  U["客服端"] --> G["退款服务 (行锁+幂等)"]\n'
                    '  G --> A["审批引擎"]\n'
                    '  A --> T["超时扫描任务"]\n'
                    "```\n\n"
                    "## 2. 一致性与超时保障\n"
                    "- 已按 P0 意见增加 `SELECT ... FOR UPDATE` 与 `Idempotency-Key` 唯一索引。\n"
                    "- 已按 P1 意见补充 24h 审批超时催办任务。\n"
                ),
                model=self.name,
            )
        # Generate initial design draft
        return LlmResult(
            text=(
                "# 订单部分退款 · 系统设计说明书\n\n"
                "## 1. 总体架构设计\n"
                "```mermaid\n"
                "flowchart TD\n"
                '  CS["客服控制台"] --> API["退款 API 网关"]\n'
                '  API --> SVC["退款与审批核心服务"]\n'
                '  SVC --> DB[("MySQL 退款主库")]\n'
                "```\n\n"
                "## 2. 核心状态机\n"
                "```mermaid\n"
                "stateDiagram-v2\n"
                "  [*] --> Pending\n"
                "  Pending --> Approved : 金额 <= 500 或主管通过\n"
                "  Approved --> Refunded : 渠道成功\n"
                "```\n\n"
                "## 3. 选型决策记录\n"
                "- 采用数据库悲观锁 + 幂等唯一键与轻量状态机表驱动。\n"
            ),
            model=self.name,
        )


class DesignAssistantApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings = get_settings()
        self.store = MemoryStore()
        base = build_container(self.store)
        self.stage_repo = MemoryStageWorkflowRepository()
        self.stage_svc = StageWorkflowService(base.uow_factory, self.stage_repo)
        self.req_repo = MemoryRequirementAssistantRepository()
        self.design_repo = MemoryDesignAssistantRepository()
        self.fake_llm = FakeDesignLlm()
        self.req_svc = RequirementAssistantService(
            uow_factory=base.uow_factory,
            stage_workflow_repo=self.stage_repo,
            repo=self.req_repo,
            git=base.git,
            llm=self.fake_llm,
        )
        self.design_svc = DesignAssistantService(
            uow_factory=base.uow_factory,
            stage_workflow_repo=self.stage_repo,
            requirement_repo=self.req_repo,
            repo=self.design_repo,
            git=base.git,
            llm=self.fake_llm,
        )
        container = replace(
            base,
            stage_workflow_repo=self.stage_repo,
            stage_workflows=self.stage_svc,
            requirement_assistant_repo=self.req_repo,
            requirement_assistant=self.req_svc,
            design_assistant_repo=self.design_repo,
            design_assistant=self.design_svc,
        )
        self.app = create_app(settings, container)
        self.client = TestClient(self.app)

    def _create_standard_project(self, name: str, desc: str = "") -> str:
        fixed = self.client.get(
            "/v1/workflow-templates?category=builtin_fixed", headers=_ENGINEER
        ).json()["items"][0]
        resp = self.client.post(
            "/v1/projects",
            json={"template_id": fixed["template_id"], "name": name, "description": desc},
            headers=_ENGINEER,
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["project_id"]

    def test_full_three_step_design_workflow_review_revise_chat_confirm_and_history(self) -> None:
        proj_a = self._create_standard_project("项目A：订单部分退款", "支持客服部分退款和主管审批")

        # Seed a confirmed Stage 1 requirement doc on Project A
        save_req = self.client.post(
            f"/v1/projects/{proj_a}/requirements/documents",
            json={
                "title": "订单部分退款 · 需求规格说明书",
                "content_markdown": "# 需求规格\n- 支持客服按订单发起部分退款\n- 累计超 500 元需主管审批\n- 审批超时 24h 自动提醒",
                "note": "定稿测试",
            },
            headers=_ENGINEER,
        )
        self.assertEqual(save_req.status_code, 201, save_req.text)
        req_doc_id = save_req.json()["documents"][0]["doc_id"]
        confirm_req = self.client.post(
            f"/v1/projects/{proj_a}/requirements/documents/{req_doc_id}/confirm",
            headers=_ENGINEER,
        )
        self.assertEqual(confirm_req.status_code, 200, confirm_req.text)

        # 1. Stage 2 workspace automatically discovers confirmed Stage 1 PRD
        ws0 = self.client.get(f"/v1/projects/{proj_a}/design/workspace", headers=_ENGINEER)
        self.assertEqual(ws0.status_code, 200, ws0.text)
        self.assertEqual(ws0.json()["upstream_requirement"]["source"], "confirmed")
        self.assertIn("累计超 500 元", ws0.json()["upstream_requirement"]["content_markdown"])

        # 2. Step 1 -> Step 2: Analyze key architecture decisions
        opt_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/options",
            json={"constraints_input": "Java 17 + MySQL 8.0 + Redis，日均退款 2 万笔"},
            headers=_ENGINEER,
        )
        self.assertEqual(opt_resp.status_code, 200, opt_resp.text)
        opt_ws = opt_resp.json()
        self.assertEqual(len(opt_ws["session"]["decisions"]), 2)
        self.assertEqual(
            opt_ws["session"]["selected_decisions"]["dec-1"]["choice"],
            "数据库悲观锁 + 幂等唯一键",
        )

        # Save engineer's refined decision rationale
        dec_save = self.client.put(
            f"/v1/projects/{proj_a}/design/decisions",
            json={
                "selected_decisions": {
                    "dec-1": {
                        "choice": "数据库悲观锁 + 幂等唯一键",
                        "rationale": "资金强一致优先",
                        "deferred": False,
                    }
                }
            },
            headers=_ENGINEER,
        )
        self.assertEqual(dec_save.status_code, 200, dec_save.text)
        self.assertEqual(
            dec_save.json()["session"]["selected_decisions"]["dec-1"]["rationale"],
            "资金强一致优先",
        )

        # 3. Step 2 -> Step 3: Generate System Design Markdown with Mermaid diagrams (v1)
        draft_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/draft",
            json={"extra_instruction": "重点说明状态机与幂等防重"},
            headers=_ENGINEER,
        )
        self.assertEqual(draft_resp.status_code, 201, draft_resp.text)
        doc_v1 = draft_resp.json()["documents"][0]
        self.assertEqual(doc_v1["version_no"], 1)
        self.assertIn("```mermaid", doc_v1["content_markdown"])

        # 4. Run AI Design Review (coverage matrix + P0/P1/P2 findings)
        rev_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/review",
            json={},
            headers=_ENGINEER,
        )
        self.assertEqual(rev_resp.status_code, 200, rev_resp.text)
        rev_ws = rev_resp.json()
        self.assertEqual(len(rev_ws["session"]["coverage_items"]), 2)
        self.assertEqual(len(rev_ws["session"]["review_findings"]), 2)
        self.assertEqual(rev_ws["session"]["review_findings"][0]["severity"], "P0")

        # 5. One-click Revise from Review -> creates v2
        revise_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/revise",
            json={"finding_ids": ["rev-1", "rev-2"]},
            headers=_ENGINEER,
        )
        self.assertEqual(revise_resp.status_code, 201, revise_resp.text)
        doc_v2 = revise_resp.json()["documents"][0]
        self.assertEqual(doc_v2["version_no"], 2)
        self.assertIn("Idempotency-Key", doc_v2["content_markdown"])

        # 6. Plain-text side chat with <<<UPDATED_DRAFT>>> patch
        chat_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/chat",
            json={"message": "帮我把幂等锁说明单独成章并更新设计稿"},
            headers=_ENGINEER,
        )
        self.assertEqual(chat_resp.status_code, 200, chat_resp.text)
        chat_ws = chat_resp.json()
        self.assertEqual(len(chat_ws["messages"]), 2)
        suggested_md = chat_ws["messages"][-1]["suggested_markdown"]
        self.assertIsNotNone(suggested_md)
        self.assertIn("幂等锁策略", suggested_md)

        # 7. Save as v3 and confirm it
        save_v3 = self.client.post(
            f"/v1/projects/{proj_a}/design/documents",
            json={"title": "订单部分退款 · 系统设计说明书", "content_markdown": suggested_md, "note": "应用对话修订"},
            headers=_ENGINEER,
        )
        self.assertEqual(save_v3.status_code, 201, save_v3.text)
        doc_v3 = save_v3.json()["documents"][0]
        self.assertEqual(doc_v3["version_no"], 3)

        confirm_resp = self.client.post(
            f"/v1/projects/{proj_a}/design/documents/{doc_v3['doc_id']}/confirm",
            headers=_ENGINEER,
        )
        self.assertEqual(confirm_resp.status_code, 200, confirm_resp.text)
        self.assertEqual(confirm_resp.json()["confirmed_document"]["status"], "confirmed")
        self.assertEqual(confirm_resp.json()["confirmed_document"]["version_no"], 3)

        # 8. Cross-project confirmed design history recall on Project B
        proj_b = self._create_standard_project("项目B：售后退款对账系统", "关联订单部分退款状态机与财务对账")
        ws_b = self.client.get(f"/v1/projects/{proj_b}/design/workspace", headers=_ENGINEER).json()
        hist = ws_b["available_history_docs"]
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["project_id"], proj_a)
        self.assertGreater(hist[0]["relevance_score"], 0.0)
        self.assertIn(hist[0]["doc_id"], ws_b["session"]["selected_history_doc_ids"])

    def test_standalone_design_without_stage1_using_uploaded_docx(self) -> None:
        proj_c = self._create_standard_project("项目C：STM32 冷链监测终端", "独立进入系统设计")
        ws_c = self.client.get(f"/v1/projects/{proj_c}/design/workspace", headers=_ENGINEER).json()
        self.assertEqual(ws_c["upstream_requirement"]["source"], "none")

        docx_b64 = base64.b64encode(
            _make_minimal_docx(["STM32L4 电池供电，每 5 分钟采样温湿度，断网本地缓存 30 天，支持 4G MQTT 上报与 OTA"])
        ).decode("ascii")
        parsed = self.client.post(
            f"/v1/projects/{proj_c}/design/parse-file",
            json={"filename": "coldchain_prd.docx", "content_base64": docx_b64},
            headers=_ENGINEER,
        )
        self.assertEqual(parsed.status_code, 200, parsed.text)
        extracted = parsed.json()["content"]
        self.assertIn("STM32L4", extracted)

        opt = self.client.post(
            f"/v1/projects/{proj_c}/design/options",
            json={"requirement_override": extracted, "constraints_input": "MCU Flash 512KB, 外置 8MB SPI Flash"},
            headers=_ENGINEER,
        )
        self.assertEqual(opt.status_code, 200, opt.text)
        self.assertGreaterEqual(len(opt.json()["session"]["decisions"]), 2)

    def test_readonly_member_is_denied_and_llm_unavailable_fails_closed(self) -> None:
        proj = self._create_standard_project("权限与降级测试项目")
        denied = self.client.post(
            f"/v1/projects/{proj}/design/options",
            json={"requirement_override": "测试需求"},
            headers=_MEMBER,
        )
        self.assertEqual(denied.status_code, 403)

        self.design_svc._llm = None
        unavail = self.client.post(
            f"/v1/projects/{proj}/design/options",
            json={"requirement_override": "测试需求"},
            headers=_ENGINEER,
        )
        self.assertEqual(unavail.status_code, 503)


if __name__ == "__main__":
    unittest.main()
