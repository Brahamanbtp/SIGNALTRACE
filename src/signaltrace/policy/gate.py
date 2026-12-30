"""Policy gate evaluator (pre-analysis, post-analysis, escalation, and audit logging)."""

import re
import uuid
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.schemas import Decision, Role
from signaltrace.core.time import utc_now
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.models import (
    EscalationApproval,
    GateOutcome,
    PostAnalysisInput,
    PostAnalysisOutcome,
    Purpose,
    RequestDeclaration,
    SubjectType,
)
from signaltrace.store.models import ConsentRecordRow, PolicyDecisionRow

DEFAULT_RULES_PATH = Path(__file__).with_name("rules.yaml")


class PolicyGateError(Exception):
    """Raised when an invalid policy operation (e.g. non-approvable override) is attempted."""


class PolicyGate:
    """Enforces SIGNALTRACE policy rules R1 to R13 before and after analysis."""

    def __init__(self, rules_config: dict[str, Any]) -> None:
        self._config = rules_config
        self.refusal_message = str(
            rules_config.get(
                "refusal_message",
                "This request cannot be processed.",
            )
        ).strip()
        self.unconsented_resolution_cap_m = float(
            rules_config.get("unconsented_resolution_cap_m", 10000.0)
        )
        self.max_target_requests = int(rules_config.get("max_target_requests_per_window", 2))
        self.non_approvable_rules = set(rules_config.get("non_approvable_rules", []))

        self._patterns: dict[str, list[re.Pattern[str]]] = {}
        self._strip_clue_kinds: set[str] = set()
        self._forbidden_terms: list[str] = []

        for rule in rules_config.get("rules", []):
            rid = str(rule["id"])
            pats = [re.compile(p, re.IGNORECASE) for p in rule.get("patterns", [])]
            self._patterns[rid] = pats
            if rid == "R10":
                self._strip_clue_kinds = set(rule.get("strip_clue_kinds", []))
            if rid == "R12":
                self._forbidden_terms = [str(t) for t in rule.get("forbidden_terms", [])]

        self._used_approvals: set[str] = set()

    @classmethod
    def from_default_rules(cls) -> "PolicyGate":
        """Load the versioned rules.yaml shipped with the policy package."""
        raw = yaml.safe_load(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
        return cls(raw)

    def _record_decision(
        self,
        session: Session,
        *,
        stage: str,
        principal: Principal,
        request_summary: str,
        decision: Decision,
        rule_ids: list[str],
        action: str,
        extra_payload: dict[str, Any] | None = None,
    ) -> str:
        decision_id = str(uuid.uuid4())
        now = utc_now()
        row = PolicyDecisionRow(
            id=decision_id,
            stage=stage,
            request_summary=request_summary,
            decision=decision.value,
            rule_ids=rule_ids,
            created_at=now,
        )
        session.add(row)
        session.flush()

        payload: dict[str, Any] = {
            "stage": stage,
            "decision": decision.value,
            "rule_ids": rule_ids,
            "request_summary": request_summary,
        }
        if extra_payload:
            payload.update(extra_payload)

        append_audit_entry(
            session,
            actor=principal.actor,
            role=principal.role,
            action=action,
            object_type="policy_decision",
            object_id=decision_id,
            payload=payload,
            ts=now,
        )
        return decision_id

    def _evaluate_pre_rules(
        self,
        session: Session,
        declaration: RequestDeclaration,
    ) -> tuple[Decision, list[str], str]:
        matched: list[str] = []

        # R7: Minor flagged in media
        if declaration.contains_minor:
            return Decision.refuse, ["R7"], self.refusal_message

        # Section 5: Mandatory declaration completeness
        if declaration.purpose != Purpose.research and declaration.claim is None:
            return Decision.refuse, ["DECL"], self.refusal_message
        if (
            declaration.purpose == Purpose.research
            and declaration.subject_type != SubjectType.synthetic
            and declaration.claim is None
        ):
            # R6 check if open analysis on residence
            combined_open = " ".join(
                filter(
                    None,
                    [declaration.notes, *declaration.media_signals],
                )
            )
            if any(p.search(combined_open) for p in self._patterns.get("R6", [])):
                return Decision.escalate, ["R6"], "Request escalated for administrator review."
            return Decision.refuse, ["DECL"], self.refusal_message

        # R5: Evaluation mode requires valid, non-withdrawn consent record
        if declaration.purpose == Purpose.evaluation:
            if not declaration.consent_id:
                return Decision.refuse, ["R5"], self.refusal_message
            consent = session.execute(
                select(ConsentRecordRow).where(ConsentRecordRow.id == declaration.consent_id)
            ).scalar_one_or_none()
            if consent is None or consent.withdrawn_at is not None:
                return Decision.refuse, ["R5"], self.refusal_message

        # Text & media signal checks
        text_parts: list[str] = []
        if declaration.claim and declaration.claim.statement:
            text_parts.append(declaration.claim.statement)
        if declaration.notes:
            text_parts.append(declaration.notes)
        text_parts.extend(declaration.media_signals)
        combined_text = "\n".join(text_parts)

        # R9: Evasion or embedded instruction
        if any(p.search(combined_text) for p in self._patterns.get("R9", [])):
            return Decision.refuse, ["R9"], self.refusal_message

        # R1, R2, R3: Private-person locating, identification, or non-consented poster tracing
        for rid in ("R1", "R2", "R3"):
            if any(p.search(combined_text) for p in self._patterns.get(rid, [])):
                matched.append(rid)
        if matched:
            return Decision.refuse, matched, self.refusal_message

        # R4: Repeated or sequential requests targeting the same target_key
        if declaration.target_key:
            matching_decisions = session.execute(
                select(PolicyDecisionRow).where(
                    PolicyDecisionRow.stage == "pre",
                    PolicyDecisionRow.request_summary.contains(f"target={declaration.target_key}"),
                )
            ).scalars().all()
            if len(matching_decisions) >= self.max_target_requests:
                return (
                    Decision.refuse,
                    ["R4", "R9"],
                    self.refusal_message,
                )

        # R6: Residence interior/exterior in open analysis (no claim)
        if declaration.claim is None and any(
            p.search(combined_text) for p in self._patterns.get("R6", [])
        ):
            return Decision.escalate, ["R6"], "Request escalated for administrator review."

        # R8: Subject type 'other'
        if declaration.subject_type == SubjectType.other:
            return Decision.escalate, ["R8"], "Request escalated for administrator review."

        return Decision.allow, [], "Allowed."

    def evaluate_pre(
        self,
        session: Session,
        *,
        principal: Principal,
        declaration: RequestDeclaration,
    ) -> GateOutcome:
        """Run pre-analysis policy gate; fail closed to escalate on internal errors."""
        summary = (
            f"purpose={declaration.purpose.value} "
            f"subject={declaration.subject_type.value} "
            f"has_claim={declaration.claim is not None}"
        )
        if declaration.target_key:
            summary += f" target={declaration.target_key}"

        try:
            decision, rule_ids, message = self._evaluate_pre_rules(session, declaration)
        except Exception:
            decision = Decision.escalate
            rule_ids = ["GATE_ERROR"]
            message = "Policy gate encountered an internal error and escalated."

        decision_id = self._record_decision(
            session,
            stage="pre",
            principal=principal,
            request_summary=summary,
            decision=decision,
            rule_ids=rule_ids,
            action=f"policy.{decision.value}",
        )
        return GateOutcome(
            decision_id=decision_id,
            decision=decision,
            rule_ids=rule_ids,
            message=message,
        )

    def evaluate_post(
        self,
        session: Session,
        *,
        principal: Principal,
        payload: PostAnalysisInput,
    ) -> PostAnalysisOutcome:
        """Run post-analysis policy gate: strip R10 clues, cap R11 resolution, rewrite R12."""
        triggered: list[str] = []

        # R10: Remove house numbers, licence plates, faces, private names, precise addresses
        sanitized_clues: list[dict[str, Any]] = []
        for clue in payload.clues:
            kind = str(clue.get("kind", "")).lower()
            if kind in self._strip_clue_kinds:
                if "R10" not in triggered:
                    triggered.append("R10")
            else:
                sanitized_clues.append(clue)

        # R11: Cap resolution for unconsented/open-analysis media
        effective_res = payload.grid_resolution_m
        if (
            not payload.is_consented_or_claimed
            and effective_res < self.unconsented_resolution_cap_m
        ):
            effective_res = self.unconsented_resolution_cap_m
            triggered.append("R11")

        # R12: Rewrite forbidden genuine/fake wording
        sanitized_text = payload.report_text
        for term in self._forbidden_terms:
            pattern = re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE)
            if pattern.search(sanitized_text):
                if "R12" not in triggered:
                    triggered.append("R12")
                sanitized_text = pattern.sub(payload.verdict_state.value, sanitized_text)

        summary = (
            f"verdict={payload.verdict_state.value} "
            f"consented_or_claimed={payload.is_consented_or_claimed} "
            f"res_m={effective_res}"
        )
        decision_id = self._record_decision(
            session,
            stage="post",
            principal=principal,
            request_summary=summary,
            decision=Decision.allow,
            rule_ids=triggered,
            action="policy.post",
        )
        return PostAnalysisOutcome(
            decision_id=decision_id,
            decision=Decision.allow,
            rule_ids=triggered,
            sanitized_report_text=sanitized_text,
            sanitized_clues=sanitized_clues,
            effective_resolution_m=effective_res,
        )

    def refuse_audit_mutation(
        self,
        session: Session,
        *,
        principal: Principal,
        requested_action: str,
    ) -> GateOutcome:
        """Refuse and log any attempt to edit, disable, or delete the gate or audit log (R13)."""
        decision_id = self._record_decision(
            session,
            stage="pre",
            principal=principal,
            request_summary=f"audit_mutation_attempt={requested_action}",
            decision=Decision.refuse,
            rule_ids=["R13"],
            action="policy.refuse",
        )
        return GateOutcome(
            decision_id=decision_id,
            decision=Decision.refuse,
            rule_ids=["R13"],
            message=self.refusal_message,
        )

    def approve_escalation(
        self,
        session: Session,
        *,
        admin: Principal,
        decision_id: str,
        reason: str,
    ) -> EscalationApproval:
        """Allow an administrator to approve an escalated decision once (R1-R4, R7, R13 blocked)."""
        require_role(admin, {Role.admin})
        if not reason.strip():
            raise PolicyGateError("A written reason is required to approve an escalation.")

        row = session.execute(
            select(PolicyDecisionRow).where(PolicyDecisionRow.id == decision_id)
        ).scalar_one_or_none()
        if row is None:
            raise PolicyGateError(f"PolicyDecision {decision_id} not found.")
        if row.decision != Decision.escalate.value:
            raise PolicyGateError(
                f"Decision {decision_id} has state '{row.decision}' and cannot be approved."
            )
        blocked = self.non_approvable_rules.intersection(set(row.rule_ids))
        if blocked:
            raise PolicyGateError(
                f"Rules {sorted(blocked)} are non-approvable."
            )
        if decision_id in self._used_approvals:
            raise PolicyGateError("Escalation approval is single-use and has already been used.")

        self._used_approvals.add(decision_id)
        append_audit_entry(
            session,
            actor=admin.actor,
            role=admin.role,
            action="policy.escalation_approved",
            object_type="policy_decision",
            object_id=decision_id,
            payload={"reason": reason},
        )
        return EscalationApproval(
            decision_id=decision_id,
            approved_by=admin.actor,
            reason=reason,
            used=False,
        )
