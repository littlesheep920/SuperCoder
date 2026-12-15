"""SQLAlchemy 2 mappings for the Stage-3 Development Implementation AI Workbench."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, JSON, MEDIUMTEXT, TEXT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from .models_resource import Base, MYSQL_TABLE_OPTIONS

__all__ = [
    "ProjectDevMessage",
    "ProjectDevSession",
]


class ProjectDevSession(Base):
    __tablename__ = "project_dev_session"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pdev_public_id"),
        UniqueConstraint("project_id", name="uq_pdev_project"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", ondelete="CASCADE", onupdate="RESTRICT"),
        nullable=False,
    )
    context_override: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False, default="")
    extra_notes: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False, default="")
    attachments_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    selected_resource_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    plan_summary: Mapped[str] = mapped_column(TEXT, nullable=False, default="")
    tasks_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    extracted_assets_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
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


class ProjectDevMessage(Base):
    __tablename__ = "project_dev_message"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pdevm_public_id"),
        Index("idx_pdevm_project_created", "project_id", "created_at"),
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
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
