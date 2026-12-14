"""Automated verification gate endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..auth import AuthContext
from ..dependencies import Container, get_auth, get_container, get_context
from ..domain.errors import ServiceUnavailableError

router = APIRouter(tags=["Verification"])


class VerifyVersionBody(BaseModel):
    auto_transition: bool = True


@router.post("/resource-versions/{version_id}/verify")
def verify_resource_version(
    version_id: str,
    body: VerifyVersionBody | None = None,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
    context=Depends(get_context),
):
    if container.verification is None:
        raise ServiceUnavailableError(message="verification service is unavailable")
    auto_transition = body.auto_transition if body is not None else True
    result = container.verification.verify_version(
        auth=auth,
        version_public_id=version_id,
        correlation_id=context.correlation_id,
        auto_transition=auto_transition,
        request_id=context.request_id,
    )
    return result.to_dict()


@router.get("/resource-versions/{version_id}/verifications")
def list_resource_verifications(
    version_id: str,
    container: Container = Depends(get_container),
    auth: AuthContext = Depends(get_auth),
):
    if container.verification is None:
        raise ServiceUnavailableError(message="verification service is unavailable")
    runs = container.verification.list_verifications(version_id)
    return {
        "items": [run.to_dict() for run in runs],
        "latest": runs[0].to_dict() if runs else None,
    }
