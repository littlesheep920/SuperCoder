"""Isolated local sandbox runner for verifying Tool resources.

Safety constraints:
- Copies the tool's managed files into a fresh temporary directory so the Git
  working tree can never be mutated by untrusted tool code.
- Strips all credentials and proxy variables from the child environment
  (SUPERCODER_*, *_KEY, *_TOKEN, *_SECRET, *_PASSWORD, HTTP_PROXY, HTTPS_PROXY).
- Enforces hard wall-clock timeouts and output size caps (64 KiB).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Mapping, Sequence

from ..domain.verification import (
    CaseOutcome,
    VerificationCase,
    VerificationOutcome,
    evaluate_deterministic_assertions,
    evaluate_gate_decision,
    has_tool_test_files,
)

__all__ = ["DEFAULT_SANDBOX_TIMEOUT_SECONDS", "MAX_SANDBOX_OUTPUT_BYTES", "run_tool_sandbox"]

DEFAULT_SANDBOX_TIMEOUT_SECONDS = 15
MAX_SANDBOX_OUTPUT_BYTES = 64 * 1024

_SENSITIVE_SUBSTRINGS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "PROXY")


def _sanitized_env(workdir: Path) -> dict[str, str]:
    clean: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper.startswith("SUPERCODER_"):
            continue
        if any(marker in upper for marker in _SENSITIVE_SUBSTRINGS):
            continue
        clean[key] = value
    clean["PYTHONUTF8"] = "1"
    clean["PYTHONIOENCODING"] = "utf-8"
    clean["PYTHONDONTWRITEBYTECODE"] = "1"
    clean["PYTHONPATH"] = str(workdir)
    return clean


def _materialize_files(workdir: Path, files: Mapping[str, str]) -> None:
    root = workdir.resolve()
    for rel_path, content in files.items():
        target = (root / rel_path).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"unsafe relative path in tool files: {rel_path!r}") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _truncate(text: str, limit: int = MAX_SANDBOX_OUTPUT_BYTES) -> str:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore") + "\n...[truncated]"


def run_tool_sandbox(
    *,
    files: Mapping[str, str],
    entrypoint: str,
    cases: Sequence[VerificationCase],
    timeout_seconds: int = DEFAULT_SANDBOX_TIMEOUT_SECONDS,
) -> VerificationOutcome:
    """Execute bundled unit tests and/or ``eval_cases.json`` cases in an isolated temp dir."""

    effective_timeout = max(1, min(int(timeout_seconds), 60))
    test_files = has_tool_test_files(files)
    outcomes: list[CaseOutcome] = []

    with tempfile.TemporaryDirectory(prefix="supercoder-sandbox-") as tmp_dir:
        workdir = Path(tmp_dir)
        _materialize_files(workdir, files)
        env = _sanitized_env(workdir)

        # 1. Run bundled Python unit tests if present.
        for test_rel in test_files:
            started = time.perf_counter()
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", test_rel, "-v"],
                    cwd=str(workdir),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=effective_timeout,
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                combined = _truncate((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                passed = proc.returncode == 0
                outcomes.append(
                    CaseOutcome(
                        case_id=f"unittest:{test_rel}",
                        name=f"单元测试 {test_rel}",
                        passed=passed,
                        input_preview=f"python -m unittest {test_rel}",
                        actual_output=combined or f"exit_code={proc.returncode}",
                        assertion_failures=() if passed else (f"进程退出码非 0：{proc.returncode}",),
                        latency_ms=latency_ms,
                    )
                )
            except subprocess.TimeoutExpired:
                latency_ms = int((time.perf_counter() - started) * 1000)
                outcomes.append(
                    CaseOutcome(
                        case_id=f"unittest:{test_rel}",
                        name=f"单元测试 {test_rel}",
                        passed=False,
                        input_preview=f"python -m unittest {test_rel}",
                        actual_output="",
                        error=f"沙箱执行超时（>{effective_timeout}s）",
                        latency_ms=latency_ms,
                    )
                )

        # 2. Run eval_cases.json cases against the Python entrypoint.
        entry_path = workdir / entrypoint
        for case in cases:
            if not entry_path.is_file() or entry_path.suffix.lower() != ".py":
                outcomes.append(
                    CaseOutcome(
                        case_id=case.case_id,
                        name=case.name,
                        passed=False,
                        input_preview=str(case.input_data)[:200],
                        actual_output="",
                        error=f"沙箱当前仅支持 Python 入口脚本，无法直接执行 {entrypoint!r}",
                    )
                )
                continue

            stdin_text = (
                case.input_data
                if isinstance(case.input_data, str)
                else json.dumps(case.input_data, ensure_ascii=False)
            )
            started = time.perf_counter()
            try:
                proc = subprocess.run(
                    [sys.executable, str(entry_path)],
                    input=stdin_text,
                    cwd=str(workdir),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=effective_timeout,
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                stdout_text = _truncate(proc.stdout or "").strip()
                stderr_text = _truncate(proc.stderr or "").strip()
                failures = list(
                    evaluate_deterministic_assertions(
                        stdout_text, case.assertions, latency_ms=latency_ms
                    )
                )
                if proc.returncode != 0:
                    failures.insert(0, f"进程退出码非 0：{proc.returncode} ({stderr_text[:200]})")
                outcomes.append(
                    CaseOutcome(
                        case_id=case.case_id,
                        name=case.name,
                        passed=len(failures) == 0,
                        input_preview=stdin_text[:300],
                        actual_output=stdout_text or stderr_text,
                        assertion_failures=tuple(failures),
                        latency_ms=latency_ms,
                    )
                )
            except subprocess.TimeoutExpired:
                latency_ms = int((time.perf_counter() - started) * 1000)
                outcomes.append(
                    CaseOutcome(
                        case_id=case.case_id,
                        name=case.name,
                        passed=False,
                        input_preview=stdin_text[:300],
                        actual_output="",
                        error=f"沙箱执行超时（>{effective_timeout}s）",
                        latency_ms=latency_ms,
                    )
                )

    passed, overall, dims, summary = evaluate_gate_decision(outcomes)
    return VerificationOutcome(
        verifier_mode="sandbox_tool",
        passed=passed,
        overall_score=overall,
        dimension_scores=dims,
        case_results=tuple(outcomes),
        summary=summary,
        model_used=f"python-sandbox:{sys.version.split()[0]}",
    )
