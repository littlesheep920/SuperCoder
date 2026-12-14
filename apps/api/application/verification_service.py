"""Application service for the automated resource verification gate."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from ..auth import AuthContext
from ..domain.capabilities import is_engineer, is_validator
from ..domain.errors import NotFoundError, PermissionDeniedError
from ..domain.models import ActorIdentity, ActorType, LifecycleState, ResourceKind, new_ulid
from ..domain.verification import (
    DEFAULT_MIN_DIMENSION_SCORE,
    DEFAULT_MIN_OVERALL_SCORE,
    EvalCaseError,
    VerificationOutcome,
    parse_eval_cases,
)
from ..providers.judge import verify_llm_resource, verify_mcp_contract
from ..providers.llm import LlmClient
from ..providers.manifest_loader import ManifestLoader, ManifestLoadError
from ..providers.sandbox import DEFAULT_SANDBOX_TIMEOUT_SECONDS, run_tool_sandbox
from ..repositories.contracts import UnitOfWorkFactory
from ..repositories.sql_verification import (
    VerificationRepository,
    VerificationRunRecord,
)
from ..schemas.resources import LifecycleTransitionRequest
from .governance import GovernanceService
from .helpers import AuditWriter, Clock, now_utc

__all__ = ["VerificationResult", "VerificationService"]

_SYSTEM_VALIDATOR_AUTH = AuthContext(
    actor=ActorIdentity(
        subject_id="system-verifier",
        actor_type=ActorType.WORKER,
        display_name="Automated Verification Gate",
    ),
    grants=(),
    teams=frozenset(),
    ui_roles_by_team={},
    organization_member=True,
    governance_roles=frozenset({"validator"}),
)


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True, slots=True)
class VerificationResult:
    run: VerificationRunRecord
    version_status: str
    row_version: int

    def to_dict(self) -> dict[str, Any]:
        payload = self.run.to_dict()
        payload["version_status"] = self.version_status
        payload["row_version"] = self.row_version
        return payload


class VerificationService:
    """Runs sandbox / LLM-as-a-Judge verification and records durable evidence."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        manifest_loader: ManifestLoader,
        verification_repo: VerificationRepository,
        governance: GovernanceService,
        *,
        llm: LlmClient | None = None,
        judge_llm: LlmClient | None = None,
        min_overall_score: int | None = None,
        min_dimension_score: int | None = None,
        clock: Clock = now_utc,
    ) -> None:
        self._uow_factory = uow_factory
        self._manifest_loader = manifest_loader
        self._repo = verification_repo
        self._governance = governance
        self._llm = llm
        self._judge_llm = judge_llm
        self._min_overall = (
            min_overall_score
            if min_overall_score is not None
            else _int_env("SUPERCODER_VERIFY_MIN_SCORE", DEFAULT_MIN_OVERALL_SCORE)
        )
        self._min_dimension = (
            min_dimension_score
            if min_dimension_score is not None
            else _int_env("SUPERCODER_VERIFY_MIN_DIM_SCORE", DEFAULT_MIN_DIMENSION_SCORE)
        )
        self._clock = clock

    def list_verifications(self, version_public_id: str, *, limit: int = 20) -> tuple[VerificationRunRecord, ...]:
        return self._repo.list_for_version(version_public_id, limit=limit)

    def latest_for_version(
        self, version_public_id: str, *, artifact_hash: str | None = None
    ) -> VerificationRunRecord | None:
        return self._repo.latest_for_version(version_public_id, artifact_hash=artifact_hash)

    def verify_version(
        self,
        *,
        auth: AuthContext,
        version_public_id: str,
        correlation_id: str,
        auto_transition: bool = True,
        request_id: str | None = None,
    ) -> VerificationResult:
        if not (is_engineer(auth) or is_validator(auth)):
            raise PermissionDeniedError(message="running verification requires engineer, admin, or worker role")

        with self._uow_factory() as uow:
            version = uow.versions.get(version_public_id)
            if version is None:
                uow.rollback()
                raise NotFoundError("version not found or not visible")
            uow.commit()

        started_at = self._clock()
        kind_raw = str(version.manifest.get("kind") or "")
        slug = str(version.manifest.get("slug") or "")
        outcome = self._execute_verification(
            kind_raw=kind_raw,
            slug=slug,
            expected_hash=str(version.artifact_hash),
            manifest=version.manifest,
        )
        finished_at = self._clock()

        run_id = new_ulid()
        record = VerificationRunRecord(
            public_id=run_id,
            version_public_id=version_public_id,
            artifact_hash=str(version.artifact_hash),
            verifier_mode=outcome.verifier_mode,
            status="passed" if outcome.passed else "failed",
            overall_score=outcome.overall_score,
            dimension_scores=dict(outcome.dimension_scores),
            case_results=[case.to_dict() for case in outcome.case_results],
            model_used=outcome.model_used,
            summary=outcome.summary,
            triggered_by=auth.actor.subject_id,
            started_at=started_at,
            finished_at=finished_at,
        )
        self._repo.add(record)

        with self._uow_factory() as uow:
            AuditWriter(uow).append(
                actor=auth.actor,
                action="version.verify",
                outcome="succeeded" if outcome.passed else "failed",
                entity_type="resource_version",
                entity_public_id=version_public_id,
                correlation_id=correlation_id,
                reason_code="VERIFY_PASSED" if outcome.passed else "VERIFY_FAILED",
                reason_summary=outcome.summary[:500],
                request_id=request_id,
                version_public_id=version_public_id,
                artifact_hash=version.artifact_hash,
                evidence_refs=(f"verification:{run_id}",),
            )
            uow.commit()

        current_status = version.status
        current_row_version = version.row_version

        if auto_transition:
            current_status, current_row_version = self._apply_gate_transition(
                auth=auth,
                version_public_id=version_public_id,
                current_status=current_status,
                current_row_version=current_row_version,
                passed=outcome.passed,
                run_id=run_id,
                summary=outcome.summary,
                correlation_id=correlation_id,
                request_id=request_id,
            )

        return VerificationResult(
            run=record,
            version_status=current_status.value,
            row_version=current_row_version,
        )

    def _apply_gate_transition(
        self,
        *,
        auth: AuthContext,
        version_public_id: str,
        current_status: LifecycleState,
        current_row_version: int,
        passed: bool,
        run_id: str,
        summary: str,
        correlation_id: str,
        request_id: str | None,
    ) -> tuple[LifecycleState, int]:
        if passed:
            if current_status is LifecycleState.DRAFT:
                step1 = self._governance.transition(
                    auth=auth if is_engineer(auth) else _SYSTEM_VALIDATOR_AUTH,
                    version_public_id=version_public_id,
                    request=LifecycleTransitionRequest(
                        target_status=LifecycleState.VALIDATING.value,
                        reason="发起自动化实测门禁",
                        row_version=current_row_version,
                        evidence_refs=[f"verification:{run_id}"],
                    ),
                    correlation_id=correlation_id,
                    request_id=request_id,
                )
                current_status = step1.version.status
                current_row_version = step1.version.row_version

            if current_status is LifecycleState.VALIDATING:
                step2 = self._governance.transition(
                    auth=_SYSTEM_VALIDATOR_AUTH,
                    version_public_id=version_public_id,
                    request=LifecycleTransitionRequest(
                        target_status=LifecycleState.APPROVED.value,
                        reason=summary[:500],
                        row_version=current_row_version,
                        evidence_refs=[f"verification:{run_id}"],
                    ),
                    correlation_id=correlation_id,
                    request_id=request_id,
                )
                return step2.version.status, step2.version.row_version
        else:
            if current_status is LifecycleState.VALIDATING:
                reverted = self._governance.transition(
                    auth=_SYSTEM_VALIDATOR_AUTH,
                    version_public_id=version_public_id,
                    request=LifecycleTransitionRequest(
                        target_status=LifecycleState.DRAFT.value,
                        reason=summary[:500],
                        row_version=current_row_version,
                        evidence_refs=[f"verification:{run_id}"],
                    ),
                    correlation_id=correlation_id,
                    request_id=request_id,
                )
                return reverted.version.status, reverted.version.row_version

        return current_status, current_row_version

    def _execute_verification(
        self,
        *,
        kind_raw: str,
        slug: str,
        expected_hash: str,
        manifest: dict[str, Any],
    ) -> VerificationOutcome:
        try:
            kind = ResourceKind(kind_raw)
            loaded = self._manifest_loader.load(kind, slug)
        except (ValueError, ManifestLoadError) as exc:
            return VerificationOutcome(
                verifier_mode="static_check",
                passed=False,
                overall_score=0,
                dimension_scores={},
                case_results=(),
                summary=f"静态清单与安全校验失败：{exc}",
            )

        if str(loaded.artifact_hash) != expected_hash:
            return VerificationOutcome(
                verifier_mode="static_check",
                passed=False,
                overall_score=0,
                dimension_scores={},
                case_results=(),
                summary=(
                    f"工作树内容哈希与当前版本不一致（期望 {expected_hash[:18]}…，"
                    f"实际 {str(loaded.artifact_hash)[:18]}…），拒绝验证。"
                ),
            )

        try:
            cases = parse_eval_cases(loaded.files, kind=kind.value)
        except EvalCaseError as exc:
            return VerificationOutcome(
                verifier_mode="case_check",
                passed=False,
                overall_score=0,
                dimension_scores={},
                case_results=(),
                summary=f"缺少有效测试样例：{exc}",
            )

        body = loaded.files.get(loaded.entrypoint, "")
        if kind is ResourceKind.TOOL:
            tool_spec = manifest.get("tool") if isinstance(manifest.get("tool"), dict) else {}
            timeout = int(tool_spec.get("timeout_seconds") or DEFAULT_SANDBOX_TIMEOUT_SECONDS)
            return run_tool_sandbox(
                files=loaded.files,
                entrypoint=loaded.entrypoint,
                cases=cases,
                timeout_seconds=timeout,
            )

        if kind is ResourceKind.MCP:
            return verify_mcp_contract(
                llm=self._judge_llm or self._llm,
                manifest=manifest,
                body=body,
                cases=cases,
                min_overall_score=self._min_overall,
                min_dimension_score=self._min_dimension,
            )

        return verify_llm_resource(
            llm=self._llm,
            judge_llm=self._judge_llm,
            kind=kind.value,
            name=str(manifest.get("name") or slug),
            description=str(manifest.get("description") or ""),
            body=body,
            cases=cases,
            min_overall_score=self._min_overall,
            min_dimension_score=self._min_dimension,
        )
