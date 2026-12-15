"""Application service for the Stage-2 System Design AI Workbench.

Three-step structured workflow + context-aware plain-text side chat:
  1. Upstream requirement (auto-loaded from Stage 1 confirmed/draft doc, or
     pasted/uploaded manually) + technical constraints + references.
  2. Architecture & technology option analysis (`analyze_options`): AI identifies
     3~6 key decisions with trade-offs and recommended choices for engineers to confirm.
  3. System Design Document generation (`generate_design`) with standard Mermaid
     diagrams, structured Design Review (`review_design`: requirement coverage +
     P0/P1/P2 findings), one-click revision (`revise_design`), revision history,
     confirmation, and cross-project confirmed-design history recall.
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
from ..repositories.sql_design_assistant import (
    DesignAssistantRepository,
    DesignDocumentRecord,
    DesignMessageRecord,
    DesignSessionRecord,
)
from ..repositories.sql_requirement_assistant import RequirementAssistantRepository
from ..repositories.sql_stage_workflows import StageWorkflowRepository
from .helpers import AuditWriter, Clock, now_utc
from .requirement_assistant import _extract_json_object, _relevance_score

__all__ = ["DEFAULT_DESIGN_TEMPLATE", "DesignAssistantService"]

DEFAULT_DESIGN_TEMPLATE = """# {project_name} · 系统设计说明书

## 1. 设计目标与约束
- 核心业务与技术目标
- 关键运行环境、平台或硬件约束
- 非设计范围与边界前提

## 2. 总体架构设计
（请给出模块/分层架构说明，并使用 ```mermaid 块绘制 `flowchart TD` 总体架构图，节点文字包含括号或特殊字符时用双引号包裹）

## 3. 关键技术选型与决策记录
| 决策项 | 选定方案 | 核心理由与权衡 |
| --- | --- | --- |

## 4. 核心流程与状态机设计
（请使用 ```mermaid 块绘制核心 `stateDiagram-v2` 状态机或 `sequenceDiagram` 时序图，并说明触发条件与异常处理）

## 5. 数据结构与存储 / 分区设计
- 核心实体、字段/帧结构或存储布局
- 持久化、缓存、容量预算或版本演进策略

## 6. 接口与协议契约
- 对外/模块间接口、通信协议、鉴权与错误码约定
- 幂等性、重试与降级策略

## 7. 异常容错、安全与可观测性
- 故障恢复、边界保护、安全校验与审计日志
- 监控指标、告警与排查手段

