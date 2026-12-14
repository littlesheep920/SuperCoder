"""Pure domain rules for the automated resource verification gate.

This module has no I/O or network dependencies. It defines:
- parsing and schema validation of companion ``eval_cases.json`` files;
- safe prompt/template variable rendering (never ``str.format``);
- deterministic output assertions (must_contain, must_not_contain, JSON keys, length);
- 4-dimension LLM-as-a-Judge rubric scoring and pass/fail threshold evaluation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

__all__ = [
    "DEFAULT_MIN_DIMENSION_SCORE",
    "DEFAULT_MIN_OVERALL_SCORE",
    "EVAL_CASES_FILENAME",
    "JUDGE_DIMENSIONS",
    "CaseOutcome",
    "EvalCaseError",
    "JudgeRubricScore",
    "VerificationCase",
    "VerificationOutcome",
    "evaluate_deterministic_assertions",
    "evaluate_gate_decision",
    "has_tool_test_files",
    "parse_eval_cases",
    "parse_judge_response",
    "render_prompt_template",
]

EVAL_CASES_FILENAME = "eval_cases.json"
DEFAULT_MIN_OVERALL_SCORE = 75
DEFAULT_MIN_DIMENSION_SCORE = 3
MAX_CASES = 20

JUDGE_DIMENSIONS: tuple[str, ...] = (
    "task_completion",
    "actionability",
    "grounding",
    "value_add",
)

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")


class EvalCaseError(ValueError):
    """Raised when a resource lacks valid executable verification cases."""


@dataclass(frozen=True, slots=True)
class VerificationCase:
    case_id: str
    name: str
    input_data: str | dict[str, Any]
    expected_criteria: str = ""
    assertions: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JudgeRubricScore:
    task_completion: int
    actionability: int
    grounding: int
    value_add: int
    rationale: str
    improvements: tuple[str, ...] = ()

    @property
    def overall_score(self) -> int:
        total = self.task_completion + self.actionability + self.grounding + self.value_add
        return round((total / 20.0) * 100)

    def dimension_dict(self) -> dict[str, int]:
        return {
            "task_completion": self.task_completion,
            "actionability": self.actionability,
            "grounding": self.grounding,
            "value_add": self.value_add,
        }


@dataclass(frozen=True, slots=True)
class CaseOutcome:
    case_id: str
    name: str
    passed: bool
    input_preview: str
    actual_output: str
    assertion_failures: tuple[str, ...] = ()
    judge_score: JudgeRubricScore | None = None
    latency_ms: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_id": self.case_id,
            "name": self.name,
            "passed": self.passed,
            "input_preview": self.input_preview,
            "actual_output": self.actual_output,
            "assertion_failures": list(self.assertion_failures),
            "latency_ms": self.latency_ms,
        }
        if self.error:
            payload["error"] = self.error
        if self.judge_score is not None:
            payload["judge"] = {
                "overall_score": self.judge_score.overall_score,
                "dimensions": self.judge_score.dimension_dict(),
                "rationale": self.judge_score.rationale,
                "improvements": list(self.judge_score.improvements),
            }
        return payload


@dataclass(frozen=True, slots=True)
class VerificationOutcome:
    verifier_mode: str
    passed: bool
    overall_score: int
    dimension_scores: dict[str, float]
    case_results: tuple[CaseOutcome, ...]
    summary: str
    model_used: str | None = None


def has_tool_test_files(files: Mapping[str, str]) -> list[str]:
    """Return relative paths of Python test files bundled inside a tool resource."""

    found: list[str] = []
    for rel_path in sorted(files):
        normalized = rel_path.replace("\\", "/")
        parts = normalized.split("/")
        filename = parts[-1]
        if filename.startswith("test_") and filename.endswith(".py"):
            found.append(normalized)
    return found


def parse_eval_cases(files: Mapping[str, str], *, kind: str) -> tuple[VerificationCase, ...]:
    """Parse ``eval_cases.json`` from a resource directory (fail-closed)."""

    raw = files.get(EVAL_CASES_FILENAME)
    if raw is None:
        if kind == "tool" and has_tool_test_files(files):
            return ()
        raise EvalCaseError(
            f"资源缺少可执行测试样例文件 {EVAL_CASES_FILENAME}（Tool 类型也可提供 tests/test_*.py）。"
        )

    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EvalCaseError(f"{EVAL_CASES_FILENAME} 不是合法 JSON: {exc.msg}") from exc

    if not isinstance(doc, Mapping) or not isinstance(doc.get("cases"), list):
        raise EvalCaseError(f"{EVAL_CASES_FILENAME} 必须包含非空数组字段 'cases'。")

    raw_cases = doc["cases"]
    if not raw_cases:
        raise EvalCaseError(f"{EVAL_CASES_FILENAME} 的 'cases' 不能为空，至少提供 1 条实测样例。")
    if len(raw_cases) > MAX_CASES:
        raise EvalCaseError(f"{EVAL_CASES_FILENAME} 最多允许 {MAX_CASES} 条用例，当前为 {len(raw_cases)}。")

    cases: list[VerificationCase] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_cases, start=1):
        if not isinstance(item, Mapping):
            raise EvalCaseError(f"cases[{index - 1}] 必须是 JSON 对象。")
        case_id = str(item.get("id") or f"case-{index}").strip()
        if case_id in seen_ids:
            raise EvalCaseError(f"重复的用例 id: {case_id!r}")
        seen_ids.add(case_id)
        name = str(item.get("name") or case_id).strip()
        if "input" not in item:
            raise EvalCaseError(f"用例 {case_id!r} 缺少 'input' 字段。")
        input_data = item["input"]
        if not isinstance(input_data, (str, dict)):
            raise EvalCaseError(f"用例 {case_id!r} 的 'input' 必须是字符串或 JSON 对象。")
        if isinstance(input_data, str) and not input_data.strip():
            raise EvalCaseError(f"用例 {case_id!r} 的 'input' 不能为空。")
        assertions = item.get("assertions") or {}
        if not isinstance(assertions, Mapping):
            raise EvalCaseError(f"用例 {case_id!r} 的 'assertions' 必须是对象。")
        expected_criteria = str(item.get("expected_criteria") or "").strip()
        cases.append(
            VerificationCase(
                case_id=case_id,
                name=name,
                input_data=input_data,
                expected_criteria=expected_criteria,
                assertions=dict(assertions),
            )
        )
    return tuple(cases)


def render_prompt_template(template: str, input_data: str | Mapping[str, Any]) -> str:
    """Render ``{{variable}}`` placeholders safely without choking on code braces."""

    if not isinstance(input_data, Mapping):
        return template

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in input_data:
            value = input_data[key]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return match.group(0)

    return _TEMPLATE_VAR_RE.sub(_replace, template)


def evaluate_deterministic_assertions(
    output_text: str,
    assertions: Mapping[str, Any],
    *,
    latency_ms: int | None = None,
) -> tuple[str, ...]:
    """Check deterministic constraints on an execution output."""

    failures: list[str] = []
    text = output_text or ""
    if not text.strip():
        failures.append("输出为空")
        return tuple(failures)

    min_length = assertions.get("min_length")
    if isinstance(min_length, int) and len(text.strip()) < min_length:
        failures.append(f"输出长度不足：实际 {len(text.strip())} < 要求 {min_length}")

    max_length = assertions.get("max_length")
    if isinstance(max_length, int) and len(text.strip()) > max_length:
        failures.append(f"输出长度超限：实际 {len(text.strip())} > 上限 {max_length}")

    must_contain = assertions.get("must_contain") or []
    for needle in must_contain:
        if str(needle).lower() not in text.lower():
            failures.append(f"缺少必需内容：{needle!r}")

    must_not_contain = assertions.get("must_not_contain") or []
    for forbidden in must_not_contain:
        if str(forbidden).lower() in text.lower():
            failures.append(f"包含禁止内容：{forbidden!r}")

    json_required_keys = assertions.get("json_required_keys") or []
    if json_required_keys:
        parsed = _extract_json_object(text)
        if not isinstance(parsed, Mapping):
            failures.append("输出不是可解析的 JSON 对象")
        else:
            for key in json_required_keys:
                if key not in parsed:
                    failures.append(f"JSON 缺少必需字段：{key!r}")

    max_latency_ms = assertions.get("max_latency_ms")
    if latency_ms is not None and isinstance(max_latency_ms, int) and latency_ms > max_latency_ms:
        failures.append(f"耗时超限：{latency_ms}ms > {max_latency_ms}ms")

    return tuple(failures)


def _extract_json_object(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            stripped = "\n".join(lines[1:-1]).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start : end + 1])
            except json.JSONDecodeError:
                return None
        return None


def parse_judge_response(raw_text: str) -> JudgeRubricScore:
    """Parse and validate a strict 4-dimension JSON payload from LLM-as-a-Judge."""

    parsed = _extract_json_object(raw_text)
    if not isinstance(parsed, Mapping):
        raise ValueError("judge response is not a JSON object")

    scores: dict[str, int] = {}
    for dim in JUDGE_DIMENSIONS:
        raw_val = parsed.get(dim)
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
            raise ValueError(f"judge score {dim!r} must be a number in 1..5")
        val = int(round(raw_val))
        if val < 1 or val > 5:
            raise ValueError(f"judge score {dim!r} out of range 1..5: {val}")
        scores[dim] = val

    rationale = str(parsed.get("rationale") or "").strip()
    if not rationale:
        raise ValueError("judge rationale must be non-empty")

    raw_improvements = parsed.get("improvements") or []
    improvements = tuple(str(item).strip() for item in raw_improvements if str(item).strip())[:5]
    return JudgeRubricScore(
        task_completion=scores["task_completion"],
        actionability=scores["actionability"],
        grounding=scores["grounding"],
        value_add=scores["value_add"],
        rationale=rationale,
        improvements=improvements,
    )


def evaluate_gate_decision(
    case_results: Sequence[CaseOutcome],
    *,
    min_overall_score: int = DEFAULT_MIN_OVERALL_SCORE,
    min_dimension_score: int = DEFAULT_MIN_DIMENSION_SCORE,
) -> tuple[bool, int, dict[str, float], str]:
    """Aggregate case results into a deterministic pass/fail decision."""

    if not case_results:
        return False, 0, {}, "未执行任何测试样例。"

    judged = [item.judge_score for item in case_results if item.judge_score is not None]
    any_error = [item for item in case_results if item.error]
    any_assertion_fail = [item for item in case_results if item.assertion_failures]
    all_case_passed = all(item.passed for item in case_results)

    if judged:
        dim_avg: dict[str, float] = {}
        for dim in JUDGE_DIMENSIONS:
            dim_avg[dim] = round(
                sum(getattr(score, dim) for score in judged) / len(judged), 2
            )
        overall = round(sum(score.overall_score for score in judged) / len(judged))
        low_dims = [
            f"{dim}={val}" for dim, val in dim_avg.items() if val < min_dimension_score
        ]
        passed = (
            all_case_passed
            and not any_error
            and not any_assertion_fail
            and overall >= min_overall_score
            and not low_dims
        )
        if passed:
            summary = (
                f"实测通过：{len(case_results)}/{len(case_results)} 条用例断言通过，"
                f"裁判综合分 {overall}/100（门槛 ≥ {min_overall_score}）。"
            )
        else:
            reasons: list[str] = []
            if any_error:
                reasons.append(f"{len(any_error)} 条用例执行异常")
            if any_assertion_fail:
                reasons.append(f"{len(any_assertion_fail)} 条用例确定性断言失败")
            if overall < min_overall_score:
                reasons.append(f"综合分 {overall} 低于门槛 {min_overall_score}")
            if low_dims:
                reasons.append(f"单项未达标（< {min_dimension_score}）：{', '.join(low_dims)}")
            summary = "实测未通过：" + "；".join(reasons) + "。"
        return passed, overall, dim_avg, summary

    # Deterministic sandbox mode (no LLM judge involved, e.g. pure Tool unit tests).
    passed_count = sum(1 for item in case_results if item.passed)
    overall = round((passed_count / len(case_results)) * 100)
    passed = all_case_passed and not any_error and not any_assertion_fail
    dim_scores = {"sandbox_pass_rate": round(passed_count / len(case_results), 4)}
    if passed:
        summary = f"沙箱实测通过：{passed_count}/{len(case_results)} 条用例全部通过（100/100）。"
    else:
        summary = f"沙箱实测未通过：{passed_count}/{len(case_results)} 条用例通过，请检查失败日志。"
    return passed, overall, dim_scores, summary
