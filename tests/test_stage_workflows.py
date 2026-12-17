"""Tests for Phase 3: self-service workflow templates, project instances, stage deposits, and reuse."""

from __future__ import annotations

import unittest
from dataclasses import replace

from fastapi.testclient import TestClient

from apps.api.application.stage_workflow_service import StageWorkflowService
from apps.api.auth import AuthContext
from apps.api.config import get_settings
from apps.api.domain.models import ActorIdentity, ActorType, ResourceKind
from apps.api.main import create_app
from apps.api.repositories.sql_stage_workflows import MemoryStageWorkflowRepository
from apps.api.repositories.sql_verification import MemoryVerificationRepository
from apps.api.schemas.resources import LifecycleTransitionRequest
from tests.support.memory import MemoryStore
from tests.test_stage1_api import _request_body, build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}
_ADMIN = {"Authorization": "Bearer dev-admin-token"}
_MEMBER = {"Authorization": "Bearer dev-member-token"}


class StageWorkflowApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore()
        base = build_container(self.store)
        self.sw_repo = MemoryStageWorkflowRepository()
        self.v_repo = MemoryVerificationRepository()
        self.container = replace(
            base,
            verification_repo=self.v_repo,
            stage_workflow_repo=self.sw_repo,
            stage_workflows=StageWorkflowService(
                base.uow_factory, self.sw_repo, verification_repo=self.v_repo
            ),
        )
        self.client = TestClient(create_app(get_settings(), self.container))

    def _create_and_publish_resource(self, kind: ResourceKind, slug: str) -> tuple[str, str]:
        created = self.client.post(
            "/v1/resources", json=_request_body(kind, slug), headers=_ENGINEER
        )
        self.assertEqual(created.status_code, 201, created.text)
        res_id = created.json()["resource_id"]
        ver = created.json()["version"]
        ver_id = ver["version_id"]
        row_ver = ver["row_version"]

        # Move draft -> validating -> approved -> published
        step1 = self.client.post(
            f"/v1/resource-versions/{ver_id}/transitions",
            json={"target_status": "validating", "reason": "verify", "row_version": row_ver, "evidence_refs": []},
            headers={**_ENGINEER, "If-Match": f'"{ver_id}:{row_ver}"', "Idempotency-Key": f"val-{slug}"},
        )
        self.assertEqual(step1.status_code, 202, step1.text)
        row_ver = step1.json()["version"]["row_version"]

        worker_auth = AuthContext(
            actor=ActorIdentity("system-verifier", ActorType.WORKER),
            grants=(),
            teams=frozenset(),
            ui_roles_by_team={},
            organization_member=True,
            governance_roles=frozenset({"validator"}),
        )
        step2 = self.container.governance.transition(
            auth=worker_auth,
            version_public_id=ver_id,
            request=LifecycleTransitionRequest(
                target_status="approved",
                reason="automated verification passed",
                row_version=row_ver,
                evidence_refs=["verification:test"],
            ),
            correlation_id="corr-pub",
        )
        row_ver = step2.version.row_version

        step3 = self.client.post(
            f"/v1/resource-versions/{ver_id}/transitions",
            json={"target_status": "published", "reason": "confirm publish", "row_version": row_ver, "evidence_refs": []},
            headers={**_ENGINEER, "If-Match": f'"{ver_id}:{row_ver}"', "Idempotency-Key": f"pub-{slug}"},
        )
        self.assertEqual(step3.status_code, 200, step3.text)
        return res_id, ver_id

    def test_custom_template_deposit_and_cross_project_reuse(self) -> None:
        # 1. Engineer self-creates a custom workflow template with 3 stages
        tpl_resp = self.client.post(
            "/v1/workflow-templates",
            json={
                "name": "后端微服务迭代流程",
                "description": "团队标准后端需求研发流程",
                "stages": [
                    {"title": "需求分析与拆分", "description": "明确验收标准和边界条件"},
                    {"title": "接口与架构设计", "description": "制定 API 契约与库表方案"},
                    {"title": "代码审查与测试", "description": "执行安全检查与单测覆盖"},
                ],
            },
            headers=_ENGINEER,
        )
        self.assertEqual(tpl_resp.status_code, 201, tpl_resp.text)
        tpl = tpl_resp.json()
        tpl_id = tpl["template_id"]
        self.assertEqual(len(tpl["stages"]), 3)
        stage_review_id = tpl["stages"][2]["stage_id"]

        # 2. Start Project A using the template and advance to stage 3
        proj_a = self.client.post(
            "/v1/projects",
            json={"template_id": tpl_id, "name": "项目 A：支付中心升级", "description": "第一轮实践"},
            headers=_ENGINEER,
        ).json()
        proj_a_id = proj_a["project_id"]
        adv = self.client.patch(
            f"/v1/projects/{proj_a_id}/stage",
            json={"current_stage_id": stage_review_id},
            headers=_ENGINEER,
        )
        self.assertEqual(adv.status_code, 200)
        self.assertEqual(adv.json()["current_stage_id"], stage_review_id)

        # 3. Draft resource cannot be bound to a stage before publishing
        draft_created = self.client.post(
            "/v1/resources", json=_request_body(ResourceKind.PROMPT, "demo-bugfix"), headers=_ENGINEER
        ).json()
        refused = self.client.post(
            f"/v1/workflow-templates/{tpl_id}/stages/{stage_review_id}/resources",
            json={"resource_id": draft_created["resource_id"], "source_project_id": proj_a_id},
            headers=_ENGINEER,
        )
        self.assertEqual(refused.status_code, 422)

        # 4. Publish a resource and bind (deposit) it into stage 3 from Project A
        res_id, ver_id = self._create_and_publish_resource(ResourceKind.SKILL, "demo-code-review")
        bound = self.client.post(
            f"/v1/workflow-templates/{tpl_id}/stages/{stage_review_id}/resources",
            json={
                "resource_id": res_id,
                "version_id": ver_id,
                "source_project_id": proj_a_id,
                "note": "在支付中心升级的代码审查中非常好用",
            },
            headers=_ENGINEER,
        )
        self.assertEqual(bound.status_code, 201, bound.text)
        self.assertEqual(bound.json()["source_project_name"], "项目 A：支付中心升级")

        # 5. Start Project B using the SAME template -> sees Project A's deposited resource and reuses it!
        proj_b = self.client.post(
            "/v1/projects",
            json={"template_id": tpl_id, "name": "项目 B：订单中心重构", "description": "第二轮复用"},
            headers=_ENGINEER,
        ).json()
        proj_b_id = proj_b["project_id"]

        stage_resources = self.client.get(
            f"/v1/workflow-templates/{tpl_id}/stages/{stage_review_id}/resources",
            headers=_ENGINEER,
        )
        self.assertEqual(stage_resources.status_code, 200)
        items = stage_resources.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["slug"], "demo-code-review")
        self.assertEqual(items[0]["reuse_count"], 0)

        # Record reuse in Project B
        reuse = self.client.post(
            f"/v1/projects/{proj_b_id}/stages/{stage_review_id}/reuse",
            json={
                "resource_id": res_id,
                "version_id": ver_id,
                "feedback": "helpful",
                "comment": "直接复用，省了一半审查时间",
            },
            headers=_ENGINEER,
        )
        self.assertEqual(reuse.status_code, 201, reuse.text)
        self.assertEqual(reuse.json()["resource_reuse_count"], 1)

        # Stage listing now reflects reuse_count == 1
        updated_items = self.client.get(
            f"/v1/workflow-templates/{tpl_id}/stages/{stage_review_id}/resources",
            headers=_ENGINEER,
        ).json()["items"]
        self.assertEqual(updated_items[0]["reuse_count"], 1)

    def test_readonly_member_cannot_create_template(self) -> None:
        resp = self.client.post(
            "/v1/workflow-templates",
            json={"name": "禁止创建", "stages": [{"title": "阶段1"}]},
            headers=_MEMBER,
        )
        self.assertEqual(resp.status_code, 403)

    def test_builtin_standard_rd_flow_is_separate_and_immutable(self) -> None:
        # Built-in fixed flow is fetched via category=builtin_fixed with 4 fixed stages
        fixed_resp = self.client.get(
            "/v1/workflow-templates?category=builtin_fixed",
            headers=_ENGINEER,
        )
        self.assertEqual(fixed_resp.status_code, 200, fixed_resp.text)
        fixed_items = fixed_resp.json()["items"]
        self.assertEqual(len(fixed_items), 1)
        fixed = fixed_items[0]
        self.assertEqual(fixed["name"], "标准研发流程")
        self.assertEqual(
            [s["title"] for s in fixed["stages"]],
            ["需求分析", "系统设计", "开发实现", "集成测试"],
        )

        # Must NOT appear in regular custom workflow templates list
        regular = self.client.get("/v1/workflow-templates", headers=_ENGINEER).json()["items"]
        self.assertFalse(any(t["template_id"] == fixed["template_id"] for t in regular))

        # Cannot be modified or deleted even by admin/engineer
        del_resp = self.client.delete(
            f"/v1/workflow-templates/{fixed['template_id']}",
            headers=_ENGINEER,
        )
        self.assertEqual(del_resp.status_code, 403)

        # Create one project in standard flow and one in a custom template
        custom_tpl = self.client.post(
            "/v1/workflow-templates",
            json={"name": "自定义模板", "stages": [{"title": "步骤一"}]},
            headers=_ENGINEER,
        ).json()
        p_fixed = self.client.post(
            "/v1/projects",
            json={"template_id": fixed["template_id"], "name": "标准项目A", "description": ""},
            headers=_ENGINEER,
        )
        self.assertEqual(p_fixed.status_code, 201, p_fixed.text)
        p_custom = self.client.post(
            "/v1/projects",
            json={"template_id": custom_tpl["template_id"], "name": "自定义项目B", "description": ""},
            headers=_ENGINEER,
        )
        self.assertEqual(p_custom.status_code, 201, p_custom.text)

        # scope=builtin only returns standard flow projects; scope=custom only returns custom projects
        builtin_projs = self.client.get("/v1/projects?scope=builtin", headers=_ENGINEER).json()["items"]
        custom_projs = self.client.get("/v1/projects?scope=custom", headers=_ENGINEER).json()["items"]
        self.assertEqual([p["name"] for p in builtin_projs], ["标准项目A"])
        self.assertEqual([p["name"] for p in custom_projs], ["自定义项目B"])

    def test_delete_project_rbac_and_template_guard_and_health_tables_parity(self) -> None:
        import pathlib
        import re
        from apps.api.db.health import _EXPECTED_TABLES

        # 1. All SQL migration tables must be checked by /v1/health
        sql_tables: set[str] = set()
        for path in sorted(pathlib.Path("infra/migrations").glob("*.sql")):
            if path.is_file():
                sql_tables.update(
                    re.findall(
                        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)",
                        path.read_text(encoding="utf-8"),
                        re.I,
                    )
                )
        self.assertEqual(set(_EXPECTED_TABLES), sql_tables)

        # 2. Create custom template + project owned by engineer
        tpl = self.client.post(
            "/v1/workflow-templates",
            json={"name": "待清理模板", "stages": [{"title": "阶段一"}]},
            headers=_ENGINEER,
        ).json()
        proj = self.client.post(
            "/v1/projects",
            json={"template_id": tpl["template_id"], "name": "待删除测试项目", "description": ""},
            headers=_ENGINEER,
        ).json()
        pid = proj["project_id"]

        # Template cannot be deleted while it still has projects (returns 422 instead of 500)
        tpl_blocked = self.client.delete(
            f"/v1/workflow-templates/{tpl['template_id']}", headers=_ENGINEER
        )
        self.assertEqual(tpl_blocked.status_code, 422)

        # Readonly member & non-creator engineer cannot delete project
        self.assertEqual(self.client.delete(f"/v1/projects/{pid}", headers=_MEMBER).status_code, 403)
        self.assertEqual(
            self.client.delete(
                f"/v1/projects/{pid}", headers={"Authorization": "Bearer dev-owner-token"}
            ).status_code,
            403,
        )

        # Creator or admin can delete project, and afterwards template deletes cleanly
        del_proj = self.client.delete(f"/v1/projects/{pid}", headers=_ADMIN)
        self.assertEqual(del_proj.status_code, 204, del_proj.text)
        self.assertEqual(self.client.get(f"/v1/projects/{pid}", headers=_ENGINEER).status_code, 404)

        del_tpl = self.client.delete(f"/v1/workflow-templates/{tpl['template_id']}", headers=_ENGINEER)
        self.assertEqual(del_tpl.status_code, 204, del_tpl.text)


if __name__ == "__main__":
    unittest.main()
