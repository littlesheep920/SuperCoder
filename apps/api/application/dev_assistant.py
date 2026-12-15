"""Application service for the Stage-3 Development Implementation AI Workbench.

Focused, zero-bloat workflow designed to complement external coding agents
(Claude Code, Cursor, etc.) rather than replacing the engineer's IDE:
  1. Editable Progress Task Checklist (`generate_plan`, `save_tasks`):
     AI breaks down Stage-1 PRD + Stage-2 System Design (or standalone uploaded
     context) into ordered, editable development tasks with DoD & design refs.
  2. Per-Task External Agent Execution Brief (`generate_task_brief`):
     On demand, AI compiles a concise 600~1200 char high-density brief for a
     specific task by slicing relevant PRD/Design details + Stage-3 team
     Skill/Prompt resources + DoD, and caches it for instant reuse/copying.
  3. Experience-to-Asset Extraction (`extract_assets`, `create_draft_from_asset`):
     Scans Stage-3 task notes, side-chat Q&A, and extra pitfall notes to extract
     reusable cross-project Skill/Prompt/Tool candidates, then creates real
     managed `draft` resources via DraftCommitService (preserving the verify ->
     publish -> bind quality gate).
  4. Context-aware plain-text side chat (`chat`).
"""

from __future__ import annotations

import base64
import re
import time
from datetime import timezone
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
from ..repositories.sql_dev_assistant import (
    DevAssistantRepository,
    DevMessageRecord,
    DevSessionRecord,
)
from ..repositories.sql_requirement_assistant import RequirementAssistantRepository
from ..repositories.sql_stage_workflows import StageWorkflowRepository
from .draft_commit import DraftCommitService
from .helpers import AuditWriter, Clock, now_utc
from .requirement_assistant import _extract_json_object

__all__ = ["DevAssistantService"]

_VALID_STATUSES = ("todo", "in_progress", "done", "skipped")
_VALID_PRIORITIES = ("P0", "P1", "P2")
_VALID_ASSET_KINDS = ("skill", "prompt", "tool")
_ENTRYPOINT_MAP = {
    "skill": "SKILL.md",
    "prompt": "PROMPT.md",
    "tool": "tool.py",
}
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _sanitize_slug(raw: str, fallback_prefix: str = "dev-asset") -> str:
    cleaned = _SLUG_RE.sub("-", (raw or "").strip().lower()).strip("-")
    if len(cleaned) < 3 or not cleaned[0].isalnum():
        cleaned = f"{fallback_prefix}-{int(time.time()) % 100000}"
    return cleaned[:64].rstrip("-") or f"{fallback_prefix}-1"


def _compute_progress(tasks: Sequence[dict[str, Any]]) -> dict[str, int]:
    total = len(tasks)
    done = sum(1 for t in tasks if t.get("status") == "done")
    in_progress = sum(1 for t in tasks if t.get("status") == "in_progress")
    skipped = sum(1 for t in tasks if t.get("status") == "skipped")
    todo = total - done - in_progress - skipped
    notes_count = sum(1 for t in tasks if str(t.get("notes") or "").strip())
    return {
        "total": total,
        "done": done,
        "in_progress": in_progress,
        "todo": todo,
        "skipped": skipped,
        "notes_count": notes_count,
    }


def _normalize_task(raw: dict[str, Any], idx: int) -> dict[str, Any]:
    status = str(raw.get("status") or "todo").strip().lower()
    if status not in _VALID_STATUSES:
        status = "todo"
    priority = str(raw.get("priority") or "P1").strip().upper()
    if priority not in _VALID_PRIORITIES:
        priority = "P1"
    tid = str(raw.get("id") or f"task-{idx}").strip() or f"task-{idx}"
    return {
        "id": tid[:64],
        "module": str(raw.get("module") or "核心模块").strip()[:80],
        "title": str(raw.get("title") or f"开发任务 {idx}").strip()[:160],
        "description": str(raw.get("description") or "").strip()[:1500],
        "design_ref": str(raw.get("design_ref") or "").strip()[:160],
        "dod": str(raw.get("dod") or "").strip()[:800],
        "priority": priority,
        "status": status,
        "notes": str(raw.get("notes") or "").strip()[:4000],
        "agent_brief": str(raw.get("agent_brief") or "").strip()[:12000],
        "agent_brief_updated_at": raw.get("agent_brief_updated_at"),
    }


