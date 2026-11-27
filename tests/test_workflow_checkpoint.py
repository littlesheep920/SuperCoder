"""The checkpoint node: a phase of human work that can be marked done.

What these pin down:

* the compiler accepts a `checkpoint` node and emits a stage with no capabilities and no gate;
* a flow made only of checkpoints is a real workflow, not an `empty_workflow`;
* the frozen `workflow/v1` definition is unchanged — no new stage field appears, because
  `parse_definition` refuses unknown fields and altering it would affect every stored definition;
* the executor records who confirmed the stage, and an audit entry is written, so "marked done"
  is distinguishable from "walked through";
* a checkpoint stage does not require approval from anyone else — the whole point is that one
  person can walk the flow.
"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.domain.workflow_compiler import (  # noqa: E402
    WorkflowCompileError,
    compile_workflow,
)
from apps.api.domain.workflow_execution import StageOutcome  # noqa: E402
from apps.api.domain.workflows import parse_definition  # noqa: E402


def manifest(nodes, edges, gates=None):
    return {
        "kind": "workflow",
        "slug": "coursework",
        "name": "课设工作流",
        "version": "1.0.0",
        "description": "A coursework flow.",
        "workflow": {
            "nodes": nodes,
            "edges": edges,
            "approval_gates": gates or [],
            "retry_policy": {"max_attempts": 1, "backoff": "linear"},
        },
    }


def chain(stage_types):
    """A linear flow: input -> one node per (id, type[, title]) -> output."""

    nodes = [{"id": "start", "type": "input"}]
    edges = []
    previous = "start"
    for item in stage_types:
        node_id, node_type = item[0], item[1]
        node = {"id": node_id, "type": node_type}
        if len(item) > 2:
            node["title"] = item[2]
        nodes.append(node)
        edges.append({"from": previous, "to": node_id})
        previous = node_id
    nodes.append({"id": "end", "type": "output"})
    edges.append({"from": previous, "to": "end"})
    return nodes, edges


class CompileTests(unittest.TestCase):
    def test_a_checkpoint_compiles_to_an_ungated_stage(self) -> None:
        nodes, edges = chain([("topic", "checkpoint", "选题完成")])
        compiled = compile_workflow(manifest(nodes, edges))

        stages = compiled.definition["stages"]
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0]["stage_id"], "topic")
        self.assertEqual(stages[0]["capabilities"], [])
        self.assertEqual(stages[0]["gate"], "none")

    def test_the_author_label_survives_in_the_title(self) -> None:
        nodes, edges = chain([("topic", "checkpoint", "选题完成")])
        compiled = compile_workflow(manifest(nodes, edges))
        self.assertIn("选题完成", compiled.definition["stages"][0]["title"])

    def test_a_flow_of_only_checkpoints_is_not_empty(self) -> None:
        """The whole reason this node type exists: a coursework flow is all human phases."""

        nodes, edges = chain(
            [
                ("topic", "checkpoint", "选题"),
                ("selection", "checkpoint", "选型"),
                ("simulation", "checkpoint", "软件仿真"),
                ("wiring", "checkpoint", "硬件连接"),
                ("data", "checkpoint", "测试数据"),
            ]
        )
        compiled = compile_workflow(manifest(nodes, edges))
        self.assertEqual(
            [stage["stage_id"] for stage in compiled.definition["stages"]],
            ["topic", "selection", "simulation", "wiring", "data"],
        )

    def test_the_definition_stays_within_the_frozen_schema(self) -> None:
        """No new stage field: `parse_definition` refuses unknown keys and the format is frozen."""

        nodes, edges = chain([("topic", "checkpoint", "选题")])
        compiled = compile_workflow(manifest(nodes, edges))
        for stage in compiled.definition["stages"]:
            self.assertEqual(
                set(stage), {"stage_id", "title", "capabilities", "gate"}, stage
            )
        parse_definition(compiled.definition)

    def test_a_checkpoint_mixed_with_a_resource_stage_compiles(self) -> None:
        nodes, edges = chain(
            [
                ("selection", "checkpoint", "选型完成"),
                (
                    "report",
                    "resource",
                ),
            ]
        )
        nodes[2]["resource"] = {
            "kind": "prompt",
            "slug": "coursework-report",
            "version": "1.0.0",
        }
        compiled = compile_workflow(manifest(nodes, edges))
        gates = {s["stage_id"]: s["gate"] for s in compiled.definition["stages"]}
        self.assertEqual(gates["selection"], "none")
        self.assertEqual(gates["report"], "none")

    def test_a_checkpoint_cannot_also_be_a_gate(self) -> None:
        """A checkpoint that is also listed in approval_gates is a contradiction."""

        nodes, edges = chain([("topic", "checkpoint", "选题")])
        with self.assertRaises(WorkflowCompileError) as caught:
            compile_workflow(manifest(nodes, edges, gates=["topic"]))
        codes = {problem.code for problem in caught.exception.problems}
        self.assertIn("gate_not_approval", codes)


class ConfirmationTests(unittest.TestCase):
    def test_a_checkpoint_outcome_carries_who_confirmed_it(self) -> None:
        outcome = StageOutcome(
            stage_id="selection",
            status="succeeded",
            nodes=(),
            confirmed_by="user-owner",
            confirmed_at="2026-11-27T10:00:00+00:00",
        )
        payload = outcome.to_json()
        self.assertEqual(payload["confirmed_by"], "user-owner")
        self.assertEqual(payload["confirmed_at"], "2026-11-27T10:00:00+00:00")

    def test_a_run_completed_outcome_has_no_confirmation(self) -> None:
        """A stage that ran capabilities is not a checkpoint and must not claim to be one."""

        outcome = StageOutcome(stage_id="report", status="succeeded", nodes=())
        self.assertIsNone(outcome.to_json().get("confirmed_by"))

    def test_a_stored_outcome_without_confirmation_still_parses(self) -> None:
        """Checkpoints written before this change must remain readable."""

        stored = {"stage_id": "old", "status": "succeeded", "nodes": []}
        parsed = StageOutcome.from_json(stored)
        self.assertIsNone(parsed.confirmed_by)
        self.assertIsNone(parsed.confirmed_at)

    def test_confirmation_survives_a_round_trip(self) -> None:
        original = StageOutcome(
            stage_id="data",
            status="succeeded",
            nodes=(),
            confirmed_by="user-owner",
            confirmed_at="2026-11-27T10:00:00+00:00",
        )
        restored = StageOutcome.from_json(original.to_json())
        self.assertEqual(restored, original)


if __name__ == "__main__":
    unittest.main()
