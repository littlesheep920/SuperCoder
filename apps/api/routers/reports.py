"""Report endpoints.

`POST /reports/generate` turns pasted test material into a stored report. `GET /reports` and
`GET /reports/{id}` read the history. `GET /reports/{id}/markdown` and `.../docx` export it.

Why the export endpoints exist
------------------------------
The report leaves the platform as a file, so the hash stored at generation is something a reader
can check against what they downloaded. The Markdown route returns exactly the stored bytes; the
DOCX route renders those same bytes, so the two exports cannot disagree about content.

DOCX is produced only when the optional writer is installed. Without it the route answers 503
with a reason instead of emitting a broken file.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from ..application.report_service import (
    MAX_SOURCE_CHARS,
    ReportGenerationError,
    ReportService,
    ReportSource,
)
from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container
from ..domain.errors import NotFoundError, ServiceUnavailableError, ValidationError

router = APIRouter(tags=["Reports"])


class GenerateReportBody(BaseModel):
    """The material a report is written from."""

    source: str = Field(min_length=1, max_length=MAX_SOURCE_CHARS)
    source_kind: str = Field(default="freeform", pattern="^(freeform|structured|upstream_agent)$")


def _service(container: Container) -> ReportService:
    service = getattr(container, "reports", None)
    if service is None:
        raise ServiceUnavailableError(message="report generation requires MySQL")
    return service


def _payload(report) -> dict:
    return {
        "report_id": report.public_id,
        "title": report.title,
        "report_hash": report.report_hash,
        "source_kind": report.source_kind,
        "source_hash": report.source_hash,
        "llm_provider": report.llm_provider,
        "model_id": report.model_id,
        "prompt_version": report.prompt_version,
        "requested_by": report.requested_by,
        "created_at": report.created_at.isoformat(),
        "prompt_tokens": report.prompt_tokens,
        "completion_tokens": report.completion_tokens,
        "duration_ms": report.duration_ms,
    }


@router.post("/reports/generate", operation_id="generateReport", status_code=201)
def generate_report(
    body: GenerateReportBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
) -> dict:
    """Write a report from the supplied material and store it."""

    service = _service(container)
    try:
        report = service.generate(
            actor_id=auth.actor.subject_id,
            source=ReportSource(kind=body.source_kind, text=body.source),
        )
    except ReportGenerationError as error:
        # 503 when no model is configured, 422 when the model produced nothing usable. The two are
        # different problems for the caller: one is "try again later or configure a model", the
        # other is "the model did not deliver".
        if error.reason == "llm_unavailable":
            raise ServiceUnavailableError(
                message="report generation needs an enabled external model",
                detail=str(error),
            ) from error
        raise ValidationError(
            message="the model did not return a usable report",
            detail=f"{error.reason}: {error}",
        ) from error

    payload = _payload(report)
    payload["report_markdown"] = report.markdown
    return payload


@router.get("/reports", operation_id="listReports")
def list_reports(
    mine: bool = Query(default=False, description="Only reports you generated."),
    limit: int = Query(default=50, ge=1, le=200),
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
) -> dict:
    """Recent reports, newest first."""

    reports = _service(container).list_recent(
        actor_id=auth.actor.subject_id, mine_only=mine, limit=limit
    )
    return {
        "items": [_payload(report) for report in reports],
        "page": {"next_cursor": None, "has_more": False, "total": len(reports)},
    }


@router.get("/reports/{report_id}", operation_id="getReport")
def get_report(
    report_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
) -> dict:
    """One stored report, with its material and the document itself."""

    report = _service(container).get(report_id)
    if report is None:
        raise NotFoundError("report not found")
    payload = _payload(report)
    payload["source_text"] = report.source_text
    payload["report_markdown"] = report.markdown
    return payload


@router.get(
    "/reports/{report_id}/markdown",
    operation_id="exportReportMarkdown",
    response_class=Response,
)
def export_report_markdown(
    report_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
) -> Response:
    """The stored document, byte for byte, so its hash can be checked."""

    report = _service(container).get(report_id)
    if report is None:
        raise NotFoundError("report not found")

    filename = f"{report.public_id}.md"
    return Response(
        content=report.markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename={filename}; filename*=UTF-8''{quote(filename)}",
            "X-Report-Digest": report.report_hash,
        },
    )


@router.get(
    "/reports/{report_id}/docx",
    operation_id="exportReportDocx",
    response_class=Response,
)
def export_report_docx(
    report_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
) -> Response:
    """The same document as a Word file."""

    report = _service(container).get(report_id)
    if report is None:
        raise NotFoundError("report not found")

    from ..application.report_docx import DocxUnavailable, render_docx

    try:
        data = render_docx(title=report.title, markdown=report.markdown)
    except DocxUnavailable as error:
        raise ServiceUnavailableError(
            message="Word export is not available in this deployment",
            detail=str(error),
        ) from error

    filename = f"{report.public_id}.docx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
            "X-Report-Digest": report.report_hash,
        },
    )