def _normalize_asset(raw: dict[str, Any], idx: int) -> dict[str, Any]:
    kind = str(raw.get("kind") or "skill").strip().lower()
    if kind not in _VALID_ASSET_KINDS:
        kind = "skill"
    raw_tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
    tags = []
    seen = set()
    for t in raw_tags[:10]:
        s = str(t or "").strip()[:60]
        if s and s not in seen:
            seen.add(s)
            tags.append(s)
    if not tags:
        tags = ["engineering", "implementation"]
    raw_cases = raw.get("eval_cases") if isinstance(raw.get("eval_cases"), list) else []
    eval_cases = [c for c in raw_cases[:5] if isinstance(c, dict)]
    return {
        "id": str(raw.get("id") or f"asset-{idx}").strip()[:64],
        "kind": kind,
        "slug": _sanitize_slug(str(raw.get("slug") or ""), f"eng-{kind}"),
        "name": str(raw.get("name") or f"开发经验资产 {idx}").strip()[:180],
        "description": str(raw.get("description") or "从项目开发实践中提炼的可复用工程资产").strip()[:1000],
        "tags": tags,
        "entrypoint": _ENTRYPOINT_MAP[kind],
        "body": str(raw.get("body") or "").strip()[:40000],
        "eval_cases": eval_cases,
        "source_rationale": str(raw.get("source_rationale") or "").strip()[:500],
        "created_resource_id": raw.get("created_resource_id"),
    }


class DevAssistantService:
    """Orchestrates Stage-3 development progress table, task agent briefs, asset extraction, and chat."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        stage_workflow_repo: StageWorkflowRepository,
        requirement_repo: RequirementAssistantRepository,
        design_repo: DesignAssistantRepository,
        repo: DevAssistantRepository,
        draft_commit: DraftCommitService | None = None,
        git: GitProvider | None = None,
        llm: LlmClient | None = None,
        clock: Clock = now_utc,
    ) -> None:
        self._uow_factory = uow_factory
        self._stage_repo = stage_workflow_repo
        self._req_repo = requirement_repo
        self._design_repo = design_repo
        self._repo = repo
        self._draft_commit = draft_commit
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
                message="外部大模型未启用或未配置 API Key，请先配置模型后再使用 AI 开发工作台功能。"
            )
        return self._llm

    def _load_project_and_dev_stage(self, project_id: str) -> tuple[Any, Any, Any | None]:
        project = self._stage_repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        template = self._stage_repo.get_template(project.template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        dev_stage = next(
            (st for st in template.stages if st.stage_key == "development"),
            template.stages[2] if len(template.stages) > 2 else (template.stages[-1] if template.stages else None),
        )
        return project, template, dev_stage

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
        return {"source": "none", "doc_id": None, "title": "", "version_no": None, "content_markdown": ""}

    def _resolve_upstream_design(self, project_id: str) -> dict[str, Any]:
        docs = self._design_repo.list_documents(project_id)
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
        return {"source": "none", "doc_id": None, "title": "", "version_no": None, "content_markdown": ""}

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

    def _get_or_blank_session(self, project_id: str, actor_id: str = "system") -> DevSessionRecord:
        existing = self._repo.get_session(project_id)
        if existing is not None:
            return existing
        now = self._clock()
        return DevSessionRecord(
            public_id=new_ulid(),
            project_id=project_id,
            context_override="",
            extra_notes="",
            attachments=(),
            selected_resource_ids=(),
            plan_summary="",
            tasks=(),
            extracted_assets=(),
            last_model_used=None,
            updated_by=actor_id,
            created_at=now,
            updated_at=now,
        )

    def _assemble_upstream_context(
        self,
        *,
        project_id: str,
        session: DevSessionRecord,
    ) -> tuple[str, str]:
        upstream_req = self._resolve_upstream_requirement(project_id)
        upstream_des = self._resolve_upstream_design(project_id)
        req_text = upstream_req["content_markdown"]
        des_text = upstream_des["content_markdown"]

        extra_parts: list[str] = []
        if session.context_override.strip():
            extra_parts.append(session.context_override.strip())
        for att in session.attachments:
            if att.get("content"):
                extra_parts.append(f"附加文档（{att.get('filename', 'file')}）：\n{str(att['content'])[:6000]}")
        extra_blob = "\n\n".join(extra_parts).strip()

        if extra_blob and not des_text:
            des_text = extra_blob
        elif extra_blob:
            des_text = f"{des_text}\n\n=== 工程师补充目标/约束 ===\n{extra_blob}"

        return req_text.strip(), des_text.strip()

    def _assemble_stage_resources_text(
        self,
        *,
        dev_stage_id: str | None,
        session: DevSessionRecord,
    ) -> str:
        stage_resources = self._load_stage_resources(dev_stage_id)
        if session.selected_resource_ids:
            chosen = set(session.selected_resource_ids)
            active = [r for r in stage_resources if r["resource_id"] in chosen]
        else:
            active = stage_resources
        if not active:
            return "（当前阶段未关联额外团队规范资源）"
        blocks: list[str] = []
        for res in active[:4]:
            blocks.append(
                f"### [{res['kind']}] {res['name']} ({res['slug']})\n"
                f"说明：{res['description']}\n"
                f"核心规范：\n{res['body'][:2200]}"
            )
        return "\n\n".join(blocks)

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
                    entity_type="project_dev",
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
        self._require_engineer(auth, "uploading development files")
        self._load_project_and_dev_stage(project_id)
        try:
            raw_bytes = base64.b64decode(content_base64, validate=True)
        except Exception as error:
            raise ValidationError(message="文件内容 Base64 解码失败") from error
        text = extract_text_from_upload(filename, raw_bytes)
        return {"filename": filename.strip(), "char_count": len(text), "content": text}

    def get_workspace(self, project_id: str) -> dict[str, Any]:
        project, _, dev_stage = self._load_project_and_dev_stage(project_id)
        session = self._get_or_blank_session(project_id)
        upstream_req = self._resolve_upstream_requirement(project_id)
        upstream_des = self._resolve_upstream_design(project_id)
        stage_resources = self._load_stage_resources(dev_stage.public_id if dev_stage else None)
        messages = self._repo.list_messages(project_id, limit=50)

        effective_res_ids = (
            list(session.selected_resource_ids)
            if session.selected_resource_ids
            else [r["resource_id"] for r in stage_resources]
        )

        return {
            "project": project.to_dict(),
            "llm_available": bool(self._llm is not None and self._llm.available),
            "draft_commit_available": self._draft_commit is not None,
            "upstream_requirement": upstream_req,
            "upstream_design": upstream_des,
            "progress_stats": _compute_progress(session.tasks),
            "session": {
                **session.to_dict(),
                "selected_resource_ids": effective_res_ids,
            },
            "available_stage_resources": [
                {k: v for k, v in r.items() if k != "body"} for r in stage_resources
            ],
            "messages": [m.to_dict() for m in messages],
        }

    def save_input(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        context_override: str | None = None,
        extra_notes: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self._require_engineer(auth, "saving development workspace input")
        self._load_project_and_dev_stage(project_id)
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
        updated = DevSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            context_override=context_override if context_override is not None else prev.context_override,
            extra_notes=extra_notes if extra_notes is not None else prev.extra_notes,
            attachments=clean_attachments,
            selected_resource_ids=tuple(
                selected_resource_ids if selected_resource_ids is not None else prev.selected_resource_ids
            ),
            plan_summary=prev.plan_summary,
            tasks=prev.tasks,
            extracted_assets=prev.extracted_assets,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def generate_plan(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        context_override: str | None = None,
        attachments: Sequence[dict[str, Any]] | None = None,
        selected_resource_ids: Sequence[str] | None = None,
        extra_instruction: str = "",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate an ordered, editable development task progress checklist."""

        self._require_engineer(auth, "generating development task plan")
        llm = self._require_llm()
        project, _, dev_stage = self._load_project_and_dev_stage(project_id)
        if any(v is not None for v in (context_override, attachments, selected_resource_ids)):
            self.save_input(
                auth=auth,
                project_id=project_id,
                context_override=context_override,
                attachments=attachments,
                selected_resource_ids=selected_resource_ids,
            )

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        req_text, des_text = self._assemble_upstream_context(project_id=project_id, session=session)
        if not req_text and not des_text:
            raise ValidationError(
                message="请先在阶段 1/2 完成需求或系统设计，或在当前页面补充开发目标说明。"
            )

        stage_res_text = self._assemble_stage_resources_text(
            dev_stage_id=dev_stage.public_id if dev_stage else None,
            session=session,
        )

        system_prompt = (
            "你是一名资深研发技术负责人，负责在「开发实现」阶段把需求与系统设计拆解成一份清晰、可执行、按先后依赖排序的《开发进度对照表》。\n"
            "注意：不要生成具体业务源代码，只拆解工程实现任务，方便工程师自己在本地 IDE / 外部编码 Agent 逐项推进。\n"
            "严格返回一个合法 JSON 对象（不要输出额外文本）：\n"
            "{\n"
            '  "plan_summary": "1~2 句话概括整体开发落地路线与先后依赖",\n'
            '  "tasks": [\n'
            "    {\n"
            '      "id": "task-1",\n'
            '      "module": "所属模块（如：存储层 / 核心状态机 / 通信上报 / OTA）",\n'
            '      "title": "具体可验收的开发任务标题（≤30字）",\n'
            '      "description": "本步核心要实现的内容与关键边界（≤65字）",\n'
            '      "design_ref": "对应的需求或设计章节（如：第 4 章状态机、第 5 章存储布局）",\n'
            '      "dod": "完成定义：做到什么算这一项过关（≤55字）",\n'
            '      "priority": "P0 | P1 | P2"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "要求：\n"
            "1. 输出 5~9 个粒度适中、按实施依赖顺序排列的任务（先基础设施/数据结构，再核心业务/状态机，再接口集成与容错）。\n"
            "2. 全部使用中文，字段精炼，确保 JSON 完整闭合。"
        )
        user_prompt = (
            f"=== 项目信息 ===\n名称：{project.name}\n简介：{project.description or '无'}\n\n"
            f"=== 阶段 1 需求规格 ===\n{req_text[:6000] or '（无）'}\n\n"
            f"=== 阶段 2 系统设计 / 开发目标 ===\n{des_text[:9000] or '（无）'}\n\n"
            f"=== 阶段 3 团队开发规范资源 ===\n{stage_res_text[:2500]}\n\n"
            + (f"=== 工程师额外要求 ===\n{extra_instruction.strip()}\n" if extra_instruction.strip() else "")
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
            raise ServiceUnavailableError(message=f"拆解开发进度表失败（{error.reason}），请稍后重试。") from error

        parsed = _extract_json_object(result.text)
        summary = str(parsed.get("plan_summary") or "已按系统设计拆解开发任务进度对照表。").strip()
        raw_tasks = parsed.get("tasks") if isinstance(parsed.get("tasks"), list) else []
        clean_tasks = [
            _normalize_task(item, idx)
            for idx, item in enumerate(raw_tasks[:15], start=1)
            if isinstance(item, dict)
        ]
        if not clean_tasks:
            raise ServiceUnavailableError(message="大模型未能解析出有效的任务清单，请重试。")

        saved = DevSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            context_override=session.context_override,
            extra_notes=session.extra_notes,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            plan_summary=summary,
            tasks=tuple(clean_tasks),
            extracted_assets=session.extracted_assets,
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="dev.generate_plan",
            entity_id=project_id,
            summary=f"Generated {len(clean_tasks)} development tasks for {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_workspace(project_id)

    def save_tasks(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        tasks: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Persist engineer's manual edits, status changes, notes, and ordering."""

        self._require_engineer(auth, "updating development tasks")
        self._load_project_and_dev_stage(project_id)
        prev = self._get_or_blank_session(project_id, auth.actor.subject_id)
        clean_tasks = [
            _normalize_task(item, idx)
            for idx, item in enumerate(tasks[:40], start=1)
            if isinstance(item, dict)
        ]
        updated = DevSessionRecord(
            public_id=prev.public_id,
            project_id=project_id,
            context_override=prev.context_override,
            extra_notes=prev.extra_notes,
            attachments=prev.attachments,
            selected_resource_ids=prev.selected_resource_ids,
            plan_summary=prev.plan_summary,
            tasks=tuple(clean_tasks),
            extracted_assets=prev.extracted_assets,
            last_model_used=prev.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=prev.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(updated)
        return self.get_workspace(project_id)

    def generate_task_brief(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        task_id: str,
        force_regenerate: bool = False,
        extra_instruction: str = "",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Compile and cache a concise external-agent execution brief for a single task."""

        self._require_engineer(auth, "generating external agent task brief")
        project, _, dev_stage = self._load_project_and_dev_stage(project_id)
        session = self._get_or_blank_session(project_id, auth.actor.subject_id)

        tasks_list = [dict(t) for t in session.tasks]
        target_idx = next((i for i, t in enumerate(tasks_list) if t.get("id") == task_id), None)
        if target_idx is None:
            raise NotFoundError("development task not found")

        target_task = tasks_list[target_idx]
        if target_task.get("agent_brief") and not force_regenerate and not extra_instruction.strip():
            ws = self.get_workspace(project_id)
            ws["task"] = target_task
            return ws

        llm = self._require_llm()
        req_text, des_text = self._assemble_upstream_context(project_id=project_id, session=session)
        stage_res_text = self._assemble_stage_resources_text(
            dev_stage_id=dev_stage.public_id if dev_stage else None,
            session=session,
        )

        sibling_summary = "\n".join(
            f"- [{t.get('status')}] {t.get('id')} ({t.get('module')}): {t.get('title')}"
            for t in tasks_list
        )

        system_prompt = (
            "你是一名资深工程架构师，正在把大型需求与系统设计文档裁剪成一份**高密度、可直接粘贴给本地外部编码 Agent（如 Claude Code / Cursor）执行的单任务指令包**。\n"
            "要求：\n"
            "1. 严禁输出冗长业务代码，而是输出清晰的 Markdown 执行指令（总长度控制在 600~1200 字），包含以下 5 个紧凑小节：\n"
            "   - `## 任务目标`（只聚焦本条任务要落地的模块与范围）\n"
            "   - `## 必须严格遵守的设计契约`（从上游需求与系统设计中精准摘出本任务涉及的字段、协议、状态机转换、幂等/并发/硬件约束）\n"
            "   - `## 团队编码规范与红线`（融合阶段 3 关联资源的关键规范；明确说明不要改动范围外模块）\n"
            "   - `## 边界与异常防坑`（列出本任务最容易写漏的边界条件与故障处理）\n"
            "   - `## 验收清单（DoD）`（3~6 条可验证的自测/单测检查项）\n"
            "2. 精准裁剪，剔除与本任务无关的设计章节；直接输出干净的 Markdown，不要外层代码块包裹。"
        )
        user_prompt = (
            f"=== 当前目标任务 ===\n"
            f"ID：{target_task.get('id')}\n"
            f"所属模块：{target_task.get('module')}\n"
            f"任务标题：{target_task.get('title')}\n"
            f"任务说明：{target_task.get('description')}\n"
            f"关联设计章节：{target_task.get('design_ref')}\n"
            f"完成定义（DoD）：{target_task.get('dod')}\n"
            f"工程师备注：{target_task.get('notes') or '无'}\n\n"
            f"=== 项目全部任务上下文（便于明确范围边界） ===\n{sibling_summary}\n\n"
            f"=== 阶段 1 需求规格 ===\n{req_text[:5000] or '（无）'}\n\n"
            f"=== 阶段 2 系统设计 ===\n{des_text[:8000] or '（无）'}\n\n"
            f"=== 阶段 3 团队编码规范资源 ===\n{stage_res_text[:2500]}\n\n"
            + (f"=== 本次补充指令 ===\n{extra_instruction.strip()}\n" if extra_instruction.strip() else "")
        )

        try:
            result = llm.chat(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                json_mode=False,
                max_tokens=3000,
            )
        except LlmUnavailable as error:
            raise ServiceUnavailableError(message="大模型当前不可用，请检查配置。") from error
        except LlmError as error:
            raise ServiceUnavailableError(message=f"生成任务指令包失败（{error.reason}），请稍后重试。") from error

        brief_md = (result.text or "").strip()
        if not brief_md:
            raise ServiceUnavailableError(message="大模型返回了空指令包，请重试。")

        now = self._clock()
        iso_now = now.astimezone(timezone.utc).isoformat() if now.tzinfo else now.replace(tzinfo=timezone.utc).isoformat()
        target_task["agent_brief"] = brief_md
        target_task["agent_brief_updated_at"] = iso_now
        tasks_list[target_idx] = target_task

        saved = DevSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            context_override=session.context_override,
            extra_notes=session.extra_notes,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            plan_summary=session.plan_summary,
            tasks=tuple(tasks_list),
            extracted_assets=session.extracted_assets,
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=now,
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="dev.generate_task_brief",
            entity_id=f"{project_id}:{task_id}",
            summary=f"Generated external-agent brief for task {task_id} in {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["task"] = target_task
        return ws

    def extract_assets(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        extra_notes: str | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Extract reusable cross-project Skill/Prompt/Tool candidates from dev notes & chat."""

        self._require_engineer(auth, "extracting reusable engineering assets")
        llm = self._require_llm()
        project, _, _ = self._load_project_and_dev_stage(project_id)
        if extra_notes is not None:
            self.save_input(auth=auth, project_id=project_id, extra_notes=extra_notes)

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        messages = self._repo.list_messages(project_id, limit=30)

        note_lines = [
            f"- [{t.get('module')}] {t.get('title')}：{t.get('notes')}"
            for t in session.tasks
            if str(t.get("notes") or "").strip()
        ]
        chat_lines = [
            f"[{m.role}] {m.content[:800]}"
            for m in messages[-16:]
            if m.content.strip()
        ]

        if not note_lines and not chat_lines and not session.extra_notes.strip():
            raise ValidationError(
                message="当前还没有可提炼的开发备注、踩坑笔记或排障对话记录，请先在进度表填写备注或在下方补充踩坑经验。"
            )

        system_prompt = (
            "你是研发知识资产提炼专家，负责从工程师在项目开发阶段留下的备注、排障对话和踩坑记录中，"
            "过滤掉一次性项目业务细节，抽提出**具备跨项目复用价值**的团队资产草稿（Skill 规范清单 / Prompt 提示词 / Tool 脚本）。\n"
            "严格返回合法 JSON 对象（不要输出额外文本）：\n"
            "{\n"
            '  "assets": [\n'
            "    {\n"
            '      "id": "asset-1",\n'
            '      "kind": "skill | prompt | tool",\n'
            '      "slug": "english-kebab-case-slug",\n'
            '      "name": "清晰的中文资产名称（≤30字）",\n'
            '      "description": "一句话说明适用场景与核心价值（≤80字）",\n'
            '      "tags": ["标签1", "标签2"],\n'
            '      "source_rationale": "从哪条开发经验提炼、为什么值得跨项目复用（≤60字）",\n'
            '      "body": "完整可直接使用的 Markdown 正文（Skill/Prompt）或纯标准库 Python 脚本（Tool），条理清晰、去除了具体项目敏感信息",\n'
            '      "eval_cases": [\n'
            '        {"name": "典型测试样例", "input": {"scenario": "测试场景输入"}, "expected_criteria": "输出必须覆盖的关键要点"}\n'
            "      ]\n"
            "    }\n"
            "  ]\n"
            "}\n"
            "要求：\n"
            "1. 宁缺毋滥，提炼 1~3 条最扎实、跨项目真能复用的高质量资产。\n"
            "2. slug 必须为全小写英文字母、数字和连字符（例如 stm32-stop2-dma-checklist）。\n"
            "3. 正文 body 要具体可执行（包含检查项、避坑规则或完整 Prompt 模板），确保 JSON 完整闭合。"
        )
        user_prompt = (
            f"=== 项目背景 ===\n名称：{project.name}\n简介：{project.description or '无'}\n\n"
            f"=== 进度表任务开发备注 ===\n"
            + ("\n".join(note_lines) if note_lines else "（无）")
            + "\n\n=== 工程师补充的踩坑/提示词记录 ===\n"
            + (session.extra_notes[:6000] if session.extra_notes.strip() else "（无）")
            + "\n\n=== 阶段 3 侧边排障对话摘录 ===\n"
            + ("\n".join(chat_lines)[:5000] if chat_lines else "（无）")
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
            raise ServiceUnavailableError(message=f"提炼可复用资产失败（{error.reason}），请稍后重试。") from error

        parsed = _extract_json_object(result.text)
        raw_assets = parsed.get("assets") if isinstance(parsed.get("assets"), list) else []
        clean_assets = [
            _normalize_asset(item, idx)
            for idx, item in enumerate(raw_assets[:5], start=1)
            if isinstance(item, dict) and str(item.get("body") or "").strip()
        ]
        if not clean_assets:
            raise ServiceUnavailableError(message="未能从当前记录中提炼出有效资产，请补充更具体的踩坑过程或提示词后重试。")

        saved = DevSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            context_override=session.context_override,
            extra_notes=session.extra_notes,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            plan_summary=session.plan_summary,
            tasks=session.tasks,
            extracted_assets=tuple(clean_assets),
            last_model_used=result.model,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="dev.extract_assets",
            entity_id=project_id,
            summary=f"Extracted {len(clean_assets)} reusable asset candidates from {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_workspace(project_id)

    def create_draft_from_asset(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        asset_id: str,
        overrides: dict[str, Any] | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Materialize an extracted asset candidate into a real managed `draft` resource."""

        self._require_engineer(auth, "creating resource draft from development asset")
        if self._draft_commit is None:
            raise ServiceUnavailableError(
                message="当前受管 Git 仓库处于只读模式，无法自动写入资源草稿。"
            )
        project, _, _ = self._load_project_and_dev_stage(project_id)
        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        assets_list = [dict(a) for a in session.extracted_assets]
        idx = next((i for i, a in enumerate(assets_list) if a.get("id") == asset_id), None)
        if idx is None:
            raise NotFoundError("extracted asset candidate not found")

        merged = dict(assets_list[idx])
        if overrides:
            for key in ("kind", "slug", "name", "description", "tags", "body", "eval_cases"):
                if overrides.get(key) is not None:
                    merged[key] = overrides[key]
        asset = _normalize_asset(merged, idx + 1)
        if not asset["body"].strip():
            raise ValidationError(message="资产正文内容不能为空。")

        kind = asset["kind"]
        slug = asset["slug"]
        # Ensure unique slug if an identical kind/slug already exists in catalog
        with self._uow_factory() as uow:
            existing = uow.resources.get_by_identity(ResourceKind(kind), slug)
            if existing is not None:
                slug = f"{slug[:54].rstrip('-')}-{int(time.time()) % 100000}"
            uow.commit()

        owner_team = _sanitize_slug(
            auth.actor.team_ids[0] if getattr(auth.actor, "team_ids", None) else "platform-eng",
            "platform-eng",
        )
        manifest: dict[str, Any] = {
            "schema_version": "1",
            "kind": kind,
            "slug": slug,
            "name": asset["name"],
            "version": "0.1.0",
            "description": asset["description"],
            "aliases": [],
            "tags": asset["tags"],
            "categories": ["engineering"],
            "runtimes": ["claude-code", "cursor"],
            "inputs": [
                {
                    "name": "context",
                    "type": "string",
                    "required": True,
                    "description": "开发场景或待处理输入",
                }
            ],
            "outputs": [
                {
                    "name": "result",
                    "type": "string",
                    "required": True,
                    "description": "规范检查结果或输出内容",
                }
            ],
            "permissions": [],
            "dependencies": [],
            "entrypoint": _ENTRYPOINT_MAP[kind],
            "status": "draft",
            "owner_team": owner_team,
        }
        if kind == "skill":
            manifest["skill"] = {
                "scenarios": [asset["description"][:200]],
                "constraints": ["结合目标项目代码与设计约束使用"],
            }
        elif kind == "prompt":
            manifest["prompt"] = {
                "prompt_type": "task",
                "variables": [
                    {
                        "name": "context",
                        "type": "string",
                        "required": True,
                        "description": "输入上下文",
                    }
                ],
                "models": ["deepseek-chat"],
            }
        elif kind == "tool":
            manifest["tool"] = {
                "execution_mode": "python",
                "parameters_schema": {"type": "object", "properties": {}},
                "returns_schema": {"type": "object", "properties": {}},
                "deterministic": True,
                "timeout_seconds": 30,
            }

        eval_cases = asset["eval_cases"] or None
        commit_res = self._draft_commit.commit(
            actor=auth.actor,
            manifest=manifest,
            reason=f"从标准研发流程项目「{project.name}」阶段 3 经验提炼入库",
            correlation_id=correlation_id,
            request_id=request_id,
            body=asset["body"],
            eval_cases=eval_cases,
        )

        asset["slug"] = slug
        asset["created_resource_id"] = commit_res.resource_id
        assets_list[idx] = asset
        saved = DevSessionRecord(
            public_id=session.public_id,
            project_id=project_id,
            context_override=session.context_override,
            extra_notes=session.extra_notes,
            attachments=session.attachments,
            selected_resource_ids=session.selected_resource_ids,
            plan_summary=session.plan_summary,
            tasks=session.tasks,
            extracted_assets=tuple(assets_list),
            last_model_used=session.last_model_used,
            updated_by=auth.actor.subject_id,
            created_at=session.created_at,
            updated_at=self._clock(),
        )
        self._repo.upsert_session(saved)
        self._audit(
            auth=auth,
            action="dev.create_draft_from_asset",
            entity_id=commit_res.resource_id,
            summary=f"Created draft resource {kind}/{slug} from Stage-3 experience in {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["created_resource"] = {
            "resource_id": commit_res.resource_id,
            "version_id": commit_res.version_id,
            "kind": commit_res.kind,
            "slug": commit_res.slug,
            "version": commit_res.version,
        }
        return ws

    def chat(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        message: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Plain-text context-aware side chat sharing PRD, Design, and Task Checklist."""

        self._require_engineer(auth, "chatting with development assistant")
        llm = self._require_llm()
        project, _, _ = self._load_project_and_dev_stage(project_id)
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValidationError(message="请输入想讨论的问题。")

        session = self._get_or_blank_session(project_id, auth.actor.subject_id)
        req_text, des_text = self._assemble_upstream_context(project_id=project_id, session=session)
        history_msgs = self._repo.list_messages(project_id, limit=12)

        user_record = self._repo.append_message(
            DevMessageRecord(
                public_id=new_ulid(),
                project_id=project_id,
                role="user",
                content=clean_msg,
                created_by=auth.actor.subject_id,
                created_at=self._clock(),
            )
        )

        task_summary = "\n".join(
            f"- [{t.get('status')}] {t.get('id')} ({t.get('module')}): {t.get('title')}"
            + (f" | 备注：{t.get('notes')[:120]}" if t.get("notes") else "")
            for t in session.tasks
        )

        system_prompt = (
            "你是嵌入在 SuperCoder「标准研发流程 · 开发实现」工作台侧边的 AI 工程开发搭档。\n"
            "你实时共享当前项目的上游需求定稿、系统设计定稿与当前开发进度对照表。\n"
            "回复规范：\n"
            "1. 直接用自然、清晰、务实的中文回答（禁止返回 JSON 格式）。\n"
            "2. 重点帮助工程师解决实现疑难、排错思路、方案权衡或评估某个实现微调是否影响原设计，不强行输出大段冗余样板代码。\n\n"
            f"【当前项目】{project.name}（{project.description or '无简介'}）\n"
            f"【上游需求摘要】\n{req_text[:3000] or '（无）'}\n\n"
            f"【系统设计摘要】\n{des_text[:4500] or '（无）'}\n\n"
            f"【当前开发进度对照表】\n{task_summary or '（尚未拆解）'}"
        )

        llm_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for prev in history_msgs[-10:]:
            if not prev.content or not prev.content.strip():
                continue
            llm_messages.append({"role": prev.role, "content": prev.content[:1500]})
        llm_messages.append({"role": "user", "content": clean_msg})

        try:
            result = llm.chat(llm_messages, json_mode=False, max_tokens=4000)
        except LlmUnavailable as error:
            raise ServiceUnavailableError(message="大模型当前不可用，请检查配置。") from error
        except LlmError as error:
            raise ServiceUnavailableError(message=f"对话调用失败（{error.reason}），请稍后重试。") from error

        reply_text = (result.text or "").strip() or "抱歉，这次模型返回了空响应，请重新发送或换个问法试试。"

        assistant_record = self._repo.append_message(
            DevMessageRecord(
                public_id=new_ulid(),
                project_id=project_id,
                role="assistant",
                content=reply_text,
                created_by=result.model,
                created_at=self._clock(),
            )
        )
        self._audit(
            auth=auth,
            action="dev.chat",
            entity_id=assistant_record.public_id,
            summary=f"Development side-chat turn on project {project.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        ws = self.get_workspace(project_id)
        ws["last_turn"] = {
            "user": user_record.to_dict(),
            "assistant": assistant_record.to_dict(),
        }
        return ws
