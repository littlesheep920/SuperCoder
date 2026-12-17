"""Application service for self-service workflow templates, project instances, and stage reuse."""

from __future__ import annotations

import re
from typing import Any, Sequence

from ..auth import AuthContext
from ..domain.capabilities import is_admin, is_engineer
from ..domain.errors import NotFoundError, PermissionDeniedError, ValidationError
from ..domain.models import LifecycleState, new_ulid
from ..repositories.contracts import UnitOfWorkFactory
from ..repositories.sql_stage_workflows import (
    ProjectInstanceRecord,
    StageResourceBindingRecord,
    StageReuseEventRecord,
    StageWorkflowRepository,
    WorkflowStageRecord,
    WorkflowTemplateRecord,
)
from ..repositories.sql_verification import VerificationRepository
from .helpers import AuditWriter, Clock, now_utc

__all__ = [
    "BUILTIN_FIXED_CATEGORY",
    "STANDARD_RD_FLOW_SLUG",
    "StageWorkflowService",
]

BUILTIN_FIXED_CATEGORY = "builtin_fixed"
STANDARD_RD_FLOW_SLUG = "builtin-standard-rd-flow"
STANDARD_RD_FLOW_NAME = "标准研发流程"
STANDARD_RD_FLOW_DESCRIPTION = (
    "系统内置固定四阶段研发流程：需求分析 → 系统设计 → 开发实现 → 集成测试。"
    "直接新建项目无需选择模板，各阶段添加的好用资源会在所有标准研发项目之间自动共享。"
)
STANDARD_RD_FLOW_STAGES: tuple[tuple[str, str, str], ...] = (
    ("requirements", "需求分析", "梳理业务背景、拆分用户需求、功能范围与验收标准"),
    ("system-design", "系统设计", "架构方案、数据建模、接口契约与技术设计评审"),
    ("implementation", "开发实现", "代码实现、工程规范自检、静态检查与单元测试"),
    ("integration-testing", "集成测试", "联调验证、回归测试、上线前检查与发布交付"),
)

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str, prefix: str = "wf") -> str:
    base = _SLUG_CLEAN_RE.sub("-", text.strip().lower()).strip("-")
    if not base:
        return f"{prefix}-{new_ulid()[:8].lower()}"
    return base[:120]


