"""Persistence for the Stage-1 Requirement Analysis AI Workbench."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_requirement_assistant import (
    ProjectRequirementDocument,
    ProjectRequirementMessage,
    ProjectRequirementSession,
)
from ..db.models_stage_workflow import ProjectInstance
from ..domain.errors import NotFoundError

__all__ = [
    "MemoryRequirementAssistantRepository",
    "RequirementAssistantRepository",
    "RequirementDocumentRecord",
    "RequirementMessageRecord",
    "RequirementSessionRecord",
    "SqlRequirementAssistantRepository",
]


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class RequirementSessionRecord:
    public_id: str
    project_id: str
    raw_input: str
    attachments: tuple[dict[str, Any], ...]
    selected_resource_ids: tuple[str, ...]
    selected_history_doc_ids: tuple[str, ...]
    diagnosis_summary: str
    checklist_items: tuple[dict[str, Any], ...]
    ambiguities: tuple[dict[str, Any], ...]
    clarifications: dict[str, Any]
    last_model_used: str | None
    updated_by: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.public_id,
            "project_id": self.project_id,
            "raw_input": self.raw_input,
            "attachments": list(self.attachments),
            "selected_resource_ids": list(self.selected_resource_ids),
            "selected_history_doc_ids": list(self.selected_history_doc_ids),
            "diagnosis_summary": self.diagnosis_summary,
            "checklist_items": list(self.checklist_items),
            "ambiguities": list(self.ambiguities),
            "clarifications": dict(self.clarifications),
            "last_model_used": self.last_model_used,
            "updated_by": self.updated_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class RequirementDocumentRecord:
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
class RequirementMessageRecord:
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


class RequirementAssistantRepository(Protocol):
    def get_session(self, project_id: str) -> RequirementSessionRecord | None: ...
    def upsert_session(self, record: RequirementSessionRecord) -> RequirementSessionRecord: ...
    def list_documents(self, project_id: str) -> list[RequirementDocumentRecord]: ...
    def get_document(self, doc_id: str) -> RequirementDocumentRecord | None: ...
    def create_document(self, record: RequirementDocumentRecord) -> RequirementDocumentRecord: ...
    def confirm_document(
        self,
        project_id: str,
        doc_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> RequirementDocumentRecord: ...
    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[RequirementDocumentRecord]: ...
    def list_messages(self, project_id: str, *, limit: int = 50) -> list[RequirementMessageRecord]: ...
    def append_message(self, record: RequirementMessageRecord) -> RequirementMessageRecord: ...


class MemoryRequirementAssistantRepository:
    """In-memory implementation for unit tests."""

    def __init__(self) -> None:
        self._sessions: dict[str, RequirementSessionRecord] = {}
        self._docs: dict[str, RequirementDocumentRecord] = {}
        self._messages: dict[str, list[RequirementMessageRecord]] = {}

    def get_session(self, project_id: str) -> RequirementSessionRecord | None:
        return self._sessions.get(project_id)

    def upsert_session(self, record: RequirementSessionRecord) -> RequirementSessionRecord:
        existing = self._sessions.get(record.project_id)
        if existing is not None:
            saved = replace(record, public_id=existing.public_id, created_at=existing.created_at)
        else:
            saved = record
        self._sessions[record.project_id] = saved
        return saved

    def list_documents(self, project_id: str) -> list[RequirementDocumentRecord]:
        items = [d for d in self._docs.values() if d.project_id == project_id]
        items.sort(key=lambda d: d.version_no, reverse=True)
        return items

    def get_document(self, doc_id: str) -> RequirementDocumentRecord | None:
        return self._docs.get(doc_id)

    def create_document(self, record: RequirementDocumentRecord) -> RequirementDocumentRecord:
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
    ) -> RequirementDocumentRecord:
        target = self._docs.get(doc_id)
        if target is None or target.project_id != project_id:
            raise NotFoundError("requirement document not found")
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
    ) -> list[RequirementDocumentRecord]:
        items = [
            d
            for d in self._docs.values()
            if d.status == "confirmed"
            and (exclude_project_id is None or d.project_id != exclude_project_id)
        ]
        items.sort(key=lambda d: d.confirmed_at or d.created_at, reverse=True)
        return items[:limit]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[RequirementMessageRecord]:
        msgs = list(self._messages.get(project_id, []))
        return msgs[-limit:]

    def append_message(self, record: RequirementMessageRecord) -> RequirementMessageRecord:
        self._messages.setdefault(record.project_id, []).append(record)
        return record


class SqlRequirementAssistantRepository:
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
    def _to_session(row: ProjectRequirementSession, project_public_id: str) -> RequirementSessionRecord:
        return RequirementSessionRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            raw_input=row.raw_input or "",
            attachments=tuple(row.attachments_json or ()),
            selected_resource_ids=tuple(str(x) for x in (row.selected_resource_ids_json or ())),
            selected_history_doc_ids=tuple(str(x) for x in (row.selected_history_doc_ids_json or ())),
            diagnosis_summary=row.diagnosis_summary or "",
            checklist_items=tuple(row.checklist_items_json or ()),
            ambiguities=tuple(row.ambiguities_json or ()),
            clarifications=dict(row.clarifications_json or {}),
            last_model_used=row.last_model_used,
            updated_by=row.updated_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _to_doc(
        row: ProjectRequirementDocument, project_public_id: str, project_name: str
    ) -> RequirementDocumentRecord:
        return RequirementDocumentRecord(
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
    def _to_message(row: ProjectRequirementMessage, project_public_id: str) -> RequirementMessageRecord:
        return RequirementMessageRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            role=row.role,
            content=row.content,
            suggested_markdown=row.suggested_markdown,
            created_by=row.created_by,
            created_at=row.created_at,
        )

    def get_session(self, project_id: str) -> RequirementSessionRecord | None:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return None
            row = session.scalar(
                select(ProjectRequirementSession).where(ProjectRequirementSession.project_id == proj.id)
            )
            return self._to_session(row, proj.public_id) if row is not None else None

    def upsert_session(self, record: RequirementSessionRecord) -> RequirementSessionRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            row = session.scalar(
                select(ProjectRequirementSession).where(ProjectRequirementSession.project_id == proj.id)
            )
            if row is None:
                row = ProjectRequirementSession(
                    public_id=record.public_id,
                    project_id=proj.id,
                    raw_input=record.raw_input,
                    attachments_json=list(record.attachments),
                    selected_resource_ids_json=list(record.selected_resource_ids),
                    selected_history_doc_ids_json=list(record.selected_history_doc_ids),
                    diagnosis_summary=record.diagnosis_summary,
                    checklist_items_json=list(record.checklist_items),
                    ambiguities_json=list(record.ambiguities),
                    clarifications_json=dict(record.clarifications),
                    last_model_used=record.last_model_used,
                    updated_by=record.updated_by,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                )
                session.add(row)
            else:
                row.raw_input = record.raw_input
                row.attachments_json = list(record.attachments)
                row.selected_resource_ids_json = list(record.selected_resource_ids)
                row.selected_history_doc_ids_json = list(record.selected_history_doc_ids)
                row.diagnosis_summary = record.diagnosis_summary
                row.checklist_items_json = list(record.checklist_items)
                row.ambiguities_json = list(record.ambiguities)
                row.clarifications_json = dict(record.clarifications)
                row.last_model_used = record.last_model_used
                row.updated_by = record.updated_by
                row.updated_at = record.updated_at
            session.commit()
            session.refresh(row)
            return self._to_session(row, proj.public_id)

    def list_documents(self, project_id: str) -> list[RequirementDocumentRecord]:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = session.scalars(
                select(ProjectRequirementDocument)
                .where(ProjectRequirementDocument.project_id == proj.id)
                .order_by(desc(ProjectRequirementDocument.version_no))
            ).all()
            return [self._to_doc(r, proj.public_id, proj.name) for r in rows]

    def get_document(self, doc_id: str) -> RequirementDocumentRecord | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectRequirementDocument).where(ProjectRequirementDocument.public_id == doc_id)
            )
            if row is None:
                return None
            proj = session.get(ProjectInstance, row.project_id)
            if proj is None:
                return None
            return self._to_doc(row, proj.public_id, proj.name)

    def create_document(self, record: RequirementDocumentRecord) -> RequirementDocumentRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            latest = session.scalar(
                select(ProjectRequirementDocument.version_no)
                .where(ProjectRequirementDocument.project_id == proj.id)
                .order_by(desc(ProjectRequirementDocument.version_no))
                .limit(1)
            )
            next_ver = (int(latest) + 1) if latest is not None else 1
            row = ProjectRequirementDocument(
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
    ) -> RequirementDocumentRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, project_id)
            target = session.scalar(
                select(ProjectRequirementDocument).where(
                    ProjectRequirementDocument.public_id == doc_id,
                    ProjectRequirementDocument.project_id == proj.id,
                )
            )
            if target is None:
                raise NotFoundError("requirement document not found")
            prev_confirmed = session.scalars(
                select(ProjectRequirementDocument).where(
                    ProjectRequirementDocument.project_id == proj.id,
                    ProjectRequirementDocument.status == "confirmed",
                    ProjectRequirementDocument.id != target.id,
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
    ) -> list[RequirementDocumentRecord]:
        with self._session_factory() as session:
            stmt = (
                select(ProjectRequirementDocument, ProjectInstance)
                .join(ProjectInstance, ProjectInstance.id == ProjectRequirementDocument.project_id)
                .where(ProjectRequirementDocument.status == "confirmed")
                .order_by(
                    desc(ProjectRequirementDocument.confirmed_at),
                    desc(ProjectRequirementDocument.created_at),
                )
                .limit(limit)
            )
            if exclude_project_id is not None:
                stmt = stmt.where(ProjectInstance.public_id != exclude_project_id)
            rows = session.execute(stmt).all()
            return [self._to_doc(doc, proj.public_id, proj.name) for doc, proj in rows]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[RequirementMessageRecord]:
        with self._session_factory() as session:
            proj = session.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = session.scalars(
                select(ProjectRequirementMessage)
                .where(ProjectRequirementMessage.project_id == proj.id)
                .order_by(desc(ProjectRequirementMessage.created_at))
                .limit(limit)
            ).all()
            rows.reverse()
            return [self._to_message(r, proj.public_id) for r in rows]

    def append_message(self, record: RequirementMessageRecord) -> RequirementMessageRecord:
        with self._session_factory() as session:
            proj = self._resolve_project(session, record.project_id)
            row = ProjectRequirementMessage(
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
