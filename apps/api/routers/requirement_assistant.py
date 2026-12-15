"""REST endpoints for the Stage-1 Requirement Analysis AI Workbench."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["RequirementAssistant"])


class AttachmentItem(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    role: str = Field(default="input", pattern="^(input|reference)$")
    content: str = Field(default="", max_length=100_000)


class ParseFileBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=3_000_000)


class SaveInputBody(BaseModel):
    raw_input: str = Field(default="", max_length=100_000)
    attachments: list[AttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class DiagnoseBody(BaseModel):
    raw_input: str | None = Field(default=None, max_length=100_000)
    attachments: list[AttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class SaveClarificationsBody(BaseModel):
    clarifications: dict[str, Any] = Field(default_factory=dict)


class GenerateDraftBody(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    extra_instruction: str = Field(default="", max_length=4000)
    clarifications: dict[str, Any] | None = None


class SaveDocumentBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    content_markdown: str = Field(min_length=1, max_length=200_000)
    note: str = Field(default="人工编辑保存", max_length=1000)


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)
    current_markdown: str | None = Field(default=None, max_length=200_000)


def _service(container: Container):
    svc = getattr(container, "requirement_assistant", None)
    if svc is None:
        raise ServiceUnavailableError(message="requirement assistant service is unavailable")
    return svc


@router.get("/projects/{project_id}/requirements/workspace")
def get_requirement_workspace(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_workspace(project_id)


@router.post("/projects/{project_id}/requirements/parse-file")
def parse_requirement_file(
    project_id: str,
    body: ParseFileBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).parse_uploaded_file(
        auth=auth,
        project_id=project_id,
        filename=body.filename,
        content_base64=body.content_base64,
    )


@router.put("/projects/{project_id}/requirements/input")
def save_requirement_input(
    project_id: str,
    body: SaveInputBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_input(
        auth=auth,
        project_id=project_id,
        raw_input=body.raw_input,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
    )


@router.post("/projects/{project_id}/requirements/diagnose")
def diagnose_requirements(
    project_id: str,
    body: DiagnoseBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).diagnose(
        auth=auth,
        project_id=project_id,
        raw_input=body.raw_input,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.put("/projects/{project_id}/requirements/clarifications")
def save_requirement_clarifications(
    project_id: str,
    body: SaveClarificationsBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_clarifications(
        auth=auth,
        project_id=project_id,
        clarifications=body.clarifications,
    )


@router.post("/projects/{project_id}/requirements/draft", status_code=201)
def generate_requirement_draft(
    project_id: str,
    body: GenerateDraftBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).generate_draft(
        auth=auth,
        project_id=project_id,
        title=body.title,
        extra_instruction=body.extra_instruction,
        clarifications=body.clarifications,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/requirements/documents", status_code=201)
def save_requirement_document(
    project_id: str,
    body: SaveDocumentBody,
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


@router.post("/projects/{project_id}/requirements/documents/{doc_id}/confirm")
def confirm_requirement_document(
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


@router.post("/projects/{project_id}/requirements/chat")
def chat_requirement_assistant(
    project_id: str,
    body: ChatBody,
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
