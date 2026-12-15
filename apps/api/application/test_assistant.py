"""Application service for the Stage-4 Integration Testing Report Agent Workbench.

Two-step structured flow + context-aware plain-text side chat:
  1. Natural-language raw test data + multi-format file upload (.md/.txt/.log/.csv/.json/.docx),
     automatically enriched with Stage-1 PRD, Stage-2 System Design, Stage-3 Dev progress & notes,
     Stage-4 team resources, and historical confirmed integration test reports.
  2. Coverage & gap audit (`analyze_results`): AI compares raw test results against upstream
     acceptance criteria, design metrics, and Stage-3 pitfalls -> outputs coverage items
     (`passed | failed | partial | not_tested`), P0/P1/P2 defects, Go/Conditional Go/No-Go
     verdict recommendation, and follow-up clarifications.
  3. Structured Integration Test Acceptance Report generation (`generate_report`, works both
     after Step 2 OR directly via skip-check shortcut) with Mermaid pie/overview diagram,
     multi-version saving, side chat (`<<<UPDATED_DRAFT>>>`), confirmation (feeds cross-project
     historical test report recall), and optional project completion (`status = completed`).
"""

from __future__ import annotations

import base64
from typing import Any, Sequence

from ..auth import AuthContext
from ..domain.capabilities import is_engineer
from ..domain.errors import NotFoundError, PermissionDeniedError, ServiceUnavailableError, ValidationError
from ..domain.models import ResourceKind, new_ulid
from ..providers.doc_parser import extract_text_from_upload
from ..providers.git_repository import GitProvider
from ..providers.llm import LlmClient, LlmError, LlmUnavailable
from ..repositories.contracts import UnitOfWorkFactory
from ..repositories.sql_design_assistant import DesignAssistantRepository
from ..repositories.sql_dev_assistant import DevAssistantRepository
from ..repositories.sql_requirement_assistant import RequirementAssistantRepository
from ..repositories.sql_stage_workflows import StageWorkflowRepository
from ..repositories.sql_test_assistant import (
    TestAssistantRepository,
    TestDocumentRecord,
    TestMessageRecord,
    TestSessionRecord,
)
from .helpers import AuditWriter, Clock, now_utc
from .requirement_assistant import _extract_json_object, _relevance_score

__all__ = ["DEFAULT_TEST_REPORT_TEMPLATE", "TestAssistantService"]

_VALID_VERDICTS = ("go", "conditional_go", "no_go")
_VALID_COV_STATUSES = ("passed", "failed", "partial", "not_tested")

DEFAULT_TEST_REPORT_TEMPLATE = """# {project_name} · 集成测试验收报告

## 1. 验收结论与放行建议
- 综合准出结论（建议放行 Go / 有条件放行 Conditional Go / 建议拦截 No-Go）
- 核心结论摘要与上线/量产前提条件

## 2. 测试范围与环境信息
- 测试对象、版本/固件号、测试环境与样本规模
- 本期覆盖与暂不覆盖边界说明

## 3. 测试结果分布概览
（请输出一个语法严谨的 ```mermaid 块绘制 `pie showData` 验收覆盖分布饼图，例如 `title 验收覆盖分布` 下展示已通过、失败、部分覆盖、未测项数量）

## 4. 需求与设计指标覆盖核对表
| 验收条目 / 关键指标 | 来源阶段 | 实测结果与数据 | 判定 | 备注 |
| --- | --- | --- | --- | --- |

## 5. 实测数据汇总与关键验证记录
- 汇总用户提交的实测数据、日志结论与性能/功耗/边界指标对比

## 6. 遗留缺陷与风险清单（P0 / P1 / P2）
| 级别 | 问题描述 | 影响范围 | 处置建议 / 规避措施 |
| --- | --- | --- | --- |

## 7. 回归验证与回滚预案
- 放行前必须补测或修复的清单
- 发布/量产后监控指标与回滚触发条件
"""


def _compute_coverage_metrics(
    coverage_items: Sequence[dict[str, Any]],
    defects: Sequence[dict[str, Any]],
) -> dict[str, int]:
    passed = sum(1 for c in coverage_items if c.get("status") == "passed")
    failed = sum(1 for c in coverage_items if c.get("status") == "failed")
    partial = sum(1 for c in coverage_items if c.get("status") == "partial")
    not_tested = sum(1 for c in coverage_items if c.get("status") == "not_tested")
    p0 = sum(1 for d in defects if d.get("severity") == "P0")
    p1 = sum(1 for d in defects if d.get("severity") == "P1")
    p2 = sum(1 for d in defects if d.get("severity") == "P2")
    return {
        "total_items": len(coverage_items),
        "passed": passed,
        "failed": failed,
        "partial": partial,
        "not_tested": not_tested,
        "p0_defects": p0,
        "p1_defects": p1,
        "p2_defects": p2,
    }


def _infer_verdict(
    raw_verdict: str | None,
    metrics: dict[str, int],
) -> str:
    cleaned = (raw_verdict or "").strip().lower()
    if cleaned in _VALID_VERDICTS:
        return cleaned
    if metrics.get("p0_defects", 0) > 0 or metrics.get("failed", 0) > 0:
        return "no_go"
    if metrics.get("p1_defects", 0) > 0 or metrics.get("not_tested", 0) > 0 or metrics.get("partial", 0) > 0:
        return "conditional_go"
    return "go"


