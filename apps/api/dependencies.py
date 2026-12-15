"""Composition root: builds settings, providers, services, and dependencies."""

from __future__ import annotations

from dataclasses import dataclass, replace

from fastapi import Depends, Request

from .auth import AuthContext, DevTokenAuth
from .application.catalog import CatalogService
from .application.discovery_service import DiscoveryService
from .application.draft_commit import DraftCommitService
from .application.version_editor import VersionEditorService
from .application.draft_comparer import DraftComparer
from .application.diffs import DiffService
from .application.export import ExportService
from .application.review import ReviewService
from .application.workflow_runs import WorkflowRunService
from .application.governance import GovernanceService
from .application.job_service import JobService
from .application.resource_commands import ResourceCommandService
from .application.resource_queries import ResourceQueryService
from .application.rollback import RollbackService
from .application.search_service import DocumentCache, SearchServiceFactory
from .application.snapshots import SnapshotService
from .application.versions import VersionQueryService
from .application.stage_workflow_service import StageWorkflowService
from .application.design_assistant import DesignAssistantService
from .application.dev_assistant import DevAssistantService
from .application.requirement_assistant import RequirementAssistantService
from .application.test_assistant import TestAssistantService
from .application.verification_service import VerificationService
from .repositories.sql_design_assistant import (
    DesignAssistantRepository,
    MemoryDesignAssistantRepository,
    SqlDesignAssistantRepository,
)
from .repositories.sql_dev_assistant import (
    DevAssistantRepository,
    MemoryDevAssistantRepository,
    SqlDevAssistantRepository,
)
from .repositories.sql_test_assistant import (
    MemoryTestAssistantRepository,
    SqlTestAssistantRepository,
    TestAssistantRepository,
)
from .repositories.sql_requirement_assistant import (
    MemoryRequirementAssistantRepository,
    RequirementAssistantRepository,
    SqlRequirementAssistantRepository,
)
from .repositories.sql_stage_workflows import (
    MemoryStageWorkflowRepository,
    SqlStageWorkflowRepository,
    StageWorkflowRepository,
)
from .repositories.sql_verification import MemoryVerificationRepository, SqlVerificationRepository, VerificationRepository
from .config import Settings, get_settings
from .domain.discovery import build_decider
from .domain.registration import build_drafter
from .domain.errors import AuthenticationRequiredError, ServiceUnavailableError
from .middleware.context import RequestContext
from .providers.git_repository import GitProvider
from .providers.llm import build_llm_client
from .providers.manifest_loader import ManifestLoader
from .repositories.contracts import UnitOfWorkFactory
from .search.cache import CachingEmbeddingProvider, CachingRerankProvider, LRUCache
from .search.factory import build_embedding_provider, build_rerank_provider
from .search.vector import DocumentVectorCache


def _cached_embedding(settings) -> object:
    """Build the embedding provider and cache query vectors.

    A capacity of 0 returns the provider unwrapped, which keeps the historical
    behaviour available for benchmarking and incident triage.
    """

    provider = build_embedding_provider(settings)
    if settings.query_cache_size <= 0:
        return provider
    return CachingEmbeddingProvider(provider, LRUCache(settings.query_cache_size))


def _cached_rerank(settings) -> object:
    provider = build_rerank_provider(settings)
    if settings.rerank_cache_size <= 0:
        return provider
    return CachingRerankProvider(provider, LRUCache(settings.rerank_cache_size))

__all__ = ["Container", "build_container", "get_auth", "get_container", "get_context"]


class UnavailableUnitOfWorkFactory:
    """Fail-closed unit-of-work factory used when MySQL is disabled."""

    def __call__(self):
        raise ServiceUnavailableError(
            message="MySQL is disabled; relational operations are unavailable."
        )


