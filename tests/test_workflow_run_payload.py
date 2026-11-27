"""The run payload must carry the checkpoint, and the definition payload must not.

This test exists because the first attempt put the field in the wrong builder. Everything still
passed: the code was present, the suite was green, and the API returned nothing, because
`getattr(record, "checkpoint", None)` ran against a definition record that has no such attribute.
A test that reads the two builders' source would have caught it in a second.
"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SOURCE = (ROOT / "apps" / "api" / "routers" / "workflows.py").read_text(encoding="utf-8")


def builder_body(name: str) -> str:
    """The source of one payload builder, from its def to the next top-level def."""

    start = SOURCE.index(f"def {name}(")
    end = SOURCE.index("\n\n\n", start)
    return SOURCE[start:end]


class PayloadPlacementTests(unittest.TestCase):
    def test_the_run_payload_carries_the_checkpoint(self) -> None:
        self.assertIn('"checkpoint"', builder_body("_run_payload"))

    def test_the_definition_payload_does_not(self) -> None:
        """A definition record has no checkpoint; the field there would always be None."""

        self.assertNotIn('"checkpoint"', builder_body("_definition_payload"))

    def test_the_checkpoint_is_read_from_the_record(self) -> None:
        self.assertIn('getattr(record, "checkpoint", None)', builder_body("_run_payload"))


if __name__ == "__main__":
    unittest.main()
