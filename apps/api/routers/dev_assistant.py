"""REST endpoints for the Stage-3 Development Implementation AI Workbench."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["DevAssistant"])


class DevAttachmentItem(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    role: str = Field(default="input", pattern="^(input|reference)$")
    content: str = Field(default="", max_length=100_000)


class ParseDevFileBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=3_000_000)


class SaveDevInputBody(BaseModel):
    context_override: str | None = Field(default=None, max_length=100_000)
    extra_notes: str | None = Field(default=None, max_length=50_000)
    attachments: list[DevAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None


class GeneratePlanBody(BaseModel):
    context_override: str | None = Field(default=None, max_length=100_000)
    attachments: list[DevAttachmentItem] | None = None
    selected_resource_ids: list[str] | None = None
    extra_instruction: str = Field(default="", max_length=4000)


class SaveTasksBody(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)


class GenerateTaskBriefBody(BaseModel):
    force_regenerate: bool = False
    extra_instruction: str = Field(default="", max_length=4000)


class ExtractAssetsBody(BaseModel):
    extra_notes: str | None = Field(default=None, max_length=50_000)


class CreateAssetDraftBody(BaseModel):
    kind: str | None = Field(default=None, pattern="^(skill|prompt|tool)$")
    slug: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=180)
    description: str | None = Field(default=None, max_length=1000)
    tags: list[str] | None = None
    body: str | None = Field(default=None, max_length=40_000)
    eval_cases: list[dict[str, Any]] | None = None


class DevChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)


def _service(container: Container):
    svc = getattr(container, "dev_assistant", None)
    if svc is None:
        raise ServiceUnavailableError(message="development assistant service is unavailable")
    return svc


@router.get("/projects/{project_id}/dev/workspace")
def get_dev_workspace(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_workspace(project_id)


@router.post("/projects/{project_id}/dev/parse-file")
def parse_dev_file(
    project_id: str,
    body: ParseDevFileBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).parse_uploaded_file(
        auth=auth,
        project_id=project_id,
        filename=body.filename,
        content_base64=body.content_base64,
    )


@router.put("/projects/{project_id}/dev/input")
def save_dev_input(
    project_id: str,
    body: SaveDevInputBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_input(
        auth=auth,
        project_id=project_id,
        context_override=body.context_override,
        extra_notes=body.extra_notes,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
    )


@router.post("/projects/{project_id}/dev/plan")
def generate_dev_plan(
    project_id: str,
    body: GeneratePlanBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).generate_plan(
        auth=auth,
        project_id=project_id,
        context_override=body.context_override,
        attachments=[a.model_dump() for a in body.attachments] if body.attachments is not None else None,
        selected_resource_ids=body.selected_resource_ids,
        extra_instruction=body.extra_instruction,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.put("/projects/{project_id}/dev/tasks")
def save_dev_tasks(
    project_id: str,
    body: SaveTasksBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).save_tasks(
        auth=auth,
        project_id=project_id,
        tasks=body.tasks,
    )


@router.post("/projects/{project_id}/dev/tasks/{task_id}/brief")
def generate_dev_task_brief(
    project_id: str,
    task_id: str,
    body: GenerateTaskBriefBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).generate_task_brief(
        auth=auth,
        project_id=project_id,
        task_id=task_id,
        force_regenerate=body.force_regenerate,
        extra_instruction=body.extra_instruction,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/dev/extract-assets")
def extract_dev_assets(
    project_id: str,
    body: ExtractAssetsBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).extract_assets(
        auth=auth,
        project_id=project_id,
        extra_notes=body.extra_notes,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/dev/assets/{asset_id}/create-draft", status_code=201)
def create_draft_from_dev_asset(
    project_id: str,
    asset_id: str,
    body: CreateAssetDraftBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).create_draft_from_asset(
        auth=auth,
        project_id=project_id,
        asset_id=asset_id,
        overrides=body.model_dump(exclude_none=True),
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.post("/projects/{project_id}/dev/chat")
def chat_dev_assistant(
    project_id: str,
    body: DevChatBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).chat(
        auth=auth,
        project_id=project_id,
        message=body.message,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )
