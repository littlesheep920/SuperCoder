"""Live end-to-end verification of apps.mcp_server.server over real stdio against localhost:8000."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

BASE_URL = os.environ.get("SUPERCODER_LIVE_URL", "http://localhost:8000")
TOKEN = os.environ.get("SUPERCODER_API_TOKEN", "dev-engineer-token")


def rpc(proc: subprocess.Popen[str], payload: dict) -> dict | None:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    if "id" not in payload:
        return None
    line = proc.stdout.readline()
    if not line:
        stderr = proc.stderr.read() if proc.stderr else ""
        raise RuntimeError(f"MCP server closed stdout unexpectedly. stderr={stderr}")
    return json.loads(line)


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'[PASS]' if ok else '[FAIL]'} {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise AssertionError(f"{name}: {detail}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="supercoder-mcp-live-") as tmp:
        install_dir = pathlib.Path(tmp) / "skills_installed"
        env = dict(os.environ)
        env["SUPERCODER_API_BASE_URL"] = BASE_URL
        env["SUPERCODER_API_TOKEN"] = TOKEN
        env["SUPERCODER_MCP_INSTALL_DIR"] = str(install_dir)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        proc = subprocess.Popen(
            [sys.executable, "-m", "apps.mcp_server.server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        try:
            # 1. initialize + notification + ping + tools/list
            init = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            check("MCP initialize over stdio", init is not None and init["result"]["protocolVersion"] == "2025-06-18")
            rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            ping = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
            check("MCP ping", ping is not None and "result" in ping)

            listed = rpc(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            tool_names = [t["name"] for t in listed["result"]["tools"]]
            check("MCP exposes all 5 stage-aware tools", len(tool_names) == 5 and "install_capability" in tool_names, str(tool_names))

            # 2. list_workflow_stages against live API
            stages_res = rpc(
                proc,
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_workflow_stages", "arguments": {}}},
            )
            check("MCP list_workflow_stages (live MySQL)", not stages_res["result"]["isError"])
            templates = stages_res["result"]["structuredContent"]["items"]
            backend_tpl = next(t for t in templates if t["slug"] == "example-backend-feature-delivery")
            api_stage = backend_tpl["stages"][1]
            check(
                "live template stage found via MCP",
                api_stage["resource_count"] >= 1,
                f"template={backend_tpl['slug']}, stage={api_stage['title']} ({api_stage['stage_id']})",
            )

            # 3. search_capabilities with live stage context
            search_res = rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "search_capabilities",
                        "arguments": {
                            "query": "接口幂等与越权审查",
                            "workflow_template_id": backend_tpl["template_id"],
                            "workflow_stage_id": api_stage["stage_id"],
                            "verified_only": True,
                        },
                    },
                },
            )
            check("MCP search_capabilities (live stage + verified_only)", not search_res["result"]["isError"])
            hits = search_res["result"]["structuredContent"]["items"]
            top = hits[0]
            check(
                "MCP stage search returns verified eng-api-contract-review #1",
                top["slug"] == "eng-api-contract-review" and top["stage_matched"] and top["verification_passed"],
                f"slug={top['slug']}, score={top['verification_score']}, version_id={top['version_id']}",
            )

            # 4. get_capability against live API
            get_res = rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "get_capability", "arguments": {"version_id": top["version_id"]}},
                },
            )
            check(
                "MCP get_capability returns verified body + score",
                not get_res["result"]["isError"] and "100/100" in get_res["result"]["content"][0]["text"],
                f"body_len={len(get_res['result']['structuredContent'].get('body', ''))}",
            )

            # 5. install_capability exports zip from live API and writes safely to disk
            inst_res = rpc(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "install_capability",
                        "arguments": {"version_id": top["version_id"], "target": "claude-code"},
                    },
                },
            )
            check("MCP install_capability succeeds against live export endpoint", not inst_res["result"]["isError"], inst_res["result"]["content"][0]["text"])
            written = inst_res["result"]["structuredContent"]["written_files"]
            check(
                "installed files exist on disk inside sandbox dir",
                len(written) >= 1 and all((install_dir / f).is_file() for f in written),
                f"files={written}",
            )
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=5)

    print("\nALL LIVE MCP STDIO -> REAL API CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