## 8. 需求追踪与待确认风险
- 核心需求与设计章节的对应关系
- 尚未敲定的技术风险与后续验证计划
"""


class DesignAssistantService:
    """Orchestrates Stage-2 option analysis, design drafting, review, revision, and chat."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        stage_workflow_repo: StageWorkflowRepository,
        requirement_repo: RequirementAssistantRepository,
        repo: DesignAssistantRepository,
        git: GitProvider | None = None,
        llm: LlmClient | None = None,
        clock: Clock = now_utc,
    ) -> None:
        self._uow_factory = uow_factory
        self._stage_repo = stage_workflow_repo
        self._req_repo = requirement_repo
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
                message="外部大模型未启用或未配置 API Key，请先配置模型后再使用 AI 系统设计功能。"
            )
        return self._llm

    def _load_project_and_design_stage(self, project_id: str) -> tuple[Any, Any, Any | None]:
        project = self._stage_repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        template = self._stage_repo.get_template(project.template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        design_stage = next(
            (st for st in template.stages if st.stage_key == "system-design"),
            template.stages[1] if len(template.stages) > 1 else (template.stages[0] if template.stages else None),
        )
        return project, template, design_stage

    def _resolve_upstream_requirement(self, project_id: str) -> dict[str, Any]:
        docs = self._req_repo.list_documents(project_id)
        confirmed = next((d for d in docs if d.status == "confirmed"), None)
        if confirmed is not None:
            return {
                "source": "confirmed",
                "doc_id": confirmed.public_id,
                "title": confirmed.title,
                "version_no": confirmed.version_no,
                "content_markdown": confirmed.content_markdown,
            }
        if docs:
            latest = docs[0]
            return {
                "source": "draft",
                "doc_id": latest.public_id,
                "title": latest.title,
                "version_no": latest.version_no,
                "content_markdown": latest.content_markdown,
            }
        req_sess = self._req_repo.get_session(project_id)
        if req_sess and req_sess.raw_input.strip():
            return {
                "source": "raw_input",
                "doc_id": None,
                "title": "阶段 1 原始需求",
                "version_no": None,
                "content_markdown": req_sess.raw_input.strip(),
            }
        return {
            "source": "none",
            "doc_id": None,
            "title": "",
            "version_no": None,
            "content_markdown": "",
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
                        "body": body[:6000],
                        "body_excerpt": body[:240],
                    }
                )
            uow.commit()
        return out

    def _load_history_candidates(
        self, *, project_id: str, query_text: str, limit: int = 8
    ) -> list[dict[str, Any]]:
        confirmed = self._repo.list_confirmed_documents(exclude_project_id=project_id, limit=30)
        scored: list[tuple[float, DesignDocumentRecord]] = []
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

    def _get_or_blank_session(self, project_id: str, actor_id: str = "system") -> DesignSessionRecord:
        existing = self._repo.get_session(project_id)
        if existing is not None:
            return existing
        now = self._clock()
        return DesignSessionRecord(
            public_id=new_ulid(),
            project_id=project_id,
            requirement_override="",
            constraints_input="",
            attachments=(),
            selected_resource_ids=(),
            selected_history_doc_ids=(),
            analysis_summary="",
            decisions=(),
            selected_decisions={},
            review_summary="",
            coverage_items=(),
            review_findings=(),
            last_model_used=None,
            updated_by=actor_id,
            created_at=now,
            updated_at=now,
        )

    def _effective_requirement_text(self, project_id: str, session: DesignSessionRecord) -> str:
        if session.requirement_override.strip():
            return session.requirement_override.strip()
        upstream = self._resolve_upstream_requirement(project_id)
        parts: list[str] = []
        if upstream["content_markdown"]:
            parts.append(upstream["content_markdown"])
        for att in session.attachments:
            if att.get("role", "input") == "input" and att.get("content"):
                parts.append(f"附加输入文件（{att['filename']}）：\n{str(att['content'])[:8000]}")
        return "\n\n".join(parts).strip()

    def _assemble_reference_context(
        self,
        *,
        design_stage_id: str | None,
        session: DesignSessionRecord,
    ) -> tuple[str, str, dict[str, Any]]:
        stage_resources = self._load_stage_resources(design_stage_id)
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
                f"### 阶段资源：[{res['kind']}] {res['name']} ({res['slug']})\n"
                f"说明：{res['description']}\n"
                f"内容：\n{res['body'][:2500]}"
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
                    f"### 过往项目系统设计参考：{doc.project_name} - {doc.title} (v{doc.version_no})\n"
                    f"{doc.content_markdown[:2500]}"
                )

        extra_refs = [a for a in session.attachments if a.get("role") == "reference" and a.get("content")]
        for ref in extra_refs[:3]:
            history_blocks.append(f"### 临时参考文件：{ref['filename']}\n{str(ref['content'])[:2500]}")

        stage_ctx = "\n\n".join(stage_blocks) if stage_blocks else "（使用通用系统设计骨架与通用工程风险维度）"
        history_ctx = "\n\n".join(history_blocks) if history_blocks else "（暂无选定的历史系统设计参考）"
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
                    entity_type="project_design",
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
        self._require_engineer(auth, "uploading design files")
        self._load_project_and_design_stage(project_id)
        try:
            raw_bytes = base64.b64decode(content_base64, validate=True)
        except Exception as error:
            raise ValidationError(message="文件内容 Base64 解码失败") from error
        text = extract_text_from_upload(filename, raw_bytes)
        return {"filename": filename.strip(), "char_count": len(text), "content": text}

    def get_workspace(self, project_id: str) -> dict[str, Any]:
        project, _, design_stage = self._load_project_and_design_stage(project_id)
        session = self._get_or_blank_session(project_id)
        upstream = self._resolve_upstream_requirement(project_id)
        stage_resources = self._load_stage_resources(design_stage.public_id if design_stage else None)
        query_seed = "\n".join(
            filter(
                None,
                [
                    project.name,
                    project.description,
                    session.requirement_override[:1000] or upstream["content_markdown"][:1000],
                    session.constraints_input[:500],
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
            "upstream_requirement": upstream,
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
        requirement_override: str | None = None,
        constraints_input: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        selected_history_doc_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving system design input")
        self._load_project_and_design_stage(project_id)
        prev = self._get_or_blank_session(project_id, auth.actor.subject_id)
        clean_attachments = tuple(
            {
                "filename": str(a.get("filename") or "attachment.txt")[:200],
                "role": str(a.get("role") or "input"),
                "content": str(a.get("content") or "")[:60_000],
                "char_count": len(str(a.get("content") or "")),
            }
            for a in (attachments if attachments is not None else prev.attachments)
        )
        updated = DesignSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            requirement_override=(
                requirement_override if requirement_override is not None else prev.requirement_override
            ),
            constraints_input=(
                constraints_input if constraints_input is not None else prev.constraints_input
            ),
            attachments=clean_attachments,
            selected_resource_ids=tuple(
                selected_resource_ids if selected_resource_ids is not None else prev.selected_resource_ids
            ),
            selected_history_doc_ids=tuple(
                selected_history_doc_ids
                if selected_history_doc_ids is not None
                else prev.selected_history_doc_ids
            ),
            analysis_summary=prev.analysis_summary,
            decisions=prev.decisions,
            selected_decisions=prev.selected_decisions,
            review_summary=prev.review_summary,
            coverage_items=prev.coverage_items,
            review_findings=prev.review_findings,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def analyze_options(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        requirement_override: str | None = None,
        constraints_input: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        selected_history_doc_ids: Sequence[str] | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Step 1 -> Step 2: Identify 3~6 key architectural & technical decisions with trade-offs."""

        self._require_engineer(auth, "analyzing system design options")
        llm = self._require_llm()
        project, _, design_stage = self._load_project_and_design_stage(project_id)
        if any(
            v is not None
            for v in (
                requirement_override,
                constraints_input,
                attachments,
                selected_resource_ids,
                selected_history_doc_ids,
            )
        ):
            self.save_input(
                auth=auth,
                project_id=project_id,
                requirement_override=requirement_override,
                constraints_input=constraints_input,
                attachments=attachments,
                selected_resource_ids=selected_resource_ids,
                selected_history_doc_ids=selected_history_doc_ids,
            )

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        req_text = self._effective_requirement_text(project_id, session)
        if not req_text:
            raise ValidationError(message="请先在阶段 1 完成需求分析，或在当前页面粘贴/导入需求说明。")

        stage_ctx, history_ctx, _ = self._assemble_reference_context(
            design_stage_id=design_stage.public_id if design_stage else None,
            session=session,
        )

        system_prompt = (
            "你是一名资深系统架构师，负责在研发第二阶段（系统设计）帮工程师提炼最关键的架构与技术选型决策点。\n"
            "请根据需求内容自适应判断项目形态（如后端服务、Web 应用、嵌入式固件、端云一体 IoT 等），"
            "严格返回一个合法 JSON 对象（不要输出额外文本）：\n"
            "{\n"
            '  "summary": "用 1~2 句话概括该系统的核心架构挑战与设计重点",\n'
            '  "decisions": [\n'
            "    {\n"
            '      "id": "dec-1",\n'
            '      "topic": "决策主题（如：离线数据存储方案 / 幂等与并发控制 / 通信协议选型）",\n'
            '      "context": "为什么要做这个决定（≤45字）",\n'
            '      "severity": "high | medium | low",\n'
            '      "default_choice": "推荐选定的方案名称",\n'
            '      "options": [\n'
            '        {"label": "方案A", "pros": "优点（≤35字）", "cons": "缺点（≤35字）", "recommended": true},\n'
            '        {"label": "方案B", "pros": "优点（≤35字）", "cons": "缺点（≤35字）", "recommended": false}\n'
            "      ]\n"
            "    }\n"
            "  ]\n"
            "}\n"
            "要求：\n"
            "1. 输出 3~6 个真正影响系统质量与返工风险的关键决策点，每个决策点给 2~3 个具体方案。\n"
            "2. 所有字段表述精炼专业，全部使用中文，确保 JSON 完整闭合。"
        )
        user_prompt = (
            f"=== 项目信息 ===\n名称：{project.name}\n简介：{project.description or '无'}\n\n"
            f"=== 上游需求说明（数据） ===\n{req_text[:10000]}\n\n"
            f"=== 技术栈 / 硬件 / 现有约束（数据） ===\n{session.constraints_input[:3000] or '（未额外指定）'}\n\n"
            f"=== 阶段 2 团队设计规范参考（数据） ===\n{stage_ctx[:3000]}\n\n"
            f"=== 过往同类项目设计参考（数据） ===\n{history_ctx[:3000]}"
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
            raise ServiceUnavailableError(message=f"架构选型分析失败（{error.reason}），请稍后重试。") from error

        parsed = _extract_json_object(result.text)
        summary = str(parsed.get("summary") or "已完成关键架构与技术选型识别。").strip()
        raw_decisions = parsed.get("decisions") if isinstance(parsed.get("decisions"), list) else []

        clean_decisions: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_decisions, start=1):
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity") or "medium").lower()
            if sev not in ("high", "medium", "low"):
                sev = "medium"
            raw_opts = item.get("options") if isinstance(item.get("options"), list) else []
            opts: list[dict[str, Any]] = []
            for o in raw_opts[:4]:
                if isinstance(o, dict) and str(o.get("label") or "").strip():
                    opts.append(
                        {
                            "label": str(o.get("label")).strip(),
                            "pros": str(o.get("pros") or "").strip(),
                            "cons": str(o.get("cons") or "").strip(),
                            "recommended": bool(o.get("recommended", False)),
                        }
                    )
            default_choice = str(item.get("default_choice") or "").strip()
            if not default_choice and opts:
                rec = next((o for o in opts if o["recommended"]), opts[0])
                default_choice = rec["label"]
            clean_decisions.append(
                {
                    "id": str(item.get("id") or f"dec-{idx}"),
                    "topic": str(item.get("topic") or f"架构决策 {idx}"),
                    "context": str(item.get("context") or ""),
                    "severity": sev,
                    "default_choice": default_choice,
                    "options": opts,
                }
            )

        # Pre-populate default selections for any newly discovered decisions
        merged_selections = dict(session.selected_decisions)
        for dec in clean_decisions:
            if dec["id"] not in merged_selections:
                merged_selections[dec["id"]] = {
                    "choice": dec["default_choice"],
                    "rationale": "",
                    "deferred": False,
                }

        saved = DesignSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            requirement_override=session.requirement_override,
            constraints_input=session.constraints_input,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            selected_history_doc_ids=session.selected_history_doc_ids,
            analysis_summary=summary,
            decisions=tuple(clean_decisions),
            selected_decisions=merged_selections,
            review_summary=session.review_summary,
            coverage_items=session.coverage_items,
            review_findings=session.review_findings,
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="design.analyze_options",
            entity_id=project_id,
            summary=f"Analyzed {len(clean_decisions)} architecture decisions for {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_workspace(project_id)

    def save_decisions(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        selected_decisions: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving architecture decisions")
        self._load_project_and_design_stage(project_id)
        prev = self._get_or_blank_session(project_id, auth.actor.subject_id)
        merged = dict(prev.selected_decisions)
        for key, val in selected_decisions.items():
            if isinstance(val, dict):
                merged[str(key)] = {
                    "choice": str(val.get("choice") or "").strip(),
                    "rationale": str(val.get("rationale") or "").strip(),
                    "deferred": bool(val.get("deferred", False)),
                }
            else:
                merged[str(key)] = {"choice": str(val or "").strip(), "rationale": "", "deferred": False}
        updated = DesignSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            requirement_override=prev.requirement_override,
            constraints_input=prev.constraints_input,
            attachments=prev.attachments,
            selected_resource_ids=prev.selected_resource_ids,
            selected_history_doc_ids=prev.selected_history_doc_ids,
            analysis_summary=prev.analysis_summary,
            decisions=prev.decisions,
            selected_decisions=merged,
            review_summary=prev.review_summary,
            coverage_items=prev.coverage_items,
            review_findings=prev.review_findings,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def generate_design(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        title: str | None = None,
        extra_instruction: str = "",
        selected_decisions: dict[str, Any] | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Step 2 -> Step 3: Generate complete System Design Markdown with Mermaid diagrams."""

        self._require_engineer(auth, "generating system design document")
        llm = self._require_llm()
        project, _, design_stage = self._load_project_and_design_stage(project_id)
        if selected_decisions is not None:
            self.save_decisions(auth=auth, project_id=project_id, selected_decisions=selected_decisions)

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        req_text = self._effective_requirement_text(project_id, session)
        if not req_text:
            raise ValidationError(message="请先提供需求说明，再生成系统设计初稿。")

        stage_ctx, history_ctx, source_summary = self._assemble_reference_context(
            design_stage_id=design_stage.public_id if design_stage else None,
            session=session,
        )

        decision_lines: list[str] = []
        for dec in session.decisions:
            sel = session.selected_decisions.get(str(dec.get("id")), {})
            choice = str(sel.get("choice") or "").strip() if isinstance(sel, dict) else ""
            rationale = str(sel.get("rationale") or "").strip() if isinstance(sel, dict) else ""
            deferred = bool(sel.get("deferred")) if isinstance(sel, dict) else False
            if choice and not deferred:
                extra = f"（补充：{rationale}）" if rationale else ""
                decision_lines.append(f"- 【已拍板】{dec.get('topic')} → {choice}{extra}")
            else:
                decision_lines.append(
                    f"- 【暂定】{dec.get('topic')} → 建议默认：{dec.get('default_choice')}"
                )

        doc_title = (title or "").strip() or f"{project.name} · 系统设计说明书"
        skeleton = DEFAULT_DESIGN_TEMPLATE.replace("{project_name}", project.name)

        system_prompt = (
            "你是一名资深系统架构师，负责产出清晰、可落地、可直接指导开发的《系统设计说明书》（Markdown）。\n"
            "写作要求：\n"
            "1. 根据需求与约束自适应展开设计细节（若是后端/Web 系统则落到模块、API 与库表；若是嵌入式/IoT 固件则落到任务调度、外设总线、Flash/OTA 分区、功耗与看门狗）。\n"
            "2. 严格遵守用户已拍板的选型决策；标记【暂定】的决策先按推荐方案落稿并在末尾风险章节注明待验证点。\n"
            "3. 至少包含 2 个语法严谨的 ```mermaid 代码块（如总体架构 `flowchart TD` + 核心状态机 `stateDiagram-v2` 或时序图 `sequenceDiagram`）。"
            "Mermaid 节点文字中如含括号、冒号、斜杠等特殊字符，务必用英文双引号包裹，例如 `A[\"采集模块 (STM32)\"]`，确保前端 mermaid.js 一次渲染成功。\n"
            "4. 直接输出干净的 Markdown 文档正文，不要用代码块包裹整篇文档。"
        )
        user_prompt = (
            f"=== 目标文档标题 ===\n{doc_title}\n\n"
            f"=== 上游需求规格 ===\n{req_text[:10000]}\n\n"
            f"=== 技术栈 / 硬件 / 现有约束 ===\n{session.constraints_input[:3000] or '（无额外指定）'}\n\n"
            f"=== 已拍板的技术选型 ===\n"
            + ("\n".join(decision_lines) if decision_lines else "（尚未显式选型，请给出合理推荐并说明理由）")
            + f"\n\n=== 通用系统设计骨架 ===\n{skeleton}\n\n"
            f"=== 阶段 2 团队规范/模板资源 ===\n{stage_ctx[:3500]}\n\n"
            f"=== 过往同类项目系统设计参考 ===\n{history_ctx[:4000]}\n\n"
            + (f"=== 用户额外要求 ===\n{extra_instruction.strip()}\n" if extra_instruction.strip() else "")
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
            raise ServiceUnavailableError(message=f"生成系统设计初稿失败（{error.reason}），请稍后重试。") from error

        markdown = (result.text or "").strip()
        if not markdown:
            raise ServiceUnavailableError(message="大模型返回了空的设计文档，请重试。")

        source_summary["model_used"] = result.model
        doc = self._repo.create_document(
            DesignDocumentRecord(
                public_id=new_ulid(),
                project_id=project_id,
                project_name=project.name,
                version_no=1,
                title=doc_title,
                status="draft",
                content_markdown=markdown,
                source_summary=source_summary,
                note="AI 基于需求、选型结论与历史设计参考生成初稿",
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
                confirmed_by=None,
                confirmed_at=None,
            )
        )
        self._audit(
            auth=auth,
            action="design.generate_draft",
            entity_id=doc.public_id,
            summary=f"Generated system design v{doc.version_no} for {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["latest_document"] = doc.to_dict(include_content=True)
        return ws

    def review_design(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        content_markdown: str | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Run AI Design Review: requirement coverage matrix + P0/P1/P2 risk findings."""

        self._require_engineer(auth, "running system design review")
        llm = self._require_llm()
        project, _, design_stage = self._load_project_and_design_stage(project_id)
        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        docs = self._repo.list_documents(project_id)
        target_md = (
            content_markdown.strip()
            if (isinstance(content_markdown, str) and content_markdown.strip())
            else (docs[0].content_markdown if docs else "")
        )
        if not target_md:
            raise ValidationError(message="当前还没有可评审的系统设计文档，请先生成或粘贴设计稿。")

        req_text = self._effective_requirement_text(project_id, session)
        stage_ctx, _, _ = self._assemble_reference_context(
            design_stage_id=design_stage.public_id if design_stage else None,
            session=session,
        )

        system_prompt = (
            "你是一名严苛的首席架构师，正在主持系统设计评审（Design Review）。\n"
            "请对照上游需求和工程最佳实践审查设计稿，严格返回合法 JSON 对象（不要输出额外文本）：\n"
            "{\n"
            '  "review_summary": "1~2 句话总体评审结论",\n'
            '  "coverage_items": [\n'
            "    {\n"
            '      "id": "cov-1",\n'
            '      "requirement": "上游关键需求要点（≤35字）",\n'
            '      "status": "covered | partial | missing",\n'
            '      "design_ref": "设计稿对应章节或写‘未覆盖’",\n'
            '      "note": "覆盖核对说明（≤45字）"\n'
            "    }\n"
            "  ],\n"
            '  "findings": [\n'
            "    {\n"
            '      "id": "rev-1",\n'
            '      "severity": "P0 | P1 | P2",\n'
            '      "category": "维度（如：一致性与幂等 / 安全鉴权 / 异常容错 / 存储与性能 / OTA与功耗）",\n'
            '      "title": "隐患标题（≤25字）",\n'
            '      "detail": "具体问题点（≤50字）",\n'
            '      "suggestion": "可直接落地的修改方案（≤55字）"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "要求：\n"
            "1. coverage_items 覆盖 5~8 条上游核心需求要点。\n"
            "2. findings 输出 3~7 条具体到当前设计稿的真实工程隐患（P0 阻断级、P1 重要建议、P2 优化项）。\n"
            "3. 简洁专业，全部使用中文，确保 JSON 完整闭合。"
        )
        user_prompt = (
            f"=== 上游需求规格 ===\n{req_text[:7000] or '（无上游需求，重点做通用架构与工程风险评审）'}\n\n"
            f"=== 阶段 2 团队评审规范资源 ===\n{stage_ctx[:3000]}\n\n"
            f"=== 待评审系统设计文档 ===\n{target_md[:12000]}"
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
            raise ServiceUnavailableError(message=f"AI 设计评审失败（{error.reason}），请稍后重试。") from error

        parsed = _extract_json_object(result.text)
        review_summary = str(parsed.get("review_summary") or "已完成系统设计评审。").strip()
        raw_cov = parsed.get("coverage_items") if isinstance(parsed.get("coverage_items"), list) else []
        raw_find = parsed.get("findings") if isinstance(parsed.get("findings"), list) else []

        clean_cov: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_cov, start=1):
            if not isinstance(item, dict):
                continue
            st = str(item.get("status") or "partial").lower()
            if st not in ("covered", "partial", "missing"):
                st = "partial"
            clean_cov.append(
                {
                    "id": str(item.get("id") or f"cov-{idx}"),
                    "requirement": str(item.get("requirement") or ""),
                    "status": st,
                    "design_ref": str(item.get("design_ref") or ""),
                    "note": str(item.get("note") or ""),
                }
            )

        clean_find: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_find, start=1):
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity") or "P1").upper()
            if sev not in ("P0", "P1", "P2"):
                sev = "P1"
            clean_find.append(
                {
                    "id": str(item.get("id") or f"rev-{idx}"),
                    "severity": sev,
                    "category": str(item.get("category") or "架构评审"),
                    "title": str(item.get("title") or f"评审项 {idx}"),
                    "detail": str(item.get("detail") or ""),
                    "suggestion": str(item.get("suggestion") or ""),
                }
            )

        saved = DesignSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            requirement_override=session.requirement_override,
            constraints_input=session.constraints_input,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            selected_history_doc_ids=session.selected_history_doc_ids,
            analysis_summary=session.analysis_summary,
            decisions=session.decisions,
            selected_decisions=session.selected_decisions,
            review_summary=review_summary,
            coverage_items=tuple(clean_cov),
            review_findings=tuple(clean_find),
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="design.review",
            entity_id=project_id,
            summary=f"Reviewed system design for {project.name}: {len(clean_cov)} coverage items, {len(clean_find)} findings",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_workspace(project_id)

    def revise_design(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        current_markdown: str | None = None,
        finding_ids: Sequence[str] | None = None,
        extra_instruction: str = "",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """One-click revision of the design doc applying selected review findings."""

        self._require_engineer(auth, "revising system design")
        llm = self._require_llm()
        project, _, _ = self._load_project_and_design_stage(project_id)
        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        docs = self._repo.list_documents(project_id)
        base_md = (
            current_markdown.strip()
            if (isinstance(current_markdown, str) and current_markdown.strip())
            else (docs[0].content_markdown if docs else "")
        )
        if not base_md:
            raise ValidationError(message="没有可修订的系统设计稿。")

        chosen_ids = set(finding_ids or [])
        target_findings = [
            f for f in session.review_findings if (not chosen_ids or f.get("id") in chosen_ids)
        ]
        gap_cov = [c for c in session.coverage_items if c.get("status") != "covered"]
        if not target_findings and not gap_cov and not extra_instruction.strip():
            raise ValidationError(message="请先运行评审或选择至少一条评审意见。")

        items_text = "\n".join(
            [
                f"- [{f.get('severity')}] {f.get('title')}：{f.get('detail')} → 改进方案：{f.get('suggestion')}"
                for f in target_findings
            ]
            + [
                f"- [需求未全覆盖] {c.get('requirement')}：{c.get('note')}"
                for c in gap_cov
            ]
        )

        system_prompt = (
            "你是一名资深系统架构师，请严格基于现有的《系统设计说明书》，逐条吸收并修复下方列出的评审意见和需求缺口，"
            "输出完整、干净的修订版 Markdown 设计文档（保留并完善 Mermaid 图表，确保 Mermaid 节点含特殊字符时用双引号包裹；不要用外层代码块包裹整篇文档）。"
        )
        user_prompt = (
            f"=== 需要吸收修复的评审意见 ===\n{items_text or '（见额外指令）'}\n\n"
            + (f"=== 用户补充要求 ===\n{extra_instruction.strip()}\n\n" if extra_instruction.strip() else "")
            + f"=== 当前系统设计稿 ===\n{base_md[:12000]}"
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
            raise ServiceUnavailableError(message=f"自动修订设计稿失败（{error.reason}），请稍后重试。") from error

        revised_md = (result.text or "").strip()
        if not revised_md:
            raise ServiceUnavailableError(message="大模型返回了空修订稿，请重试。")

        base_title = docs[0].title if docs else f"{project.name} · 系统设计说明书"
        doc = self._repo.create_document(
            DesignDocumentRecord(
                public_id=new_ulid(),
                project_id=project_id,
                project_name=project.name,
                version_no=1,
                title=base_title,
                status="draft",
                content_markdown=revised_md,
                source_summary={
                    "origin": "review_revision",
                    "addressed_finding_ids": [f.get("id") for f in target_findings],
                    "model_used": result.model,
                },
                note=f"按 {len(target_findings)} 条评审意见自动修订",
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
                confirmed_by=None,
                confirmed_at=None,
            )
        )
        self._audit(
            auth=auth,
            action="design.revise_from_review",
            entity_id=doc.public_id,
            summary=f"Revised system design to v{doc.version_no} addressing {len(target_findings)} findings",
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
        note: str = "人工修订",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving system design document")
        project, _, _ = self._load_project_and_design_stage(project_id)
        clean_md = (content_markdown or "").strip()
        if not clean_md:
            raise ValidationError(message="系统设计文档内容不能为空。")
        doc = self._repo.create_document(
            DesignDocumentRecord(
                public_id=new_ulid(),
                project_id=project_id,
                project_name=project.name,
                version_no=1,
                title=(title or "").strip() or f"{project.name} · 系统设计说明书",
                status="draft",
                content_markdown=clean_md,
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
            action="design.save_document",
            entity_id=doc.public_id,
            summary=f"Saved system design v{doc.version_no} for {project.name}",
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
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "confirming system design document")
        project, _, _ = self._load_project_and_design_stage(project_id)
        confirmed = self._repo.confirm_document(
            project_id,
            doc_id,
            confirmed_by=auth.actor.subject_id,
            confirmed_at=self._clock(),
        )
        self._audit(
            auth=auth,
            action="design.confirm_document",
            entity_id=confirmed.public_id,
            summary=f"Confirmed system design v{confirmed.version_no} for {project.name}",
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
        """Plain-text context-aware side chat with optional `<<<UPDATED_DRAFT>>>` patch."""

        self._require_engineer(auth, "chatting with system design assistant")
        llm = self._require_llm()
        project, _, _ = self._load_project_and_design_stage(project_id)
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValidationError(message="请输入想讨论的问题。")

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        req_text = self._effective_requirement_text(project_id, session)
        docs = self._repo.list_documents(project_id)
        latest_doc_md = (
            current_markdown.strip()
            if (isinstance(current_markdown, str) and current_markdown.strip())
            else (docs[0].content_markdown if docs else "")
        )
        history_msgs = self._repo.list_messages(project_id, limit=12)

        user_record = self._repo.append_message(
            DesignMessageRecord(
                public_id=new_ulid(),
                project_id=project_id,
                role="user",
                content=clean_msg,
                suggested_markdown=None,
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
            )
        )

        dec_summary = "\n".join(
            f"- {d.get('topic')}: {session.selected_decisions.get(str(d.get('id')), {}).get('choice', d.get('default_choice'))}"
            for d in session.decisions
        )
        find_summary = "\n".join(
            f"- [{f.get('severity')}] {f.get('title')}: {f.get('detail')}"
            for f in session.review_findings
        )
        system_prompt = (
            "你是嵌入在 SuperCoder「标准研发流程 · 系统设计」工作台侧边的 AI 架构设计搭档。\n"
            "你实时共享当前项目的上游需求、技术约束、架构选型、最新系统设计稿与评审意见。\n"
            "回复规范：\n"
            "1. 直接用自然、清晰、专业的中文正常回答（禁止返回 JSON 格式）。\n"
            "2. 只有当用户明确要求「更新设计稿 / 补充图表或章节并应用」时，先简述修改要点，再用以下标记包裹完整的新版 Markdown 设计文档：\n"
            "<<<UPDATED_DRAFT>>>\n"
            "（此处放完整的新版 Markdown 系统设计文档）\n"
            "<<<END_UPDATED_DRAFT>>>\n"
            "3. 纯讨论问答时不要输出上述标记。\n\n"
            f"【当前项目】{project.name}（{project.description or '无简介'}）\n"
            f"【上游需求摘要】\n{req_text[:3500] or '（暂未填写）'}\n\n"
            f"【技术约束】\n{session.constraints_input[:1500] or '（无）'}\n\n"
            f"【架构选型】\n{dec_summary or '（无）'}\n\n"
            f"【评审隐患】\n{find_summary or '（无）'}\n\n"
            f"【当前系统设计稿】\n{latest_doc_md[:5500] or '（尚未生成）'}"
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
                    reply_text = "已整理出新版系统设计稿，点击下方「应用到设计稿」即可同步。"

        if not reply_text:
            reply_text = "抱歉，这次模型返回了空响应，请重新发送或换个问法试试。"

        assistant_record = self._repo.append_message(
            DesignMessageRecord(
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
            action="design.chat",
            entity_id=assistant_record.public_id,
            summary=f"System design side-chat turn on project {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["last_turn"] = {
            "user": user_record.to_dict(),
            "assistant": assistant_record.to_dict(),
        }
        return ws
