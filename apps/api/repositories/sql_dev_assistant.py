"""Repository for the Stage-3 Development Implementation AI Workbench."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_dev_assistant import ProjectDevMessage, ProjectDevSession
from ..db.models_stage_workflow import ProjectInstance
from ..domain.errors import NotFoundError

__all__ = [
    "DevAssistantRepository",
    "DevMessageRecord",
    "DevSessionRecord",
    "MemoryDevAssistantRepository",
    "SqlDevAssistantRepository",
]


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class DevSessionRecord:
    public_id: str
    project_id: str
    context_override: str
    extra_notes: str
    attachments: tuple[dict[str, Any], ...]
    selected_resource_ids: tuple[str, ...]
    plan_summary: str
    tasks: tuple[dict[str, Any], ...]
    extracted_assets: tuple[dict[str, Any], ...]
    last_model_used: str | None
    updated_by: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.public_id,
            "project_id": self.project_id,
            "context_override": self.context_override,
            "extra_notes": self.extra_notes,
            "attachments": list(self.attachments),
            "selected_resource_ids": list(self.selected_resource_ids),
            "plan_summary": self.plan_summary,
            "tasks": list(self.tasks),
            "extracted_assets": list(self.extracted_assets),
            "last_model_used": self.last_model_used,
            "updated_by": self.updated_by,
            "created_at": _iso_utc(self.created_at),
            "updated_at": _iso_utc(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class DevMessageRecord:
    public_id: str
    project_id: str
    role: str
    content: str
    created_by: str
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.public_id,
            "project_id": self.project_id,
            "role": self.role,
            "content": self.content,
            "created_by": self.created_by,
            "created_at": _iso_utc(self.created_at),
        }


class DevAssistantRepository(Protocol):
    def get_session(self, project_id: str) -> DevSessionRecord | None: ...
    def upsert_session(self, record: DevSessionRecord) -> DevSessionRecord: ...
    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DevMessageRecord]: ...
    def append_message(self, record: DevMessageRecord) -> DevMessageRecord: ...


class MemoryDevAssistantRepository:
    """In-memory implementation for unit tests."""

    def __init__(self) -> None:
        self._sessions: dict[str, DevSessionRecord] = {}
        self._messages: dict[str, list[DevMessageRecord]] = {}

    def get_session(self, project_id: str) -> DevSessionRecord | None:
        return self._sessions.get(project_id)

    def upsert_session(self, record: DevSessionRecord) -> DevSessionRecord:
        self._sessions[record.project_id] = record
        return record

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DevMessageRecord]:
        items = list(self._messages.get(project_id, []))
        items.sort(key=lambda m: m.created_at)
        return items[-limit:]

    def append_message(self, record: DevMessageRecord) -> DevMessageRecord:
        self._messages.setdefault(record.project_id, []).append(record)
        return record


class SqlDevAssistantRepository:
    """MySQL-backed repository for Stage-3 development sessions and messages."""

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
    def _to_session(row: ProjectDevSession, project_public_id: str) -> DevSessionRecord:
        return DevSessionRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            context_override=row.context_override or "",
            extra_notes=row.extra_notes or "",
            attachments=tuple(row.attachments_json or ()),
            selected_resource_ids=tuple(row.selected_resource_ids_json or ()),
            plan_summary=row.plan_summary or "",
            tasks=tuple(row.tasks_json or ()),
            extracted_assets=tuple(row.extracted_assets_json or ()),
            last_model_used=row.last_model_used,
            updated_by=row.updated_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _to_message(row: ProjectDevMessage, project_public_id: str) -> DevMessageRecord:
        return DevMessageRecord(
            public_id=row.public_id,
            project_id=project_public_id,
            role=row.role,
            content=row.content,
            created_by=row.created_by,
            created_at=row.created_at,
        )

    def get_session(self, project_id: str) -> DevSessionRecord | None:
        with self._session_factory() as s:
            proj = s.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return None
            row = s.scalar(select(ProjectDevSession).where(ProjectDevSession.project_id == proj.id))
            return self._to_session(row, project_id) if row is not None else None

    def upsert_session(self, record: DevSessionRecord) -> DevSessionRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, record.project_id)
            row = s.scalar(select(ProjectDevSession).where(ProjectDevSession.project_id == proj.id))
            if row is None:
                row = ProjectDevSession(
                    public_id=record.public_id,
                    project_id=proj.id,
                    context_override=record.context_override,
                    extra_notes=record.extra_notes,
                    attachments_json=list(record.attachments),
                    selected_resource_ids_json=list(record.selected_resource_ids),
                    plan_summary=record.plan_summary,
                    tasks_json=list(record.tasks),
                    extracted_assets_json=list(record.extracted_assets),
                    last_model_used=record.last_model_used,
                    updated_by=record.updated_by,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                )
                s.add(row)
            else:
                row.context_override = record.context_override
                row.extra_notes = record.extra_notes
                row.attachments_json = list(record.attachments)
                row.selected_resource_ids_json = list(record.selected_resource_ids)
                row.plan_summary = record.plan_summary
                row.tasks_json = list(record.tasks)
                row.extracted_assets_json = list(record.extracted_assets)
                row.last_model_used = record.last_model_used
                row.updated_by = record.updated_by
                row.updated_at = record.updated_at
            s.commit()
            s.refresh(row)
            return self._to_session(row, record.project_id)

    def list_messages(self, project_id: str, *, limit: int = 50) -> list[DevMessageRecord]:
        with self._session_factory() as s:
            proj = s.scalar(select(ProjectInstance).where(ProjectInstance.public_id == project_id))
            if proj is None:
                return []
            rows = (
                s.scalars(
                    select(ProjectDevMessage)
                    .where(ProjectDevMessage.project_id == proj.id)
                    .order_by(ProjectDevMessage.created_at.asc(), ProjectDevMessage.id.asc())
                )
                .all()
            )
            return [self._to_message(r, project_id) for r in rows[-limit:]]

    def append_message(self, record: DevMessageRecord) -> DevMessageRecord:
        with self._session_factory() as s:
            proj = self._resolve_project(s, record.project_id)
            row = ProjectDevMessage(
                public_id=record.public_id,
                project_id=proj.id,
                role=record.role,
                content=record.content,
                created_by=record.created_by,
                created_at=record.created_at,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            return self._to_message(row, record.project_id)
