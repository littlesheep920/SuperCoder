"""Persistence for generated reports.

Two implementations, one shape:

* `SqlReportStore` writes through the shared session so a report is stored in the same
  transaction as everything else in the request;
* `InMemoryReportStore` exists so the service can be tested without a database, and it stores
  rather than echoes — a double that returns the record without keeping it would let every test
  pass against an empty history.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models_governance import GeneratedReport as GeneratedReportModel
from .report_service import GeneratedReport


class SqlReportStore:
    """Reports in MySQL, through the shared unit-of-work factory.

    The session comes from the unit of work rather than a second session factory: one connection
    strategy means a report cannot be written under different isolation or pooling settings than
    the rest of the request.
    """

    def __init__(self, uow_factory) -> None:
        self._uow_factory = uow_factory

    def _session(self, uow):
        """The SQLAlchemy session behind a unit of work, or None when it has no engine."""

        for attribute in ("session", "_session"):
            session = getattr(uow, attribute, None)
            if session is not None:
                return session
        return None

    def save(self, report: GeneratedReport) -> None:
        with self._uow_factory() as uow:
            session = self._session(uow)
            if session is None:
                # No engine in this deployment: fail loudly rather than pretend to store.
                raise RuntimeError("the report store needs a relational unit of work")
            session.add(
                GeneratedReportModel(
                    public_id=report.public_id,
                    requested_by=report.requested_by,
                    source_kind=report.source_kind,
                    source_text=report.source_text,
                    source_hash=report.source_hash,
                    title=report.title[:300],
                    report_markdown=report.markdown,
                    report_hash=report.report_hash,
                    llm_provider=report.llm_provider[:64],
                    model_id=report.model_id[:120],
                    prompt_version=report.prompt_version[:64],
                    temperature=0.0,
                    prompt_tokens=report.prompt_tokens,
                    completion_tokens=report.completion_tokens,
                    duration_ms=report.duration_ms,
                    created_at=report.created_at,
                )
            )
            session.flush()
            uow.commit()

    def list_recent(
        self, *, requested_by: str | None, limit: int = 50
    ) -> list[GeneratedReport]:
        with self._uow_factory() as uow:
            session = self._session(uow)
            if session is None:
                uow.commit()
                return []
            statement = select(GeneratedReportModel).order_by(
                GeneratedReportModel.created_at.desc(), GeneratedReportModel.id.desc()
            )
            if requested_by is not None:
                statement = statement.where(GeneratedReportModel.requested_by == requested_by)
            rows = list(session.execute(statement.limit(limit)).scalars())
            uow.commit()
            return [self._to_record(row) for row in rows]

    def get(self, public_id: str) -> GeneratedReport | None:
        with self._uow_factory() as uow:
            session = self._session(uow)
            if session is None:
                uow.commit()
                return None
            row = session.execute(
                select(GeneratedReportModel).where(GeneratedReportModel.public_id == public_id)
            ).scalar_one_or_none()
            uow.commit()
            return None if row is None else self._to_record(row)

    def _to_record(self, row: GeneratedReportModel) -> GeneratedReport:
        return GeneratedReport(
            public_id=row.public_id,
            title=row.title,
            markdown=row.report_markdown,
            report_hash=row.report_hash,
            source_kind=row.source_kind,
            source_text=row.source_text,
            source_hash=row.source_hash,
            llm_provider=row.llm_provider,
            model_id=row.model_id,
            prompt_version=row.prompt_version,
            requested_by=row.requested_by,
            created_at=row.created_at,
            prompt_tokens=row.prompt_tokens,
            completion_tokens=row.completion_tokens,
            duration_ms=row.duration_ms,
        )


class InMemoryReportStore:
    """Reports in a list, newest last. Used by tests and by the no-MySQL container."""

    def __init__(self) -> None:
        # Insertion order, which is also generation order. Sorting on it rather than on the
        # timestamp keeps two reports generated in the same microsecond in the order they were
        # produced, the way the SQL store's auto-increment id does.
        self._reports: list[GeneratedReport] = []

    def save(self, report: GeneratedReport) -> None:
        self._reports.append(copy.deepcopy(report))

    def list_recent(
        self, *, requested_by: str | None, limit: int = 50
    ) -> list[GeneratedReport]:
        selected = [
            report
            for report in self._reports
            if requested_by is None or report.requested_by == requested_by
        ]
        # Newest first. The list is in generation order, so reversing it is exact even when
        # two reports share a timestamp — which `created_at` sorting cannot distinguish.
        selected.reverse()
        return selected[:limit]

    def get(self, public_id: str) -> GeneratedReport | None:
        for report in self._reports:
            if report.public_id == public_id:
                return report
        return None
