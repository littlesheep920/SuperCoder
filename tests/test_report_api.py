"""The report endpoints: generate, list, read, and the two exports.

The export tests matter most: a stored hash is only useful if what a reader downloads can be
checked against it, so the Markdown route must return exactly the stored bytes.

The Word route is tested for its contract rather than its typography. When `python-docx` is
installed the response is a real .docx; when it is not, the route answers 503 with a reason
instead of a broken file. Which of those happens depends on the deployment, so both are allowed —
but never a silent empty response.
"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from apps.api.application.report_service import ReportService, digest  # noqa: E402
from apps.api.application.report_store import InMemoryReportStore  # noqa: E402
from apps.api.auth import AuthContext  # noqa: E402
from apps.api.dependencies import Container, get_auth, get_container  # noqa: E402
from apps.api.domain.models import ActorIdentity  # noqa: E402
from apps.api.main import create_app  # noqa: E402
from apps.api.providers.llm import LlmResult  # noqa: E402

REPORT = """# 采集模块测试报告

## 1. 概述
测试温湿度采集模块。

## 2. 测试执行情况
12 条用例，10 条通过。

## 3. 结论
部分通过。
"""

MATERIAL = "用例1-12 执行结果：10 通过，2 失败"


class FakeLlm:
    @property
    def available(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "fake:model-1"

    def complete(self, *, system: str, user: str, json_mode: bool = False) -> LlmResult:
        return LlmResult(text=REPORT, model="fake:model-1", prompt_tokens=10, completion_tokens=20)


def build_client(*, with_reports: bool = True) -> TestClient:
    store = InMemoryReportStore()
    container = Container(
        settings=None,
        git=None,
        manifest_loader=None,
        uow_factory=None,
        auth=None,
        snapshots=None,
        resource_commands=None,
        resource_queries=None,
        versions=None,
        diffs=None,
        rollback=None,
        governance=None,
        catalog=None,
        jobs=None,
        search=None,
        reports=ReportService(FakeLlm(), store) if with_reports else None,
        mysql_engine=None,
    )
    app = create_app()
    app.state.container = container
    app.dependency_overrides[get_container] = lambda: container
    app.dependency_overrides[get_auth] = lambda: AuthContext(
        actor=ActorIdentity(subject_id="user-owner", actor_type="user", display_name="Owner"),
        grants=(),
        teams=frozenset(),
        ui_roles_by_team={},
        organization_member=True,
    )
    return TestClient(app)


class GenerateTests(unittest.TestCase):
    def test_generate_returns_201_and_the_report(self) -> None:
        client = build_client()
        response = client.post("/v1/reports/generate", json={"source": MATERIAL})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["title"], "采集模块测试报告")
        self.assertIn("report_markdown", body)

    def test_the_stored_hash_matches_the_returned_document(self) -> None:
        client = build_client()
        body = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()
        self.assertEqual(body["report_hash"], digest(body["report_markdown"]))

    def test_the_model_is_reported(self) -> None:
        client = build_client()
        body = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()
        self.assertEqual(body["model_id"], "fake:model-1")

    def test_empty_material_is_refused(self) -> None:
        client = build_client()
        response = client.post("/v1/reports/generate", json={"source": ""})
        self.assertEqual(response.status_code, 422)

    def test_a_disabled_service_is_503_not_an_empty_report(self) -> None:
        client = build_client(with_reports=False)
        response = client.post("/v1/reports/generate", json={"source": MATERIAL})
        self.assertEqual(response.status_code, 503)


class ReadTests(unittest.TestCase):
    def test_the_list_shows_what_was_generated(self) -> None:
        client = build_client()
        client.post("/v1/reports/generate", json={"source": MATERIAL})
        response = client.get("/v1/reports")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["items"]), 1)

    def test_a_single_report_includes_its_material(self) -> None:
        client = build_client()
        created = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()
        body = client.get(f"/v1/reports/{created['report_id']}").json()
        self.assertEqual(body["source_text"], MATERIAL)

    def test_an_unknown_report_is_404(self) -> None:
        client = build_client()
        self.assertEqual(client.get("/v1/reports/nope").status_code, 404)


class ExportTests(unittest.TestCase):
    def test_markdown_export_returns_the_stored_bytes(self) -> None:
        client = build_client()
        created = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()

        response = client.get(f"/v1/reports/{created['report_id']}/markdown")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, created["report_markdown"].encode("utf-8"))
        self.assertEqual(response.headers["X-Report-Digest"], created["report_hash"])

    def test_markdown_export_is_an_attachment(self) -> None:
        client = build_client()
        created = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()
        response = client.get(f"/v1/reports/{created['report_id']}/markdown")
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn(".md", response.headers["content-disposition"])

    def test_docx_export_is_a_file_or_a_reason(self) -> None:
        """Either a real .docx, or 503 saying why — never an empty 200."""

        client = build_client()
        created = client.post("/v1/reports/generate", json={"source": MATERIAL}).json()
        response = client.get(f"/v1/reports/{created['report_id']}/docx")

        if response.status_code == 200:
            self.assertEqual(
                response.headers["content-type"],
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
            # A .docx is a ZIP: it must start with the PK signature.
            self.assertTrue(response.content.startswith(b"PK"))
            self.assertGreater(len(response.content), 1000)
        else:
            self.assertEqual(response.status_code, 503)
            self.assertTrue(response.text.strip())

    def test_exporting_an_unknown_report_is_404(self) -> None:
        client = build_client()
        self.assertEqual(client.get("/v1/reports/nope/markdown").status_code, 404)
        self.assertEqual(client.get("/v1/reports/nope/docx").status_code, 404)


if __name__ == "__main__":
    unittest.main()