class TestAssistantService:
    """Orchestrates Stage-4 coverage/gap analysis, integration test report drafting, chat, and confirmation."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        stage_workflow_repo: StageWorkflowRepository,
        requirement_repo: RequirementAssistantRepository,
        design_repo: DesignAssistantRepository,
        dev_repo: DevAssistantRepository,
        repo: TestAssistantRepository,
        git: GitProvider | None = None,
        llm: LlmClient | None = None,
        clock: Clock = now_utc,
    ) -> None:
        self._uow_factory = uow_factory
        self._stage_repo = stage_workflow_repo
        self._req_repo = requirement_repo
        self._design_repo = design_repo
        self._dev_repo = dev_repo
        self._repo = repo
        self._git = git
        self._llm = llm
        self._clock = clock

    # --------------------------------------------------------- helpers

    def _require_engineer(self, auth: AuthContext, action: str) -> None:
        if not is_engineer(auth):
            raise PermissionDeniedError(message=f"{action} requires engineer or admin role")

    def _require_llm(self) -> LlmClient:
        if self._llm is None or not self._llm.available:
            raise ServiceUnavailableError(
                message="外部大模型未启用或未配置 API Key，请先配置模型后再使用 AI 测试报告工作台。"
            )
        return self._llm

    def _load_project_and_test_stage(self, project_id: str) -> tuple[Any, Any, Any | None]:
        project = self._stage_repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        template = self._stage_repo.get_template(project.template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        test_stage = next(
            (st for st in template.stages if st.stage_key == "integration-testing"),
            template.stages[-1] if template.stages else None,
        )
        return project, template, test_stage

    def _load_upstream_bundle(self, project_id: str) -> dict[str, Any]:
        req_docs = self._req_repo.list_documents(project_id)
        req_doc = next((d for d in req_docs if d.status == "confirmed"), req_docs[0] if req_docs else None)

        des_docs = self._design_repo.list_documents(project_id)
        des_doc = next((d for d in des_docs if d.status == "confirmed"), des_docs[0] if des_docs else None)

        dev_sess = self._dev_repo.get_session(project_id)
        dev_tasks = list(dev_sess.tasks) if dev_sess else []
        dev_done = sum(1 for t in dev_tasks if t.get("status") == "done")
        dev_notes_lines = [
            f"- [{t.get('status')}] [{t.get('module')}] {t.get('title')}"
            + (f"（备注/踩坑：{t.get('notes')}）" if str(t.get("notes") or "").strip() else "")
            for t in dev_tasks
        ]

        return {
            "requirement": {
                "source": ("confirmed" if req_doc and req_doc.status == "confirmed" else ("draft" if req_doc else "none")),
                "title": req_doc.title if req_doc else "",
                "version_no": req_doc.version_no if req_doc else None,
                "content_markdown": req_doc.content_markdown if req_doc else "",
            },
            "design": {
                "source": ("confirmed" if des_doc and des_doc.status == "confirmed" else ("draft" if des_doc else "none")),
                "title": des_doc.title if des_doc else "",
                "version_no": des_doc.version_no if des_doc else None,
                "content_markdown": des_doc.content_markdown if des_doc else "",
            },
            "dev": {
                "total_tasks": len(dev_tasks),
                "done_tasks": dev_done,
                "notes_count": sum(1 for t in dev_tasks if str(t.get("notes") or "").strip()),
                "summary_text": "\n".join(dev_notes_lines),
            },
        }

    def _load_stage_resources(self, stage_id: str | None) -> list[dict[str, Any]]:
        if not stage_id:
            return []
        bindings = self._stage_repo.list_stage_bindings(stage_id)
        if not bindings:
            return []
        out: list[dict[str, Any]] = []
        with self._uow_factory() as uow:
            for b in bindings:
                res = uow.resources.get(b.resource_id)
                ver = uow.versions.get(b.resource_version_id)
                if res is None or ver is None:
                    continue
                body = ""
                if self._git is not None:
                    try:
                        body = self._git.read_resource_file(
                            ResourceKind(res.kind.value), res.slug, ver.entrypoint
                        )
                    except Exception:  # noqa: BLE001
                        body = ""
                out.append(
                    {
                        "resource_id": res.public_id,
                        "version_id": ver.public_id,
                        "kind": res.kind.value,
                        "slug": res.slug,
                        "name": ver.name,
                        "description": ver.description,
                        "note": b.note,
                        "body": body[:5000],
                        "body_excerpt": body[:240],
                    }
                )
            uow.commit()
        return out

    def _load_history_candidates(
        self, *, project_id: str, query_text: str, limit: int = 8
    ) -> list[dict[str, Any]]:
        confirmed = self._repo.list_confirmed_documents(exclude_project_id=project_id, limit=30)
        scored: list[tuple[float, TestDocumentRecord]] = []
        for doc in confirmed:
            score = _relevance_score(
                query_text,
                f"{doc.project_name}\n{doc.title}\n{doc.content_markdown[:3000]}",
            )
            scored.append((score, doc))
        scored.sort(key=lambda pair: (pair[0], pair[1].confirmed_at or pair[1].created_at), reverse=True)
        out: list[dict[str, Any]] = []
        for score, doc in scored[:limit]:
            item = doc.to_dict(include_content=False)
            item["relevance_score"] = score
            item["excerpt"] = doc.content_markdown[:240].replace("\n", " ").strip()
            out.append(item)
        return out

    def _get_or_blank_session(self, project_id: str, actor_id: str = "system") -> TestSessionRecord:
        existing = self._repo.get_session(project_id)
        if existing is not None:
            return existing
        now = self._clock()
        return TestSessionRecord(
            public_id=new_ulid(),
            project_id=project_id,
            raw_test_input="",
            environment_notes="",
            attachments=(),
            selected_resource_ids=(),
            selected_history_doc_ids=(),
            analysis_summary="",
            verdict_recommendation="pending",
            coverage_items=(),
            defects=(),
            followups=(),
            followup_answers={},
            last_model_used=None,
            updated_by=actor_id,
            created_at=now,
            updated_at=now,
        )

    def _assemble_raw_test_data(self, session: TestSessionRecord) -> str:
        parts: list[str] = []
        if session.raw_test_input.strip():
            parts.append(session.raw_test_input.strip())
        for att in session.attachments:
            if att.get("role", "input") == "input" and att.get("content"):
                parts.append(f"上传的实测数据文件（{att.get('filename', 'data')}）：\n{str(att['content'])[:8000]}")
        return "\n\n".join(parts).strip()

    def _assemble_reference_context(
        self,
        *,
        test_stage_id: str | None,
        session: TestSessionRecord,
    ) -> tuple[str, str, dict[str, Any]]:
        stage_resources = self._load_stage_resources(test_stage_id)
        if session.selected_resource_ids:
            chosen = set(session.selected_resource_ids)
            active_resources = [r for r in stage_resources if r["resource_id"] in chosen]
        else:
            active_resources = stage_resources

        stage_blocks: list[str] = []
        used_resources: list[dict[str, str]] = []
        for res in active_resources[:4]:
            used_resources.append(
                {"resource_id": res["resource_id"], "name": res["name"], "kind": res["kind"]}
            )
            stage_blocks.append(
                f"### 阶段 4 测试规范资源：[{res['kind']}] {res['name']} ({res['slug']})\n"
                f"说明：{res['description']}\n"
                f"内容：\n{res['body'][:2200]}"
            )

        used_history: list[dict[str, Any]] = []
        history_blocks: list[str] = []
        for doc_id in session.selected_history_doc_ids[:3]:
            doc = self._repo.get_document(doc_id)
            if doc is not None and doc.status == "confirmed":
                used_history.append(
                    {
                        "doc_id": doc.public_id,
                        "project_name": doc.project_name,
                        "title": doc.title,
                        "version_no": doc.version_no,
                    }
                )
                history_blocks.append(
                    f"### 过往同类项目测试报告参考：{doc.project_name} - {doc.title} (v{doc.version_no})\n"
                    f"{doc.content_markdown[:2500]}"
                )

        extra_refs = [a for a in session.attachments if a.get("role") == "reference" and a.get("content")]
        for ref in extra_refs[:3]:
            history_blocks.append(f"### 临时参考文件：{ref['filename']}\n{str(ref['content'])[:2500]}")

        stage_ctx = "\n\n".join(stage_blocks) if stage_blocks else "（使用通用集成测试验收规范）"
        history_ctx = "\n\n".join(history_blocks) if history_blocks else "（暂无选定的历史测试报告参考）"
        source_summary = {
            "stage_resources": used_resources,
            "history_documents": used_history,
            "reference_attachments": [a["filename"] for a in extra_refs],
        }
        return stage_ctx, history_ctx, source_summary

    def _audit(
        self,
        *,
        auth: AuthContext,
        action: str,
        entity_id: str,
        summary: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> None:
        try:
            with self._uow_factory() as uow:
                AuditWriter(uow, self._clock).record(
                    actor=auth.actor,
                    action=action,
                    outcome="succeeded",
                    entity_type="project_test",
                    entity_public_id=entity_id,
                    correlation_id=correlation_id,
                    request_id=request_id,
                    reason_summary=summary,
                )
                uow.commit()
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------- public API

    def parse_uploaded_file(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        filename: str,
        content_base64: str,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "uploading test data files")
        self._load_project_and_test_stage(project_id)
        try:
            raw_bytes = base64.b64decode(content_base64, validate=True)
        except Exception as error:
            raise ValidationError(message="文件内容 Base64 解码失败") from error
        text = extract_text_from_upload(filename, raw_bytes)
        return {"filename": filename.strip(), "char_count": len(text), "content": text}

    def get_workspace(self, project_id: str) -> dict[str, Any]:
        project, _, test_stage = self._load_project_and_test_stage(project_id)
        session = self._get_or_blank_session(project_id)
        upstream = self._load_upstream_bundle(project_id)
        stage_resources = self._load_stage_resources(test_stage.public_id if test_stage else None)

        query_seed = "\n".join(
            filter(
                None,
                [
                    project.name,
                    project.description,
                    session.raw_test_input[:1000],
                    upstream["requirement"]["content_markdown"][:600],
                    upstream["design"]["content_markdown"][:600],
                ],
            )
        )
        history_docs = self._load_history_candidates(project_id=project_id, query_text=query_seed)
        documents = self._repo.list_documents(project_id)
        confirmed_doc = next((d for d in documents if d.status == "confirmed"), None)
        messages = self._repo.list_messages(project_id, limit=50)

        effective_res_ids = (
            list(session.selected_resource_ids)
            if session.selected_resource_ids
            else [r["resource_id"] for r in stage_resources]
        )
        effective_hist_ids = (
            list(session.selected_history_doc_ids)
            if session.selected_history_doc_ids
            else [h["doc_id"] for h in history_docs[:2]]
        )

        return {
            "project": project.to_dict(),
            "llm_available": bool(self._llm is not None and self._llm.available),
            "upstream_summary": {
                "requirement_source": upstream["requirement"]["source"],
                "requirement_version": upstream["requirement"]["version_no"],
                "design_source": upstream["design"]["source"],
                "design_version": upstream["design"]["version_no"],
                "dev_done_tasks": upstream["dev"]["done_tasks"],
                "dev_total_tasks": upstream["dev"]["total_tasks"],
                "dev_notes_count": upstream["dev"]["notes_count"],
            },
            "metrics": _compute_coverage_metrics(session.coverage_items, session.defects),
            "session": {
                **session.to_dict(),
                "selected_resource_ids": effective_res_ids,
                "selected_history_doc_ids": effective_hist_ids,
            },
            "available_stage_resources": [
                {k: v for k, v in r.items() if k != "body"} for r in stage_resources
            ],
            "available_history_docs": history_docs,
            "documents": [d.to_dict(include_content=True) for d in documents],
            "confirmed_document": confirmed_doc.to_dict(include_content=True) if confirmed_doc else None,
            "messages": [m.to_dict() for m in messages],
        }

    def save_input(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        raw_test_input: str | None = None,
        environment_notes: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        selected_history_doc_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving test data input")
        self._load_project_and_test_stage(project_id)
        prev = self._get_or_blank_session(project_id, auth.actor.subject_id)
        clean_attachments = tuple(
            {
                "filename": str(a.get("filename") or "test-data.txt")[:200],
                "role": str(a.get("role") or "input"),
                "content": str(a.get("content") or "")[:60_000],
                "char_count": len(str(a.get("content") or "")),
            }
            for a in (attachments if attachments is not None else prev.attachments)
        )
        updated = TestSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            raw_test_input=raw_test_input if raw_test_input is not None else prev.raw_test_input,
            environment_notes=environment_notes if environment_notes is not None else prev.environment_notes,
            attachments=clean_attachments,
            selected_resource_ids=tuple(
                selected_resource_ids if selected_resource_ids is not None else prev.selected_resource_ids
            ),
            selected_history_doc_ids=tuple(
                selected_history_doc_ids if selected_history_doc_ids is not None else prev.selected_history_doc_ids
            ),
            analysis_summary=prev.analysis_summary,
            verdict_recommendation=prev.verdict_recommendation,
            coverage_items=prev.coverage_items,
            defects=prev.defects,
            followups=prev.followups,
            followup_answers=prev.followup_answers,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def analyze_results(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        raw_test_input: str | None = None,
        environment_notes: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        selected_history_doc_ids: Sequence[str] | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Step 1 -> Step 2: Audit raw test results against Stages 1-3 for coverage, defects, and missing data."""

        self._require_engineer(auth, "analyzing integration test results")
        llm = self._require_llm()
        project, _, test_stage = self._load_project_and_test_stage(project_id)
        if any(
            v is not None
            for v in (raw_test_input, environment_notes, attachments, selected_resource_ids, selected_history_doc_ids)
        ):
            self.save_input(
                auth=auth,
                project_id=project_id,
                raw_test_input=raw_test_input,
                environment_notes=environment_notes,
                attachments=attachments,
                selected_resource_ids=selected_resource_ids,
                selected_history_doc_ids=selected_history_doc_ids,
            )

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        raw_data = self._assemble_raw_test_data(session)
        if not raw_data:
            raise ValidationError(message="请先用自然语言描述测试结果，或上传测试日志/数据文件。")

        upstream = self._load_upstream_bundle(project_id)
        stage_ctx, history_ctx, _ = self._assemble_reference_context(
            test_stage_id=test_stage.public_id if test_stage else None,
            session=session,
        )

        system_prompt = (
            "你是一名严谨的资深测试架构师与质量门禁负责人（测试报告生成 Agent）。\n"
            "请对照上游需求验收标准、系统设计关键指标、开发阶段踩坑备注以及过往同类项目测试经验，审查工程师提交的自然语言测试结果与实测数据，"
            "严格返回一个合法 JSON 对象（不要输出额外文本）：\n"
            "{\n"
            '  "analysis_summary": "1~2 句话给出整体实测评价与准出判断理由",\n'
            '  "verdict_recommendation": "go | conditional_go | no_go",\n'
            '  "coverage_items": [\n'
            "    {\n"
            '      "id": "tcov-1",\n'
            '      "item": "核心验收要求或关键指标（≤35字）",\n'
            '      "source": "需求 | 系统设计 | 开发踩坑",\n'
            '      "status": "passed | failed | partial | not_tested",\n'
            '      "evidence": "用户提交的对应实测数据或写‘暂无实测数据’（≤45字）",\n'
            '      "note": "判定说明或漏测提醒（≤45字）"\n'
            "    }\n"
            "  ],\n"
            '  "defects": [\n'
            "    {\n"
            '      "id": "def-1",\n'
            '      "severity": "P0 | P1 | P2",\n'
            '      "title": "缺陷或风险标题（≤28字）",\n'
            '      "detail": "实测表现与影响（≤50字）",\n'
            '      "suggestion": "修复或规避建议（≤50字）"\n'
            "    }\n"
            "  ],\n"
            '  "followups": [\n'
            "    {\n"
            '      "id": "fup-1",\n'
            '      "topic": "待补充参数或漏测确认项（≤28字）",\n'
            '      "question": "具体要向工程师确认什么（≤55字）",\n'
            '      "default_note": "若本期暂不补测时的默认风险备注（≤40字）",\n'
            '      "severity": "high | medium | low"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "要求：\n"
            "1. coverage_items 覆盖 5~9 条关键需求/设计/开发踩坑验收项，忠实区分 passed / failed / partial / not_tested。\n"
            "2. 严格依据用户实际提交的测试数据判定，绝不凭空编造未提供的测试通过数据。\n"
            "3. followups 输出 2~5 条最有价值的补测或缺失环境/版本/样本量追问；全部使用中文，确保 JSON 完整闭合。"
        )
        user_prompt = (
            f"=== 项目信息 ===\n名称：{project.name}\n简介：{project.description or '无'}\n\n"
            f"=== 工程师提交的自然语言测试结果与实测数据 ===\n{raw_data[:10000]}\n\n"
            f"=== 测试环境 / 版本说明 ===\n{session.environment_notes[:2000] or '（未单独填写）'}\n\n"
            f"=== 阶段 1 需求规格 ===\n{upstream['requirement']['content_markdown'][:4500] or '（无）'}\n\n"
            f"=== 阶段 2 系统设计 ===\n{upstream['design']['content_markdown'][:4500] or '（无）'}\n\n"
            f"=== 阶段 3 开发进度与踩坑备注 ===\n{upstream['dev']['summary_text'][:2500] or '（无）'}\n\n"
            f"=== 阶段 4 团队测试规范 ===\n{stage_ctx[:2000]}\n\n"
            f"=== 过往同类项目测试报告参考 ===\n{history_ctx[:2000]}"
        )

        try:
            result = llm.chat(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                json_mode=True,
                max_tokens=4096,
            )
        except LlmUnavailable as error:
            raise ServiceUnavailableError(message="大模型当前不可用，请检查配置。") from error
        except LlmError as error:
            raise ServiceUnavailableError(message=f"核对测试数据失败（{error.reason}），请稍后重试。") from error

        parsed = _extract_json_object(result.text)
        summary = str(parsed.get("analysis_summary") or "已完成测试数据覆盖核对与异常识别。").strip()

        clean_cov: list[dict[str, Any]] = []
        for idx, item in enumerate(parsed.get("coverage_items") or [], start=1):
            if not isinstance(item, dict):
                continue
            st = str(item.get("status") or "not_tested").strip().lower()
            if st not in _VALID_COV_STATUSES:
                st = "not_tested"
            clean_cov.append(
                {
                    "id": str(item.get("id") or f"tcov-{idx}"),
                    "item": str(item.get("item") or f"验收项 {idx}"),
                    "source": str(item.get("source") or "需求"),
                    "status": st,
                    "evidence": str(item.get("evidence") or ""),
                    "note": str(item.get("note") or ""),
                }
            )

        clean_defects: list[dict[str, Any]] = []
        for idx, item in enumerate(parsed.get("defects") or [], start=1):
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity") or "P1").strip().upper()
            if sev not in ("P0", "P1", "P2"):
                sev = "P1"
            clean_defects.append(
                {
                    "id": str(item.get("id") or f"def-{idx}"),
                    "severity": sev,
                    "title": str(item.get("title") or f"缺陷 {idx}"),
                    "detail": str(item.get("detail") or ""),
                    "suggestion": str(item.get("suggestion") or ""),
                }
            )

        clean_followups: list[dict[str, Any]] = []
        for idx, item in enumerate(parsed.get("followups") or [], start=1):
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity") or "medium").strip().lower()
            if sev not in ("high", "medium", "low"):
                sev = "medium"
            clean_followups.append(
                {
                    "id": str(item.get("id") or f"fup-{idx}"),
                    "topic": str(item.get("topic") or f"补充项 {idx}"),
                    "question": str(item.get("question") or ""),
                    "default_note": str(item.get("default_note") or "本期暂未覆盖，纳入后续回归计划"),
                    "severity": sev,
                }
            )

        metrics = _compute_coverage_metrics(clean_cov, clean_defects)
        verdict = _infer_verdict(parsed.get("verdict_recommendation"), metrics)

        saved = TestSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            raw_test_input=session.raw_test_input,
            environment_notes=session.environment_notes,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            selected_history_doc_ids=session.selected_history_doc_ids,
            analysis_summary=summary,
            verdict_recommendation=verdict,
            coverage_items=tuple(clean_cov),
            defects=tuple(clean_defects),
            followups=tuple(clean_followups),
            followup_answers=session.followup_answers,
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="testing.analyze_results",
            entity_id=project_id,
            summary=f"Analyzed integration test results for {project.name}: verdict={verdict}, coverage={len(clean_cov)}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_workspace(project_id)

    def save_answers(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        followup_answers: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving test followup answers")
        self._load_project_and_test_stage(project_id)
        prev = self._get_or_blank_session(project_id, auth.actor.subject_id)
        merged = dict(prev.followup_answers)
        for key, val in followup_answers.items():
            if isinstance(val, dict):
                merged[str(key)] = {
                    "answer": str(val.get("answer") or "").strip(),
                    "deferred": bool(val.get("deferred", False)),
                }
            else:
                merged[str(key)] = {"answer": str(val or "").strip(), "deferred": False}
        updated = TestSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            raw_test_input=prev.raw_test_input,
            environment_notes=prev.environment_notes,
            attachments=prev.attachments,
            selected_resource_ids=prev.selected_resource_ids,
            selected_history_doc_ids=prev.selected_history_doc_ids,
            analysis_summary=prev.analysis_summary,
            verdict_recommendation=prev.verdict_recommendation,
            coverage_items=prev.coverage_items,
            defects=prev.defects,
            followups=prev.followups,
            followup_answers=merged,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def generate_report(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        title: str | None = None,
        verdict_override: str | None = None,
        extra_instruction: str = "",
        raw_test_input: str | None = None,
        environment_notes: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        selected_history_doc_ids: Sequence[str] | None = None,
        followup_answers: dict[str, Any] | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate structured Markdown Integration Test Acceptance Report (works after Step 2 or directly)."""

        self._require_engineer(auth, "generating integration test report")
        llm = self._require_llm()
        project, _, test_stage = self._load_project_and_test_stage(project_id)
        if any(
            v is not None
            for v in (raw_test_input, environment_notes, attachments, selected_resource_ids, selected_history_doc_ids)
        ):
            self.save_input(
                auth=auth,
                project_id=project_id,
                raw_test_input=raw_test_input,
                environment_notes=environment_notes,
                attachments=attachments,
                selected_resource_ids=selected_resource_ids,
                selected_history_doc_ids=selected_history_doc_ids,
            )
        if followup_answers is not None:
            self.save_answers(auth=auth, project_id=project_id, followup_answers=followup_answers)

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        raw_data = self._assemble_raw_test_data(session)
        if not raw_data:
            raise ValidationError(message="请先输入自然语言测试结果或上传测试数据文件，再生成验收报告。")

        upstream = self._load_upstream_bundle(project_id)
        stage_ctx, history_ctx, source_summary = self._assemble_reference_context(
            test_stage_id=test_stage.public_id if test_stage else None,
            session=session,
        )

        metrics = _compute_coverage_metrics(session.coverage_items, session.defects)
        verdict = _infer_verdict(verdict_override or session.verdict_recommendation, metrics)
        verdict_label = {
            "go": "建议放行（Go）",
            "conditional_go": "有条件放行（Conditional Go）",
            "no_go": "建议拦截（No-Go）",
        }[verdict]

        cov_lines = [
            f"- [{c.get('status')}] {c.get('item')}（来源：{c.get('source')}）| 证据：{c.get('evidence')} | 说明：{c.get('note')}"
            for c in session.coverage_items
        ]
        defect_lines = [
            f"- [{d.get('severity')}] {d.get('title')}：{d.get('detail')} → 建议：{d.get('suggestion')}"
            for d in session.defects
        ]
        fup_lines = []
        for f in session.followups:
            ans = session.followup_answers.get(str(f.get("id")), {})
            text_ans = str(ans.get("answer") or "").strip() if isinstance(ans, dict) else ""
            deferred = bool(ans.get("deferred")) if isinstance(ans, dict) else False
            if text_ans and not deferred:
                fup_lines.append(f"- 【已补充】{f.get('topic')}：{text_ans}")
            else:
                fup_lines.append(f"- 【暂不测/已知风险】{f.get('topic')}：{f.get('default_note')}")

        doc_title = (title or "").strip() or f"{project.name} · 集成测试验收报告"
        skeleton = DEFAULT_TEST_REPORT_TEMPLATE.replace("{project_name}", project.name)

        system_prompt = (
            "你是一名资深测试架构师，正在根据工程师提交的真实测试数据与前序研发文档，撰写正式、客观、可直接用于评审/结项的《集成测试验收报告》（Markdown）。\n"
            "写作要求：\n"
            "1. **绝对忠于实测数据**：所有通过率、测量值、日志现象与失败项必须来自工程师提交的数据和补充说明，绝不编造虚假数据；未测项必须诚实标注为「未覆盖/暂不测」。\n"
            "2. 报告必须包含 1 个语法完全规范的 ```mermaid 饼图代码块（使用 `pie showData`），准确展示本次验收覆盖情况（仅列出数量 > 0 的分类，标签用英文双引号包裹，例如 `\"已通过\" : 6`），确保前端 mermaid.js 一次渲染成功。\n"
            "3. 严格使用清晰 Markdown 表格呈现「需求与设计指标覆盖核对表」与「遗留缺陷及风险清单（P0/P1/P2）」。\n"
            "4. 直接输出干净的 Markdown 报告正文，不要用外层代码块包裹整篇报告。"
        )
        user_prompt = (
            f"=== 报告标题 ===\n{doc_title}\n\n"
            f"=== 当前综合准出结论 ===\n{verdict_label}\n\n"
            f"=== 工程师提交的自然语言测试结果与实测数据 ===\n{raw_data[:10000]}\n\n"
            f"=== 测试环境 / 版本说明 ===\n{session.environment_notes[:2000] or '（见测试数据）'}\n\n"
            f"=== 覆盖核对结果 ===\n" + ("\n".join(cov_lines) if cov_lines else "（直接生成模式：请基于实测数据与上游需求自动整理覆盖表）") + "\n\n"
            f"=== 已识别缺陷 ===\n" + ("\n".join(defect_lines) if defect_lines else "（无显式缺陷记录，请从实测数据中提炼）") + "\n\n"
            f"=== 工程师补充说明与暂不测声明 ===\n" + ("\n".join(fup_lines) if fup_lines else "（无）") + "\n\n"
            f"=== 上游需求规格 ===\n{upstream['requirement']['content_markdown'][:4000] or '（无）'}\n\n"
            f"=== 上游系统设计 ===\n{upstream['design']['content_markdown'][:4000] or '（无）'}\n\n"
            f"=== 上游开发进度与踩坑备注 ===\n{upstream['dev']['summary_text'][:2000] or '（无）'}\n\n"
            f"=== 报告结构骨架 ===\n{skeleton}\n\n"
            f"=== 阶段 4 测试规范 ===\n{stage_ctx[:2000]}\n\n"
            f"=== 过往同类项目测试报告参考 ===\n{history_ctx[:2500]}\n\n"
            + (f"=== 额外要求 ===\n{extra_instruction.strip()}\n" if extra_instruction.strip() else "")
        )

        try:
            result = llm.chat(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                json_mode=False,
                max_tokens=6000,
            )
        except LlmUnavailable as error:
            raise ServiceUnavailableError(message="大模型当前不可用，请检查配置。") from error
        except LlmError as error:
            raise ServiceUnavailableError(message=f"生成验收报告失败（{error.reason}），请稍后重试。") from error

        markdown = (result.text or "").strip()
        if not markdown:
            raise ServiceUnavailableError(message="大模型返回了空报告，请重试。")

        source_summary["model_used"] = result.model
        doc = self._repo.create_document(
            TestDocumentRecord(
                public_id=new_ulid(),
                project_id=project_id,
                project_name=project.name,
                version_no=1,
                title=doc_title,
                verdict=verdict,
                status="draft",
                content_markdown=markdown,
                metrics_summary=metrics,
                source_summary=source_summary,
                note="AI 基于实测数据与全链路研发上下文生成验收报告",
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
                confirmed_by=None,
                confirmed_at=None,
            )
        )
        self._audit(
            auth=auth,
            action="testing.generate_report",
            entity_id=doc.public_id,
            summary=f"Generated integration test report v{doc.version_no} ({verdict}) for {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["latest_document"] = doc.to_dict(include_content=True)
        return ws

    def save_document(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        title: str,
        content_markdown: str,
        verdict: str | None = None,
        note: str = "人工修订",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving integration test report")
        project, _, _ = self._load_project_and_test_stage(project_id)
        clean_md = (content_markdown or "").strip()
        if not clean_md:
            raise ValidationError(message="测试报告内容不能为空。")
        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        metrics = _compute_coverage_metrics(session.coverage_items, session.defects)
        resolved_verdict = _infer_verdict(verdict or session.verdict_recommendation, metrics)

        doc = self._repo.create_document(
            TestDocumentRecord(
                public_id=new_ulid(),
                project_id=project_id,
                project_name=project.name,
                version_no=1,
                title=(title or "").strip() or f"{project.name} · 集成测试验收报告",
                verdict=resolved_verdict,
                status="draft",
                content_markdown=clean_md,
                metrics_summary=metrics,
                source_summary={"origin": "manual_edit"},
                note=(note or "人工修订").strip()[:1000],
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
                confirmed_by=None,
                confirmed_at=None,
            )
        )
        self._audit(
            auth=auth,
            action="testing.save_document",
            entity_id=doc.public_id,
            summary=f"Saved integration test report v{doc.version_no} for {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["latest_document"] = doc.to_dict(include_content=True)
        return ws

    def confirm_document(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        doc_id: str,
        complete_project: bool = False,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "confirming integration test report")
        project, _, _ = self._load_project_and_test_stage(project_id)
        confirmed = self._repo.confirm_document(
            project_id,
            doc_id,
            confirmed_by=auth.actor.subject_id,
            confirmed_at=self._clock(),
        )
        if complete_project and project.status != "completed":
            self._stage_repo.update_project_stage(
                project_id,
                current_stage_id=project.current_stage_id,
                status="completed",
                updated_at=self._clock(),
            )
        self._audit(
            auth=auth,
            action="testing.confirm_document",
            entity_id=confirmed.public_id,
            summary=(
                f"Confirmed integration test report v{confirmed.version_no} for {project.name}"
                + (" (project marked completed)" if complete_project else "")
            ),
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["confirmed_document"] = confirmed.to_dict(include_content=True)
        return ws

    def chat(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        message: str,
        current_markdown: str | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Plain-text context-aware side chat with optional `<<<UPDATED_DRAFT>>>` report patch."""

        self._require_engineer(auth, "chatting with test report assistant")
        llm = self._require_llm()
        project, _, _ = self._load_project_and_test_stage(project_id)
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValidationError(message="请输入想讨论的问题或补充的测试数据。")

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        upstream = self._load_upstream_bundle(project_id)
        raw_data = self._assemble_raw_test_data(session)
        docs = self._repo.list_documents(project_id)
        latest_doc_md = (
            current_markdown.strip()
            if (isinstance(current_markdown, str) and current_markdown.strip())
            else (docs[0].content_markdown if docs else "")
        )
        history_msgs = self._repo.list_messages(project_id, limit=12)

        user_record = self._repo.append_message(
            TestMessageRecord(
                public_id=new_ulid(),
                project_id=project_id,
                role="user",
                content=clean_msg,
                suggested_markdown=None,
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
            )
        )

        system_prompt = (
            "你是嵌入在 SuperCoder「标准研发流程 · 集成测试」工作台侧边的 AI 测试报告与排障搭档。\n"
            "你实时共享当前项目的需求定稿、系统设计定稿、开发进度与踩坑备注、实测数据以及最新验收报告。\n"
            "回复规范：\n"
            "1. 直接用自然、清晰、严谨的中文回答（禁止返回 JSON 格式）。\n"
            "2. 只有当用户明确要求「把补充测试数据写进报告 / 修改报告章节并更新」时，先简述修改要点，再用以下标记包裹完整的新版 Markdown 验收报告：\n"
            "<<<UPDATED_DRAFT>>>\n"
            "（此处放完整的新版 Markdown 集成测试验收报告）\n"
            "<<<END_UPDATED_DRAFT>>>\n"
            "3. 纯排障讨论或问答时不要输出上述标记。\n\n"
            f"【当前项目】{project.name}（{project.description or '无简介'}）\n"
            f"【上游需求摘要】\n{upstream['requirement']['content_markdown'][:2500] or '（无）'}\n\n"
            f"【系统设计摘要】\n{upstream['design']['content_markdown'][:2500] or '（无）'}\n\n"
            f"【开发进度与踩坑】\n{upstream['dev']['summary_text'][:1500] or '（无）'}\n\n"
            f"【原始实测数据】\n{raw_data[:3000] or '（无）'}\n\n"
            f"【当前测试验收报告】\n{latest_doc_md[:5000] or '（尚未生成）'}"
        )

        llm_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for prev in history_msgs[-10:]:
            if not prev.content or not prev.content.strip():
                continue
            llm_messages.append({"role": prev.role, "content": prev.content[:1500]})
        llm_messages.append({"role": "user", "content": clean_msg})

        try:
            result = llm.chat(llm_messages, json_mode=False, max_tokens=6000)
        except LlmUnavailable as error:
            raise ServiceUnavailableError(message="大模型当前不可用，请检查配置。") from error
        except LlmError as error:
            raise ServiceUnavailableError(message=f"对话调用失败（{error.reason}），请稍后重试。") from error

        raw_text = (result.text or "").strip()
        suggested_md: str | None = None
        reply_text = raw_text
        start_marker = "<<<UPDATED_DRAFT>>>"
        end_marker = "<<<END_UPDATED_DRAFT>>>"
        if start_marker in raw_text:
            before, after = raw_text.split(start_marker, 1)
            if end_marker in after:
                draft_part, tail = after.split(end_marker, 1)
                reply_text = (before.strip() + ("\n\n" + tail.strip() if tail.strip() else "")).strip()
            else:
                draft_part = after
                reply_text = before.strip()
            cleaned_draft = draft_part.strip()
            if cleaned_draft:
                suggested_md = cleaned_draft
                if not reply_text:
                    reply_text = "已整理出新版集成测试验收报告，点击下方「应用到报告」即可同步。"

        if not reply_text:
            reply_text = "抱歉，这次模型返回了空响应，请重新发送或换个问法试试。"

        assistant_record = self._repo.append_message(
            TestMessageRecord(
                public_id=new_ulid(),
                project_id=project_id,
                role="assistant",
                content=reply_text,
                suggested_markdown=suggested_md,
                created_by=result.model,
                created_at=self._clock(),
            )
        )
        self._audit(
            auth=auth,
            action="testing.chat",
            entity_id=assistant_record.public_id,
            summary=f"Testing report side-chat turn on project {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["last_turn"] = {
            "user": user_record.to_dict(),
            "assistant": assistant_record.to_dict(),
        }
        return ws
