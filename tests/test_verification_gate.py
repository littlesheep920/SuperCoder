"""Tests for Phase 2: automated verification gate (Tool sandbox + LLM-as-a-Judge)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from apps.api.application.governance import GovernanceService
from apps.api.application.verification_service import VerificationService
from apps.api.config import get_settings
from apps.api.domain.hashing import normalize_utf8_text, sha256_digest
from apps.api.domain.models import ResourceKind
from apps.api.domain.verification import (
    EvalCaseError,
    evaluate_deterministic_assertions,
    parse_eval_cases,
    parse_judge_response,
    render_prompt_template,
)
from apps.api.main import create_app
from apps.api.providers.git_repository import GitProvider
from apps.api.providers.llm import LlmResult
from apps.api.providers.manifest_loader import ManifestLoader
from apps.api.providers.sandbox import run_tool_sandbox
from apps.api.repositories.sql_verification import MemoryVerificationRepository
from tests.support.memory import MemoryStore
from tests.test_stage1_api import build_container

_ENGINEER = {"Authorization": "Bearer dev-engineer-token"}


class _FakeLlm:
    def __init__(self, responses: list[str], *, available: bool = True, name: str = "fake:deepseek-chat") -> None:
        self._responses = list(responses)
        self._available = available
        self._name = name
        self.calls: list[dict[str, object]] = []

    @property
    def available(self) -> bool:
        return self._available

    @property
    def name(self) -> str:
        return self._name

    def complete(self, *, system: str, user: str, json_mode: bool = False) -> LlmResult:
        self.calls.append({"system": system, "user": user, "json_mode": json_mode})
        text = self._responses.pop(0) if self._responses else ""
        return LlmResult(text=text, model=self._name)


class VerificationDomainTests(unittest.TestCase):
    def test_parse_eval_cases_requires_non_empty_cases(self) -> None:
        with self.assertRaises(EvalCaseError):
            parse_eval_cases({}, kind="prompt")
        with self.assertRaises(EvalCaseError):
            parse_eval_cases({"eval_cases.json": '{"cases": []}'}, kind="prompt")

    def test_tool_with_unittest_file_needs_no_eval_cases_json(self) -> None:
        cases = parse_eval_cases({"tests/test_tool.py": "import unittest\n"}, kind="tool")
        self.assertEqual(cases, ())

    def test_render_prompt_template_preserves_json_braces(self) -> None:
        tpl = '请分析 {{code}} 并输出 {"ok": true}'
        rendered = render_prompt_template(tpl, {"code": "x = 1"})
        self.assertEqual(rendered, '请分析 x = 1 并输出 {"ok": true}')

    def test_deterministic_assertions_catch_violations(self) -> None:
        failures = evaluate_deterministic_assertions(
            '{"summary": "short"}',
            {
                "min_length": 30,
                "must_contain": ["risk"],
                "must_not_contain": ["short"],
                "json_required_keys": ["summary", "checklist"],
            },
        )
        self.assertEqual(len(failures), 4)

    def test_parse_judge_response_validates_bounds(self) -> None:
        raw = json.dumps(
            {
                "task_completion": 5,
                "actionability": 4,
                "grounding": 4,
                "value_add": 5,
                "rationale": "步骤清晰、约束明确。",
                "improvements": ["可增加异常分支示例"],
            }
        )
        score = parse_judge_response(raw)
        self.assertEqual(score.overall_score, 90)
        with self.assertRaises(ValueError):
            parse_judge_response('{"task_completion": 6, "actionability": 4, "grounding": 4, "value_add": 4, "rationale": "x"}')


class ToolSandboxTests(unittest.TestCase):
    def test_tool_sandbox_passes_and_strips_secrets(self) -> None:
        os.environ["SUPERCODER_TEST_SECRET_KEY"] = "dummy-env-value-not-leaked"
        try:
            tool_code = (
                "import json, os, sys\n"
                "data = json.loads(sys.stdin.read())\n"
                "leaked = any('SUPERCODER_' in k for k in os.environ)\n"
                "print(json.dumps({'sum': data['a'] + data['b'], 'leaked': leaked}))\n"
            )
            cases = parse_eval_cases(
                {
                    "eval_cases.json": json.dumps(
                        {
                            "cases": [
                                {
                                    "id": "add-1",
                                    "name": "基础求和与隔离检查",
                                    "input": {"a": 2, "b": 3},
                                    "assertions": {
                                        "json_required_keys": ["sum", "leaked"],
                                        "must_contain": ['"sum": 5', '"leaked": false'],
                                    },
                                }
                            ]
                        }
                    )
                },
                kind="tool",
            )
            outcome = run_tool_sandbox(
                files={"tool.py": tool_code},
                entrypoint="tool.py",
                cases=cases,
                timeout_seconds=10,
            )
            self.assertTrue(outcome.passed, outcome.summary)
            self.assertEqual(outcome.overall_score, 100)
        finally:
            os.environ.pop("SUPERCODER_TEST_SECRET_KEY", None)

    def test_tool_sandbox_enforces_timeout(self) -> None:
        cases = parse_eval_cases(
            {"eval_cases.json": json.dumps({"cases": [{"id": "slow", "input": "hi"}]})},
            kind="tool",
        )
        outcome = run_tool_sandbox(
            files={"tool.py": "import time\ntime.sleep(5)\n"},
            entrypoint="tool.py",
            cases=cases,
            timeout_seconds=1,
        )
        self.assertFalse(outcome.passed)
        self.assertIn("超时", outcome.case_results[0].error or "")


class VerificationApiFlowTests(unittest.TestCase):
    def _setup_temp_repo_with_prompt(self, slug: str, eval_cases: dict | None) -> tuple[Path, dict]:
        tmp = Path(tempfile.mkdtemp(prefix="supercoder-verify-test-"))
        # Copy schema so ManifestLoader works
        schema_src = Path("schemas/resource.schema.json").read_text(encoding="utf-8")
        (tmp / "schemas").mkdir(parents=True, exist_ok=True)
        (tmp / "schemas/resource.schema.json").write_text(schema_src, encoding="utf-8")

        res_dir = tmp / "resources" / "prompts" / slug
        res_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": "1",
            "kind": "prompt",
            "slug": slug,
            "name": "API 验收标准拆解提示词",
            "version": "1.0.0",
            "description": "将模糊的业务需求拆解为可测试的验收标准、边界条件与异常清单。",
            "aliases": ["需求拆解"],
            "tags": ["requirements", "acceptance"],
            "categories": ["engineering"],
            "runtimes": ["claude-code"],
            "inputs": [{"name": "requirement", "type": "text", "required": True, "description": "原始需求"}],
            "outputs": [{"name": "criteria", "type": "markdown", "required": True, "description": "验收标准"}],
            "permissions": [],
            "dependencies": [],
            "entrypoint": "PROMPT.md",
            "status": "draft",
            "owner_team": "platform-ai",
            "prompt": {
                "prompt_type": "template",
                "variables": [{"name": "requirement", "type": "text", "required": True, "description": "原始需求"}],
                "models": ["deepseek-chat"],
            },
        }
        (res_dir / "resource.yaml").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        (res_dir / "PROMPT.md").write_text(
            "# 验收标准拆解\n请针对 {{requirement}} 输出：1. 正常场景 2. 边界条件 3. 异常路径。\n",
            encoding="utf-8",
        )
        if eval_cases is not None:
            (res_dir / "eval_cases.json").write_text(
                json.dumps(eval_cases, indent=2, ensure_ascii=False), encoding="utf-8"
            )

        loader = ManifestLoader(GitProvider(str(tmp), read_only=True))
        loaded = loader.load(ResourceKind.PROMPT, slug)
        artifacts = []
        for path, content in sorted(loaded.files.items()):
            norm = normalize_utf8_text(content)
            artifacts.append({"path": path, "digest": sha256_digest(norm), "size_bytes": len(norm)})
        return tmp, {"manifest": loaded.manifest, "artifacts": artifacts, "reason": "register test prompt"}

    def _build_client(self, repo_root: Path, llm: _FakeLlm) -> TestClient:
        from dataclasses import replace

        store = MemoryStore()
        base = build_container(store)
        git = GitProvider(str(repo_root), read_only=True)
        loader = ManifestLoader(git)
        from apps.api.application.snapshots import SnapshotService
        from apps.api.application.resource_commands import ResourceCommandService

        snapshots = SnapshotService(loader)
        v_repo = MemoryVerificationRepository()
        v_service = VerificationService(
            base.uow_factory,
            loader,
            v_repo,
            base.governance,
            llm=llm,
        )
        container = replace(
            base,
            git=git,
            manifest_loader=loader,
            snapshots=snapshots,
            resource_commands=ResourceCommandService(base.uow_factory, snapshots),
            verification_repo=v_repo,
            verification=v_service,
        )
        return TestClient(create_app(get_settings(), container))

    def test_pass_auto_approves_and_engineer_can_publish_directly(self) -> None:
        eval_cases = {
            "cases": [
                {
                    "id": "req-1",
                    "name": "登录限流需求拆解",
                    "input": {"requirement": "登录接口 5 分钟内错误 5 次锁定 15 分钟"},
                    "assertions": {"must_contain": ["正常场景", "边界条件", "异常路径"]},
                    "expected_criteria": "覆盖正常、边界和异常三类验收标准",
                }
            ]
        }
        tmp, req_body = self._setup_temp_repo_with_prompt("test-req-breakdown", eval_cases)
        llm = _FakeLlm(
            [
                "### 正常场景\n- 密码正确返回 200。\n### 边界条件\n- 第 5 次错误触发锁定 15 分钟。\n### 异常路径\n- 锁定期内输入正确密码仍拒绝。",
                json.dumps(
                    {
                        "task_completion": 5,
                        "actionability": 4,
                        "grounding": 5,
                        "value_add": 4,
                        "rationale": "结构完整且边界清晰。",
                        "improvements": [],
                    }
                ),
            ]
        )
        client = self._build_client(tmp, llm)

        created = client.post("/v1/resources", json=req_body, headers=_ENGINEER)
        self.assertEqual(created.status_code, 201, created.text)
        version_id = created.json()["version"]["version_id"]

        # 1. Trigger automated verification gate
        verified = client.post(f"/v1/resource-versions/{version_id}/verify", headers=_ENGINEER)
        self.assertEqual(verified.status_code, 200, verified.text)
        v_body = verified.json()
        self.assertEqual(v_body["status"], "passed")
        self.assertEqual(v_body["overall_score"], 90)
        self.assertEqual(v_body["version_status"], "approved")

        # 2. Engineer confirms publish directly (2-role dual-track flow!)
        row_version = v_body["row_version"]
        published = client.post(
            f"/v1/resource-versions/{version_id}/transitions",
            json={"target_status": "published", "reason": "实测 90 分达标，确认上架", "row_version": row_version, "evidence_refs": []},
            headers={**_ENGINEER, "If-Match": f'"{version_id}:{row_version}"', "Idempotency-Key": "pub-verify-1"},
        )
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(published.json()["version"]["status"], "published")

        # 3. History query returns the stored run
        history = client.get(f"/v1/resource-versions/{version_id}/verifications", headers=_ENGINEER)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.json()["items"]), 1)
        self.assertEqual(history.json()["latest"]["overall_score"], 90)

    def test_low_judge_score_blocks_approval_and_keeps_draft(self) -> None:
        eval_cases = {
            "cases": [
                {
                    "id": "req-weak",
                    "name": "空壳提示词测试",
                    "input": {"requirement": "设计支付重试"},
                    "expected_criteria": "给出具体幂等键和退避策略",
                }
            ]
        }
        tmp, req_body = self._setup_temp_repo_with_prompt("test-weak-prompt", eval_cases)
        llm = _FakeLlm(
            [
                "好的，这是一个很好的需求，请注意做好重试。",
                json.dumps(
                    {
                        "task_completion": 2,
                        "actionability": 1,
                        "grounding": 3,
                        "value_add": 1,
                        "rationale": "输出空洞，没有任何可落地的幂等与退避设计。",
                        "improvements": ["补充明确的输出结构与必填检查项"],
                    }
                ),
            ]
        )
        client = self._build_client(tmp, llm)
        created = client.post("/v1/resources", json=req_body, headers=_ENGINEER).json()
        version_id = created["version"]["version_id"]

        verified = client.post(f"/v1/resource-versions/{version_id}/verify", headers=_ENGINEER)
        self.assertEqual(verified.status_code, 200, verified.text)
        v_body = verified.json()
        self.assertEqual(v_body["status"], "failed")
        self.assertEqual(v_body["overall_score"], 35)
        self.assertEqual(v_body["version_status"], "draft")


if __name__ == "__main__":
    unittest.main()
