"""Persistence for the Stage-2 System Design AI Workbench."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_design_assistant import (
    ProjectDesignDocument,
    ProjectDesignMessage,
    ProjectDesignSession,
)
from ..db.models_stage_workflow import ProjectInstance
from ..domain.errors import NotFoundError

__all__ = [
    "DesignAssistantRepository",
    "DesignDocumentRecord",
    "DesignMessageRecord",
    "DesignSessionRecord",
    "MemoryDesignAssistantRepository",
    "SqlDesignAssistantRepository",
]


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class DesignSessionRecord:
    public_id: str
    project_id: str
    requirement_override: str
    constraints_input: str
    attachments: tuple[dict[str, Any], ...]
    selected_resource_ids: tuple[str, ...]
    selected_history_doc_ids: tuple[str, ...]
    analysis_summary: str
    decisions: tuple[dict[str, Any], ...]
    selected_decisions: dict[str, Any]
    review_summary: str
    coverage_items: tuple[dict[str, Any], ...]
    review_findings: tuple[dict[str, Any], ...]
    last_model_used: str | None
    updated_by: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.public_id,
            "project_id": self.project_id,
            "requirement_override": self.requirement_override,
            "constraints_input": self.constraints_input,
            "attachments": list(self.attachments),
            "selected_resource_ids": list(self.selected_resource_ids),
            "selected_history_doc_ids": list(self.selected_history_doc_ids),
            "analysis_summary": self.analysis_summary,
            "decisions": list(self.decisions),
            "selected_decisions": dict(self.selected_decisions),
            "review_summary": self.review_summary,
            "coverage_items": list(self.coverage_items),
            "review_findings": list(self.review_findings),
            "last_model_used": self.last_model_used,
            "updated_by": self.updated_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class DesignDocumentRecord:
    public_id: str
    project_id: str
    project_name: str
    version_no: int
    title: str
    status: str
    content_markdown: str
    source_summary: dict[str, Any]
    note: str
    created_by: str
    created_at: datetime
    confirmed_by: str | None
    confirmed_at: datetime | None

    def to_dict(self, *, include_content: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "doc_id": self.public_id,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "version_no": self.version_no,
            "title": self.title,
            "status": self.status,
            "source_summary": dict(self.source_summary),
            "note": self.note,
            "created_by": self.created_by,
            "created_at": _iso_utc(self.created_at),
            "confirmed_by": self.confirmed_by,
            "confirmed_at": _iso_utc(self.confirmed_at),
        }
        if include_content:
            payload["content_markdown"] = self.content_markdown
        return payload


@dataclass(frozen=True, slots=True)
class DesignMessageRecord:
    public_id: str
    project_id: str
    role: str
    content: str
    suggested_markdown: str | None
    created_by: str
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.public_id,
            "project_id": self.project_id,
            "role": self.role,
            "content": self.content,
            "suggested_markdown": self.suggested_markdown,
            "created_by": self.created_by,
            "created_at": _iso_utc(self.created_at),
        }


class DesignAssistantRepository(Protocol):
    def get_session(self, project_id: str) -> DesignSessionRecord | None: ...
    def upsert_session(self, record: DesignSessionRecord) -> DesignSessionRecord: ...
    def list_documents(self, project_id: str) -> list[DesignDocumentRecord]: ...
    def get_document(self, doc_id: str) -> DesignDocumentRecord | None: ...
    def create_document(self, record: DesignDocumentRecord) -> DesignDocumentRecord: ...
    def confirm_document(
        self,
        project_id: str,
        doc_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> DesignDocumentRecord: ...
    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[DesignDocumentRecord]: ...
    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DesignMessageRecord]: ...
    def append_message(self, record: DesignMessageRecord) -> DesignMessageRecord: ...


class MemoryDesignAssistantRepository:
    """In-memory implementation for unit tests."""

    def __init__(self) -> None:
        self._sessions: dict[str, DesignSessionRecord] = {}
        self._docs: dict[str, DesignDocumentRecord] = {}
        self._messages: dict[str, list[DesignMessageRecord]] = {}

    def get_session(self, project_id: str) -> DesignSessionRecord | None:
        return self._sessions.get(project_id)

    def upsert_session(self, record: DesignSessionRecord) -> DesignSessionRecord:
        existing = self._sessions.get(record.project_id)
        if existing is not None:
            saved = replace(record, public_id=existing.public_id, created_at=existing.created_at)
        else:
            saved = record
        self._sessions[record.project_id] = saved
        return saved

    def list_documents(self, project_id: str) -> list[DesignDocumentRecord]:
        items = [d for d in self._docs.values() if d.project_id == project_id]
        items.sort(key=lambda d: d.version_no, reverse=True)
        return items

    def get_document(self, doc_id: str) -> DesignDocumentRecord | None:
        return self._docs.get(doc_id)

    def create_document(self, record: DesignDocumentRecord) -> DesignDocumentRecord:
        existing = self.list_documents(record.project_id)
        next_ver = (existing[0].version_no + 1) if existing else 1
        saved = replace(record, version_no=next_ver)
        self._docs[saved.public_id] = saved
        return saved

    def confirm_document(
        self,
        project_id: str,
        doc_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> DesignDocumentRecord:
        target = self._docs.get(doc_id)
        if target is None or target.project_id != project_id:
            raise NotFoundError("design document not found")
        for pid, doc in list(self._docs.items()):
            if doc.project_id == project_id and doc.status == "confirmed" and pid != doc_id:
                self._docs[pid] = replace(doc, status="superseded")
        confirmed = replace(
            target,
            status="confirmed",
            confirmed_by=confirmed_by,
            confirmed_at=confirmed_at,
        )
        self._docs[doc_id] = confirmed
        return confirmed

    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[DesignDocumentRecord]:
        items = [
            d
            for d in self._docs.values()
            if d.status == "confirmed"
            and (exclude_project_id is None or d.project_id != exclude_project_id)
        ]
        items.sort(key=lambda d: d.confirmed_at or d.created_at, reverse=True)
        return items[:limit]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DesignMessageRecord]:
        msgs = list(self._messages.get(project_id, []))
        return msgs[-limit:]

    def append_message(self, record: DesignMessageRecord) -> DesignMessageRecord:
        self._messages.setdefault(record.project_id, []).append(record)
        return record


class SqlDesignAssistantRepository:
    """SQLAlchemy MySQL implementation."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _resolve_project(session: Session, project_public_id: str) -> ProjectInstance:
        row = session.scalar(
            select(ProjectInstance).where(ProjectInstance.public_id == project_public_id)
        )
        if row is None:
            raise NotFoundError("project not found")
        return row

    @staticmethod
    def _to_session(row: ProjectDesignSession, project_public_id: str) -> DesignSessionRecord:
        return DesignSessionRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            requirement_override=row.requirement_override or "",
            constraints_input=row.constraints_input or "",
            attachments=tuple(row.attachments_json or ()),
            selected_resource_ids=tuple(str(x) for x in (row.selected_resource_ids_json or ())),
            selected_history_doc_ids=tuple(str(x) for x in (row.selected_history_doc_ids_json or ())),
            analysis_summary=row.analysis_summary or "",
            decisions=tuple(row.decisions_json or ()),
            selected_decisions=dict(row.selected_decisions_json or {}),
            review_summary=row.review_summary or "",
            coverage_items=tuple(row.coverage_items_json or ()),
            review_findings=tuple(row.review_findings_json or ()),
            last_model_used=row.last_model_used,
            updated_by=row.updated_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _to_doc(
        row: ProjectDesignDocument, project_public_id: str, project_name: str
    ) -> DesignDocumentRecord:
        return DesignDocumentRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            project_name=project_name,
            version_no=int(row.version_no),
            title=row.title,
            status=row.status,
            content_markdown=row.content_markdown,
            source_summary=dict(row.source_summary_json or {}),
            note=row.note or "",
            created_by=row.created_by,
            created_at=row.created_at,
            confirmed_by=row.confirmed_by,
            confirmed_at=row.confirmed_at,
        )

    @staticmethod
    def _to_message(row: ProjectDesignMessage, project_public_id: str) -> DesignMessageRecord:
        return DesignMessageRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            role=row.role,
            content=row.content,
            suggested_markdown=row.suggested_markdown,
            created_by=row.created_by,
            created_at=row.created_at,
        )

    def get_session(self, project_id: str) -> DesignSessionRecord | None:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return None
            row = session.scalar(
                select(ProjectDesignSession).where(ProjectDesignSession.project_id == proj.id)
            )
            return self._to_session(row, proj.public_id) if row is not None else None

    def upsert_session(self, record: DesignSessionRecord) -> DesignSessionRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            row = session.scalar(
                select(ProjectDesignSession).where(ProjectDesignSession.project_id == proj.id)
            )
            if row is None:
                row = ProjectDesignSession(
                    public_id=record.public_id,
                    project_id=proj.id,
                    requirement_override=record.requirement_override,
                    constraints_input=record.constraints_input,
                    attachments_json=list(record.attachments),
                    selected_resource_ids_json=list(record.selected_resource_ids),
                    selected_history_doc_ids_json=list(record.selected_history_doc_ids),
                    analysis_summary=record.analysis_summary,
                    decisions_json=list(record.decisions),
                    selected_decisions_json=dict(record.selected_decisions),
                    review_summary=record.review_summary,
                    coverage_items_json=list(record.coverage_items),
                    review_findings_json=list(record.review_findings),
                    last_model_used=record.last_model_used,
                    updated_by=record.updated_by,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                )
                session.add(row)
            else:
                row.requirement_override = record.requirement_override
                row.constraints_input = record.constraints_input
                row.attachments_json = list(record.attachments)
                row.selected_resource_ids_json = list(record.selected_resource_ids)
                row.selected_history_doc_ids_json = list(record.selected_history_doc_ids)
                row.analysis_summary = record.analysis_summary
                row.decisions_json = list(record.decisions)
                row.selected_decisions_json = dict(record.selected_decisions)
                row.review_summary = record.review_summary
                row.coverage_items_json = list(record.coverage_items)
                row.review_findings_json = list(record.review_findings)
                row.last_model_used = record.last_model_used
                row.updated_by = record.updated_by
                row.updated_at = record.updated_at
            session.commit()
            session.refresh(row)
            return self._to_session(row, proj.public_id)

    def list_documents(self, project_id: str) -> list[DesignDocumentRecord]:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = session.scalars(
                select(ProjectDesignDocument)
                .where(ProjectDesignDocument.project_id == proj.id)
                .order_by(desc(ProjectDesignDocument.version_no))
            ).all()
            return [self._to_doc(r, proj.public_id, proj.name) for r in rows]

    def get_document(self, doc_id: str) -> DesignDocumentRecord | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectDesignDocument).where(ProjectDesignDocument.public_id == doc_id)
            )
            if row is None:
                return None
            proj = session.get(ProjectInstance, row.project_id)
            if proj is None:
                return None
            return self._to_doc(row, proj.public_id, proj.name)

    def create_document(self, record: DesignDocumentRecord) -> DesignDocumentRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            latest = session.scalar(
                select(ProjectDesignDocument.version_no)
                .where(ProjectDesignDocument.project_id == proj.id)
                .order_by(desc(ProjectDesignDocument.version_no))
                .limit(1)
            )
            next_ver = (int(latest) + 1) if latest is not None else 1
            row = ProjectDesignDocument(
                public_id=record.public_id,
                project_id=proj.id,
                version_no=next_ver,
                title=record.title,
                status=record.status,
                content_markdown=record.content_markdown,
                source_summary_json=dict(record.source_summary),
                note=record.note,
                created_by=record.created_by,
                created_at=record.created_at,
                confirmed_by=record.confirmed_by,
                confirmed_at=record.confirmed_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return self._to_doc(row, proj.public_id, proj.name)

    def confirm_document(
        self,
        project_id: str,
        doc_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> DesignDocumentRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, project_id)
            target = session.scalar(
                select(ProjectDesignDocument).where(
                    ProjectDesignDocument.public_id == doc_id,
                    ProjectDesignDocument.project_id == proj.id,
                )
            )
            if target is None:
                raise NotFoundError("design document not found")
            prev_confirmed = session.scalars(
                select(ProjectDesignDocument).where(
                    ProjectDesignDocument.project_id == proj.id,
                    ProjectDesignDocument.status == "confirmed",
                    ProjectDesignDocument.id != target.id,
                )
            ).all()
            for item in prev_confirmed:
                item.status = "superseded"
            target.status = "confirmed"
            target.confirmed_by = confirmed_by
            target.confirmed_at = confirmed_at
            session.commit()
            session.refresh(target)
            return self._to_doc(target, proj.public_id, proj.name)

    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[DesignDocumentRecord]:
        with self._session_factory() as session:
            stmt = (
                select(ProjectDesignDocument, ProjectInstance)
                .join(ProjectInstance, ProjectInstance.id == ProjectDesignDocument.project_id)
                .where(ProjectDesignDocument.status == "confirmed")
                .order_by(
                    desc(ProjectDesignDocument.confirmed_at),
                    desc(ProjectDesignDocument.created_at),
                )
                .limit(limit)
            )
            if exclude_project_id is not None:
                stmt = stmt.where(ProjectInstance.public_id != exclude_project_id)
            rows = session.execute(stmt).all()
            return [self._to_doc(doc, proj.public_id, proj.name) for doc, proj in rows]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DesignMessageRecord]:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = session.scalars(
                select(ProjectDesignMessage)
                .where(ProjectDesignMessage.project_id == proj.id)
                .order_by(desc(ProjectDesignMessage.created_at))
                .limit(limit)
            ).all()
            rows.reverse()
            return [self._to_message(r, proj.public_id) for r in rows]

    def append_message(self, record: DesignMessageRecord) -> DesignMessageRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            row = ProjectDesignMessage(
                public_id=record.public_id,
                project_id=proj.id,
                role=record.role,
                content=record.content,
                suggested_markdown=record.suggested_markdown,
                created_by=record.created_by,
                created_at=record.created_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return self._to_message(row, proj.public_id)
