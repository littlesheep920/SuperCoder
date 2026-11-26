"""The report screen must show what produced the document, not just the document.

Two claims worth pinning:

* the page displays the report hash next to the download buttons, so a reader can compare what
  they downloaded against what was recorded;
* a failed generation shows a reason and no document — there is no placeholder.

These check the component source, the same way the other view tests do.
"""

from __future__ import annotations

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "web" / "src"
VIEW = WEB / "views" / "ReportView.vue"
CLIENT = WEB / "api" / "client.ts"
TYPES = WEB / "api" / "types.ts"
ROUTER = WEB / "router" / "index.ts"


class ReportViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.view = VIEW.read_text(encoding="utf-8")

    def test_the_page_exists(self) -> None:
        self.assertTrue(VIEW.exists())

    def test_the_route_is_registered(self) -> None:
        self.assertIn("/reports", ROUTER.read_text(encoding="utf-8"))

    def test_the_sidebar_links_to_it(self) -> None:
        self.assertIn('to="/reports"', (WEB / "App.vue").read_text(encoding="utf-8"))

    def test_both_export_formats_are_offered(self) -> None:
        self.assertIn("download('markdown')", self.view)
        self.assertIn("download('docx')", self.view)

    def test_the_report_hash_is_shown(self) -> None:
        """A stored hash is only useful if a reader can compare it with the file."""
        self.assertIn("report_hash", self.view)

    def test_the_material_hash_and_model_are_shown(self) -> None:
        self.assertIn("source_hash", self.view)
        self.assertIn("model_id", self.view)

    def test_an_error_is_surfaced_and_no_document_is_shown(self) -> None:
        self.assertIn('v-if="error"', self.view)
        # The document block only renders when a report exists.
        self.assertIn('v-if="current"', self.view)

    def test_an_empty_history_explains_itself(self) -> None:
        self.assertIn("还没有生成过报告", self.view)

    def test_the_material_limit_is_communicated(self) -> None:
        self.assertIn("MATERIAL_LIMIT", self.view)
        self.assertIn("超出上限", self.view)

    def test_generation_is_disabled_without_material(self) -> None:
        self.assertIn("canGenerate", self.view)


class ReportClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = CLIENT.read_text(encoding="utf-8")

    def test_the_endpoints_are_wrapped(self) -> None:
        for name in ("generateReport", "listReports", "getReport", "downloadReport"):
            with self.subTest(endpoint=name):
                self.assertIn(name, self.client)

    def test_the_download_surfaces_the_server_reason(self) -> None:
        """A 503 means Word export is unavailable; saying only 'HTTP 503' hides that."""
        self.assertIn("body.detail", self.client)

    def test_the_types_cover_the_report(self) -> None:
        self.assertIn("GeneratedReport", TYPES.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
