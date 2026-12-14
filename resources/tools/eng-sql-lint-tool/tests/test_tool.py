import importlib.util
import unittest
from pathlib import Path

_TOOL_PATH = Path(__file__).resolve().parents[1] / "tool.py"
_SPEC = importlib.util.spec_from_file_location("eng_sql_lint_tool_mod", _TOOL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
lint_sql = _MOD.lint_sql


class SqlLintToolTests(unittest.TestCase):
    def test_clean_indexed_query_passes(self) -> None:
        res = lint_sql("SELECT id, name FROM orders WHERE user_id = 42 LIMIT 20")
        self.assertTrue(res["passed"])
        self.assertEqual(res["findings"], [])

    def test_detects_unsafe_delete_and_select_star(self) -> None:
        bad_delete = lint_sql("DELETE FROM orders")
        self.assertFalse(bad_delete["passed"])
        self.assertEqual(bad_delete["findings"][0]["rule"], "require-where-clause")

        bad_select = lint_sql("SELECT * FROM users WHERE name LIKE '%alice'")
        rules = {f["rule"] for f in bad_select["findings"]}
        self.assertIn("no-select-star", rules)
        self.assertIn("no-leading-wildcard-like", rules)


if __name__ == "__main__":
    unittest.main()
