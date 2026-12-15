"""REST endpoints for the Stage-2 System Design AI Workbench."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["DesignAssistant"])


class DesignAttachmentItem(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    role: str = Field(default="input", pattern="^(input|reference)$")
    content: str = Field(default="", max_length=100_000)


class ParseDesignFileBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=3_000_000)


class SaveDesignInputBody(BaseModel):
    requirement_override: str | None = Field(default=None, max_length=100_000)
    constraints_input: str | None = Field(default=None, max_length=50_000)
    attachments: list[DesignAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class AnalyzeOptionsBody(BaseModel):
    requirement_override: str | None = Field(default=None, max_length=100_000)
    constraints_input: str | None = Field(default=None, max_length=50_000)
    attachments: list[DesignAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class SaveDecisionsBody(BaseModel):
    selected_decisions: dict[str, Any] = Field(default_factory=dict)


class GenerateDesignBody(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    extra_instruction: str = Field(default="", max_length=4000)
    selected_decisions: dict[str, Any] | None = None


class ReviewDesignBody(BaseModel):
    content_markdown: str | None = Field(default=None, max_length=200_000)


class ReviseDesignBody(BaseModel):
    current_markdown: str | None = Field(default=None, max_length=200_000)
    finding_ids: list[str] | None = None
    extra_instruction: str = Field(default="", max_length=4000)


class SaveDesignDocumentBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    content_markdown: str = Field(min_length=1, max_length=200_000)
    note: str = Field(default="人工修订", max_length=1000)


class DesignChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)
    current_markdown: str | None = Field(default=None, max_length=200_000)


def _service(container: Container):
    svc = getattr(container, "design_assistant", None)
    if svc is None:
        raise ServiceUnavailableError(message="design assistant service is unavailable")
    return svc


@router.get("/projects/{project_id}/design/workspace")
def get_design_workspace(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_workspace(project_id)


@router.post("/projects/{project_id}/design/parse-file")
def parse_design_file(
    project_id: str,
    body: ParseDesignFileBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).parse_uploaded_file(
        auth=auth,
        project_id=project_id,
        filename=body.filename,
        content_base64=body.content_base64,
    )


@router.put("/projects/{project_id}/design/input")
def save_design_input(
    project_id: str,
    body: SaveDesignInputBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_input(
        auth=auth,
        project_id=project_id,
        requirement_override=body.requirement_override,
        constraints_input=body.constraints_input,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
    )


@router.post("/projects/{project_id}/design/options")
def analyze_design_options(
    project_id: str,
    body: AnalyzeOptionsBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).analyze_options(
        auth=auth,
        project_id=project_id,
        requirement_override=body.requirement_override,
        constraints_input=body.constraints_input,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.put("/projects/{project_id}/design/decisions")
def save_design_decisions(
    project_id: str,
    body: SaveDecisionsBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_decisions(
        auth=auth,
        project_id=project_id,
        selected_decisions=body.selected_decisions,
    )


@router.post("/projects/{project_id}/design/draft", status_code=201)
def generate_design_draft(
    project_id: str,
    body: GenerateDesignBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).generate_design(
        auth=auth,
        project_id=project_id,
        title=body.title,
        extra_instruction=body.extra_instruction,
        selected_decisions=body.selected_decisions,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/design/review")
def review_design_document(
    project_id: str,
    body: ReviewDesignBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).review_design(
        auth=auth,
        project_id=project_id,
        content_markdown=body.content_markdown,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/design/revise", status_code=201)
def revise_design_document(
    project_id: str,
    body: ReviseDesignBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).revise_design(
        auth=auth,
        project_id=project_id,
        current_markdown=body.current_markdown,
        finding_ids=body.finding_ids,
        extra_instruction=body.extra_instruction,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/design/documents", status_code=201)
def save_design_document(
    project_id: str,
    body: SaveDesignDocumentBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).save_document(
        auth=auth,
        project_id=project_id,
        title=body.title,
        content_markdown=body.content_markdown,
        note=body.note,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/design/documents/{doc_id}/confirm")
def confirm_design_document(
    project_id: str,
    doc_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).confirm_document(
        auth=auth,
        project_id=project_id,
        doc_id=doc_id,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/design/chat")
def chat_design_assistant(
    project_id: str,
    body: DesignChatBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).chat(
        auth=auth,
        project_id=project_id,
        message=body.message,
        current_markdown=body.current_markdown,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )
