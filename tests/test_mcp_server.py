"""Tests for Phase 5: stdlib-only stage-aware MCP Server."""

from __future__ import annotations

import ast
import io
import json
import pathlib
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

from apps.mcp_server.client import PlatformClient
from apps.mcp_server.protocol import McpServer
from apps.mcp_server.tools import build_tools


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _MockApiHandler(BaseHTTPRequestHandler):
    recorded_reuses: list[dict] = []
    export_zip: bytes = _make_zip({"skills/demo/SKILL.md": b"# Demo Skill\n"})

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/v1/workflow-templates":
            self._send_json(
                200,
                {
                    "items": [
                        {
                            "template_id": "TPL1",
                            "name": "后端研发流程",
                            "stages": [
                                {"stage_id": "ST1", "ordinal": 1, "title": "接口设计", "resource_count": 1}
                            ],
                        }
                    ]
                },
            )
            return
        if self.path.startswith("/v1/resource-versions/VER1/export"):
            raw = self.export_zip
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == "/v1/resource-versions/VER1":
            self._send_json(
                200,
                {"version_id": "VER1", "name": "API 契约审查", "version": "1.0.0", "status": "published", "artifact_hash": "sha256:abc"},
            )
            return
        if self.path == "/v1/resource-versions/VER1/body":
            self._send_json(200, {"content": "# API 契约审查\n检查幂等和越权。"})
            return
        if self.path == "/v1/resource-versions/VER1/verifications":
            self._send_json(
                200,
                {"items": [], "latest": {"status": "passed", "overall_score": 92, "summary": "实测通过"}},
            )
            return
        self._send_json(404, {"message": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        if self.path == "/v1/search/stage-resources":
            self._send_json(
                200,
                {
                    "items": [
                        {
                            "rank": 1,
                            "score": 1.32,
                            "stage_matched": True,
                            "verification_passed": True,
                            "verification_score": 92,
                            "reuse_count": 3,
                            "resource_id": "RES1",
                            "version_id": "VER1",
                            "kind": "skill",
                            "slug": "eng-api-contract-review",
                            "name": "API 契约审查",
                            "version": "1.0.0",
                        }
                    ]
                },
            )
            return
        if self.path == "/v1/projects/PROJ1/stages/ST1/reuse":
            _MockApiHandler.recorded_reuses.append(body)
            self._send_json(201, {"reuse_id": "REUSE1", "resource_reuse_count": 4})
            return
        self._send_json(404, {"message": "not found"})


class McpServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = HTTPServer(("127.0.0.1", 0), _MockApiHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_mcp_server_uses_only_python_stdlib(self) -> None:
        third_party = {"fastapi", "pydantic", "sqlalchemy", "httpx", "numpy", "yaml", "jsonschema"}
        for py_file in pathlib.Path("apps/mcp_server").glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], third_party)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], third_party)

    def test_stdio_protocol_search_get_and_install_with_reuse(self) -> None:
        _MockApiHandler.recorded_reuses.clear()
        _MockApiHandler.export_zip = _make_zip({"skills/api-review/SKILL.md": b"# Verified Skill\n"})
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = pathlib.Path(tmp) / "installed"
            client = PlatformClient(base_url=f"http://127.0.0.1:{self.port}", token="t")
            server = McpServer(tools=build_tools(client, install_dir=install_dir))

            # 1. initialize + notification (no reply) + tools/list
            init_resp = server.handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
            )
            self.assertEqual(init_resp["result"]["protocolVersion"], "2025-06-18")
            self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

            listed = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [t["name"] for t in listed["result"]["tools"]]
            self.assertEqual(
                names,
                [
                    "list_workflow_stages",
                    "search_capabilities",
                    "recommend_capability",
                    "get_capability",
                    "install_capability",
                ],
            )

            # 2. list_workflow_stages
            stages = server.handle_message(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_workflow_stages", "arguments": {}}}
            )
            self.assertFalse(stages["result"]["isError"])
            self.assertIn("ST1", stages["result"]["content"][0]["text"])

            # 3. search_capabilities with stage context
            search = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "search_capabilities",
                        "arguments": {"query": "接口评审", "workflow_template_id": "TPL1", "workflow_stage_id": "ST1"},
                    },
                }
            )
            self.assertFalse(search["result"]["isError"])
            self.assertIn("同阶段沉淀", search["result"]["content"][0]["text"])
            self.assertIn("实测 92 分", search["result"]["content"][0]["text"])

            # 4. get_capability shows verification summary
            got = server.handle_message(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_capability", "arguments": {"version_id": "VER1"}}}
            )
            self.assertFalse(got["result"]["isError"])
            self.assertIn("92/100", got["result"]["content"][0]["text"])

            # 5. install_capability writes safely and records reuse
            inst = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "install_capability",
                        "arguments": {
                            "version_id": "VER1",
                            "target": "claude-code",
                            "project_id": "PROJ1",
                            "stage_id": "ST1",
                            "resource_id": "RES1",
                        },
                    },
                }
            )
            self.assertFalse(inst["result"]["isError"])
            self.assertTrue((install_dir / "skills/api-review/SKILL.md").is_file())
            self.assertEqual(len(_MockApiHandler.recorded_reuses), 1)

            # 6. Refuses overwrite by default
            dup = server.handle_message(
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "install_capability", "arguments": {"version_id": "VER1"}}}
            )
            self.assertTrue(dup["result"]["isError"])
            self.assertIn("already exists", dup["result"]["content"][0]["text"])

    def test_install_rejects_path_traversal(self) -> None:
        _MockApiHandler.export_zip = _make_zip({"../../escape.md": b"bad"})
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = pathlib.Path(tmp) / "safe"
            client = PlatformClient(base_url=f"http://127.0.0.1:{self.port}", token="t")
            server = McpServer(tools=build_tools(client, install_dir=install_dir))
            resp = server.handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "install_capability", "arguments": {"version_id": "VER1"}}}
            )
            self.assertTrue(resp["result"]["isError"])
            self.assertIn("unsafe path", resp["result"]["content"][0]["text"])
            self.assertFalse((pathlib.Path(tmp) / "escape.md").exists())

    def test_install_tool_hidden_without_install_dir(self) -> None:
        client = PlatformClient(base_url=f"http://127.0.0.1:{self.port}", token="t")
        tools = build_tools(client, install_dir=None)
        self.assertNotIn("install_capability", [t.name for t in tools])


if __name__ == "__main__":
    unittest.main()
