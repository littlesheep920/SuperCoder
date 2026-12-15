"""SQLAlchemy 2 mappings for the Stage-4 Integration Testing Report Agent Workbench."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, INTEGER, JSON, MEDIUMTEXT, TEXT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from .models_resource import Base, MYSQL_TABLE_OPTIONS

__all__ = [
    "ProjectTestDocument",
    "ProjectTestMessage",
    "ProjectTestSession",
]


class ProjectTestSession(Base):
    __tablename__ = "project_test_session"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pts_public_id"),
        UniqueConstraint("project_id", name="uq_pts_project"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    raw_test_input: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False, default="")
    environment_notes: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False, default="")
    attachments_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    selected_resource_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    selected_history_doc_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    analysis_summary: Mapped[str] = mapped_column(TEXT, nullable=False, default="")
    verdict_recommendation: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, default="pending")
    coverage_items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    defects_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    followups_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    followup_answers_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    last_model_used: Mapped[str | None] = mapped_column(VARCHAR(128), nullable=True)
    updated_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6)"),
        server_onupdate=text("CURRENT_TIMESTAMP(6)"),
    )


class ProjectTestDocument(Base):
    __tablename__ = "project_test_document"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ptd_public_id"),
        UniqueConstraint("project_id", "version_no", name="uq_ptd_project_version"),
        Index("idx_ptd_status_confirmed", "status", "confirmed_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(240), nullable=False)
    verdict: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, default="conditional_go")
    status: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, default="draft")
    content_markdown: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    metrics_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    source_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    note: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False, default="")
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    confirmed_by: Mapped[str | None] = mapped_column(VARCHAR(160), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ProjectTestMessage(Base):
    __tablename__ = "project_test_message"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ptm_public_id"),
        Index("idx_ptm_project_created", "project_id", "created_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    suggested_markdown: Mapped[str | None] = mapped_column(MEDIUMTEXT, nullable=True)
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
