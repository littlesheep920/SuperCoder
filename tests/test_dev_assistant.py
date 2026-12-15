"""Unit and API tests for the Stage-3 Development Implementation AI Workbench."""

from __future__ import annotations

import base64
import io
import json
import unittest
import zipfile
from dataclasses import replace
from typing import Any, Mapping, Sequence

from fastapi.testclient import TestClient

from apps.api.application.design_assistant import DesignAssistantService
from apps.api.application.dev_assistant import DevAssistantService
from apps.api.application.draft_commit import DraftCommitResult
from apps.api.application.requirement_assistant import RequirementAssistantService
from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.config import get_settings
from apps.api.main import create_app
from apps.api.providers.llm import LlmResult
from apps.api.repositories.sql_design_assistant import MemoryDesignAssistantRepository
from apps.api.repositories.sql_dev_assistant import MemoryDevAssistantRepository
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


class FakeDraftCommit:
    def __init__(self) -> None:
        self.commits: list[dict[str, Any]] = []

    def commit(self, **kwargs: Any) -> DraftCommitResult:
        self.commits.append(kwargs)
        manifest = kwargs["manifest"]
        return DraftCommitResult(
            resource_id="01TESTDEVASSET000000000001",
            version_id="01TESTDEVVER00000000000001",
            version=str(manifest.get("version", "0.1.0")),
            artifact_hash="sha256:" + ("a" * 64),
            slug=str(manifest["slug"]),
            kind=str(manifest["kind"]),
        )


class FakeDevLlm:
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
        if "开发进度对照表" in system_text and json_mode:
            payload = {
                "plan_summary": "先落地 SPI Flash 环形队列，再完成 STOP2 低功耗状态机，最后集成 4G MQTT 与 OTA。",
                "tasks": [
                    {
                        "id": "task-1",
                        "module": "存储层",
                        "title": "实现 W25Q64 环形队列与掉电恢复",
                        "description": "实现 30 天采样记录环形写入、双份元数据备份与 CRC 校验。",
                        "design_ref": "第 5 章 存储分区设计",
                        "dod": "连续断电 100 次重启后队列头尾指针无错位、不丢已确认记录。",
                        "priority": "P0",
                    },
                    {
                        "id": "task-2",
                        "module": "低功耗状态机",
                        "title": "实现 STOP2 休眠与多源唤醒调度",
                        "description": "打通 RTC 定时、传感器 ALERT 和 4G URC 三路唤醒及外设上下文恢复。",
                        "design_ref": "第 4 章 低功耗状态机",
                        "dod": "休眠电流低于 25uA，三路中断均可正常唤醒并上报。",
                        "priority": "P0",
                    },
                    {
                        "id": "task-3",
                        "module": "OTA 升级",
                        "title": "实现双 Bank 验签升级与断电回滚",
                        "description": "实现 ECDSA 验签、写备区与 Bootloader 启动计数回滚。",
                        "design_ref": "第 6 章 OTA 协议",
                        "dod": "升级中断电或签名错误自动回滚至旧版本。",
                        "priority": "P1",
                    },
                ],
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        if "单任务指令包" in system_text:
            return LlmResult(
                text=(
                    "## 任务目标\n实现 W25Q64 8MB SPI Flash 环形队列及掉电原子恢复。\n\n"
                    "## 必须严格遵守的设计契约\n- 元数据区双扇区交替写入 + CRC32。\n\n"
                    "## 验收清单（DoD）\n- [ ] 模拟写中掉电后可准确恢复最新有效指针。\n"
                ),
                model=self.name,
            )
        if "研发知识资产提炼专家" in system_text and json_mode:
            payload = {
                "assets": [
                    {
                        "id": "asset-1",
                        "kind": "skill",
                        "slug": "stm32-stop2-dma-checklist",
                        "name": "STM32 STOP2 低功耗休眠前 DMA 清理规范",
                        "description": "规范 STM32L4 进入 STOP2 前后关闭与恢复 DMA/外设时钟的标准检查项，避免唤醒死机。",
                        "tags": ["stm32", "low-power", "dma"],
                        "source_rationale": "从冷链终端项目 STOP2 唤醒卡死踩坑总结，适用于所有 STM32 低功耗项目。",
                        "body": "# STM32 STOP2 休眠前检查清单\n\n1. 进 STOP2 前必须等待所有 DMA 传输完成并关闭通道。\n2. 唤醒后重新初始化 HSI/PLL 时钟树再恢复 SPI/UART。\n",
                        "eval_cases": [
                            {
                                "name": "检查 DMA 未关闭隐患",
                                "input": {"scenario": "STM32L4 休眠唤醒后 SPI 死锁"},
                                "expected_criteria": "指出进 STOP2 前关闭 DMA 并在唤醒后重配时钟",
                            }
                        ],
                    }
                ]
            }
            return LlmResult(text=json.dumps(payload, ensure_ascii=False), model=self.name)
        return LlmResult(
            text="进入 STOP2 前建议先挂起 DMA 通道并清零挂起标志位，唤醒后优先恢复系统时钟再重启 SPI DMA。",
            model=self.name,
        )


class DevAssistantApiTests(unittest.TestCase):
    def setUp(self) -> None:
        settings = get_settings()
        self.store = MemoryStore()
        base = build_container(self.store)
        self.stage_repo = MemoryStageWorkflowRepository()
        self.stage_svc = StageWorkflowService(base.uow_factory, self.stage_repo)
        self.req_repo = MemoryRequirementAssistantRepository()
        self.design_repo = MemoryDesignAssistantRepository()
        self.dev_repo = MemoryDevAssistantRepository()
        self.fake_llm = FakeDevLlm()
        self.fake_commit = FakeDraftCommit()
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
            draft_commit=self.fake_commit,  # type: ignore[arg-type]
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

    def test_full_stage3_plan_brief_cache_chat_and_asset_draft_creation(self) -> None:
        proj = self._create_standard_project("STM32 冷链温湿度监测终端", "嵌入式低功耗端云终端")

        # Seed Stage 1 confirmed PRD & Stage 2 confirmed System Design
        req_doc = self.client.post(
            f"/v1/projects/{proj}/requirements/documents",
            json={"title": "冷链需求规格", "content_markdown": "# 需求\n- 续航90天\n- 断网缓存30天", "note": "定稿"},
            headers=_ENGINEER,
        ).json()["documents"][0]
        self.client.post(f"/v1/projects/{proj}/requirements/documents/{req_doc['doc_id']}/confirm", headers=_ENGINEER)

        des_doc = self.client.post(
            f"/v1/projects/{proj}/design/documents",
            json={"title": "冷链系统设计", "content_markdown": "# 系统设计\n## 4. STOP2 状态机\n## 5. W25Q64 环形队列", "note": "定稿"},
            headers=_ENGINEER,
        ).json()["documents"][0]
        self.client.post(f"/v1/projects/{proj}/design/documents/{des_doc['doc_id']}/confirm", headers=_ENGINEER)

        # 1. Workspace auto-loads both Stage 1 & Stage 2 confirmed docs
        ws0 = self.client.get(f"/v1/projects/{proj}/dev/workspace", headers=_ENGINEER)
        self.assertEqual(ws0.status_code, 200, ws0.text)
        self.assertEqual(ws0.json()["upstream_requirement"]["source"], "confirmed")
        self.assertEqual(ws0.json()["upstream_design"]["source"], "confirmed")

        # 2. Generate ordered task progress checklist
        plan_resp = self.client.post(f"/v1/projects/{proj}/dev/plan", json={}, headers=_ENGINEER)
        self.assertEqual(plan_resp.status_code, 200, plan_resp.text)
        tasks = plan_resp.json()["session"]["tasks"]
        self.assertEqual(len(tasks), 3)
        self.assertEqual(plan_resp.json()["progress_stats"]["done"], 0)

        # 3. Engineer edits progress status and records pitfall notes
        tasks[0]["status"] = "done"
        tasks[1]["status"] = "in_progress"
        tasks[1]["notes"] = "STM32L4 进 STOP2 前未关 DMA 导致唤醒后 SPI 卡死，已加休眠前清理"
        save_resp = self.client.put(f"/v1/projects/{proj}/dev/tasks", json={"tasks": tasks}, headers=_ENGINEER)
        self.assertEqual(save_resp.status_code, 200, save_resp.text)
        self.assertEqual(save_resp.json()["progress_stats"]["done"], 1)
        self.assertEqual(save_resp.json()["progress_stats"]["in_progress"], 1)
        self.assertEqual(save_resp.json()["progress_stats"]["notes_count"], 1)

        # 4. Generate per-task external-agent brief and verify caching
        calls_before = len(self.fake_llm.calls)
        brief1 = self.client.post(f"/v1/projects/{proj}/dev/tasks/task-1/brief", json={}, headers=_ENGINEER)
        self.assertEqual(brief1.status_code, 200, brief1.text)
        self.assertIn("W25Q64", brief1.json()["task"]["agent_brief"])
        self.assertEqual(len(self.fake_llm.calls), calls_before + 1)

        # Second call without force_regenerate should return cached brief without hitting LLM
        brief2 = self.client.post(f"/v1/projects/{proj}/dev/tasks/task-1/brief", json={}, headers=_ENGINEER)
        self.assertEqual(brief2.status_code, 200)
        self.assertEqual(len(self.fake_llm.calls), calls_before + 1)

        # 5. Side chat shares context
        chat_resp = self.client.post(
            f"/v1/projects/{proj}/dev/chat",
            json={"message": "进 STOP2 前 DMA 怎么清理最稳妥？"},
            headers=_ENGINEER,
        )
        self.assertEqual(chat_resp.status_code, 200, chat_resp.text)
        self.assertEqual(len(chat_resp.json()["messages"]), 2)
        self.assertIn("DMA", chat_resp.json()["messages"][-1]["content"])

        # 6. Extract reusable assets from notes & chat
        ext_resp = self.client.post(
            f"/v1/projects/{proj}/dev/extract-assets",
            json={"extra_notes": "所有 STM32 低功耗项目都可以直接用这套 STOP2 休眠前检查表"},
            headers=_ENGINEER,
        )
        self.assertEqual(ext_resp.status_code, 200, ext_resp.text)
        assets = ext_resp.json()["session"]["extracted_assets"]
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["kind"], "skill")
        self.assertEqual(assets[0]["slug"], "stm32-stop2-dma-checklist")

        # 7. Materialize candidate into a real platform draft resource
        draft_resp = self.client.post(
            f"/v1/projects/{proj}/dev/assets/asset-1/create-draft",
            json={},
            headers=_ENGINEER,
        )
        self.assertEqual(draft_resp.status_code, 201, draft_resp.text)
        self.assertEqual(draft_resp.json()["created_resource"]["resource_id"], "01TESTDEVASSET000000000001")
        self.assertEqual(
            draft_resp.json()["session"]["extracted_assets"][0]["created_resource_id"],
            "01TESTDEVASSET000000000001",
        )
        self.assertEqual(len(self.fake_commit.commits), 1)
        self.assertEqual(self.fake_commit.commits[0]["manifest"]["status"], "draft")

    def test_standalone_dev_entry_with_docx_and_rbac_and_fail_closed(self) -> None:
        proj = self._create_standard_project("独立开发项目")
        docx_b64 = base64.b64encode(_make_minimal_docx(["实现订单导出 CSV 异步任务与进度条"])).decode("ascii")
        parsed = self.client.post(
            f"/v1/projects/{proj}/dev/parse-file",
            json={"filename": "dev-notes.docx", "content_base64": docx_b64},
            headers=_ENGINEER,
        )
        self.assertEqual(parsed.status_code, 200, parsed.text)
        self.assertIn("订单导出", parsed.json()["content"])

        denied = self.client.post(
            f"/v1/projects/{proj}/dev/plan",
            json={"context_override": parsed.json()["content"]},
            headers=_MEMBER,
        )
        self.assertEqual(denied.status_code, 403)

        self.dev_svc._llm = None
        unavail = self.client.post(
            f"/v1/projects/{proj}/dev/plan",
            json={"context_override": parsed.json()["content"]},
            headers=_ENGINEER,
        )
        self.assertEqual(unavail.status_code, 503)


if __name__ == "__main__":
    unittest.main()
