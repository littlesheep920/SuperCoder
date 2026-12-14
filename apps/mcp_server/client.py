"""Stdlib-only HTTP client for SuperCoder REST API with strict token redaction."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

__all__ = ["PlatformClient", "PlatformError"]


class PlatformError(RuntimeError):
    """Safe API error that never leaks credentials."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class PlatformClient:
    def __init__(self, *, base_url: str, token: str, timeout: float = 15.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _redact(self, text: str) -> str:
        if self._token and self._token in text:
            return text.replace(self._token, "<redacted>")
        return text

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        accept: str = "application/json",
    ) -> tuple[bytes, dict[str, str]]:
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": accept,
        }
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return raw, resp_headers
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
                parsed = json.loads(err_body)
                detail = str(parsed.get("message") or parsed.get("detail") or parsed.get("code") or "")
            except Exception:  # noqa: BLE001
                pass
            msg = f"HTTP {exc.code}: {detail or exc.reason}"
            raise PlatformError(self._redact(msg), status=exc.code) from None
        except urllib.error.URLError as exc:
            raise PlatformError(self._redact(f"Network error contacting platform: {exc.reason}")) from None

    def _json(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        raw, _ = self._request_raw(method, path, body=body)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise PlatformError(f"Malformed JSON from platform: {exc}") from None

    def list_workflow_templates(self) -> dict[str, Any]:
        return self._json("GET", "/v1/workflow-templates")

    def search_stage_resources(
        self,
        *,
        query: str,
        workflow_template_id: str | None = None,
        workflow_stage_id: str | None = None,
        kinds: list[str] | None = None,
        verified_only: bool = False,
        strict_stage: bool = False,
        limit: int = 8,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "query": query,
            "statuses": ["published"],
            "verified_only": verified_only,
            "strict_stage": strict_stage,
            "stage_boost": True,
            "limit": limit,
        }
        if workflow_template_id:
            payload["workflow_template_id"] = workflow_template_id
        if workflow_stage_id:
            payload["workflow_stage_id"] = workflow_stage_id
        if kinds:
            payload["kinds"] = kinds
        return self._json("POST", "/v1/search/stage-resources", body=payload)

    def recommend(self, *, question: str, context: str | None = None, max_recommendations: int = 3) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "question": question,
            "max_recommendations": max_recommendations,
        }
        if context:
            payload["context"] = context
        return self._json("POST", "/v1/discovery/recommend", body=payload)

    def get_version(self, version_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/resource-versions/{urllib.parse.quote(version_id, safe='')}")

    def get_version_body(self, version_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/resource-versions/{urllib.parse.quote(version_id, safe='')}/body")

    def get_verifications(self, version_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/resource-versions/{urllib.parse.quote(version_id, safe='')}/verifications")

    def export_version_zip(self, version_id: str, *, target: str = "claude-code") -> bytes:
        qs = urllib.parse.urlencode({"target": target})
        raw, _ = self._request_raw(
            "GET",
            f"/v1/resource-versions/{urllib.parse.quote(version_id, safe='')}/export?{qs}",
            accept="application/zip",
        )
        return raw

    def record_reuse(
        self,
        *,
        project_id: str,
        stage_id: str,
        resource_id: str,
        version_id: str,
        comment: str = "Installed via MCP Server",
    ) -> dict[str, Any]:
        return self._json(
            "POST",
            f"/v1/projects/{urllib.parse.quote(project_id, safe='')}/stages/{urllib.parse.quote(stage_id, safe='')}/reuse",
            body={
                "resource_id": resource_id,
                "version_id": version_id,
                "feedback": "adopted",
                "comment": comment,
            },
        )