@dataclass(frozen=True)
class Container:
    settings: Settings
    git: GitProvider
    manifest_loader: ManifestLoader
    uow_factory: UnitOfWorkFactory
    auth: DevTokenAuth
    snapshots: SnapshotService
    resource_commands: ResourceCommandService
    resource_queries: ResourceQueryService
    versions: VersionQueryService
    diffs: DiffService
    rollback: RollbackService
    governance: GovernanceService
    catalog: CatalogService
    jobs: JobService
    search: SearchServiceFactory
    # Capability discovery. Optional so tests can build a container without it;
    # the endpoint fails closed when it is absent.
    discovery: DiscoveryService | None = None
    # Registration drafting. Optional for the same reason as discovery; the
    # endpoint reports unavailability rather than emitting a template draft.
    drafter: object | None = None
    # Compares a draft against an existing resource of the same slug.
    draft_comparer: DraftComparer | None = None
    # Commits a confirmed draft. Absent when the Git provider is read-only, so
    # the endpoint fails closed rather than pretending to write.
    draft_commit: DraftCommitService | None = None
    # Edits a draft version's body. Absent when Git is read-only, because editing
    # the body means writing the file: the recorded digest must match the bytes on
    # disk, and there is no way to satisfy that without writing.
    version_editor: VersionEditorService | None = None
    # Exports a published version to a runtime environment. Needs the checkout to read the
    # body, so it is absent when Git is unavailable; the endpoint then fails closed.
    export_service: object | None = None
    # Creates and reads workflow runs. Needs persistence for the frozen snapshot, so it
    # is absent without MySQL and the endpoints fail closed rather than pretending.
    workflow_runs: object | None = None
    #: Builds a review of one run from its snapshot and usage rows. Needs persistence, so it
    #: is absent without MySQL and the endpoint fails closed.
    review: object | None = None
    verification_repo: VerificationRepository | None = None
    verification: VerificationService | None = None
    stage_workflow_repo: StageWorkflowRepository | None = None
    stage_workflows: StageWorkflowService | None = None
    requirement_assistant_repo: RequirementAssistantRepository | None = None
    requirement_assistant: RequirementAssistantService | None = None
    design_assistant_repo: DesignAssistantRepository | None = None
    design_assistant: DesignAssistantService | None = None
    dev_assistant_repo: DevAssistantRepository | None = None
    dev_assistant: DevAssistantService | None = None
    test_assistant_repo: TestAssistantRepository | None = None
    test_assistant: TestAssistantService | None = None
    mysql_engine: object = None


