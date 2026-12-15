"""Unit and API tests for the Stage-4 Integration Testing Report Agent Workbench."""

from __future__ import annotations

import base64
import json
import unittest
from dataclasses import replace
from typing import Mapping, Sequence

from fastapi.testclient import TestClient

from apps.api.application.design_assistant import DesignAssistantService
from apps.api.application.dev_assistant import DevAssistantService
from apps.api.application.requirement_assistant import RequirementAssistantService
from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.application.test_assistant import TestAssistantService
from apps.api.config import get_settings
from apps.api.main import create_app
from apps.api.providers.llm import LlmResult
from apps.api.repositories.sql_design_assistant import MemoryDesignAssistantRepository
from apps.api.repositories.sql_dev_assistant import MemoryDevAssistantRepository
from apps.api.repositories.sql_requirement_assistant import MemoryRequirementAssistantRepository
from apps.api.repositories.sql_stage_workflows import MemoryStageWorkflowRepository
from apps.api.repositories.sql_test_assistant import MemoryTestAssistantRepository
from tests.support.memory import MemoryStore
from tests.test_stage1_api import build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}
_MEMBER = {"Authorization": "Bearer dev-member-token"}


class FakeTestLlm:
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
        if "测试报告与排障搭档" in system_text:
            return LlmResult(
                text=(
                    "已把补测后的弱网重试功耗（18mA）与 72h 零丢包复测结果写入报告，并将结论调整为建议放行。\n\n"
                    "<<<UPDATED_DRAFT>>>\n"
                    "# 冷链终端 · 集成测试验收报告（复测更新版）\n\n"
                    "## 1. 验收结论\n- **建议放行（Go）**：所有 P0/P1 缺陷已回归关闭。\n\n"
                    "## 2. 覆盖分布\n"
                    "```mermaid\n"
                    "pie showData\n"
                    '  title "验收覆盖分布"\n'
                    '  "已通过" : 4\n'
                    "```\n"
                    "<<<END_UPDATED_DRAFT>>>"
                ),
                model=self.name,
            )
        if "测试报告生成 Agent" in system_text and json_mode:
            payload = {
                "analysis_summary": "常温采样、OTA 断电回滚与 STOP2 电流均通过，但 72h 断网补传偶发丢尾包，建议修复后再放行。",
                "verdict_recommendation": "conditional_go",
                "coverage_items": [
                    {
                        "id": "tcov-1",
                        "item": "温湿度采样精度 ±0.2℃",
                        "source": "需求",
                        "status": "passed",
                        "evidence": "实测误差 ±0.15℃",
                        "note": "满足精度要求",
                    },
                    {
                        "id": "tcov-2",
                        "item": "断网 72h 环形队列断点续传不丢包",
                        "source": "系统设计",
                        "status": "failed",
                        "evidence": "重连补传丢失最后 2 条记录",
                        "note": "需核查 ack_seq 落盘时机",
                    },
                    {
                        "id": "tcov-3",
                        "item": "OTA 传输中断电自动回滚",
                        "source": "需求",
                        "status": "passed",
                        "evidence": "5 次断电均成功回滚至旧版本",
                        "note": "表现稳定",
                    },
                    {
                        "id": "tcov-4",
                        "item": "-20℃ 低温环境下电池续航与唤醒",
                        "source": "开发踩坑",
                        "status": "not_tested",
                        "evidence": "暂无实测数据",
                        "note": "尚未提交低温温箱测试数据",
                    },
                ],
                "defects": [
                    {
                        "id": "def-1",
                        "severity": "P1",
                        "title": "断网补传重连后丢失末尾 2 条采样记录",
                        "detail": "72h 断网重连续传时最后 2 条记录未同步至云端。",
                        "suggestion": "确认 ack_seq 仅在收到 MQTT PUBACK 后推进并加双份 CRC 校验。",
                    }
                ],
                "followups": [
                    {
                        "id": "fup-1",
                        "topic": "低温环境（-20℃）唤醒测试数据",
                        "question": "是否已完成 -20℃ 低温箱连续唤醒测试？样本机数量是多少？",
                        "default_note": "低温箱测试排入下轮试产前补测",
                        "severity": "medium",
                    }
                ],
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        return LlmResult(
            text=(
                "# 冷链终端 · 集成测试验收报告\n\n"
                "## 1. 验收结论与放行建议\n"
                "- **有条件放行（Conditional Go）**：核心功能通过，需关闭断网尾包问题。\n\n"
                "## 2. 测试结果分布概览\n"
                "```mermaid\n"
                "pie showData\n"
                '  title "验收覆盖分布"\n'
                '  "已通过" : 2\n'
                '  "失败" : 1\n'
                '  "未测" : 1\n'
                "```\n\n"
                "## 3. 覆盖核对表\n"
                "| 验收项 | 实测结果 | 判定 |\n"
                "| --- | --- | --- |\n"
                "| 采样精度 | ±0.15℃ | 通过 |\n"
                "| 断网补传 | 丢末尾 2 条 | 失败 |\n"
            ),
            model=self.name,
        )


class TestAssistantApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings = get_settings()
        self.store = MemoryStore()
        base = build_container(self.store)
        self.stage_repo = MemoryStageWorkflowRepository()
        self.stage_svc = StageWorkflowService(base.uow_factory, self.stage_repo)
        self.req_repo = MemoryRequirementAssistantRepository()
        self.design_repo = MemoryDesignAssistantRepository()
        self.dev_repo = MemoryDevAssistantRepository()
        self.test_repo = MemoryTestAssistantRepository()
        self.fake_llm = FakeTestLlm()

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
        self.dev_svc = DevAssistantService(
            uow_factory=base.uow_factory,
            stage_workflow_repo=self.stage_repo,
            requirement_repo=self.req_repo,
            design_repo=self.design_repo,
            repo=self.dev_repo,
            git=base.git,
            llm=self.fake_llm,
        )
        self.test_svc = TestAssistantService(
            uow_factory=base.uow_factory,
            stage_workflow_repo=self.stage_repo,
            requirement_repo=self.req_repo,
            design_repo=self.design_repo,
            dev_repo=self.dev_repo,
            repo=self.test_repo,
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
            dev_assistant_repo=self.dev_repo,
            dev_assistant=self.dev_svc,
            test_assistant_repo=self.test_repo,
            test_assistant=self.test_svc,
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

    def test_full_stage4_csv_log_upload_analyze_report_chat_confirm_complete_and_history(self) -> None:
        proj_a = self._create_standard_project("项目A：冷链温湿度智能终端", "STM32L4 电池冷链监测终端")

        # Parse .csv and .log test data files
        csv_bytes = "用例,实测值,结论\n常温采样,±0.15℃,通过\nSTOP2电流,22uA,通过\n".encode("utf-8")
        csv_parsed = self.client.post(
            f"/v1/projects/{proj_a}/testing/parse-file",
            json={"filename": "lab-metrics.csv", "content_base64": base64.b64encode(csv_bytes).decode("ascii")},
            headers=_ENGINEER,
        )
        self.assertEqual(csv_parsed.status_code, 200, csv_parsed.text)
        self.assertIn("| 用例 | 实测值 | 结论 |", csv_parsed.json()["content"])

        log_bytes = b"[INFO] OTA power-loss rollback count=5/5 OK\n[WARN] 72h offline sync missed tail=2\n"
        log_parsed = self.client.post(
            f"/v1/projects/{proj_a}/testing/parse-file",
            json={"filename": "serial.log", "content_base64": base64.b64encode(log_bytes).decode("ascii")},
            headers=_ENGINEER,
        )
        self.assertEqual(log_parsed.status_code, 200, log_parsed.text)
        self.assertIn("rollback count=5/5", log_parsed.json()["content"])

        # Step 1 -> Step 2: Analyze raw natural-language + uploaded test results
        analyze = self.client.post(
            f"/v1/projects/{proj_a}/testing/analyze",
            json={
                "raw_test_input": "常温采样 ±0.15℃ 通过；OTA 断电 5 次全回滚成功；断网 72h 续传丢最后 2 条。",
                "environment_notes": "固件 v1.0.0-rc1，样机 3 台",
                "attachments": [
                    {"filename": "lab-metrics.csv", "role": "input", "content": csv_parsed.json()["content"]},
                    {"filename": "serial.log", "role": "input", "content": log_parsed.json()["content"]},
                ],
            },
            headers=_ENGINEER,
        )
        self.assertEqual(analyze.status_code, 200, analyze.text)
        ana_ws = analyze.json()
        self.assertEqual(ana_ws["session"]["verdict_recommendation"], "conditional_go")
        self.assertEqual(ana_ws["metrics"]["passed"], 2)
        self.assertEqual(ana_ws["metrics"]["failed"], 1)
        self.assertEqual(ana_ws["metrics"]["not_tested"], 1)

        # Save follow-up answer & generate report v1
        rep = self.client.post(
            f"/v1/projects/{proj_a}/testing/report",
            json={"followup_answers": {"fup-1": {"answer": "已完成 2 台样机 -20℃ 24h 测试，唤醒正常", "deferred": False}}},
            headers=_ENGINEER,
        )
        self.assertEqual(rep.status_code, 201, rep.text)
        doc_v1 = rep.json()["documents"][0]
        self.assertEqual(doc_v1["version_no"], 1)
        self.assertIn("```mermaid", doc_v1["content_markdown"])

        # Side chat returns plain text + <<<UPDATED_DRAFT>>> patch
        chat_resp = self.client.post(
            f"/v1/projects/{proj_a}/testing/chat",
            json={"message": "我们已经修了断网尾包问题并复测零丢包，请更新报告并改为建议放行"},
            headers=_ENGINEER,
        )
        self.assertEqual(chat_resp.status_code, 200, chat_resp.text)
        suggested_md = chat_resp.json()["messages"][-1]["suggested_markdown"]
        self.assertIsNotNone(suggested_md)
        self.assertIn("建议放行", suggested_md)

        # Save v2 & confirm with complete_project=True
        save_v2 = self.client.post(
            f"/v1/projects/{proj_a}/testing/documents",
            json={"title": "冷链终端 · 集成测试验收报告", "content_markdown": suggested_md, "verdict": "go", "note": "复测关闭"},
            headers=_ENGINEER,
        )
        self.assertEqual(save_v2.status_code, 201, save_v2.text)
        doc_v2 = save_v2.json()["documents"][0]
        self.assertEqual(doc_v2["version_no"], 2)

        conf = self.client.post(
            f"/v1/projects/{proj_a}/testing/documents/{doc_v2['doc_id']}/confirm",
            json={"complete_project": True},
            headers=_ENGINEER,
        )
        self.assertEqual(conf.status_code, 200, conf.text)
        self.assertEqual(conf.json()["confirmed_document"]["status"], "confirmed")
        self.assertEqual(conf.json()["project"]["status"], "completed")

        # Cross-project history recall on Project B
        proj_b = self._create_standard_project("项目B：医药冷库监测终端二期", "STM32L4 电池冷链温湿度监测")
        ws_b = self.client.get(f"/v1/projects/{proj_b}/testing/workspace", headers=_ENGINEER).json()
        hist = ws_b["available_history_docs"]
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["project_id"], proj_a)
        self.assertGreater(hist[0]["relevance_score"], 0.0)

    def test_skip_check_direct_report_and_rbac_and_fail_closed(self) -> None:
        proj = self._create_standard_project("直出测试报告项目")
        rep = self.client.post(
            f"/v1/projects/{proj}/testing/report",
            json={"raw_test_input": "接口全量回归 42/42 通过，P95 延迟 110ms"},
            headers=_ENGINEER,
        )
        self.assertEqual(rep.status_code, 201, rep.text)
        self.assertEqual(rep.json()["documents"][0]["version_no"], 1)

        denied = self.client.post(
            f"/v1/projects/{proj}/testing/analyze",
            json={"raw_test_input": "测试结果"},
            headers=_MEMBER,
        )
        self.assertEqual(denied.status_code, 403)

        self.test_svc._llm = None
        unavail = self.client.post(
            f"/v1/projects/{proj}/testing/analyze",
            json={"raw_test_input": "测试结果"},
            headers=_ENGINEER,
        )
        self.assertEqual(unavail.status_code, 503)


if __name__ == "__main__":
    unittest.main()
