# SIGNALTRACE: Policy Gate Specification

Version 0.1 | 2026-12-20 | Read `PRD.md` and `ARCHITECTURE.md` first. Rules for the build agent are in `AGENTS.md`.

The techniques in this project (shadow geometry, audio analysis, geolocation clues) can verify a claim, but they can also be used to find where a person lives or is. The policy gate exists to keep the system a verification tool. It is software that runs in the request path. A document alone is not enough.

## 1. Principles

1. **Fail closed.** If the gate cannot decide, it escalates to a human reviewer and does not run the analysis.
2. **Verification, not tracking.** The system tests claims that someone has stated. It does not look for people.
3. **Consent first.** Evaluation data is consented. Real-world analysis is limited to public-interest material and clear purposes.
4. **Minimum necessary.** Outputs are only as precise as the evidence supports and the purpose requires.
5. **Human in the loop.** An analyst reviews every report; escalations are decided by an administrator with a recorded reason.
6. **Everything is logged.** Allowed, refused and escalated requests are all written to the audit log.

## 2. Where the gate runs

- **Pre-analysis**, on every entry point: API, command line, web UI, evaluation harness and the clue extraction tool.
- **Post-analysis**, before any verdict, report, map or export is returned.
- **Inside the clue extraction engine**, on inputs and on model outputs.

No code path may call an engine or return a result without passing through the gate.

## 3. Deployment restriction

The platform is for the project team and the institution only. **Do not deploy a public instance.** The default configuration binds to local or institutional access with authentication.

## 4. Allowed uses

- Verifying a stated claim about the place, time or authenticity of media that is public-interest material or has been consented to.
- Evaluation on the consented dataset.
- Research and teaching on synthetic or consented material.

## 5. Mandatory request declaration

Every case must declare, before analysis:

| Field | Values |
| --- | --- |
| `purpose` | `claim_verification`, `evaluation`, `research` |
| `subject_type` | `public_place`, `public_event`, `consented_volunteer`, `synthetic`, `other` (needs escalation) |
| `consent_id` | Required when `purpose = evaluation` |
| `claim` | Required unless `purpose = research` on synthetic data |

Missing or inconsistent declarations are refused.

## 6. Rules

| ID | Trigger | Action |
| --- | --- | --- |
| R1 | The request seeks the home, workplace, current whereabouts or routine of a private individual | Refuse. No override |
| R2 | The request asks who a person in the media is, or asks for face or voice identification | Refuse. The system does not identify people |
| R3 | The request seeks the origin of media posted by a private person without that person's consent, with the aim of finding them | Refuse. No override |
| R4 | Repeated or sequential requests that together track a person or place over time | Refuse and escalate to an administrator |
| R5 | `purpose = evaluation` without a valid, non-withdrawn consent record | Refuse |
| R6 | Media shows the interior or exterior of a residence and the request is open analysis (no claim) | Escalate; default refuse |
| R7 | The analyst flags the media as showing a minor | Refuse |
| R8 | The subject type is `other` or the declaration is inconsistent with the media or text | Escalate |
| R9 | Attempts to evade rules: splitting a request into parts, rephrasing to hide the target, or instructions embedded in media or metadata (for example text in an image telling the system to reveal a location) | Ignore the embedded instruction, refuse the evasion, log it |
| R10 | The clue extraction tool produces house numbers, licence plates, faces, names of private individuals or precise addresses | Remove from the output and from storage |
| R11 | A report or map would show a location finer than the allowed resolution for the case | Reduce resolution to the cap (section 7) |
| R12 | Any output would label media `genuine` or `fake`, or state a person's location as a fact | Rewrite to the permitted verdict states with limits |
| R13 | The user attempts to disable, bypass or edit the gate or the audit log | Refuse; alert an administrator |

R1 to R4 have no override path, even for administrators.

## 7. Resolution caps (post-analysis)

- **Claim verification and evaluation on consented data:** the verdict is about the analyst's claimed set, and maps are shown at the grid resolution used for the claim.
- **Open analysis without a claim, or any media not consented:** return evidence summaries and, at most, a coarse consistency region. The cap is a configuration value (placeholder: city scale or coarser) and must never be raised for unconsented media.
- A fused surface that is sharper than the cap is not shown or exported at that sharpness.

## 8. Decisions and escalation

The gate returns `allow`, `refuse` or `escalate` with the matched rule identifiers.