def build_container(settings: Settings | None = None) -> Container:
    settings = settings or get_settings()
    git = GitProvider(settings.git.repository_root, read_only=settings.git.read_only)
    manifest_loader = ManifestLoader(git)
    auth = DevTokenAuth(settings.dev_auth_tokens_file)

    if settings.mysql.enabled:
        from .db.session import build_uow_factory

        uow_factory: UnitOfWorkFactory = build_uow_factory(settings)
        mysql_engine = _engine_from_factory(uow_factory)
    else:
        uow_factory = UnavailableUnitOfWorkFactory()
        mysql_engine = None

    snapshots = SnapshotService(manifest_loader)
    container = Container(
        settings=settings,
        git=git,
        manifest_loader=manifest_loader,
        uow_factory=uow_factory,
        auth=auth,
        snapshots=snapshots,
        resource_commands=ResourceCommandService(uow_factory, snapshots),
        resource_queries=ResourceQueryService(uow_factory),
        versions=VersionQueryService(uow_factory),
        diffs=DiffService(uow_factory),
        rollback=RollbackService(uow_factory, snapshots),
        governance=GovernanceService(uow_factory),
        catalog=CatalogService(uow_factory),
        jobs=JobService(uow_factory),
        # Providers are built from settings only. With remote access disabled
        # they report unavailable and never read the API key.
        #
        # Providers are wrapped once per container so their caches span
        # requests, and the document cache reuses projections across requests.
        # Both are pure performance layers: they cannot make an unauthorized
        # document visible, because visibility is resolved by the repository
        # before either cache is consulted.
        search=SearchServiceFactory(
            uow_factory,
            manifest_loader,
            embedding=_cached_embedding(settings.search),
            rerank=_cached_rerank(settings.search),
            document_cache=(
                DocumentCache(settings.search.document_cache_size)
                if settings.search.document_cache_size > 0
                else None
            ),
            document_vectors=(
                DocumentVectorCache(settings.search.document_cache_size)
                if settings.search.document_cache_size > 0
                else None
            ),
        ),
        mysql_engine=mysql_engine,
    )
    # Discovery is built after search because it resolves candidates through the
    # same service. The decider is constructed from settings only; with the LLM
    # disabled the heuristic answers and every response says so in ``degraded``.
    llm = build_llm_client(settings.external_llm)
    decider = build_decider(llm)
    drafter = build_drafter(llm)
    verification_repo: VerificationRepository = (
        SqlVerificationRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryVerificationRepository()
    )
    verification = VerificationService(
        uow_factory,
        manifest_loader,
        verification_repo,
        container.governance,
        llm=llm,
    )
    stage_workflow_repo: StageWorkflowRepository = (
        SqlStageWorkflowRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryStageWorkflowRepository()
    )
    stage_workflows = StageWorkflowService(
        uow_factory,
        stage_workflow_repo,
        verification_repo=verification_repo,
    )
    requirement_assistant_repo: RequirementAssistantRepository = (
        SqlRequirementAssistantRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryRequirementAssistantRepository()
    )
    requirement_assistant = RequirementAssistantService(
        uow_factory=uow_factory,
        stage_workflow_repo=stage_workflow_repo,
        repo=requirement_assistant_repo,
        git=git,
        llm=llm,
    )
    design_assistant_repo: DesignAssistantRepository = (
        SqlDesignAssistantRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryDesignAssistantRepository()
    )
    design_assistant = DesignAssistantService(
        uow_factory=uow_factory,
        stage_workflow_repo=stage_workflow_repo,
        requirement_repo=requirement_assistant_repo,
        repo=design_assistant_repo,
        git=git,
        llm=llm,
    )
    draft_commit_svc = (
        None
        if settings.git.read_only or not settings.mysql.enabled
        else DraftCommitService(
            git,
            ResourceCommandService(uow_factory, snapshots),
            settings.git.repository_root,
        )
    )
    dev_assistant_repo: DevAssistantRepository = (
        SqlDevAssistantRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryDevAssistantRepository()
    )
    dev_assistant = DevAssistantService(
        uow_factory=uow_factory,
        stage_workflow_repo=stage_workflow_repo,
        requirement_repo=requirement_assistant_repo,
        design_repo=design_assistant_repo,
        repo=dev_assistant_repo,
        draft_commit=draft_commit_svc,
        git=git,
        llm=llm,
    )
    test_assistant_repo: TestAssistantRepository = (
        SqlTestAssistantRepository(uow_factory._sessionmaker)  # type: ignore[attr-defined]
        if settings.mysql.enabled and hasattr(uow_factory, "_sessionmaker")
        else MemoryTestAssistantRepository()
    )
    test_assistant = TestAssistantService(
        uow_factory=uow_factory,
        stage_workflow_repo=stage_workflow_repo,
        requirement_repo=requirement_assistant_repo,
        design_repo=design_assistant_repo,
        dev_repo=dev_assistant_repo,
        repo=test_assistant_repo,
        git=git,
        llm=llm,
    )
    container.search._verification_repo = verification_repo
    container.search._stage_workflow_repo = stage_workflow_repo
    return replace(
        container,
        discovery=DiscoveryService(container.search, decider),
        drafter=drafter,
        verification_repo=verification_repo,
        verification=verification,
        stage_workflow_repo=stage_workflow_repo,
        stage_workflows=stage_workflows,
        requirement_assistant_repo=requirement_assistant_repo,
        requirement_assistant=requirement_assistant,
        design_assistant_repo=design_assistant_repo,
        design_assistant=design_assistant,
        dev_assistant_repo=dev_assistant_repo,
        dev_assistant=dev_assistant,
        test_assistant_repo=test_assistant_repo,
        test_assistant=test_assistant,
        draft_comparer=DraftComparer(uow_factory),
        draft_commit=draft_commit_svc,
        version_editor=(
            None
            if settings.git.read_only or not settings.mysql.enabled
            else VersionEditorService(
                git, ResourceCommandService(uow_factory, snapshots)
            )
        ),
        # Export only reads, so a read-only checkout is enough; MySQL is required because
        # the version's lifecycle state is what decides whether it may be exported at all.
        export_service=(
            None
            if not settings.mysql.enabled
            else ExportService(uow_factory, git, VersionQueryService(uow_factory))
        ),
        # Workflow runs need the same unit of work factory: a run and its snapshot are
        # written in one transaction, so they must not come from separate factories.
        workflow_runs=(
            None if not settings.mysql.enabled else WorkflowRunService(uow_factory)
        ),
        review=None if not settings.mysql.enabled else ReviewService(uow_factory),
    )


def _engine_from_factory(factory) -> object:
    try:
        return factory._sessionmaker.kw["bind"]  # type: ignore[union-attr]
    except Exception:
        return None


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_context(request: Request) -> RequestContext:
    return request.state.context


def get_auth(
    request: Request, container: Container = Depends(get_container)
) -> AuthContext:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise AuthenticationRequiredError()
    token = header[len("Bearer "):].strip()
    if not token:
        raise AuthenticationRequiredError()
    auth = container.auth.resolve(token)
    if auth is None:
        raise AuthenticationRequiredError(message="invalid or unknown bearer token")
    return auth
