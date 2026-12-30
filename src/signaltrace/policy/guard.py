"""Entry-point guard ensuring every analysis path passes auth, pre-gate, and post-gate."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from signaltrace.core.schemas import Decision, Role
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import (
    GateOutcome,
    PostAnalysisInput,
    PostAnalysisOutcome,
    RequestDeclaration,
)


@dataclass(frozen=True)
class GuardedResult:
    """Result of running an analysis operation through the policy guard."""

    allowed: bool
    pre: GateOutcome
    post: PostAnalysisOutcome | None


def run_guarded(
    *,
    session: Session,
    gate: PolicyGate,
    principal: Principal,
    declaration: RequestDeclaration,
    allowed_roles: set[Role],
    analysis_fn: Callable[[], PostAnalysisInput],
) -> GuardedResult:
    """Execute role check -> pre-gate -> analysis_fn -> post-gate."""
    require_role(principal, allowed_roles)
    pre = gate.evaluate_pre(session, principal=principal, declaration=declaration)
    if pre.decision != Decision.allow:
        return GuardedResult(allowed=False, pre=pre, post=None)

    raw_output = analysis_fn()
    post = gate.evaluate_post(session, principal=principal, payload=raw_output)
    return GuardedResult(allowed=True, pre=pre, post=post)
