"""CLI entrypoint for SuperCoder's stdlib-only stdio MCP Server."""

from __future__ import annotations

import os
import pathlib
import sys

from .client import PlatformClient
from .protocol import McpServer
from .tools import build_tools


def main() -> int:
    base_url = os.environ.get("SUPERCODER_API_BASE_URL", "http://localhost:8000").strip()
    token = os.environ.get("SUPERCODER_API_TOKEN", "").strip()
    if not token:
        print("SUPERCODER_API_TOKEN must be set before starting supercoder-mcp.", file=sys.stderr)
        return 2
    install_dir_raw = os.environ.get("SUPERCODER_MCP_INSTALL_DIR", "").strip()
    install_dir = pathlib.Path(install_dir_raw) if install_dir_raw else None

    client = PlatformClient(base_url=base_url, token=token)
    server = McpServer(tools=build_tools(client, install_dir=install_dir))
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