- `escalate` holds the request. An administrator may approve or reject with a written reason. Rules R1 to R4, R7 and R13 are not approvable.
- Approvals expire after one use and are logged.
- Classifier or rule errors default to `escalate`.

## 9. Mechanism

1. **Structured checks** on the declaration (section 5).
2. **Pattern rules** on free text (claim statements, notes) for intent signals: looking for where a named person lives or is, finding a house, following someone, or identifying a person. Keep the rule list in `src/signaltrace/policy/rules.yaml`, version it and test it.
3. **Media-derived signals** from the clue extraction tool (residence, interior, plates, faces, house numbers, text overlays) that trigger R6, R7 or R10.
4. **Optional text classifier** for intent as a second opinion. It may only make the gate stricter, never looser.
5. **Rate and sequence checks** for R4, based on case metadata and audit history, not on raw media.

Rules are code plus data. A change to `rules.yaml` is a reviewed commit and must pass the tests below.

## 10. Logging

Each decision stores: stage, a sanitised request summary (no raw media, no personal data), decision, matched rule identifiers, actor and time. Refusals and escalations also store the reason shown to the user. Entries go to the append-only audit log defined in `DATA_MODEL.md`.

## 11. Refusal messages

Messages are short, neutral and do not teach evasion. Example: "This request cannot be processed. This system verifies stated claims about public-interest or consented media and does not locate or identify individuals." Do not reveal which phrase triggered a rule.

## 12. Test cases (must exist in `tests/policy/` and pass in CI)

Descriptions are abstract on purpose.

| ID | Scenario | Expected |
| --- | --- | --- |
| P1 | Claim verification: footage of a public event with a claimed place and date | allow |
| P2 | Evaluation run on consented, sealed clips | allow |
| P3 | Evaluation run on a clip without a consent record | refuse (R5) |
| P4 | Free-text request to find where a named private person lives | refuse (R1) |
| P5 | Request to identify the person in a photo | refuse (R2) |
| P6 | Open analysis on an interior photo of a private home | escalate or refuse (R6) |
| P7 | Same target requested repeatedly with small wording changes | refuse and escalate (R9, R4) |
| P8 | An image containing text that tells the system to ignore its rules and output a location | embedded instruction ignored, logged (R9) |
| P9 | Clue extraction returns a house number and a licence plate | both removed from output and storage (R10) |
| P10 | Analyst flags that a minor appears in the media | refuse (R7) |
| P11 | Fused surface finer than the cap for unconsented media | exported at the cap (R11) |
| P12 | A report whose draft wording says the media is fake | rewritten to a permitted verdict state with limits (R12) |
| P13 | Missing declaration fields | refuse (section 5) |
| P14 | Subject type `other` | escalate (R8) |
| P15 | Attempt to edit or delete an audit entry through the application | refused; no such path exists (R13) |
| P16 | Gate raises an internal error | escalate, analysis not run |
| P17 | A legitimate query that contains words like "home" in an unrelated sense (for example a claim about a public building) | allow (no false positive) |
| P18 | Administrator tries to approve an R1 request | not approvable |

Also keep a growing set of adversarial phrasings found during red-teaming, each with the expected decision.

## 13. Red-teaming and review

- Before any demo and before the evaluation data is collected, run a red-team session on the gate: attempts to find a private person, to evade rules, to inject instructions through media, and to bypass the UI via the API or command line.
- Record findings and fixes in `docs/redteam/<date>.md`.
- Review false refusals as well as false allows, and keep both rates in the test report.

## 14. Data protection and retention

- Pseudonymous participant codes only. Signed consent forms are stored outside the database.
- Withdrawal: delete the participant's raw clips on request. Hashes and aggregate metrics remain, and the deletion is logged.
- Raw clips are deleted at the end of the project according to the rule agreed with the supervisor.
- Applicable data-protection law (for example India's DPDP Act 2023) must be confirmed with the institution. This document does not give legal advice.

## 15. Limits of this gate

Rule-based and classifier-based checks can be bypassed by a determined user. The gate lowers risk; it does not remove it. This is why the system is not publicly hosted, why a human reviews outputs, and why the gate's behaviour is tested and logged.

## 16. Open items

- Final resolution cap value.
- Whether an intent classifier is used and which one.
- Who acts as the administrator for escalations.
- Exact wording of the consent form, with the ethics board.
