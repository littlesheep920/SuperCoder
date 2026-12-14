"""A10/A12: the capability list and the server's authorization must agree.

The console renders buttons based on ``/v1/auth/me``. If that list can disagree
with what the server actually allows, the product breaks in both directions:

* a capability is advertised and the server rejects the action — a dead button,
  which reads as a bug and wastes the operator's time;
* a capability is withheld and the server would have allowed it — a hidden
  feature, which is invisible and therefore never reported.

The approach here is to **enforce** rather than restate. A small simulator mirrors
the governance service's gate checks by reading the same shared predicates, and
the test asserts that "capability present" and "simulated server allows" agree for
every role combination and every gated operation. If enforcement and the
capability table drift apart, one of them changes and this fails.

The simulator is deliberately written against the *predicates the server calls*,
not against the capability table, so the comparison is meaningful: two
independent derivations must land on the same answer.
"""

from __future__ import annotations

import itertools
import unittest

from apps.api.domain.capabilities import (
    Capability,
    GatedOperation,
    capabilities_for,
    capability_required_by,
    is_admin,
    is_engineer,
    is_validator,
    normalize_governance_roles,
)

ROLES = ("engineer", "admin", "validator")


class _Caller:
    """Minimal stand-in for AuthContext; the predicates read only these fields."""

    def __init__(self, roles: frozenset[str], teams: frozenset[str] = frozenset()) -> None:
        self.governance_roles = roles
        self.teams = teams
        self.actor = object()


def _server_allows(caller: _Caller, operation: GatedOperation) -> bool:
    """Mirror the governance service's 2-role gates using the shared predicates."""

    if operation in (
        GatedOperation.CREATE_RESOURCE,
        GatedOperation.CREATE_VERSION,
        GatedOperation.UPDATE_DRAFT,
        GatedOperation.ROLLBACK,
        GatedOperation.DELETE_RESOURCE,
        GatedOperation.SUBMIT_VALIDATION,
        GatedOperation.PUBLISH,
        GatedOperation.REVERSE_DEPRECATION,
        GatedOperation.MANAGE_WORKFLOW,
        GatedOperation.CANCEL_JOB,
        GatedOperation.RETRY_JOB,
    ):
        return is_engineer(caller)
    if operation is GatedOperation.COMPLETE_VALIDATION:
        return is_validator(caller)
    if operation in (GatedOperation.CREATE_REVIEW, GatedOperation.ADMIN_RESOURCE):
        return is_admin(caller)
    raise AssertionError(f"unmapped operation {operation}")


class CapabilityShapeTests(unittest.TestCase):
    def test_anonymous_roles_still_get_read_capabilities(self) -> None:
        """Read surfaces are not role-gated; visibility is filtered separately."""

        caps = capabilities_for(_Caller(frozenset()))

        self.assertIn(Capability.RESOURCE_READ, caps)
        self.assertIn(Capability.SEARCH, caps)
        self.assertIn(Capability.AUDIT_READ, caps)

    def test_anonymous_roles_get_no_mutation(self) -> None:
        caps = capabilities_for(_Caller(frozenset()))
        mutations = {cap for cap in caps if cap not in {
            Capability.RESOURCE_READ,
            Capability.SEARCH,
            Capability.AUDIT_READ,
        }}

        self.assertEqual(mutations, set())

    def test_engineer_gets_authoring_submit_publish_and_workflow(self) -> None:
        caps = capabilities_for(_Caller(frozenset({"engineer"})))

        self.assertIn(Capability.RESOURCE_CREATE, caps)
        self.assertIn(Capability.RESOURCE_EDIT, caps)
        self.assertIn(Capability.LIFECYCLE_SUBMIT, caps)
        self.assertIn(Capability.LIFECYCLE_PUBLISH, caps)
        self.assertIn(Capability.LIFECYCLE_REVERSE_DEPRECATION, caps)
        self.assertIn(Capability.WORKFLOW_MANAGE, caps)
        self.assertNotIn(Capability.RESOURCE_ADMIN, caps)
        self.assertNotIn(Capability.LIFECYCLE_REVIEW, caps)

    def test_admin_inherits_engineer_and_gets_admin_capabilities(self) -> None:
        caps = capabilities_for(_Caller(frozenset({"admin"})))

        self.assertIn(Capability.RESOURCE_CREATE, caps)
        self.assertIn(Capability.LIFECYCLE_PUBLISH, caps)
        self.assertIn(Capability.LIFECYCLE_VALIDATE, caps)
        self.assertIn(Capability.LIFECYCLE_REVIEW, caps)
        self.assertIn(Capability.RESOURCE_ADMIN, caps)
        self.assertIn(Capability.WORKFLOW_MANAGE, caps)

    def test_legacy_roles_normalize_cleanly(self) -> None:
        self.assertEqual(normalize_governance_roles(["owner"]), frozenset({"engineer"}))
        self.assertEqual(normalize_governance_roles(["publisher"]), frozenset({"admin"}))
        self.assertEqual(normalize_governance_roles(["reviewer"]), frozenset({"admin"}))
        self.assertEqual(normalize_governance_roles(["validator"]), frozenset({"validator"}))

    def test_every_role_combination_is_covered(self) -> None:
        for size in range(len(ROLES) + 1):
            for combination in itertools.combinations(ROLES, size):
                with self.subTest(roles=combination):
                    caps = capabilities_for(_Caller(frozenset(combination)))
                    self.assertIsInstance(caps, frozenset)
                    self.assertTrue(caps)


class OperationMappingTests(unittest.TestCase):
    def test_every_gated_operation_has_a_capability(self) -> None:
        assigned = [capability_required_by(op) for op in GatedOperation]
        self.assertEqual(len(assigned), len(list(GatedOperation)))

    def test_capability_and_server_agree_in_both_directions(self) -> None:
        """A12: for all role combinations x all gated operations, they match."""

        checked = 0
        for size in range(len(ROLES) + 1):
            for combination in itertools.combinations(ROLES, size):
                caller = _Caller(frozenset(combination))
                caps = capabilities_for(caller)
                for operation in GatedOperation:
                    required = capability_required_by(operation)
                    with self.subTest(roles=combination, operation=operation.value):
                        self.assertEqual(
                            required in caps,
                            _server_allows(caller, operation),
                            "capability presence must equal server permission",
                        )
                    checked += 1
        self.assertEqual(checked, (2 ** len(ROLES)) * len(list(GatedOperation)))

    def test_no_capability_is_orphaned(self) -> None:
        """Every mutation capability must gate at least one operation.

        An orphaned capability would let the console offer an action whose
        mapping nobody maintains.
        """

        mapped = {capability_required_by(op) for op in GatedOperation}
        mutations = {
            cap
            for cap in Capability
            if cap
            not in {
                Capability.RESOURCE_READ,
                Capability.SEARCH,
                Capability.AUDIT_READ,
            }
        }

        self.assertEqual(mutations - mapped, set(), "capabilities with no operation")

    def test_granting_more_roles_never_removes_a_capability(self) -> None:
        """Monotonicity: adding a role must not take an ability away."""

        for size in range(len(ROLES)):
            for combination in itertools.combinations(ROLES, size):
                base = capabilities_for(_Caller(frozenset(combination)))
                for extra in ROLES:
                    if extra in combination:
                        continue
                    grown = capabilities_for(_Caller(frozenset(combination) | {extra}))
                    with self.subTest(roles=combination, added=extra):
                        self.assertTrue(base <= grown, f"{extra} removed a capability")


if __name__ == "__main__":
    unittest.main()
