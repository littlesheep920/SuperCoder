"""REST endpoints for the Stage-4 Integration Testing Report Agent Workbench."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["TestAssistant"])


class TestAttachmentItem(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    role: str = Field(default="input", pattern="^(input|reference)$")
    content: str = Field(default="", max_length=100_000)


class ParseTestFileBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=3_000_000)


class SaveTestInputBody(BaseModel):
    raw_test_input: str | None = Field(default=None, max_length=100_000)
    environment_notes: str | None = Field(default=None, max_length=50_000)
    attachments: list[TestAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class AnalyzeTestResultsBody(BaseModel):
    raw_test_input: str | None = Field(default=None, max_length=100_000)
    environment_notes: str | None = Field(default=None, max_length=50_000)
    attachments: list[TestAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None


class SaveTestAnswersBody(BaseModel):
    followup_answers: dict[str, Any] = Field(default_factory=dict)


class GenerateTestReportBody(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    verdict_override: str | None = Field(default=None, pattern="^(go|conditional_go|no_go)$")
    extra_instruction: str = Field(default="", max_length=4000)
    raw_test_input: str | None = Field(default=None, max_length=100_000)
    environment_notes: str | None = Field(default=None, max_length=50_000)
    attachments: list[TestAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    selected_history_doc_ids: list[str] | None = None
    followup_answers: dict[str, Any] | None = None


class SaveTestDocumentBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    content_markdown: str = Field(min_length=1, max_length=200_000)
    verdict: str | None = Field(default=None, pattern="^(go|conditional_go|no_go)$")
    note: str = Field(default="人工修订", max_length=1000)


class ConfirmTestDocumentBody(BaseModel):
    complete_project: bool = False


class TestChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)
    current_markdown: str | None = Field(default=None, max_length=200_000)


def _service(container: Container):
    svc = getattr(container, "test_assistant", None)
    if svc is None:
        raise ServiceUnavailableError(message="test assistant service is unavailable")
    return svc


@router.get("/projects/{project_id}/testing/workspace")
def get_test_workspace(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_workspace(project_id)


@router.post("/projects/{project_id}/testing/parse-file")
def parse_test_file(
    project_id: str,
    body: ParseTestFileBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).parse_uploaded_file(
        auth=auth,
        project_id=project_id,
        filename=body.filename,
        content_base64=body.content_base64,
    )


@router.put("/projects/{project_id}/testing/input")
def save_test_input(
    project_id: str,
    body: SaveTestInputBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_input(
        auth=auth,
        project_id=project_id,
        raw_test_input=body.raw_test_input,
        environment_notes=body.environment_notes,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
    )


@router.post("/projects/{project_id}/testing/analyze")
def analyze_test_results(
    project_id: str,
    body: AnalyzeTestResultsBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).analyze_results(
        auth=auth,
        project_id=project_id,
        raw_test_input=body.raw_test_input,
        environment_notes=body.environment_notes,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.put("/projects/{project_id}/testing/answers")
def save_test_answers(
    project_id: str,
    body: SaveTestAnswersBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_answers(
        auth=auth,
        project_id=project_id,
        followup_answers=body.followup_answers,
    )


@router.post("/projects/{project_id}/testing/report", status_code=201)
def generate_test_report(
    project_id: str,
    body: GenerateTestReportBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).generate_report(
        auth=auth,
        project_id=project_id,
        title=body.title,
        verdict_override=body.verdict_override,
        extra_instruction=body.extra_instruction,
        raw_test_input=body.raw_test_input,
        environment_notes=body.environment_notes,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        selected_history_doc_ids=body.selected_history_doc_ids,
        followup_answers=body.followup_answers,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/testing/documents", status_code=201)
def save_test_document(
    project_id: str,
    body: SaveTestDocumentBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).save_document(
        auth=auth,
        project_id=project_id,
        title=body.title,
        content_markdown=body.content_markdown,
        verdict=body.verdict,
        note=body.note,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/testing/documents/{doc_id}/confirm")
def confirm_test_document(
    project_id: str,
    doc_id: str,
    body: ConfirmTestDocumentBody | None = None,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).confirm_document(
        auth=auth,
        project_id=project_id,
        doc_id=doc_id,
        complete_project=bool(body.complete_project) if body is not None else False,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/testing/chat")
def chat_test_assistant(
    project_id: str,
    body: TestChatBody,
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
