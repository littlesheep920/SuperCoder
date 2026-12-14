"""Stage-aware MCP tools exposed to coding agents (Claude Code / Cursor)."""

from __future__ import annotations

import io
import pathlib
import stat
import zipfile
from typing import Any, Callable

from .client import PlatformClient, PlatformError
from .protocol import Tool, ToolError, ToolResult

__all__ = ["build_tools"]

KINDS = ["skill", "mcp", "prompt", "agent", "tool"]
TARGETS = ["claude-code", "deepseek-harness", "chatgpt"]
MAX_FILES = 200


def _call(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except PlatformError as exc:
        raise ToolError(str(exc)) from None


def _list_workflow_stages_tool(client: PlatformClient) -> Tool:
    def handle(_args: dict[str, Any]) -> ToolResult:
        data = _call(client.list_workflow_templates)
        items = data.get("items", [])
        if not items:
            return ToolResult("平台尚未创建任何工作流模板。", {"items": []})
        lines = [f"共找到 {len(items)} 个工作流模板："]
        for tpl in items:
            lines.append(f"- {tpl['name']} (template_id={tpl['template_id']})")
            for st in tpl.get("stages", []):
                lines.append(
                    f"    {st['ordinal']}. {st['title']} (stage_id={st['stage_id']}, 已沉淀 {st.get('resource_count', 0)} 个资源)"
                )
        return ToolResult("\n".join(lines), {"items": items})

    return Tool(
        name="list_workflow_stages",
        description="列出平台上所有工作流模板及其标准阶段 ID，便于按项目当前阶段精准搜索沉淀资源。",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=handle,
    )


def _search_capabilities_tool(client: PlatformClient) -> Tool:
    def handle(args: dict[str, Any]) -> ToolResult:
        data = _call(
            lambda: client.search_stage_resources(
                query=str(args.get("query") or ""),
                workflow_template_id=args.get("workflow_template_id"),
                workflow_stage_id=args.get("workflow_stage_id"),
                kinds=args.get("kinds"),
                verified_only=bool(args.get("verified_only", False)),
                strict_stage=bool(args.get("strict_stage", False)),
                limit=int(args.get("limit", 6)),
            )
        )
        items = data.get("items", [])
        if not items:
            return ToolResult("未找到已发布的匹配能力。", {"items": []})
        lines = [f"找到 {len(items)} 个已发布能力（按阶段与实测质量加权排序）："]
        for hit in items:
            badges: list[str] = []
            if hit.get("stage_matched"):
                badges.append("同阶段沉淀")
            if hit.get("verification_passed"):
                badges.append(f"实测 {hit.get('verification_score')} 分")
            if hit.get("reuse_count", 0) > 0:
                badges.append(f"已复用 {hit['reuse_count']} 次")
            badge_str = f" [{' | '.join(badges)}]" if badges else ""
            lines.append(
                f"{hit['rank']}. [{hit['kind']}] {hit['slug']} v{hit['version']} — {hit['name']}{badge_str}"
            )
            lines.append(f"   version_id={hit['version_id']} resource_id={hit['resource_id']}")
        return ToolResult("\n".join(lines), {"items": items})

    return Tool(
        name="search_capabilities",
        description="按业务需求与可选的工作流阶段检索已发布能力（支持阶段优先加权、仅看已实测资源）。",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要查找的能力描述或关键词。"},
                "workflow_template_id": {"type": "string", "description": "可选：所属工作流模板 ID。"},
                "workflow_stage_id": {"type": "string", "description": "可选：当前项目所处阶段 ID。"},
                "kinds": {"type": "array", "items": {"type": "string", "enum": KINDS}},
                "verified_only": {"type": "boolean", "description": "是否仅返回已通过自动化实测的能力。"},
                "strict_stage": {"type": "boolean", "description": "是否严格限定在当前阶段已沉淀资源内。"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=handle,
    )


def _recommend_capability_tool(client: PlatformClient) -> Tool:
    def handle(args: dict[str, Any]) -> ToolResult:
        data = _call(
            lambda: client.recommend(
                question=str(args["need"]),
                context=args.get("context"),
                max_recommendations=int(args.get("max_recommendations", 3)),
            )
        )
        recs = data.get("recommendations", [])
        if not recs:
            reason = data.get("refusal_reason") or "未找到足够证据支撑的候选能力。"
            return ToolResult(f"平台拒绝推荐：{reason}", data)
        lines = ["平台推荐以下能力："]
        for r in recs:
            lines.append(f"- [{r.get('kind')}] {r.get('resource_id')} v{r.get('version')}: {r.get('reason')}")
        return ToolResult("\n".join(lines), data)

    return Tool(
        name="recommend_capability",
        description="用自然语言描述当前研发任务，获取带来源证据的能力推荐或显式拒答。",
        input_schema={
            "type": "object",
            "properties": {
                "need": {"type": "string", "minLength": 1},
                "context": {"type": "string"},
                "max_recommendations": {"type": "integer", "minimum": 1, "maximum": 8},
            },
            "required": ["need"],
            "additionalProperties": False,
        },
        handler=handle,
    )


def _get_capability_tool(client: PlatformClient) -> Tool:
    def handle(args: dict[str, Any]) -> ToolResult:
        version_id = str(args["version_id"])
        meta = _call(lambda: client.get_version(version_id))
        body = _call(lambda: client.get_version_body(version_id))
        try:
            verif = client.get_verifications(version_id)
            latest_verif = verif.get("latest")
        except PlatformError:
            latest_verif = None

        status = meta.get("status", "unknown")
        header = [
            f"名称：{meta.get('name')} ({meta.get('version')})",
            f"状态：{status}" + ("（注意：尚未发布）" if status != "published" else ""),
            f"哈希：{meta.get('artifact_hash')}",
        ]
        if latest_verif:
            header.append(
                f"实测门禁：{latest_verif.get('status')}（{latest_verif.get('overall_score')}/100）— {latest_verif.get('summary')}"
            )
        content = body.get("content") or body.get("body") or ""
        return ToolResult(
            "\n".join(header) + "\n\n---\n" + content,
            {"version": meta, "verification": latest_verif, "body": content},
        )

    return Tool(
        name="get_capability",
        description="读取指定资源版本的元数据、实测评分摘要与正文内容。",
        input_schema={
            "type": "object",
            "properties": {"version_id": {"type": "string", "minLength": 1}},
            "required": ["version_id"],
            "additionalProperties": False,
        },
        handler=handle,
    )


def _safe_extract_zip(archive_bytes: bytes, dest_root: pathlib.Path, *, overwrite: bool) -> list[str]:
    root = dest_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    planned: list[tuple[pathlib.Path, bytes]] = []

    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(infos) > MAX_FILES:
            raise ToolError(f"Export archive contains too many files ({len(infos)} > {MAX_FILES})")
        for info in infos:
            # Reject symlinks stored in zip external_attr
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ToolError(f"Refusing symlink entry in archive: {info.filename!r}")
            rel = pathlib.PurePosixPath(info.filename.replace("\\", "/"))
            if rel.is_absolute() or ".." in rel.parts:
                raise ToolError(f"Refusing unsafe path in archive: {info.filename!r}")
            target = (root / pathlib.Path(*rel.parts)).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                raise ToolError(f"Refusing path outside install dir: {info.filename!r}") from None
            if target.exists() and not overwrite:
                raise ToolError(f"Target file already exists (set overwrite=true to replace): {rel}")
            planned.append((target, zf.read(info)))

    written: list[str] = []
    for target, content in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        written.append(str(target.relative_to(root)).replace("\\", "/"))
    return written


def _install_capability_tool(client: PlatformClient, install_dir: pathlib.Path) -> Tool:
    def handle(args: dict[str, Any]) -> ToolResult:
        version_id = str(args["version_id"])
        target = str(args.get("target") or "claude-code")
        overwrite = bool(args.get("overwrite", False))
        archive = _call(lambda: client.export_version_zip(version_id, target=target))
        written = _safe_extract_zip(archive, install_dir, overwrite=overwrite)

        reuse_recorded = False
        project_id = args.get("project_id")
        stage_id = args.get("stage_id")
        resource_id = args.get("resource_id")
        if project_id and stage_id and resource_id:
            try:
                client.record_reuse(
                    project_id=str(project_id),
                    stage_id=str(stage_id),
                    resource_id=str(resource_id),
                    version_id=version_id,
                )
                reuse_recorded = True
            except PlatformError:
                reuse_recorded = False

        msg = f"已将版本 {version_id}（目标环境 {target}）安全安装到 {install_dir}，共写入 {len(written)} 个文件。"
        if reuse_recorded:
            msg += " 已自动向项目阶段回记一条复用记录。"
        return ToolResult(
            msg,
            {"written_files": written, "target": target, "reuse_recorded": reuse_recorded},
        )

    return Tool(
        name="install_capability",
        description="将已发布能力导出并安全安装到指定本地目录（防止路径穿越与误覆盖），可选自动回记项目阶段复用记录。",
        input_schema={
            "type": "object",
            "properties": {
                "version_id": {"type": "string", "minLength": 1},
                "target": {"type": "string", "enum": TARGETS},
                "overwrite": {"type": "boolean"},
                "project_id": {"type": "string"},
                "stage_id": {"type": "string"},
                "resource_id": {"type": "string"},
            },
            "required": ["version_id"],
            "additionalProperties": False,
        },
        handler=handle,
    )


def build_tools(client: PlatformClient, *, install_dir: pathlib.Path | None = None) -> list[Tool]:
    tools = [
        _list_workflow_stages_tool(client),
        _search_capabilities_tool(client),
        _recommend_capability_tool(client),
        _get_capability_tool(client),
    ]
    if install_dir is not None:
        tools.append(_install_capability_tool(client, install_dir))
    return tools
