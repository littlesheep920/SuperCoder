"""Unit and API tests for the Stage-1 Requirement Analysis AI Workbench."""

from __future__ import annotations

import base64
import io
import json
import unittest
import zipfile
from dataclasses import replace
from typing import Mapping, Sequence

from fastapi.testclient import TestClient

from apps.api.application.requirement_assistant import RequirementAssistantService
from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.config import get_settings
from apps.api.domain.errors import ValidationError
from apps.api.main import create_app
from apps.api.providers.doc_parser import extract_text_from_upload
from apps.api.providers.llm import LlmResult
from apps.api.repositories.sql_requirement_assistant import MemoryRequirementAssistantRepository
from apps.api.repositories.sql_stage_workflows import MemoryStageWorkflowRepository
from tests.support.memory import MemoryStore
from tests.test_stage1_api import build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}
_MEMBER = {"Authorization": "Bearer dev-member-token"}


def _make_minimal_docx(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    """Build a valid minimal .docx archive in memory using pure stdlib zipfile."""

    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body_parts = [f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs]
    if table_rows:
        tr_xml = []
        for row in table_rows:
            tc_xml = "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row)
            tr_xml.append(f"<w:tr>{tc_xml}</w:tr>")
        body_parts.append(f"<w:tbl>{''.join(tr_xml)}</w:tbl>")
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{ns}"><w:body>{"".join(body_parts)}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


class FakeLlm:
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
        if "AI 需求分析搭档" in system_text:
            return LlmResult(
                text=(
                    "建议对退款接口增加 `Idempotency-Key` 并在数据库对 `(order_id, refund_request_no)` 建唯一索引；我已帮你同步更新到修订初稿中。\n\n"
                    "<<<UPDATED_DRAFT>>>\n"
                    "# 订单部分退款 · 需求规格说明书（修订版）\n\n"
                    "## 1. 背景与目标\n支持安全可审计的订单部分退款。\n\n"
                    "## 2. 幂等与异常\n- 强制使用 `Idempotency-Key` 防止重复退款。\n"
                    "<<<END_UPDATED_DRAFT>>>"
                ),
                model=self.name,
            )
        if "查漏补缺" in system_text and json_mode:
            payload = {
                "summary": "订单部分退款需求目标清晰，但缺少审批超时与幂等退回规则。",
                "checklist": [
                    {
                        "id": "chk-goal",
                        "category": "业务目标与范围边界",
                        "item": "明确范围",
                        "status": "covered",
                        "finding": "已说明支持客服发起部分退款及主管审批。",
                        "suggestion": "补充本期不支持跨境币种退款的边界。",
                    },
                    {
                        "id": "chk-edge-cases",
                        "category": "异常与边界场景",
                        "item": "异常路径",
                        "status": "missing",
                        "finding": "未说明退款渠道失败重试、并发重复退款的幂等防重。",
                        "suggestion": "以退款单号作为全局幂等键，失败最多重试 3 次。",
                    },
                ],
                "ambiguities": [
                    {
                        "id": "amb-1",
                        "topic": "主管审批金额阈值计算口径",
                        "original_quote": "超过 500 元需要主管审批",
                        "question": "按单笔退款金额计算，还是按同一订单累计退款金额计算？",
                        "impact": "若按单笔算，可能被拆成两笔 300 元绕过审批。",
                        "suggested_options": ["按同一订单累计退款金额计算（建议）", "按单笔退款金额计算"],
                        "default_suggestion": "按同一订单累计退款金额计算",
                        "severity": "high",
                    }
                ],
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        # Step 2: Generate Markdown draft
        return LlmResult(
            text=(
                "# 订单部分退款 · 需求规格说明书\n\n"
                "## 1. 背景与目标\n支持客服发起订单部分退款与主管分级审批。\n\n"
                "## 2. 已确认边界\n- 超过 500 元按同一订单累计退款金额触发主管审批。\n\n"
                "## 3. 验收标准\n- [ ] 累计退款超 500 元必须进入主管审批。\n"
            ),
            model=self.name,
        )


class DocParserTests(unittest.TestCase):
    def test_extracts_markdown_and_docx_paragraphs_and_tables(self) -> None:
        md_text = extract_text_from_upload("notes.md", "# 标题\n内容".encode("utf-8"))
        self.assertIn("# 标题", md_text)

        docx_bytes = _make_minimal_docx(
            ["订单退款需求说明", "超过 500 元需要审批"],
            table_rows=[["角色", "权限"], ["客服", "发起退款"]],
        )
        docx_text = extract_text_from_upload("spec.docx", docx_bytes)
        self.assertIn("订单退款需求说明", docx_text)
        self.assertIn("| 角色 | 权限 |", docx_text)
        self.assertIn("| 客服 | 发起退款 |", docx_text)

    def test_rejects_unsupported_extension_and_corrupt_docx(self) -> None:
        with self.assertRaises(ValidationError):
            extract_text_from_upload("image.png", b"\x89PNG")
        with self.assertRaises(ValidationError):
            extract_text_from_upload("broken.docx", b"not-a-zip")


class RequirementAssistantApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings = get_settings()
        self.store = MemoryStore()
        base = build_container(self.store)
        self.stage_repo = MemoryStageWorkflowRepository()
        self.stage_svc = StageWorkflowService(base.uow_factory, self.stage_repo)
        self.req_repo = MemoryRequirementAssistantRepository()
        self.fake_llm = FakeLlm()
        self.req_svc = RequirementAssistantService(
            uow_factory=base.uow_factory,
            stage_workflow_repo=self.stage_repo,
            repo=self.req_repo,
            git=base.git,
            llm=self.fake_llm,
        )
        container = replace(
            base,
            stage_workflow_repo=self.stage_repo,
            stage_workflows=self.stage_svc,
            requirement_assistant_repo=self.req_repo,
            requirement_assistant=self.req_svc,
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

    def test_full_two_step_workflow_chat_confirm_and_history_reuse(self) -> None:
        proj_a = self._create_standard_project("项目A：订单部分退款", "支持客服部分退款和主管审批")

        # 1. Parse uploaded .docx file
        docx_b64 = base64.b64encode(_make_minimal_docx(["支持客服发起部分退款，超 500 元主管审批"])).decode("ascii")
        parsed = self.client.post(
            f"/v1/projects/{proj_a}/requirements/parse-file",
            json={"filename": "refund.docx", "content_base64": docx_b64},
            headers=_ENGINEER,
        )
        self.assertEqual(parsed.status_code, 200, parsed.text)
        extracted = parsed.json()["content"]
        self.assertIn("超 500 元主管审批", extracted)

        # 2. Step 1: Diagnose (checklist gaps + boundary ambiguities)
        diag = self.client.post(
            f"/v1/projects/{proj_a}/requirements/diagnose",
            json={"raw_input": extracted},
            headers=_ENGINEER,
        )
        self.assertEqual(diag.status_code, 200, diag.text)
        diag_ws = diag.json()
        self.assertEqual(len(diag_ws["session"]["checklist_items"]), 2)
        self.assertEqual(len(diag_ws["session"]["ambiguities"]), 1)
        self.assertEqual(diag_ws["session"]["ambiguities"][0]["severity"], "high")

        # 3. Step 2: Generate editable Markdown draft using clarifications
        draft_resp = self.client.post(
            f"/v1/projects/{proj_a}/requirements/draft",
            json={
                "clarifications": {
                    "amb-1": {"answer": "按同一订单累计退款金额计算", "deferred": False}
                }
            },
            headers=_ENGINEER,
        )
        self.assertEqual(draft_resp.status_code, 201, draft_resp.text)
        draft_ws = draft_resp.json()
        self.assertEqual(len(draft_ws["documents"]), 1)
        doc_v1 = draft_ws["documents"][0]
        self.assertEqual(doc_v1["version_no"], 1)
        self.assertEqual(doc_v1["status"], "draft")
        self.assertIn("订单部分退款", doc_v1["content_markdown"])

        # 4. Context-aware side chat returns reply + applicable markdown patch
        chat_resp = self.client.post(
            f"/v1/projects/{proj_a}/requirements/chat",
            json={"message": "帮我补上幂等防重逻辑并更新初稿"},
            headers=_ENGINEER,
        )
        self.assertEqual(chat_resp.status_code, 200, chat_resp.text)
        chat_ws = chat_resp.json()
        self.assertEqual(len(chat_ws["messages"]), 2)
        suggested_md = chat_ws["messages"][-1]["suggested_markdown"]
        self.assertIsNotNone(suggested_md)
        self.assertIn("Idempotency-Key", suggested_md)

        # 5. Apply suggested markdown as v2 and confirm it
        save_v2 = self.client.post(
            f"/v1/projects/{proj_a}/requirements/documents",
            json={"title": "订单部分退款 · 需求规格说明书", "content_markdown": suggested_md, "note": "应用对话修订"},
            headers=_ENGINEER,
        )
        self.assertEqual(save_v2.status_code, 201, save_v2.text)
        doc_v2 = save_v2.json()["documents"][0]
        self.assertEqual(doc_v2["version_no"], 2)

        confirm_resp = self.client.post(
            f"/v1/projects/{proj_a}/requirements/documents/{doc_v2['doc_id']}/confirm",
            headers=_ENGINEER,
        )
        self.assertEqual(confirm_resp.status_code, 200, confirm_resp.text)
        self.assertEqual(confirm_resp.json()["confirmed_document"]["status"], "confirmed")
        self.assertEqual(confirm_resp.json()["confirmed_document"]["version_no"], 2)

        # 6. History loop: Project B automatically discovers Project A's confirmed PRD!
        proj_b = self._create_standard_project("项目B：售后退款对账改造", "关联订单部分退款和财务对账")
        ws_b = self.client.get(f"/v1/projects/{proj_b}/requirements/workspace", headers=_ENGINEER).json()
        hist = ws_b["available_history_docs"]
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["project_id"], proj_a)
        self.assertGreater(hist[0]["relevance_score"], 0.0)
        self.assertIn(hist[0]["doc_id"], ws_b["session"]["selected_history_doc_ids"])

    def test_readonly_member_is_denied_write_actions(self) -> None:
        proj = self._create_standard_project("权限校验项目")
        resp = self.client.post(
            f"/v1/projects/{proj}/requirements/diagnose",
            json={"raw_input": "测试需求"},
            headers=_MEMBER,
        )
        self.assertEqual(resp.status_code, 403)

    def test_fails_closed_when_llm_unavailable(self) -> None:
        proj = self._create_standard_project("无模型降级项目")
        self.req_svc._llm = None
        resp = self.client.post(
            f"/v1/projects/{proj}/requirements/diagnose",
            json={"raw_input": "测试需求"},
            headers=_ENGINEER,
        )
        self.assertEqual(resp.status_code, 503)


if __name__ == "__main__":
    unittest.main()