class StageWorkflowService:
    """Manages custom workflow templates, project progression, stage deposits, and reuse."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        repo: StageWorkflowRepository,
        verification_repo: VerificationRepository | None = None,
        clock: Clock = now_utc,
    ) -> None:
        self._uow_factory = uow_factory
        self._repo = repo
        self._verification_repo = verification_repo
        self._clock = clock

    # -------------------------------------------------------------- templates

    def ensure_standard_rd_flow(self) -> WorkflowTemplateRecord:
        """Ensure the fixed 4-stage standard R&D workflow exists (idempotent)."""

        existing = self._repo.get_template_by_slug(STANDARD_RD_FLOW_SLUG)
        if existing is not None:
            return existing
        now = self._clock()
        template_id = new_ulid()
        stage_records = tuple(
            WorkflowStageRecord(
                public_id=new_ulid(),
                template_id=template_id,
                stage_key=stage_key,
                title=title,
                description=description,
                ordinal=idx,
            )
            for idx, (stage_key, title, description) in enumerate(STANDARD_RD_FLOW_STAGES, start=1)
        )
        record = WorkflowTemplateRecord(
            public_id=template_id,
            slug=STANDARD_RD_FLOW_SLUG,
            name=STANDARD_RD_FLOW_NAME,
            description=STANDARD_RD_FLOW_DESCRIPTION,
            category=BUILTIN_FIXED_CATEGORY,
            is_public=True,
            created_by="system",
            created_at=now,
            updated_at=now,
            stages=stage_records,
        )
        return self._repo.create_template(record, stage_records)

    def list_templates(
        self,
        *,
        include_builtin: bool = False,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        if include_builtin or category == BUILTIN_FIXED_CATEGORY:
            self.ensure_standard_rd_flow()
        templates = self._repo.list_templates()
        signals = self._repo.signals_by_resource()
        stage_counts: dict[str, int] = {}
        for sig in signals.values():
            for sid in sig.stage_ids:
                stage_counts[sid] = stage_counts.get(sid, 0) + 1
        out: list[dict[str, Any]] = []
        for tpl in templates:
            if category is not None:
                if tpl.category != category:
                    continue
            elif not include_builtin and tpl.category == BUILTIN_FIXED_CATEGORY:
                continue
            item = tpl.to_dict()
            for st in item["stages"]:
                st["resource_count"] = stage_counts.get(st["stage_id"], 0)
            out.append(item)
        return out

    def get_template(self, template_id: str) -> dict[str, Any]:
        tpl = self._repo.get_template(template_id)
        if tpl is None:
            raise NotFoundError("workflow template not found")
        payload = tpl.to_dict()
        for st in payload["stages"]:
            st["resources"] = self.list_stage_resources(template_id, st["stage_id"])
            st["resource_count"] = len(st["resources"])
        return payload

    def create_template(
        self,
        *,
        auth: AuthContext,
        name: str,
        description: str,
        stages: Sequence[dict[str, Any]],
        slug: str | None = None,
        category: str = "engineering",
        is_public: bool = True,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="creating workflow templates requires engineer or admin role")
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError(message="template name must not be empty")
        if not stages:
            raise ValidationError(message="workflow template must define at least one stage")

        now = self._clock()
        template_id = new_ulid()
        resolved_slug = _slugify(slug or cleaned_name, prefix="wf")
        if self._repo.get_template_by_slug(resolved_slug) is not None:
            resolved_slug = f"{resolved_slug}-{template_id[:6].lower()}"

        stage_records = self._build_stage_records(template_id, stages)
        cleaned_category = (category or "engineering").strip() or "engineering"
        if cleaned_category == BUILTIN_FIXED_CATEGORY:
            cleaned_category = "engineering"
        record = WorkflowTemplateRecord(
            public_id=template_id,
            slug=resolved_slug,
            name=cleaned_name,
            description=(description or "").strip() or cleaned_name,
            category=cleaned_category,
            is_public=bool(is_public),
            created_by=auth.actor.subject_id,
            created_at=now,
            updated_at=now,
            stages=stage_records,
        )
        created = self._repo.create_template(record, stage_records)
        self._audit(
            auth=auth,
            action="workflow_template.create",
            entity_type="workflow_template",
            entity_public_id=created.public_id,
            summary=f"Created workflow template {created.name} with {len(stage_records)} stages",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return created.to_dict()

    def update_template(
        self,
        *,
        auth: AuthContext,
        template_id: str,
        name: str,
        description: str,
        stages: Sequence[dict[str, Any]],
        category: str = "engineering",
        is_public: bool = True,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        existing = self._repo.get_template(template_id)
        if existing is None:
            raise NotFoundError("workflow template not found")
        if existing.category == BUILTIN_FIXED_CATEGORY:
            raise PermissionDeniedError(message="built-in standard workflow cannot be modified")
        if not is_admin(auth) and existing.created_by != auth.actor.subject_id:
            raise PermissionDeniedError(message="only the template creator or an admin may edit this template")
        if not stages:
            raise ValidationError(message="workflow template must keep at least one stage")

        stage_records = self._build_stage_records(template_id, stages)
        updated = self._repo.update_template(
            template_id,
            name=name.strip() or existing.name,
            description=(description or "").strip() or existing.description,
            category=(category or existing.category).strip(),
            is_public=bool(is_public),
            stages=stage_records,
            updated_at=self._clock(),
        )
        self._audit(
            auth=auth,
            action="workflow_template.update",
            entity_type="workflow_template",
            entity_public_id=updated.public_id,
            summary=f"Updated workflow template {updated.name} ({len(stage_records)} stages)",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return updated.to_dict()

    def delete_template(
        self,
        *,
        auth: AuthContext,
        template_id: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> None:
        existing = self._repo.get_template(template_id)
        if existing is None:
            raise NotFoundError("workflow template not found")
        if existing.category == BUILTIN_FIXED_CATEGORY:
            raise PermissionDeniedError(message="built-in standard workflow cannot be deleted")
        if not is_admin(auth) and existing.created_by != auth.actor.subject_id:
            raise PermissionDeniedError(message="only the template creator or an admin may delete this template")
        if self._repo.list_projects(template_id=template_id):
            raise ValidationError(message="请先删除该工作流模板下的关联项目后再删除模板。")
        self._repo.delete_template(template_id)
        self._audit(
            auth=auth,
            action="workflow_template.delete",
            entity_type="workflow_template",
            entity_public_id=template_id,
            summary=f"Deleted workflow template {existing.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )

    # --------------------------------------------------------------- projects

    def list_projects(
        self,
        *,
        template_id: str | None = None,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        if scope == "builtin":
            builtin = self.ensure_standard_rd_flow()
            projects = self._repo.list_projects(template_id=builtin.public_id)
            return [p.to_dict() for p in projects]

        projects = self._repo.list_projects(template_id=template_id)
        if scope == "custom":
            builtin_ids = {
                tpl.public_id
                for tpl in self._repo.list_templates()
                if tpl.category == BUILTIN_FIXED_CATEGORY
            }
            projects = [p for p in projects if p.template_id not in builtin_ids]
        return [p.to_dict() for p in projects]

    def get_project(self, project_id: str) -> dict[str, Any]:
        project = self._repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        template = self._repo.get_template(project.template_id)
        payload = project.to_dict()
        payload["template"] = template.to_dict() if template else None
        payload["reuses"] = [e.to_dict() for e in self._repo.list_project_reuses(project_id)]
        return payload

    def create_project(
        self,
        *,
        auth: AuthContext,
        template_id: str,
        name: str,
        description: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="creating projects requires engineer or admin role")
        template = self._repo.get_template(template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError(message="project name must not be empty")

        now = self._clock()
        first_stage = template.stages[0].public_id if template.stages else None
        project = ProjectInstanceRecord(
            public_id=new_ulid(),
            template_id=template.public_id,
            template_name=template.name,
            name=cleaned_name,
            description=(description or "").strip(),
            current_stage_id=first_stage,
            status="active",
            created_by=auth.actor.subject_id,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_project(project)
        self._audit(
            auth=auth,
            action="project.create",
            entity_type="project_instance",
            entity_public_id=created.public_id,
            summary=f"Started project {created.name} using template {template.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_project(created.public_id)

    def advance_project_stage(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        stage_id: str | None,
        status: str | None = None,
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="updating project stage requires engineer or admin role")
        project = self._repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        template = self._repo.get_template(project.template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        if stage_id is not None and not any(st.public_id == stage_id for st in template.stages):
            raise ValidationError(message="stage does not belong to this project's workflow template")
        next_status = status or project.status
        if next_status not in ("active", "completed", "archived"):
            raise ValidationError(message=f"invalid project status: {next_status!r}")
        self._repo.update_project_stage(
            project_id,
            current_stage_id=stage_id if stage_id is not None else project.current_stage_id,
            status=next_status,
            updated_at=self._clock(),
        )
        self._audit(
            auth=auth,
            action="project.update_stage",
            entity_type="project_instance",
            entity_public_id=project_id,
            summary=f"Moved project {project.name} to stage={stage_id} status={next_status}",
            correlation_id=correlation_id,
            request_id=request_id,
        )
        return self.get_project(project_id)

    def delete_project(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> None:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="deleting projects requires engineer or admin role")
        existing = self._repo.get_project(project_id)
        if existing is None:
            raise NotFoundError("project not found")
        if not is_admin(auth) and existing.created_by != auth.actor.subject_id:
            raise PermissionDeniedError(message="只有项目创建人或管理员可以删除该项目")
        self._repo.delete_project(project_id)
        self._audit(
            auth=auth,
            action="project.delete",
            entity_type="project_instance",
            entity_public_id=project_id,
            summary=f"Deleted project {existing.name}",
            correlation_id=correlation_id,
            request_id=request_id,
        )

    # ---------------------------------------------- stage deposits & reuse

    def bind_resource_to_stage(
        self,
        *,
        auth: AuthContext,
        template_id: str,
        stage_id: str,
        resource_id: str,
        version_id: str | None = None,
        source_project_id: str | None = None,
        note: str = "",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="binding resources to stages requires engineer or admin role")
        template = self._repo.get_template(template_id)
        if template is None:
            raise NotFoundError("workflow template not found")
        if not any(st.public_id == stage_id for st in template.stages):
            raise ValidationError(message="stage does not belong to this workflow template")

        with self._uow_factory() as uow:
            resource = uow.resources.get(resource_id)
            if resource is None:
                uow.rollback()
                raise NotFoundError("resource not found")
            if version_id:
                version = uow.versions.get(version_id)
                if version is None or version.resource_public_id != resource_id:
                    uow.rollback()
                    raise NotFoundError("resource version not found")
            else:
                versions = uow.versions.list_for_resource(
                    resource_id, scope=auth.visibility_scope(), limit=50
                ).items
                published = [v for v in versions if v.status is LifecycleState.PUBLISHED]
                version = published[0] if published else None
            if version is None or version.status is not LifecycleState.PUBLISHED:
                uow.rollback()
                raise ValidationError(
                    message="只有已通过实测并正式发布（published）的资源才能沉淀挂载到工作流阶段。"
                )
            uow.commit()

        binding = StageResourceBindingRecord(
            public_id=new_ulid(),
            template_id=template_id,
            stage_id=stage_id,
            resource_id=resource_id,
            resource_version_id=version.public_id,
            source_project_id=source_project_id,
            source_project_name=None,
            note=(note or "").strip()[:1000],
            bound_by=auth.actor.subject_id,
            bound_at=self._clock(),
        )
        saved = self._repo.bind_resource(binding)
        self._audit(
            auth=auth,
            action="stage.bind_resource",
            entity_type="stage_resource_binding",
            entity_public_id=saved.public_id,
            summary=f"Bound resource {resource.slug}@{version.identifier} to stage {stage_id}",
            correlation_id=correlation_id,
            request_id=request_id,
            version_public_id=version.public_id,
        )
        return saved.to_dict()

    def unbind_resource_from_stage(
        self,
        *,
        auth: AuthContext,
        template_id: str,
        stage_id: str,
        resource_id: str,
        correlation_id: str,
        request_id: str | None = None,
    ) -> None:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="unbinding resources requires engineer or admin role")
        self._repo.unbind_resource(stage_id, resource_id)
        self._audit(
            auth=auth,
            action="stage.unbind_resource",
            entity_type="stage_resource_binding",
            entity_public_id=f"{stage_id}:{resource_id}",
            summary=f"Unbound resource {resource_id} from stage {stage_id}",
            correlation_id=correlation_id,
            request_id=request_id,
        )

    def list_stage_resources(self, template_id: str, stage_id: str) -> list[dict[str, Any]]:
        bindings = self._repo.list_stage_bindings(stage_id)
        signals = self._repo.signals_by_resource()
        verifications = (
            self._verification_repo.latest_summaries_by_version()
            if self._verification_repo is not None
            else {}
        )
        results: list[dict[str, Any]] = []
        with self._uow_factory() as uow:
            for b in bindings:
                res = uow.resources.get(b.resource_id)
                ver = uow.versions.get(b.resource_version_id)
                if res is None or ver is None:
                    continue
                v_sum = verifications.get(ver.public_id)
                sig = signals.get(res.public_id)
                item = b.to_dict()
                item.update(
                    {
                        "kind": res.kind.value,
                        "slug": res.slug,
                        "name": ver.name,
                        "description": ver.description,
                        "version": str(ver.identifier),
                        "status": ver.status.value,
                        "artifact_hash": str(ver.artifact_hash),
                        "verification_passed": v_sum.passed if v_sum else False,
                        "verification_score": v_sum.overall_score if v_sum else None,
                        "reuse_count": sig.reuse_count if sig else 0,
                    }
                )
                results.append(item)
            uow.commit()
        results.sort(
            key=lambda x: (x.get("reuse_count") or 0, x.get("verification_score") or 0),
            reverse=True,
        )
        return results

    def record_reuse(
        self,
        *,
        auth: AuthContext,
        project_id: str,
        stage_id: str,
        resource_id: str,
        version_id: str | None = None,
        feedback: str = "adopted",
        comment: str = "",
        correlation_id: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if not is_engineer(auth):
            raise PermissionDeniedError(message="recording resource reuse requires engineer or admin role")
        project = self._repo.get_project(project_id)
        if project is None:
            raise NotFoundError("project not found")
        if feedback not in ("adopted", "helpful", "needs_work"):
            raise ValidationError(message=f"invalid reuse feedback: {feedback!r}")

        with self._uow_factory() as uow:
            resource = uow.resources.get(resource_id)
            if resource is None:
                uow.rollback()
                raise NotFoundError("resource not found")
            if version_id:
                version = uow.versions.get(version_id)
            else:
                versions = uow.versions.list_for_resource(
                    resource_id, scope=auth.visibility_scope(), limit=20
                ).items
                published = [v for v in versions if v.status is LifecycleState.PUBLISHED]
                version = published[0] if published else (versions[0] if versions else None)
            if version is None:
                uow.rollback()
                raise NotFoundError("resource version not found")
            uow.commit()

        event = StageReuseEventRecord(
            public_id=new_ulid(),
            project_id=project_id,
            stage_id=stage_id,
            resource_id=resource_id,
            resource_version_id=version.public_id,
            actor_id=auth.actor.subject_id,
            feedback=feedback,
            comment=(comment or "").strip()[:1000],
            created_at=self._clock(),
        )
        saved = self._repo.add_reuse_event(event)
        self._audit(
            auth=auth,
            action="stage.reuse_resource",
            entity_type="stage_reuse_event",
            entity_public_id=saved.public_id,
            summary=f"Project {project.name} reused {resource.slug}@{version.identifier} at stage {stage_id}",
            correlation_id=correlation_id,
            request_id=request_id,
            version_public_id=version.public_id,
        )
        signals = self._repo.signals_by_resource().get(resource_id)
        payload = saved.to_dict()
        payload["resource_reuse_count"] = signals.reuse_count if signals else 1
        return payload

    def list_project_reuses(self, project_id: str, *, stage_id: str | None = None) -> list[dict[str, Any]]:
        events = self._repo.list_project_reuses(project_id, stage_id=stage_id)
        return [e.to_dict() for e in events]

    # --------------------------------------------------------------- helpers

    def _build_stage_records(
        self, template_id: str, stages: Sequence[dict[str, Any]]
    ) -> tuple[WorkflowStageRecord, ...]:
        seen_keys: set[str] = set()
        records: list[WorkflowStageRecord] = []
        for idx, item in enumerate(stages, start=1):
            title = str(item.get("title") or "").strip()
            if not title:
                raise ValidationError(message=f"stages[{idx - 1}].title must not be empty")
            raw_key = str(item.get("stage_key") or "").strip()
            stage_key = _slugify(raw_key or title, prefix=f"stage-{idx}")
            if stage_key in seen_keys:
                stage_key = f"{stage_key}-{idx}"
            seen_keys.add(stage_key)
            records.append(
                WorkflowStageRecord(
                    public_id=str(item.get("stage_id") or new_ulid()),
                    template_id=template_id,
                    stage_key=stage_key,
                    title=title,
                    description=str(item.get("description") or "").strip(),
                    ordinal=idx,
                )
            )
        return tuple(records)

    def _audit(
        self,
        *,
        auth: AuthContext,
        action: str,
        entity_type: str,
        entity_public_id: str,
        summary: str,
        correlation_id: str,
        request_id: str | None = None,
        version_public_id: str | None = None,
    ) -> None:
        try:
            with self._uow_factory() as uow:
                AuditWriter(uow).append(
                    actor=auth.actor,
                    action=action,
                    outcome="succeeded",
                    entity_type=entity_type,
                    entity_public_id=entity_public_id,
                    correlation_id=correlation_id,
                    reason_code="OK",
                    reason_summary=summary[:500],
                    request_id=request_id,
                    version_public_id=version_public_id,
                )
                uow.commit()
        except Exception:  # noqa: BLE001 - do not break stage ops if MySQL UoW unavailable in standalone mode
            pass
