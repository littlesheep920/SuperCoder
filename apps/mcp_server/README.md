# SuperCoder MCP Server（零第三方依赖）

让 Claude Code、Cursor 等编码 Agent 直接按「工作流阶段」搜索、推荐、读取和安装 SuperCoder 上已通过实测门禁的能力资产。

## 环境变量
- `SUPERCODER_API_BASE_URL`：平台 API 地址，默认 `http://localhost:8000`
- `SUPERCODER_API_TOKEN`：调用者令牌（例如 `dev-engineer-token`），必填
- `SUPERCODER_MCP_INSTALL_DIR`：可选；设置后才开放 `install_capability` 写盘工具，且严格限制写入该目录内

## Claude Code / Cursor 配置示例
```json
{
  "mcpServers": {
    "supercoder": {
      "command": "python",
      "args": ["-m", "apps.mcp_server.server"],
      "env": {
        "SUPERCODER_API_BASE_URL": "http://localhost:8000",
        "SUPERCODER_API_TOKEN": "dev-engineer-token",
        "SUPERCODER_MCP_INSTALL_DIR": "./.claude/skills"
      }
    }
  }
}
```
