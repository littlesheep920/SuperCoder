"""Seed every managed resource under resources/ into MySQL via the control-plane services.

Requires ``SUPERCODER_MYSQL_ENABLED=true`` and a reachable, migrated MySQL 8
database.  The managed Git root already contains ``resources/``; this script
only registers governance metadata (identity + first draft version) for the
existing content.  It never publishes or approves anything.
"""

from __future__ import annotations

import sys
from pathlib import Path

# This file is executed as a script (``python scripts/seed_demo_resources.py``)
# rather than imported as a package module, so the repository root is not
# automatically on ``sys.path``. Add it before importing ``apps``.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from apps.api.application.resource_commands import ResourceCommandService  # noqa: E402
from apps.api.application.snapshots import SnapshotService  # noqa: E402
from apps.api.auth import AuthContext  # noqa: E402
from apps.api.config import get_settings  # noqa: E402
from apps.api.dependencies import build_container  # noqa: E402
from apps.api.domain.errors import ConflictError  # noqa: E402
from apps.api.domain.hashing import normalize_utf8_text, sha256_digest  # noqa: E402
from apps.api.domain.models import ActorIdentity, ActorType, ResourceKind  # noqa: E402
from apps.api.providers.git_repository import GitProvider  # noqa: E402
from apps.api.schemas.resources import CreateResourceRequest  # noqa: E402

_OWNER = AuthContext(
    actor=ActorIdentity("seed-owner", ActorType.SYSTEM, "seed"),
    grants=(),
    teams=frozenset({"platform-ai"}),
    ui_roles_by_team={"platform-ai": "maintainer"},
    organization_member=True,
    governance_roles=frozenset({"owner"}),
)


def main() -> int:
    settings = get_settings()
    if not settings.mysql.enabled:
        print("SUPERCODER_MYSQL_ENABLED must be true to seed MySQL.", file=sys.stderr)
        return 2

    container = build_container(settings)
    git = GitProvider(settings.git.repository_root, read_only=True)
    snapshots = SnapshotService(container.manifest_loader)

    seeded = 0
    already_present = 0
    failures: list[str] = []
    for directory in git.list_resource_directories():
        label = f"{directory.kind.value}/{directory.slug}"
        loaded = snapshots.load(directory.kind, directory.slug)
        artifacts = [
            {
                "path": path,
                "digest": sha256_digest(normalize_utf8_text(content)),
                "size_bytes": len(normalize_utf8_text(content)),
            }
            for path, content in sorted(loaded.files.items())
        ]
        request = CreateResourceRequest(
            manifest=loaded.manifest,
            artifacts=artifacts,
            reason="stage1 seed",
        )
        try:
            container.resource_commands.create_resource(
                actor=_OWNER.actor,
                request=request,
                correlation_id="seed-demo-resources",
            )
            seeded += 1
            print(f"seeded {label} {loaded.version}")
        except ConflictError:
            # Re-running the seed is expected to hit the natural unique keys.
            # That is idempotent success, not a failure.
            already_present += 1
            print(f"already present {label} {loaded.version}")
        except Exception as error:  # noqa: BLE001 - report and continue, fail at end
            failures.append(label)
            print(f"FAILED {label}: {error}", file=sys.stderr)

    print(
        f"seeded {seeded} resources, {already_present} already present, "
        f"{len(failures)} failed"
    )
    if failures:
        # Non-zero exit so a compose `service_completed_successfully` gate
        # blocks the worker instead of starting it against a partial database.
        print(f"seed failed for: {', '.join(failures)}", file=sys.stderr)
        return 1

    _seed_example_workflow_templates(container)
    return 0


def _seed_example_workflow_templates(container) -> None:
    """Seed two ready-to-use example workflow templates (users can create any custom ones)."""

    svc = getattr(container, "stage_workflows", None)
    if svc is None:
        return
    existing_slugs = {item["slug"] for item in svc.list_templates()}
    examples = [
        {
            "slug": "example-backend-feature-delivery",
            "name": "示例：企业 Web 后端功能研发流程",
            "description": "开箱示例工作流模板（可自由修改或新建任意自定义模板），覆盖需求拆解、接口设计、编码单测与代码审查四个常见阶段。",
            "stages": [
                {"stage_key": "requirements", "title": "需求分析与验收定义", "description": "明确业务目标、验收标准与边界条件"},
                {"stage_key": "api-design", "title": "架构与接口设计", "description": "制定 REST 契约、幂等策略与库表方案"},
                {"stage_key": "implementation", "title": "编码与单测实现", "description": "完成核心代码与自动化单元测试"},
                {"stage_key": "code-review", "title": "代码审查与发布检查", "description": "安全扫描、SQL 规范检查与回归复核"},
            ],
        },
        {
            "slug": "example-quality-governance-flow",
            "name": "示例：代码质量与缺陷治理流程",
            "description": "开箱示例工作流模板，适用于线上故障排查、根因定位、修复验证与复盘沉淀。",
            "stages": [
                {"stage_key": "triage", "title": "问题复现与根因定位", "description": "收集日志证据并定位缺陷根因"},
                {"stage_key": "patch", "title": "最小补丁与回归测试", "description": "编写针对性修复与防回归单测"},
                {"stage_key": "postmortem", "title": "复盘与资产沉淀", "description": "将排障方法与检查工具沉淀为团队资产"},
            ],
        },
    ]
    for tpl in examples:
        if tpl["slug"] in existing_slugs:
            continue
        try:
            svc.create_template(
                auth=_OWNER,
                name=tpl["name"],
                slug=tpl["slug"],
                description=tpl["description"],
                stages=tpl["stages"],
                correlation_id="seed-example-templates",
            )
            print(f"seeded workflow template {tpl['slug']}")
        except Exception as err:  # noqa: BLE001
            print(f"warn: could not seed template {tpl['slug']}: {err}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
