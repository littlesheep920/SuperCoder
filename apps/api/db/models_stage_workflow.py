"""SQLAlchemy 2 mappings for automated verification and stage-based workflow reuse."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, JSON, SMALLINT, TEXT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from .models_resource import Base, MYSQL_TABLE_OPTIONS

__all__ = [
    "ProjectInstance",
    "ResourceVerificationRun",
    "StageResourceBinding",
    "StageReuseEvent",
    "WorkflowStage",
    "WorkflowTemplate",
]


class ResourceVerificationRun(Base):
    """Durable record of one automated sandbox / LLM-as-a-Judge verification."""

    __tablename__ = "resource_verification_run"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_rvr_public_id"),
        Index("idx_rvr_version_hash", "resource_version_id", "artifact_hash", "finished_at"),
        Index("idx_rvr_status", "status", "finished_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    resource_version_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("resource_version.id", name="fk_rvr_version", ondelete="RESTRICT"),
        nullable=False,
    )
    artifact_hash: Mapped[str] = mapped_column(VARCHAR(80), nullable=False)
    verifier_mode: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    overall_score: Mapped[int | None] = mapped_column(SMALLINT(unsigned=True), nullable=True)
    dimension_scores_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    case_results_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    model_used: Mapped[str | None] = mapped_column(VARCHAR(128), nullable=True)
    summary: Mapped[str] = mapped_column(TEXT, nullable=False)
    triggered_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


class WorkflowTemplate(Base):
    """User-defined engineering workflow template."""

    __tablename__ = "workflow_template"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_wt_public_id"),
        UniqueConstraint("slug", name="uq_wt_slug"),
        Index("idx_wt_creator", "created_by", "updated_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    slug: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    name: Mapped[str] = mapped_column(VARCHAR(200), nullable=False)
    description: Mapped[str] = mapped_column(TEXT, nullable=False)
    category: Mapped[str] = mapped_column(VARCHAR(64), nullable=False, server_default=text("'engineering'"))
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    )


class WorkflowStage(Base):
    """One ordered stage inside a workflow template."""

    __tablename__ = "workflow_stage"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ws_public_id"),
        UniqueConstraint("template_id", "stage_key", name="uq_ws_template_key"),
        Index("idx_ws_template_order", "template_id", "ordinal"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    template_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_template.id", name="fk_ws_template", ondelete="CASCADE"),
        nullable=False,
    )
    stage_key: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(200), nullable=False)
    description: Mapped[str] = mapped_column(TEXT, nullable=False)
    ordinal: Mapped[int] = mapped_column(SMALLINT(unsigned=True), nullable=False)


class ProjectInstance(Base):
    """A concrete engineering project progressing through a workflow template."""

    __tablename__ = "project_instance"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pi_public_id"),
        Index("idx_pi_template", "template_id", "updated_at"),
        Index("idx_pi_creator", "created_by", "updated_at"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    template_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_template.id", name="fk_pi_template", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(VARCHAR(200), nullable=False)
    description: Mapped[str] = mapped_column(TEXT, nullable=False)
    current_stage_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_stage.id", name="fk_pi_stage", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, server_default=text("'active'"))
    created_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    )


class StageResourceBinding(Base):
    """Proven resource deposited into a specific workflow stage."""

    __tablename__ = "stage_resource_binding"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_srb_public_id"),
        UniqueConstraint("stage_id", "resource_id", name="uq_srb_stage_resource"),
        Index("idx_srb_resource", "resource_id"),
        Index("idx_srb_template", "template_id", "stage_id"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    template_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_template.id", name="fk_srb_template", ondelete="CASCADE"),
        nullable=False,
    )
    stage_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_stage.id", name="fk_srb_stage", ondelete="CASCADE"),
        nullable=False,
    )
    resource_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("resource.id", name="fk_srb_resource", ondelete="RESTRICT"),
        nullable=False,
    )
    resource_version_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("resource_version.id", name="fk_srb_version", ondelete="RESTRICT"),
        nullable=False,
    )
    source_project_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", name="fk_srb_project", ondelete="SET NULL"),
        nullable=True,
    )
    note: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False, server_default=text("''"))
    bound_by: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    bound_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )


class StageReuseEvent(Base):
    """Cross-project adoption record for a resource within a project stage."""

    __tablename__ = "stage_reuse_event"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_sre_public_id"),
        Index("idx_sre_resource", "resource_id", "created_at"),
        Index("idx_sre_project_stage", "project_id", "stage_id"),
        MYSQL_TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(CHAR(26), nullable=False)
    project_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("project_instance.id", name="fk_sre_project", ondelete="CASCADE"),
        nullable=False,
    )
    stage_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("workflow_stage.id", name="fk_sre_stage", ondelete="CASCADE"),
        nullable=False,
    )
    resource_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("resource.id", name="fk_sre_resource", ondelete="RESTRICT"),
        nullable=False,
    )
    resource_version_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("resource_version.id", name="fk_sre_version", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_id: Mapped[str] = mapped_column(VARCHAR(160), nullable=False)
    feedback: Mapped[str] = mapped_column(VARCHAR(32), nullable=False, server_default=text("'adopted'"))
    comment: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    )
