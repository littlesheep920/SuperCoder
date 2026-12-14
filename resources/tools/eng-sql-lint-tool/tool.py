"""Deterministic SQL performance & safety linter (Python stdlib only)."""

from __future__ import annotations

import json
import re
import sys
from typing import Any


def lint_sql(sql: str) -> dict[str, Any]:
    normalized = " ".join(sql.strip().split())
    upper = normalized.upper()
    findings: list[dict[str, str]] = []

    if re.search(r"\bSELECT\s+\*", upper):
        findings.append(
            {
                "rule": "no-select-star",
                "severity": "warning",
                "message": "禁止使用 SELECT *，请显式列出所需列以避免回表与契约漂移。",
            }
        )

    if re.search(r"\b(DELETE\s+FROM|UPDATE)\b", upper) and not re.search(r"\bWHERE\b", upper):
        findings.append(
            {
                "rule": "require-where-clause",
                "severity": "error",
                "message": "DELETE / UPDATE 语句缺少 WHERE 条件，存在全表误改风险。",
            }
        )

    if re.search(r"\bLIKE\s+['\"]%", upper):
        findings.append(
            {
                "rule": "no-leading-wildcard-like",
                "severity": "warning",
                "message": "LIKE 以通配符 '%' 开头会导致 B-Tree 索引失效，建议改用前缀匹配或全文索引。",
            }
        )

    if re.search(r"\bORDER\s+BY\s+RAND\s*\(", upper):
        findings.append(
            {
                "rule": "no-order-by-rand",
                "severity": "error",
                "message": "ORDER BY RAND() 会触发全表扫描与临时表排序，禁止在生产查询中使用。",
            }
        )

    return {
        "passed": len(findings) == 0,
        "findings": findings,
    }


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        print(json.dumps({"error": "empty input"}, ensure_ascii=False))
        return 1
    payload = json.loads(raw)
    result = lint_sql(str(payload.get("sql", "")))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
