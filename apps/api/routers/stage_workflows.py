"""REST endpoints for self-service workflow templates, projects, stage deposits, and reuse."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["StageWorkflows"])


class StageInput(BaseModel):
    stage_id: str | None = None
    stage_key: str | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class CreateTemplateBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=160)
    description: str = Field(default="", max_length=4000)
    category: str = Field(default="engineering", max_length=64)
    is_public: bool = True
    stages: list[StageInput] = Field(min_length=1, max_length=30)


class UpdateTemplateBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    category: str = Field(default="engineering", max_length=64)
    is_public: bool = True
    stages: list[StageInput] = Field(min_length=1, max_length=30)


class BindResourceBody(BaseModel):
    resource_id: str = Field(min_length=1, max_length=64)
    version_id: str | None = Field(default=None, max_length=64)
    source_project_id: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=1000)


class CreateProjectBody(BaseModel):
    template_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)


class AdvanceProjectStageBody(BaseModel):
    current_stage_id: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, pattern="^(active|completed|archived)$")


class RecordReuseBody(BaseModel):
    resource_id: str = Field(min_length=1, max_length=64)
    version_id: str | None = Field(default=None, max_length=64)
    feedback: str = Field(default="adopted", pattern="^(adopted|helpful|needs_work)$")
    comment: str = Field(default="", max_length=1000)


def _service(container: Container):
    svc = getattr(container, "stage_workflows", None)
    if svc is None:
        raise ServiceUnavailableError(message="stage workflow service is unavailable")
    return svc


# -------------------------------------------------------------- templates


@router.get("/workflow-templates")
def list_workflow_templates(
    include_builtin: bool = Query(default=False),
    category: str | None = Query(default=None),
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return {
        "items": _service(container).list_templates(
            include_builtin=include_builtin,
            category=category,
        )
    }


@router.post("/workflow-templates", status_code=201)
def create_workflow_template(
    body: CreateTemplateBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).create_template(
        auth=auth,
        name=body.name,
        slug=body.slug,
        description=body.description,
        category=body.category,
        is_public=body.is_public,
        stages=[s.model_dump() for s in body.stages],
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.get("/workflow-templates/{template_id}")
def get_workflow_template(
    template_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_template(template_id)


@router.put("/workflow-templates/{template_id}")
def update_workflow_template(
    template_id: str,
    body: UpdateTemplateBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).update_template(
        auth=auth,
        template_id=template_id,
        name=body.name,
        description=body.description,
        category=body.category,
        is_public=body.is_public,
        stages=[s.model_dump() for s in body.stages],
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.delete("/workflow-templates/{template_id}", status_code=204)
def delete_workflow_template(
    template_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    _service(container).delete_template(
        auth=auth,
        template_id=template_id,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.get("/workflow-templates/{template_id}/stages/{stage_id}/resources")
def list_stage_resources(
    template_id: str,
    stage_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return {"items": _service(container).list_stage_resources(template_id, stage_id)}


@router.post("/workflow-templates/{template_id}/stages/{stage_id}/resources", status_code=201)
def bind_stage_resource(
    template_id: str,
    stage_id: str,
    body: BindResourceBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).bind_resource_to_stage(
        auth=auth,
        template_id=template_id,
        stage_id=stage_id,
        resource_id=body.resource_id,
        version_id=body.version_id,
        source_project_id=body.source_project_id,
        note=body.note,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.delete("/workflow-templates/{template_id}/stages/{stage_id}/resources/{resource_id}", status_code=204)
def unbind_stage_resource(
    template_id: str,
    stage_id: str,
    resource_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    _service(container).unbind_resource_from_stage(
        auth=auth,
        template_id=template_id,
        stage_id=stage_id,
        resource_id=resource_id,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


# --------------------------------------------------------------- projects


@router.get("/projects")
def list_projects(
    template_id: str | None = Query(default=None),
    scope: str | None = Query(default=None, pattern="^(all|custom|builtin)$"),
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return {
        "items": _service(container).list_projects(
            template_id=template_id,
            scope=scope,
        )
    }


@router.post("/projects", status_code=201)
def create_project(
    body: CreateProjectBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).create_project(
        auth=auth,
        template_id=body.template_id,
        name=body.name,
        description=body.description,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.get("/projects/{project_id}")
def get_project(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return _service(container).get_project(project_id)


@router.patch("/projects/{project_id}/stage")
def advance_project_stage(
    project_id: str,
    body: AdvanceProjectStageBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).advance_project_stage(
        auth=auth,
        project_id=project_id,
        stage_id=body.current_stage_id,
        status=body.status,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    _service(container).delete_project(
        auth=auth,
        project_id=project_id,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )


@router.get("/projects/{project_id}/stages/{stage_id}/reuse")
def list_stage_reuses(
    project_id: str,
    stage_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    return {"items": _service(container).list_project_reuses(project_id, stage_id=stage_id)}


@router.post("/projects/{project_id}/stages/{stage_id}/reuse", status_code=201)
def record_stage_reuse(
    project_id: str,
    stage_id: str,
    body: RecordReuseBody,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    return _service(container).record_reuse(
        auth=auth,
        project_id=project_id,
        stage_id=stage_id,
        resource_id=body.resource_id,
        version_id=body.version_id,
        feedback=body.feedback,
        comment=body.comment,
        correlation_id=context.correlation_id,
        request_id=context.request_id,
    )
