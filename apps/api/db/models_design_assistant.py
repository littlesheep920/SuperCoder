"""SQLAlchemy 2 mappings for the Stage-2 System Design AI Workbench."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, INTEGER, JSON, MEDIUMTEXT, TEXT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from .models_resource import Base, MYSQL_TABLE_OPTIONS

__all__ = [
    "ProjectDesignDocument",
    "ProjectDesignMessage",
    "ProjectDesignSession",
]


class ProjectDesignSession(Base):
    """Per-project system design workbench state (constraints, decisions, review)."""

    __tablename__ = "project_design_session"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pds_public_id"),
        UniqueConstraint("project_id", name="uq_pds_project"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", name="fk_pds_project", ondelete="CASCADE"),
        nullable=False,
    )
    requirement_override: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    constraints_input: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    attachments_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    selected_resource_ids_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    selected_history_doc_ids_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    analysis_summary: Mapped[str] = mapped_column(TEXT, nullable=False)
    decisions_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    selected_decisions_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    review_summary: Mapped[str] = mapped_column(TEXT, nullable=False)
    coverage_items_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    review_findings_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    last_model_used: Mapped[str | None] = mapped_column(VARCHAR(128), nullable=True)
    updated_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    )


class ProjectDesignDocument(Base):
    """Revisioned system design document (draft or confirmed) for a project."""

    __tablename__ = "project_design_document"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pdd_public_id"),
        UniqueConstraint("project_id", "version_no", name="uq_pdd_project_version"),
        Index("idx_pdd_status_confirmed", "status", "confirmed_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", name="fk_pdd_project", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(240), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, server_default=text("'draft'"))
    content_markdown: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    source_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    note: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False, server_default=text("''"))
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    confirmed_by: Mapped[str | None] = mapped_column(VARCHAR(160), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class ProjectDesignMessage(Base):
    """Context-aware side-chat message tied to a project's system design session."""

    __tablename__ = "project_design_message"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pdm_public_id"),
        Index("idx_pdm_project_created", "project_id", "created_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", name="fk_pdm_project", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    suggested_markdown: Mapped[str | None] = mapped_column(MEDIUMTEXT, nullable=True)
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
