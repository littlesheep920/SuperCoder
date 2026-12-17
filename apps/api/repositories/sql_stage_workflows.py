"""Persistence for user-defined workflow templates, projects, stage bindings, and reuse events."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_resource import Resource, ResourceVersion
from ..db.models_stage_workflow import (
    ProjectInstance,
    StageResourceBinding,
    StageReuseEvent,
    WorkflowStage,
    WorkflowTemplate,
)
from ..domain.errors import ConflictError, ErrorCode, NotFoundError

__all__ = [
    "MemoryStageWorkflowRepository",
    "ProjectInstanceRecord",
    "ResourceStageSignals",
    "SqlStageWorkflowRepository",
    "StageResourceBindingRecord",
    "StageReuseEventRecord",
    "StageWorkflowRepository",
    "WorkflowStageRecord",
    "WorkflowTemplateRecord",
]


@dataclass(frozen=True, slots=True)
class WorkflowStageRecord:
    public_id: str
    template_id: str
    stage_key: str
    title: str
    description: str
    ordinal: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_id": self.public_id,
            "template_id": self.template_id,
            "stage_key": self.stage_key,
            "title": self.title,
            "description": self.description,
            "ordinal": self.ordinal,
        }


@dataclass(frozen=True, slots=True)
class WorkflowTemplateRecord:
    public_id: str
    slug: str
    name: str
    description: str
    category: str
    is_public: bool
    created_by: str
    created_at: datetime
    updated_at: datetime
    stages: tuple[WorkflowStageRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.public_id,
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "is_public": self.is_public,
            "created_by": self.created_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
            "stages": [s.to_dict() for s in self.stages],
        }


@dataclass(frozen=True, slots=True)
class ProjectInstanceRecord:
    public_id: str
    template_id: str
    template_name: str
    name: str
    description: str
    current_stage_id: str | None
    status: str
    created_by: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.public_id,
            "template_id": self.template_id,
            "template_name": self.template_name,
            "name": self.name,
            "description": self.description,
            "current_stage_id": self.current_stage_id,
            "status": self.status,
            "created_by": self.created_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class StageResourceBindingRecord:
    public_id: str
    template_id: str
    stage_id: str
    resource_id: str
    resource_version_id: str
    source_project_id: str | None
    source_project_name: str | None
    note: str
    bound_by: str
    bound_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.public_id,
            "template_id": self.template_id,
            "stage_id": self.stage_id,
            "resource_id": self.resource_id,
            "resource_version_id": self.resource_version_id,
            "source_project_id": self.source_project_id,
            "source_project_name": self.source_project_name,
            "note": self.note,
            "bound_by": self.bound_by,
            "bound_at": _iso_utc(self.bound_at),
        }


@dataclass(frozen=True, slots=True)
class StageReuseEventRecord:
    public_id: str
    project_id: str
    stage_id: str
    resource_id: str
    resource_version_id: str
    actor_id: str
    feedback: str
    comment: str
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "reuse_id": self.public_id,
            "project_id": self.project_id,
            "stage_id": self.stage_id,
            "resource_id": self.resource_id,
            "resource_version_id": self.resource_version_id,
            "actor_id": self.actor_id,
            "feedback": self.feedback,
            "comment": self.comment,
            "created_at": _iso_utc(self.created_at),
        }


@dataclass(frozen=True, slots=True)
class ResourceStageSignals:
    template_ids: tuple[str, ...] = ()
    stage_ids: tuple[str, ...] = ()
    stage_labels: tuple[str, ...] = ()
    reuse_count: int = 0


class StageWorkflowRepository(Protocol):
    def list_templates(self) -> tuple[WorkflowTemplateRecord, ...]: ...
    def get_template(self, template_id: str) -> WorkflowTemplateRecord | None: ...
    def get_template_by_slug(self, slug: str) -> WorkflowTemplateRecord | None: ...
    def create_template(
        self, template: WorkflowTemplateRecord, stages: Sequence[WorkflowStageRecord]
    ) -> WorkflowTemplateRecord: ...
    def update_template(
        self,
        template_id: str,
        *,
        name: str,
        description: str,
        category: str,
        is_public: bool,
        stages: Sequence[WorkflowStageRecord],
        updated_at: datetime,
    ) -> WorkflowTemplateRecord: ...
    def delete_template(self, template_id: str) -> None: ...

    def list_projects(self, *, template_id: str | None = None) -> tuple[ProjectInstanceRecord, ...]: ...
    def get_project(self, project_id: str) -> ProjectInstanceRecord | None: ...
    def create_project(self, project: ProjectInstanceRecord) -> ProjectInstanceRecord: ...
    def update_project_stage(
        self, project_id: str, *, current_stage_id: str | None, status: str, updated_at: datetime
    ) -> ProjectInstanceRecord: ...
    def delete_project(self, project_id: str) -> None: ...

    def bind_resource(self, binding: StageResourceBindingRecord) -> StageResourceBindingRecord: ...
    def unbind_resource(self, stage_id: str, resource_id: str) -> None: ...
    def list_stage_bindings(self, stage_id: str) -> tuple[StageResourceBindingRecord, ...]: ...

    def add_reuse_event(self, event: StageReuseEventRecord) -> StageReuseEventRecord: ...
    def list_project_reuses(
        self, project_id: str, *, stage_id: str | None = None
    ) -> tuple[StageReuseEventRecord, ...]: ...
    def signals_by_resource(self) -> dict[str, ResourceStageSignals]: ...


class MemoryStageWorkflowRepository:
    """In-memory implementation for unit/API tests and MySQL-free local verification."""

    def __init__(self) -> None:
        self._templates: dict[str, WorkflowTemplateRecord] = {}
        self._projects: dict[str, ProjectInstanceRecord] = {}
        self._bindings: dict[tuple[str, str], StageResourceBindingRecord] = {}
        self._reuses: list[StageReuseEventRecord] = []

    def list_templates(self) -> tuple[WorkflowTemplateRecord, ...]:
        items = sorted(self._templates.values(), key=lambda t: (t.updated_at, t.public_id), reverse=True)
        return tuple(items)

    def get_template(self, template_id: str) -> WorkflowTemplateRecord | None:
        return self._templates.get(template_id)

    def get_template_by_slug(self, slug: str) -> WorkflowTemplateRecord | None:
        for tpl in self._templates.values():
            if tpl.slug == slug:
                return tpl
        return None

    def create_template(
        self, template: WorkflowTemplateRecord, stages: Sequence[WorkflowStageRecord]
    ) -> WorkflowTemplateRecord:
        if self.get_template_by_slug(template.slug) is not None:
            raise ConflictError(code=ErrorCode.RESOURCE_ALREADY_EXISTS, message=f"template slug {template.slug!r} already exists")
        stored = replace(template, stages=tuple(sorted(stages, key=lambda s: s.ordinal)))
        self._templates[stored.public_id] = stored
        return stored

    def update_template(
        self,
        template_id: str,
        *,
        name: str,
        description: str,
        category: str,
        is_public: bool,
        stages: Sequence[WorkflowStageRecord],
        updated_at: datetime,
    ) -> WorkflowTemplateRecord:
        existing = self._templates.get(template_id)
        if existing is None:
            raise NotFoundError("workflow template not found")
        updated = replace(
            existing,
            name=name,
            description=description,
            category=category,
            is_public=is_public,
            stages=tuple(sorted(stages, key=lambda s: s.ordinal)),
            updated_at=updated_at,
        )
        self._templates[template_id] = updated
        return updated

    def delete_template(self, template_id: str) -> None:
        if template_id not in self._templates:
            raise NotFoundError("workflow template not found")
        del self._templates[template_id]
        for key in list(self._bindings):
            if self._bindings[key].template_id == template_id:
                del self._bindings[key]

    def list_projects(self, *, template_id: str | None = None) -> tuple[ProjectInstanceRecord, ...]:
        items = [
            p for p in self._projects.values() if template_id is None or p.template_id == template_id
        ]
        items.sort(key=lambda p: (p.updated_at, p.public_id), reverse=True)
        return tuple(items)

    def get_project(self, project_id: str) -> ProjectInstanceRecord | None:
        return self._projects.get(project_id)

    def create_project(self, project: ProjectInstanceRecord) -> ProjectInstanceRecord:
        self._projects[project.public_id] = project
        return project

    def update_project_stage(
        self, project_id: str, *, current_stage_id: str | None, status: str, updated_at: datetime
    ) -> ProjectInstanceRecord:
        existing = self._projects.get(project_id)
        if existing is None:
            raise NotFoundError("project not found")
        updated = replace(
            existing, current_stage_id=current_stage_id, status=status, updated_at=updated_at
        )
        self._projects[project_id] = updated
        return updated

    def delete_project(self, project_id: str) -> None:
        if project_id not in self._projects:
            raise NotFoundError("project not found")
        del self._projects[project_id]
        self._reuses = [e for e in self._reuses if e.project_id != project_id]
        for key, b in list(self._bindings.items()):
            if b.source_project_id == project_id:
                self._bindings[key] = replace(b, source_project_id=None, source_project_name=None)

    def bind_resource(self, binding: StageResourceBindingRecord) -> StageResourceBindingRecord:
        src_name = binding.source_project_name
        if binding.source_project_id and not src_name:
            proj = self._projects.get(binding.source_project_id)
            src_name = proj.name if proj else None
        stored = replace(binding, source_project_name=src_name)
        self._bindings[(binding.stage_id, binding.resource_id)] = stored
        return stored

    def unbind_resource(self, stage_id: str, resource_id: str) -> None:
        self._bindings.pop((stage_id, resource_id), None)

    def list_stage_bindings(self, stage_id: str) -> tuple[StageResourceBindingRecord, ...]:
        items = [b for b in self._bindings.values() if b.stage_id == stage_id]
        items.sort(key=lambda b: (b.bound_at, b.public_id), reverse=True)
        return tuple(items)

    def add_reuse_event(self, event: StageReuseEventRecord) -> StageReuseEventRecord:
        self._reuses.append(event)
        return event

    def list_project_reuses(
        self, project_id: str, *, stage_id: str | None = None
    ) -> tuple[StageReuseEventRecord, ...]:
        items = [
            e
            for e in self._reuses
            if e.project_id == project_id and (stage_id is None or e.stage_id == stage_id)
        ]
        items.sort(key=lambda e: (e.created_at, e.public_id), reverse=True)
        return tuple(items)

    def signals_by_resource(self) -> dict[str, ResourceStageSignals]:
        stage_lookup: dict[str, str] = {}
        for tpl in self._templates.values():
            for st in tpl.stages:
                stage_lookup[st.public_id] = f"{tpl.name} / {st.title}"

        tids: dict[str, set[str]] = {}
        sids: dict[str, set[str]] = {}
        labels: dict[str, set[str]] = {}
        counts: dict[str, int] = {}

        for b in self._bindings.values():
            tids.setdefault(b.resource_id, set()).add(b.template_id)
            sids.setdefault(b.resource_id, set()).add(b.stage_id)
            if b.stage_id in stage_lookup:
                labels.setdefault(b.resource_id, set()).add(stage_lookup[b.stage_id])
        for e in self._reuses:
            counts[e.resource_id] = counts.get(e.resource_id, 0) + 1

        all_ids = set(tids) | set(counts)
        return {
            rid: ResourceStageSignals(
                template_ids=tuple(sorted(tids.get(rid, set()))),
                stage_ids=tuple(sorted(sids.get(rid, set()))),
                stage_labels=tuple(sorted(labels.get(rid, set()))),
                reuse_count=counts.get(rid, 0),
            )
            for rid in all_ids
        }


class SqlStageWorkflowRepository:
    """MySQL-backed stage workflow & reuse repository."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def _load_template(self, session: Session, row: WorkflowTemplate) -> WorkflowTemplateRecord:
        stage_rows = session.execute(
            select(WorkflowStage)
            .where(WorkflowStage.template_id == row.id)
            .order_by(WorkflowStage.ordinal)
        ).scalars().all()
        stages = tuple(
            WorkflowStageRecord(
                public_id=s.public_id,
                template_id=row.public_id,
                stage_key=s.stage_key,
                title=s.title,
                description=s.description,
                ordinal=s.ordinal,
            )
            for s in stage_rows
        )
        return WorkflowTemplateRecord(
            public_id=row.public_id,
            slug=row.slug,
            name=row.name,
            description=row.description,
            category=row.category,
            is_public=bool(row.is_public),
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            stages=stages,
        )

    def list_templates(self) -> tuple[WorkflowTemplateRecord, ...]:
        with self._session_factory() as session:
            rows = session.execute(
                select(WorkflowTemplate).order_by(desc(WorkflowTemplate.updated_at), desc(WorkflowTemplate.id))
            ).scalars().all()
            return tuple(self._load_template(session, r) for r in rows)

    def get_template(self, template_id: str) -> WorkflowTemplateRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.public_id == template_id)
            ).scalar_one_or_none()
            return self._load_template(session, row) if row is not None else None

    def get_template_by_slug(self, slug: str) -> WorkflowTemplateRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.slug == slug)
            ).scalar_one_or_none()
            return self._load_template(session, row) if row is not None else None

    def create_template(
        self, template: WorkflowTemplateRecord, stages: Sequence[WorkflowStageRecord]
    ) -> WorkflowTemplateRecord:
        with self._session_factory() as session:
            exists = session.execute(
                select(WorkflowTemplate.id).where(WorkflowTemplate.slug == template.slug)
            ).scalar_one_or_none()
            if exists is not None:
                raise ConflictError(code=ErrorCode.RESOURCE_ALREADY_EXISTS, message=f"template slug {template.slug!r} already exists")
            row = WorkflowTemplate(
                public_id=template.public_id,
                slug=template.slug,
                name=template.name,
                description=template.description,
                category=template.category,
                is_public=template.is_public,
                created_by=template.created_by,
                created_at=template.created_at,
                updated_at=template.updated_at,
            )
            session.add(row)
            session.flush()
            for st in stages:
                session.add(
                    WorkflowStage(
                        public_id=st.public_id,
                        template_id=row.id,
                        stage_key=st.stage_key,
                        title=st.title,
                        description=st.description,
                        ordinal=st.ordinal,
                    )
                )
            session.commit()
            return self._load_template(session, row)

    def update_template(
        self,
        template_id: str,
        *,
        name: str,
        description: str,
        category: str,
        is_public: bool,
        stages: Sequence[WorkflowStageRecord],
        updated_at: datetime,
    ) -> WorkflowTemplateRecord:
        with self._session_factory() as session:
            row = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.public_id == template_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("workflow template not found")
            row.name = name
            row.description = description
            row.category = category
            row.is_public = is_public
            row.updated_at = updated_at

            existing_stages = {
                s.public_id: s
                for s in session.execute(
                    select(WorkflowStage).where(WorkflowStage.template_id == row.id)
                ).scalars().all()
            }
            incoming_ids = {st.public_id for st in stages}
            for sid, srow in existing_stages.items():
                if sid not in incoming_ids:
                    session.delete(srow)
            session.flush()

            for st in stages:
                if st.public_id in existing_stages:
                    srow = existing_stages[st.public_id]
                    srow.stage_key = st.stage_key
                    srow.title = st.title
                    srow.description = st.description
                    srow.ordinal = st.ordinal
                else:
                    session.add(
                        WorkflowStage(
                            public_id=st.public_id,
                            template_id=row.id,
                            stage_key=st.stage_key,
                            title=st.title,
                            description=st.description,
                            ordinal=st.ordinal,
                        )
                    )
            session.commit()
            return self._load_template(session, row)

    def delete_template(self, template_id: str) -> None:
        with self._session_factory() as session:
            row = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.public_id == template_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("workflow template not found")
            session.delete(row)
            session.commit()

    def _to_project(self, session: Session, row: ProjectInstance) -> ProjectInstanceRecord:
        tpl = session.get(WorkflowTemplate, row.template_id)
        stage = session.get(WorkflowStage, row.current_stage_id) if row.current_stage_id else None
        return ProjectInstanceRecord(
            public_id=row.public_id,
            template_id=tpl.public_id if tpl else "",
            template_name=tpl.name if tpl else "",
            name=row.name,
            description=row.description,
            current_stage_id=stage.public_id if stage else None,
            status=row.status,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def list_projects(self, *, template_id: str | None = None) -> tuple[ProjectInstanceRecord, ...]:
        with self._session_factory() as session:
            stmt = select(ProjectInstance).order_by(desc(ProjectInstance.updated_at), desc(ProjectInstance.id))
            if template_id is not None:
                stmt = stmt.join(WorkflowTemplate, WorkflowTemplate.id == ProjectInstance.template_id).where(
                    WorkflowTemplate.public_id == template_id
                )
            rows = session.execute(stmt).scalars().all()
            return tuple(self._to_project(session, r) for r in rows)

    def get_project(self, project_id: str) -> ProjectInstanceRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ProjectInstance).where(ProjectInstance.public_id == project_id)
            ).scalar_one_or_none()
            return self._to_project(session, row) if row is not None else None

    def create_project(self, project: ProjectInstanceRecord) -> ProjectInstanceRecord:
        with self._session_factory() as session:
            tpl = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.public_id == project.template_id)
            ).scalar_one_or_none()
            if tpl is None:
                raise NotFoundError("workflow template not found")
            stage_db_id = None
            if project.current_stage_id:
                st = session.execute(
                    select(WorkflowStage).where(WorkflowStage.public_id == project.current_stage_id)
                ).scalar_one_or_none()
                stage_db_id = st.id if st else None
            row = ProjectInstance(
                public_id=project.public_id,
                template_id=tpl.id,
                name=project.name,
                description=project.description,
                current_stage_id=stage_db_id,
                status=project.status,
                created_by=project.created_by,
                created_at=project.created_at,
                updated_at=project.updated_at,
            )
            session.add(row)
            session.commit()
            return self._to_project(session, row)

    def update_project_stage(
        self, project_id: str, *, current_stage_id: str | None, status: str, updated_at: datetime
    ) -> ProjectInstanceRecord:
        with self._session_factory() as session:
            row = session.execute(
                select(ProjectInstance).where(ProjectInstance.public_id == project_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("project not found")
            if current_stage_id is not None:
                st = session.execute(
                    select(WorkflowStage).where(WorkflowStage.public_id == current_stage_id)
                ).scalar_one_or_none()
                if st is None:
                    raise NotFoundError("workflow stage not found")
                row.current_stage_id = st.id
            row.status = status
            row.updated_at = updated_at
            session.commit()
            return self._to_project(session, row)

    def delete_project(self, project_id: str) -> None:
        with self._session_factory() as session:
            row = session.execute(
                select(ProjectInstance).where(ProjectInstance.public_id == project_id)
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("project not found")
            session.delete(row)
            session.commit()

    def bind_resource(self, binding: StageResourceBindingRecord) -> StageResourceBindingRecord:
        with self._session_factory() as session:
            tpl = session.execute(
                select(WorkflowTemplate).where(WorkflowTemplate.public_id == binding.template_id)
            ).scalar_one_or_none()
            st = session.execute(
                select(WorkflowStage).where(WorkflowStage.public_id == binding.stage_id)
            ).scalar_one_or_none()
            res = session.execute(
                select(Resource).where(Resource.public_id == binding.resource_id)
            ).scalar_one_or_none()
            ver = session.execute(
                select(ResourceVersion).where(ResourceVersion.public_id == binding.resource_version_id)
            ).scalar_one_or_none()
            if not (tpl and st and res and ver):
                raise NotFoundError("template, stage, resource, or version not found")
            proj = None
            if binding.source_project_id:
                proj = session.execute(
                    select(ProjectInstance).where(ProjectInstance.public_id == binding.source_project_id)
                ).scalar_one_or_none()

            existing = session.execute(
                select(StageResourceBinding).where(
                    StageResourceBinding.stage_id == st.id,
                    StageResourceBinding.resource_id == res.id,
                )
            ).scalar_one_or_none()
            if existing is not None:
                existing.resource_version_id = ver.id
                existing.source_project_id = proj.id if proj else existing.source_project_id
                existing.note = binding.note
                existing.bound_by = binding.bound_by
                existing.bound_at = binding.bound_at
                pub_id = existing.public_id
            else:
                row = StageResourceBinding(
                    public_id=binding.public_id,
                    template_id=tpl.id,
                    stage_id=st.id,
                    resource_id=res.id,
                    resource_version_id=ver.id,
                    source_project_id=proj.id if proj else None,
                    note=binding.note,
                    bound_by=binding.bound_by,
                    bound_at=binding.bound_at,
                )
                session.add(row)
                pub_id = binding.public_id
            session.commit()
            return replace(
                binding,
                public_id=pub_id,
                source_project_name=proj.name if proj else None,
            )

    def unbind_resource(self, stage_id: str, resource_id: str) -> None:
        with self._session_factory() as session:
            st = session.execute(
                select(WorkflowStage).where(WorkflowStage.public_id == stage_id)
            ).scalar_one_or_none()
            res = session.execute(
                select(Resource).where(Resource.public_id == resource_id)
            ).scalar_one_or_none()
            if not (st and res):
                return
            row = session.execute(
                select(StageResourceBinding).where(
                    StageResourceBinding.stage_id == st.id,
                    StageResourceBinding.resource_id == res.id,
                )
            ).scalar_one_or_none()
            if row is not None:
                session.delete(row)
                session.commit()

    def list_stage_bindings(self, stage_id: str) -> tuple[StageResourceBindingRecord, ...]:
        with self._session_factory() as session:
            st = session.execute(
                select(WorkflowStage).where(WorkflowStage.public_id == stage_id)
            ).scalar_one_or_none()
            if st is None:
                return ()
            rows = session.execute(
                select(StageResourceBinding)
                .where(StageResourceBinding.stage_id == st.id)
                .order_by(desc(StageResourceBinding.bound_at), desc(StageResourceBinding.id))
            ).scalars().all()
            out: list[StageResourceBindingRecord] = []
            for r in rows:
                tpl = session.get(WorkflowTemplate, r.template_id)
                res = session.get(Resource, r.resource_id)
                ver = session.get(ResourceVersion, r.resource_version_id)
                proj = session.get(ProjectInstance, r.source_project_id) if r.source_project_id else None
                out.append(
                    StageResourceBindingRecord(
                        public_id=r.public_id,
                        template_id=tpl.public_id if tpl else "",
                        stage_id=st.public_id,
                        resource_id=res.public_id if res else "",
                        resource_version_id=ver.public_id if ver else "",
                        source_project_id=proj.public_id if proj else None,
                        source_project_name=proj.name if proj else None,
                        note=r.note,
                        bound_by=r.bound_by,
                        bound_at=r.bound_at,
                    )
                )
            return tuple(out)

    def add_reuse_event(self, event: StageReuseEventRecord) -> StageReuseEventRecord:
        with self._session_factory() as session:
            proj = session.execute(
                select(ProjectInstance).where(ProjectInstance.public_id == event.project_id)
            ).scalar_one_or_none()
            st = session.execute(
                select(WorkflowStage).where(WorkflowStage.public_id == event.stage_id)
            ).scalar_one_or_none()
            res = session.execute(
                select(Resource).where(Resource.public_id == event.resource_id)
            ).scalar_one_or_none()
            ver = session.execute(
                select(ResourceVersion).where(ResourceVersion.public_id == event.resource_version_id)
            ).scalar_one_or_none()
            if not (proj and st and res and ver):
                raise NotFoundError("project, stage, resource, or version not found")
            session.add(
                StageReuseEvent(
                    public_id=event.public_id,
                    project_id=proj.id,
                    stage_id=st.id,
                    resource_id=res.id,
                    resource_version_id=ver.id,
                    actor_id=event.actor_id,
                    feedback=event.feedback,
                    comment=event.comment,
                    created_at=event.created_at,
                )
            )
            session.commit()
            return event

    def list_project_reuses(
        self, project_id: str, *, stage_id: str | None = None
    ) -> tuple[StageReuseEventRecord, ...]:
        with self._session_factory() as session:
            proj = session.execute(
                select(ProjectInstance).where(ProjectInstance.public_id == project_id)
            ).scalar_one_or_none()
            if proj is None:
                return ()
            stmt = (
                select(StageReuseEvent)
                .where(StageReuseEvent.project_id == proj.id)
                .order_by(desc(StageReuseEvent.created_at), desc(StageReuseEvent.id))
            )
            if stage_id is not None:
                st = session.execute(
                    select(WorkflowStage).where(WorkflowStage.public_id == stage_id)
                ).scalar_one_or_none()
                if st is None:
                    return ()
                stmt = stmt.where(StageReuseEvent.stage_id == st.id)
            rows = session.execute(stmt).scalars().all()
            out: list[StageReuseEventRecord] = []
            for r in rows:
                st_row = session.get(WorkflowStage, r.stage_id)
                res_row = session.get(Resource, r.resource_id)
                ver_row = session.get(ResourceVersion, r.resource_version_id)
                out.append(
                    StageReuseEventRecord(
                        public_id=r.public_id,
                        project_id=proj.public_id,
                        stage_id=st_row.public_id if st_row else "",
                        resource_id=res_row.public_id if res_row else "",
                        resource_version_id=ver_row.public_id if ver_row else "",
                        actor_id=r.actor_id,
                        feedback=r.feedback,
                        comment=r.comment,
                        created_at=r.created_at,
                    )
                )
            return tuple(out)

    def signals_by_resource(self) -> dict[str, ResourceStageSignals]:
        with self._session_factory() as session:
            tpl_by_id = {t.id: t for t in session.execute(select(WorkflowTemplate)).scalars().all()}
            st_by_id = {s.id: s for s in session.execute(select(WorkflowStage)).scalars().all()}
            res_by_id = {r.id: r.public_id for r in session.execute(select(Resource)).scalars().all()}

            tids: dict[str, set[str]] = {}
            sids: dict[str, set[str]] = {}
            labels: dict[str, set[str]] = {}
            counts: dict[str, int] = {}

            for b in session.execute(select(StageResourceBinding)).scalars().all():
                r_pub = res_by_id.get(b.resource_id)
                t_row = tpl_by_id.get(b.template_id)
                s_row = st_by_id.get(b.stage_id)
                if not (r_pub and t_row and s_row):
                    continue
                tids.setdefault(r_pub, set()).add(t_row.public_id)
                sids.setdefault(r_pub, set()).add(s_row.public_id)
                labels.setdefault(r_pub, set()).add(f"{t_row.name} / {s_row.title}")

            for e in session.execute(select(StageReuseEvent)).scalars().all():
                r_pub = res_by_id.get(e.resource_id)
                if r_pub:
                    counts[r_pub] = counts.get(r_pub, 0) + 1

            all_ids = set(tids) | set(counts)
            return {
                rid: ResourceStageSignals(
                    template_ids=tuple(sorted(tids.get(rid, set()))),
                    stage_ids=tuple(sorted(sids.get(rid, set()))),
                    stage_labels=tuple(sorted(labels.get(rid, set()))),
                    reuse_count=counts.get(rid, 0),
                )
                for rid in all_ids
            }
