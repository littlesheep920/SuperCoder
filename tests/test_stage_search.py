"""Tests for Phase 4: stage-priority + quality/reuse-boosted search and real engineering assets."""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from apps.api.application.search_service import SearchServiceFactory
from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.auth import AuthContext
from apps.api.config import get_settings
from apps.api.domain.models import ActorIdentity, ActorType, ResourceKind
from apps.api.domain.verification import parse_eval_cases
from apps.api.main import create_app
from apps.api.providers.git_repository import GitProvider
from apps.api.providers.manifest_loader import ManifestLoader
from apps.api.providers.sandbox import run_tool_sandbox
from apps.api.repositories.sql_stage_workflows import MemoryStageWorkflowRepository
from apps.api.repositories.sql_verification import (
    MemoryVerificationRepository,
    VerificationRunRecord,
)
from apps.api.schemas.resources import LifecycleTransitionRequest
from tests.support.memory import MemoryStore
from tests.test_stage1_api import _request_body, build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}


class StageSearchAndAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore()
        base = build_container(self.store)
        self.sw_repo = MemoryStageWorkflowRepository()
        self.v_repo = MemoryVerificationRepository()
        search_factory = SearchServiceFactory(
            base.uow_factory,
            base.manifest_loader,
            verification_repo=self.v_repo,
            stage_workflow_repo=self.sw_repo,
        )
        self.container = replace(
            base,
            search=search_factory,
            verification_repo=self.v_repo,
            stage_workflow_repo=self.sw_repo,
            stage_workflows=StageWorkflowService(
                base.uow_factory, self.sw_repo, verification_repo=self.v_repo
            ),
        )
        self.client = TestClient(create_app(get_settings(), self.container))

    def _publish(self, kind: ResourceKind, slug: str) -> tuple[str, str, str]:
        created = self.client.post("/v1/resources", json=_request_body(kind, slug), headers=_ENGINEER).json()
        res_id = created["resource_id"]
        ver = created["version"]
        ver_id = ver["version_id"]
        row_ver = ver["row_version"]
        artifact_hash = ver["artifact_hash"]

        s1 = self.client.post(
            f"/v1/resource-versions/{ver_id}/transitions",
            json={"target_status": "validating", "reason": "v", "row_version": row_ver, "evidence_refs": []},
            headers={**_ENGINEER, "If-Match": f'"{ver_id}:{row_ver}"', "Idempotency-Key": f"v-{slug}"},
        ).json()
        row_ver = s1["version"]["row_version"]
        worker_auth = AuthContext(
            actor=ActorIdentity("system-verifier", ActorType.WORKER),
            grants=(), teams=frozenset(), ui_roles_by_team={},
            organization_member=True, governance_roles=frozenset({"validator"}),
        )
        s2 = self.container.governance.transition(
            auth=worker_auth,
            version_public_id=ver_id,
            request=LifecycleTransitionRequest(
                target_status="approved", reason="ok", row_version=row_ver, evidence_refs=[]
            ),
            correlation_id="c",
        )
        row_ver = s2.version.row_version
        s3 = self.client.post(
            f"/v1/resource-versions/{ver_id}/transitions",
            json={"target_status": "published", "reason": "p", "row_version": row_ver, "evidence_refs": []},
            headers={**_ENGINEER, "If-Match": f'"{ver_id}:{row_ver}"', "Idempotency-Key": f"p-{slug}"},
        )
        self.assertEqual(s3.status_code, 200, s3.text)
        return res_id, ver_id, artifact_hash

    def test_stage_boost_and_quality_reuse_rank_deposited_asset_first(self) -> None:
        r_req, v_req, h_req = self._publish(ResourceKind.PROMPT, "eng-req-acceptance-breakdown")
        r_api, v_api, h_api = self._publish(ResourceKind.SKILL, "eng-api-contract-review")
        r_sql, v_sql, h_sql = self._publish(ResourceKind.TOOL, "eng-sql-lint-tool")

        # Mark eng-api-contract-review as verified (92/100)
        now = datetime.now(timezone.utc)
        self.v_repo.add(
            VerificationRunRecord(
                public_id="01TESTVERIFY00000000000001",
                version_public_id=v_api,
                artifact_hash=h_api,
                verifier_mode="llm_judge",
                status="passed",
                overall_score=92,
                dimension_scores={"task_completion": 5},
                case_results=[],
                model_used="deepseek-chat",
                summary="passed",
                triggered_by="user-engineer",
                started_at=now,
                finished_at=now,
            )
        )

        # Create template & bind eng-api-contract-review to stage 2
        tpl = self.client.post(
            "/v1/workflow-templates",
            json={
                "name": "企业 Web 后端研发流程",
                "stages": [
                    {"title": "需求分析与验收定义"},
                    {"title": "架构与接口设计"},
                    {"title": "编码与审查"},
                ],
            },
            headers=_ENGINEER,
        ).json()
        tpl_id = tpl["template_id"]
        stage_api_id = tpl["stages"][1]["stage_id"]

        self.client.post(
            f"/v1/workflow-templates/{tpl_id}/stages/{stage_api_id}/resources",
            json={"resource_id": r_api, "version_id": v_api, "note": "接口评审必备"},
            headers=_ENGINEER,
        )

        # Create a project & record 2 reuses for eng-api-contract-review
        proj = self.client.post(
            "/v1/projects",
            json={"template_id": tpl_id, "name": "项目 B", "description": "复用测试"},
            headers=_ENGINEER,
        ).json()
        for _ in range(2):
            self.client.post(
                f"/v1/projects/{proj['project_id']}/stages/{stage_api_id}/reuse",
                json={"resource_id": r_api, "version_id": v_api},
                headers=_ENGINEER,
            )

        # Stage-priority search inside stage 2
        res = self.client.post(
            "/v1/search/stage-resources",
            json={
                "query": "接口设计审查",
                "workflow_template_id": tpl_id,
                "workflow_stage_id": stage_api_id,
                "stage_boost": True,
                "limit": 10,
            },
            headers=_ENGINEER,
        )
        self.assertEqual(res.status_code, 200, res.text)
        items = res.json()["items"]
        self.assertGreaterEqual(len(items), 1)
        top = items[0]
        self.assertEqual(top["slug"], "eng-api-contract-review")
        self.assertTrue(top["stage_matched"])
        self.assertTrue(top["verification_passed"])
        self.assertEqual(top["verification_score"], 92)
        self.assertEqual(top["reuse_count"], 2)
        self.assertGreater(top["score_components"]["stage_boost"], 0)
        self.assertGreater(top["score_components"]["quality_boost"], 0)
        self.assertGreater(top["score_components"]["reuse_boost"], 0)

        # Strict stage + verified_only filter returns only that single asset
        strict = self.client.post(
            "/v1/search/stage-resources",
            json={
                "query": "",
                "workflow_template_id": tpl_id,
                "workflow_stage_id": stage_api_id,
                "strict_stage": True,
                "verified_only": True,
                "limit": 10,
            },
            headers=_ENGINEER,
        ).json()["items"]
        self.assertEqual([i["slug"] for i in strict], ["eng-api-contract-review"])

    def test_real_sql_lint_tool_passes_sandbox_end_to_end(self) -> None:
        loader = ManifestLoader(GitProvider(".", read_only=True))
        loaded = loader.load(ResourceKind.TOOL, "eng-sql-lint-tool")
        cases = parse_eval_cases(loaded.files, kind="tool")
        outcome = run_tool_sandbox(
            files=loaded.files,
            entrypoint=loaded.entrypoint,
            cases=cases,
            timeout_seconds=10,
        )
        self.assertTrue(outcome.passed, outcome.summary)
        self.assertEqual(outcome.overall_score, 100)
        # 1 unittest file + 2 eval_cases.json cases = 3 executed cases
        self.assertEqual(len(outcome.case_results), 3)


if __name__ == "__main__":
    unittest.main()
