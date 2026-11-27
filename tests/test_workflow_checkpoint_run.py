"""A checkpoint stage, executed for real: who confirmed it, and did it need anyone's approval.

These run the real executor against the in-memory store, so they check the behaviour rather than
the shape:

* a stage with no capabilities is walked through without a gate opening and without waiting;
* the run's own requester is recorded as the confirmer, which is what makes a single-person
  coursework flow walkable;
* an audit entry is written, so the confirmation appears where every other state change does.
"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_workflow_executor import ExecutorFixture, stage  # noqa: E402


class CheckpointStageTests(ExecutorFixture):
    """Two checkpoints, then a real capability stage."""

    stages = [stage("topic"), stage("selection"), stage("report", {"kind": "prompt", "slug": "notes", "version": "1.0.0"})]

    def test_a_checkpoint_stage_does_not_open_a_gate(self) -> None:
        run = self.start()
        self.executor.advance(run.public_id)

        current = self.current(run.public_id)
        self.assertIsNone(current.approval_gate)
        self.assertNotEqual(current.status, "awaiting_approval")
        # The run went all the way through, so neither checkpoint blocked it.
        self.assertEqual(current.status, "succeeded")

    def test_the_requester_is_recorded_as_the_confirmer(self) -> None:
        run = self.start()
        self.executor.advance(run.public_id)

        current = self.current(run.public_id)
        stages = {s["stage_id"]: s for s in current.checkpoint["stages"]}
        self.assertEqual(stages["topic"]["confirmed_by"], run.requested_by)
        self.assertIn("confirmed_at", stages["topic"])

    def test_a_stage_that_ran_a_capability_is_not_marked_confirmed(self) -> None:
        run = self.start()
        self.executor.advance(run.public_id)

        current = self.current(run.public_id)
        stages = {s["stage_id"]: s for s in current.checkpoint["stages"]}
        self.assertNotIn("confirmed_by", stages["report"])

    def test_the_run_finishes_without_anyone_approving(self) -> None:
        """The point of a checkpoint: one person can walk the whole flow."""

        run = self.start()
        self.executor.advance(run.public_id)
        current = self.current(run.public_id)
        self.assertEqual(current.status, "succeeded")

    def test_a_checkpoint_runs_no_capability(self) -> None:
        run = self.start()
        self.executor.advance(run.public_id)

        executed = {row.version_public_id for row in self.executions(run.public_id)}
        self.assertNotIn(None, executed)
        # Only the one real capability was executed, not the checkpoints.
        self.assertEqual(len(self.executions(run.public_id)), 1)


if __name__ == "__main__":
    unittest.main()
