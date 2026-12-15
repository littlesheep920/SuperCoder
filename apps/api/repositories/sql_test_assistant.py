"""Repository for the Stage-4 Integration Testing Report Agent Workbench."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_stage_workflow import ProjectInstance
from ..db.models_test_assistant import (
    ProjectTestDocument,
    ProjectTestMessage,
    ProjectTestSession,
)
from ..domain.errors import NotFoundError

__all__ = [
    "MemoryTestAssistantRepository",
    "SqlTestAssistantRepository",
    "TestAssistantRepository",
    "TestDocumentRecord",
    "TestMessageRecord",
    "TestSessionRecord",
]


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class TestSessionRecord:
    public_id: str
    project_id: str
    raw_test_input: str
    environment_notes: str
    attachments: tuple[dict[str, Any], ...]
    selected_resource_ids: tuple[str, ...]
    selected_history_doc_ids: tuple[str, ...]
    analysis_summary: str
    verdict_recommendation: str
    coverage_items: tuple[dict[str, Any], ...]
    defects: tuple[dict[str, Any], ...]
    followups: tuple[dict[str, Any], ...]
    followup_answers: dict[str, Any]
    last_model_used: str | None
    updated_by: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.public_id,
            "project_id": self.project_id,
            "raw_test_input": self.raw_test_input,
            "environment_notes": self.environment_notes,
            "attachments": list(self.attachments),
            "selected_resource_ids": list(self.selected_resource_ids),
            "selected_history_doc_ids": list(self.selected_history_doc_ids),
            "analysis_summary": self.analysis_summary,
            "verdict_recommendation": self.verdict_recommendation,
            "coverage_items": list(self.coverage_items),
            "defects": list(self.defects),
            "followups": list(self.followups),
            "followup_answers": dict(self.followup_answers),
            "last_model_used": self.last_model_used,
            "updated_by": self.updated_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class TestDocumentRecord:
    public_id: str
    project_id: str
    project_name: str
    version_no: int
    title: str
    verdict: str
    status: str
    content_markdown: str
    metrics_summary: dict[str, Any]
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
            "verdict": self.verdict,
            "status": self.status,
            "metrics_summary": dict(self.metrics_summary),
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
class TestMessageRecord:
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


class TestAssistantRepository(Protocol):
    def get_session(self, project_id: str) -> TestSessionRecord | None: ...
    def upsert_session(self, record: TestSessionRecord) -> TestSessionRecord: ...
    def list_documents(self, project_id: str) -> list[TestDocumentRecord]: ...
    def get_document(self, doc_id: str) -> TestDocumentRecord | None: ...
    def create_document(self, record: TestDocumentRecord) -> TestDocumentRecord: ...
    def confirm_document(
        self, project_id: str, doc_id: str, *, confirmed_by: str, confirmed_at: datetime
    ) -> TestDocumentRecord: ...
    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[TestDocumentRecord]: ...
    def list_messages(self, project_id: str, *, limit: int = 50) -> list[TestMessageRecord]: ...
    def append_message(self, record: TestMessageRecord) -> TestMessageRecord: ...


class MemoryTestAssistantRepository:
    """In-memory implementation for unit tests."""

    def __init__(self) -> None:
        self._sessions: dict[str, TestSessionRecord] = {}
        self._docs: dict[str, TestDocumentRecord] = {}
        self._messages: dict[str, list[TestMessageRecord]] = {}

    def get_session(self, project_id: str) -> TestSessionRecord | None:
        return self._sessions.get(project_id)

    def upsert_session(self, record: TestSessionRecord) -> TestSessionRecord:
        self._sessions[record.project_id] = record
        return record

    def list_documents(self, project_id: str) -> list[TestDocumentRecord]:
        items = [d for d in self._docs.values() if d.project_id == project_id]
        items.sort(key=lambda d: d.version_no, reverse=True)
        return items

    def get_document(self, doc_id: str) -> TestDocumentRecord | None:
        return self._docs.get(doc_id)

    def create_document(self, record: TestDocumentRecord) -> TestDocumentRecord:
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
    ) -> TestDocumentRecord:
        target = self._docs.get(doc_id)
        if target is None or target.project_id != project_id:
            raise NotFoundError("test report document not found")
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
    ) -> list[TestDocumentRecord]:
        items = [
            d
            for d in self._docs.values()
            if d.status == "confirmed"
            and (exclude_project_id is None or d.project_id != exclude_project_id)
        ]
        items.sort(key=lambda d: d.confirmed_at or d.created_at, reverse=True)
        return items[:limit]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[TestMessageRecord]:
        msgs = list(self._messages.get(project_id, []))
        return msgs[-limit:]

    def append_message(self, record: TestMessageRecord) -> TestMessageRecord:
        self._messages.setdefault(record.project_id, []).append(record)
        return record


class SqlTestAssistantRepository:
    """MySQL-backed repository for Stage-4 testing sessions, reports, and side chat."""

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
    def _to_session(row: ProjectTestSession, project_public_id: str) -> TestSessionRecord:
        return TestSessionRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            raw_test_input=row.raw_test_input or "",
            environment_notes=row.environment_notes or "",
            attachments=tuple(row.attachments_json or ()),
            selected_resource_ids=tuple(row.selected_resource_ids_json or ()),
            selected_history_doc_ids=tuple(row.selected_history_doc_ids_json or ()),
            analysis_summary=row.analysis_summary or "",
            verdict_recommendation=row.verdict_recommendation or "pending",
            coverage_items=tuple(row.coverage_items_json or ()),
            defects=tuple(row.defects_json or ()),
            followups=tuple(row.followups_json or ()),
            followup_answers=dict(row.followup_answers_json or {}),
            last_model_used=row.last_model_used,
            updated_by=row.updated_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _to_document(
        row: ProjectTestDocument, project_public_id: str, project_name: str
    ) -> TestDocumentRecord:
        return TestDocumentRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            project_name=project_name,
            version_no=row.version_no,
            title=row.title,
            verdict=row.verdict,
            status=row.status,
            content_markdown=row.content_markdown,
            metrics_summary=dict(row.metrics_summary_json or {}),
            source_summary=dict(row.source_summary_json or {}),
            note=row.note or "",
            created_by=row.created_by,
            created_at=row.created_at,
            confirmed_by=row.confirmed_by,
            confirmed_at=row.confirmed_at,
        )

    @staticmethod
    def _to_message(row: ProjectTestMessage, project_public_id: str) -> TestMessageRecord:
        return TestMessageRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            role=row.role,
            content=row.content,
            suggested_markdown=row.suggested_markdown,
            created_by=row.created_by,
            created_at=row.created_at,
        )

    def get_session(self, project_id: str) -> TestSessionRecord | None:
        with self._session_factory() as s:
            proj = s.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return None
            row = s.scalar(select(ProjectTestSession).where(ProjectTestSession.project_id == proj.id))
            return self._to_session(row, project_id) if row is not None else None

    def upsert_session(self, record: TestSessionRecord) -> TestSessionRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, record.project_id)
            row = s.scalar(select(ProjectTestSession).where(ProjectTestSession.project_id == proj.id))
            if row is None:
                row = ProjectTestSession(
                    public_id=record.public_id,
                    project_id=proj.id,
                    raw_test_input=record.raw_test_input,
                    environment_notes=record.environment_notes,
                    attachments_json=list(record.attachments),
                    selected_resource_ids_json=list(record.selected_resource_ids),
                    selected_history_doc_ids_json=list(record.selected_history_doc_ids),
                    analysis_summary=record.analysis_summary,
                    verdict_recommendation=record.verdict_recommendation,
                    coverage_items_json=list(record.coverage_items),
                    defects_json=list(record.defects),
                    followups_json=list(record.followups),
                    followup_answers_json=dict(record.followup_answers),
                    last_model_used=record.last_model_used,
                    updated_by=record.updated_by,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                )
                s.add(row)
            else:
                row.raw_test_input = record.raw_test_input
                row.environment_notes = record.environment_notes
                row.attachments_json = list(record.attachments)
                row.selected_resource_ids_json = list(record.selected_resource_ids)
                row.selected_history_doc_ids_json = list(record.selected_history_doc_ids)
                row.analysis_summary = record.analysis_summary
                row.verdict_recommendation = record.verdict_recommendation
                row.coverage_items_json = list(record.coverage_items)
                row.defects_json = list(record.defects)
                row.followups_json = list(record.followups)
                row.followup_answers_json = dict(record.followup_answers)
                row.last_model_used = record.last_model_used
                row.updated_by = record.updated_by
                row.updated_at = record.updated_at
            s.commit()
            s.refresh(row)
            return self._to_session(row, record.project_id)

    def list_documents(self, project_id: str) -> list[TestDocumentRecord]:
        with self._session_factory() as s:
            proj = s.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = (
                s.scalars(
                    select(ProjectTestDocument)
                    .where(ProjectTestDocument.project_id == proj.id)
                    .order_by(ProjectTestDocument.version_no.desc())
                )
                .all()
            )
            return [self._to_document(r, proj.public_id, proj.name) for r in rows]

    def get_document(self, doc_id: str) -> TestDocumentRecord | None:
        with self._session_factory() as s:
            row = s.execute(
                select(ProjectTestDocument, ProjectInstance)
                .join(ProjectInstance, ProjectTestDocument.project_id == ProjectInstance.id)
                .where(ProjectTestDocument.public_id == doc_id)
            ).first()
            if row is None:
                return None
            doc_row, proj_row = row
            return self._to_document(doc_row, proj_row.public_id, proj_row.name)

    def create_document(self, record: TestDocumentRecord) -> TestDocumentRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, record.project_id)
            max_ver = s.scalar(
                select(func.coalesce(func.max(ProjectTestDocument.version_no), 0)).where(
                    ProjectTestDocument.project_id == proj.id
                )
            )
            next_ver = int(max_ver or 0) + 1
            row = ProjectTestDocument(
                public_id=record.public_id,
                project_id=proj.id,
                version_no=next_ver,
                title=record.title,
                verdict=record.verdict,
                status=record.status,
                content_markdown=record.content_markdown,
                metrics_summary_json=dict(record.metrics_summary),
                source_summary_json=dict(record.source_summary),
                note=record.note,
                created_by=record.created_by,
                created_at=record.created_at,
                confirmed_by=record.confirmed_by,
                confirmed_at=record.confirmed_at,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            return self._to_document(row, proj.public_id, proj.name)

    def confirm_document(
        self,
        project_id: str,
        doc_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> TestDocumentRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, project_id)
            row = s.scalar(
                select(ProjectTestDocument).where(
                    ProjectTestDocument.project_id == proj.id,
                    ProjectTestDocument.public_id == doc_id,
                )
            )
            if row is None:
                raise NotFoundError("test report document not found")
            s.execute(
                update(ProjectTestDocument)
                .where(
                    ProjectTestDocument.project_id == proj.id,
                    ProjectTestDocument.status == "confirmed",
                    ProjectTestDocument.id != row.id,
                )
                .values(status="superseded")
            )
            row.status = "confirmed"
            row.confirmed_by = confirmed_by
            row.confirmed_at = confirmed_at
            s.commit()
            s.refresh(row)
            return self._to_document(row, proj.public_id, proj.name)

    def list_confirmed_documents(
        self, *, exclude_project_id: str | None = None, limit: int = 30
    ) -> list[TestDocumentRecord]:
        with self._session_factory() as s:
            stmt = (
                select(ProjectTestDocument, ProjectInstance)
                .join(ProjectInstance, ProjectTestDocument.project_id == ProjectInstance.id)
                .where(ProjectTestDocument.status == "confirmed")
                .order_by(ProjectTestDocument.confirmed_at.desc(), ProjectTestDocument.created_at.desc())
                .limit(limit)
            )
            if exclude_project_id:
                stmt = stmt.where(ProjectInstance.public_id != exclude_project_id)
            rows = s.execute(stmt).all()
            return [self._to_document(d, p.public_id, p.name) for d, p in rows]

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[TestMessageRecord]:
        with self._session_factory() as s:
            proj = s.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = (
                s.scalars(
                    select(ProjectTestMessage)
                    .where(ProjectTestMessage.project_id == proj.id)
                    .order_by(ProjectTestMessage.created_at.asc(), ProjectTestMessage.id.asc())
                )
                .all()
            )
            return [self._to_message(r, proj.public_id) for r in rows[-limit:]]

    def append_message(self, record: TestMessageRecord) -> TestMessageRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, record.project_id)
            row = ProjectTestMessage(
                public_id=record.public_id,
                project_id=proj.id,
                role=record.role,
                content=record.content,
                suggested_markdown=record.suggested_markdown,
                created_by=record.created_by,
                created_at=record.created_at,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            return self._to_message(row, proj.public_id)
