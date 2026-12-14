"""Persistence for automated verification runs (SQLAlchemy + in-memory store)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from ..db.models_resource import ResourceVersion
from ..db.models_stage_workflow import ResourceVerificationRun

__all__ = [
    "MemoryVerificationRepository",
    "SqlVerificationRepository",
    "VerificationRepository",
    "VerificationRunRecord",
    "VerificationSummary",
]


@dataclass(frozen=True, slots=True)
class VerificationRunRecord:
    public_id: str
    version_public_id: str
    artifact_hash: str
    verifier_mode: str
    status: str  # "passed" | "failed" | "error"
    overall_score: int | None
    dimension_scores: dict[str, Any]
    case_results: list[dict[str, Any]]
    model_used: str | None
    summary: str
    triggered_by: str
    started_at: datetime
    finished_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "verification_id": self.public_id,
            "version_id": self.version_public_id,
            "artifact_hash": self.artifact_hash,
            "verifier_mode": self.verifier_mode,
            "status": self.status,
            "overall_score": self.overall_score,
            "dimension_scores": dict(self.dimension_scores),
            "case_results": list(self.case_results),
            "model_used": self.model_used,
            "summary": self.summary,
            "triggered_by": self.triggered_by,
            "started_at": _iso_utc(self.started_at),
            "finished_at": _iso_utc(self.finished_at) if self.finished_at else None,
        }


@dataclass(frozen=True, slots=True)
class VerificationSummary:
    passed: bool
    overall_score: int | None
    verifier_mode: str | None = None
    finished_at: datetime | None = None


class VerificationRepository(Protocol):
    def add(self, record: VerificationRunRecord) -> VerificationRunRecord: ...
    def list_for_version(self, version_public_id: str, *, limit: int = 20) -> tuple[VerificationRunRecord, ...]: ...
    def latest_for_version(
        self, version_public_id: str, *, artifact_hash: str | None = None
    ) -> VerificationRunRecord | None: ...
    def latest_summaries_by_version(self) -> dict[str, VerificationSummary]: ...


class MemoryVerificationRepository:
    """In-memory verification repository used by unit/API tests and MySQL-free runs."""

    def __init__(self) -> None:
        self._records: list[VerificationRunRecord] = []

    def add(self, record: VerificationRunRecord) -> VerificationRunRecord:
        self._records.append(record)
        return record

    def list_for_version(self, version_public_id: str, *, limit: int = 20) -> tuple[VerificationRunRecord, ...]:
        matched = [r for r in self._records if r.version_public_id == version_public_id]
        matched.sort(key=lambda r: (r.started_at, r.public_id), reverse=True)
        return tuple(matched[:limit])

    def latest_for_version(
        self, version_public_id: str, *, artifact_hash: str | None = None
    ) -> VerificationRunRecord | None:
        for rec in self.list_for_version(version_public_id, limit=50):
            if artifact_hash is None or rec.artifact_hash == artifact_hash:
                return rec
        return None

    def latest_summaries_by_version(self) -> dict[str, VerificationSummary]:
        result: dict[str, VerificationSummary] = {}
        ordered = sorted(self._records, key=lambda r: (r.started_at, r.public_id), reverse=True)
        for rec in ordered:
            if rec.version_public_id not in result:
                result[rec.version_public_id] = VerificationSummary(
                    passed=rec.status == "passed",
                    overall_score=rec.overall_score,
                    verifier_mode=rec.verifier_mode,
                    finished_at=rec.finished_at,
                )
        return result


class SqlVerificationRepository:
    """MySQL-backed verification repository."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def add(self, record: VerificationRunRecord) -> VerificationRunRecord:
        with self._session_factory() as session:
            version_row = session.execute(
                select(ResourceVersion.id).where(ResourceVersion.public_id == record.version_public_id)
            ).scalar_one_or_none()
            if version_row is None:
                raise LookupError(f"resource version {record.version_public_id!r} not found")
            row = ResourceVerificationRun(
                public_id=record.public_id,
                resource_version_id=version_row,
                artifact_hash=record.artifact_hash,
                verifier_mode=record.verifier_mode,
                status=record.status,
                overall_score=record.overall_score,
                dimension_scores_json=dict(record.dimension_scores),
                case_results_json=list(record.case_results),
                model_used=record.model_used,
                summary=record.summary,
                triggered_by=record.triggered_by,
                started_at=record.started_at,
                finished_at=record.finished_at,
            )
            session.add(row)
            session.commit()
        return record

    def list_for_version(self, version_public_id: str, *, limit: int = 20) -> tuple[VerificationRunRecord, ...]:
        with self._session_factory() as session:
            stmt = (
                select(ResourceVerificationRun, ResourceVersion.public_id)
                .join(ResourceVersion, ResourceVersion.id == ResourceVerificationRun.resource_version_id)
                .where(ResourceVersion.public_id == version_public_id)
                .order_by(desc(ResourceVerificationRun.started_at), desc(ResourceVerificationRun.id))
                .limit(limit)
            )
            rows = session.execute(stmt).all()
            return tuple(_to_record(run, vid) for run, vid in rows)

    def latest_for_version(
        self, version_public_id: str, *, artifact_hash: str | None = None
    ) -> VerificationRunRecord | None:
        for rec in self.list_for_version(version_public_id, limit=20):
            if artifact_hash is None or rec.artifact_hash == artifact_hash:
                return rec
        return None

    def latest_summaries_by_version(self) -> dict[str, VerificationSummary]:
        with self._session_factory() as session:
            stmt = (
                select(ResourceVerificationRun, ResourceVersion.public_id)
                .join(ResourceVersion, ResourceVersion.id == ResourceVerificationRun.resource_version_id)
                .order_by(desc(ResourceVerificationRun.started_at), desc(ResourceVerificationRun.id))
            )
            result: dict[str, VerificationSummary] = {}
            for run, vid in session.execute(stmt).all():
                if vid not in result:
                    result[vid] = VerificationSummary(
                        passed=run.status == "passed",
                        overall_score=run.overall_score,
                        verifier_mode=run.verifier_mode,
                        finished_at=run.finished_at,
                    )
            return result


def _to_record(row: ResourceVerificationRun, version_public_id: str) -> VerificationRunRecord:
    return VerificationRunRecord(
        public_id=row.public_id,
        version_public_id=version_public_id,
        artifact_hash=row.artifact_hash,
        verifier_mode=row.verifier_mode,
        status=row.status,
        overall_score=row.overall_score,
        dimension_scores=dict(row.dimension_scores_json or {}),
        case_results=list(row.case_results_json or []),
        model_used=row.model_used,
        summary=row.summary,
        triggered_by=row.triggered_by,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )
