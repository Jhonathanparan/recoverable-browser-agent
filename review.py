"""Compare independently collected invoice evidence and record human review."""

from hashlib import sha256
from hmac import compare_digest
import json
from typing import Literal, NotRequired

from langgraph.types import interrupt
from typing_extensions import TypedDict


class InvoicePlan(TypedDict):
    invoice: str
    vendor: str


class AmountCheck(TypedDict):
    total_cents: int


class ApprovalPolicy(TypedDict):
    currency: str
    review_threshold_cents: int


class BrowserEvidence(TypedDict):
    invoice: str
    currency: str
    total_cents: int
    path: str
    visited: list[str]


class ReviewerResponse(TypedDict):
    decision: Literal["approve", "reject"]
    reviewer: str
    reason: str
    recorded_at: str
    evidence_id: NotRequired[str]


class ReviewRecord(TypedDict):
    status: Literal["pending", "approved", "rejected"]
    reviewer: NotRequired[str]
    reason: NotRequired[str]
    recorded_at: NotRequired[str]


class ReviewPacket(TypedDict):
    invoice: str
    decision: Literal["evidence_mismatch", "manager_review_required", "ready_for_operator"]
    amounts: AmountCheck
    policy: ApprovalPolicy
    evidence: BrowserEvidence
    checks: dict[str, bool]
    evidence_id: NotRequired[str]
    review: NotRequired[ReviewRecord]


class State(TypedDict, total=False):
    invoice: str
    require_review: bool
    plan: InvoicePlan
    amounts: AmountCheck
    policy: ApprovalPolicy
    browser_evidence: BrowserEvidence
    packet: ReviewPacket


def review_evidence_id(packet: ReviewPacket, expected: str | None = None) -> str:
    # Only the evaluated facts belong to the digest. Approval metadata can
    # change without changing the evidence the reviewer inspected.
    fields = ("invoice", "decision", "amounts", "policy", "evidence", "checks")
    evidence = {key: packet[key] for key in fields}
    encoded = json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    fingerprint = sha256(encoded).hexdigest()
    stored = packet.get("evidence_id")
    if stored is not None and not compare_digest(stored, fingerprint):
        raise ValueError("saved invoice evidence does not match its fingerprint")
    if expected is not None and not compare_digest(expected, fingerprint):
        raise ValueError("the supplied evidence ID differs from the pending packet")
    return fingerprint


def judge(state: State) -> State:
    plan = state["plan"]
    evidence = state["browser_evidence"]
    amounts = state["amounts"]
    policy = state["policy"]
    checks = {
        "invoice_matches": plan["invoice"] == evidence["invoice"],
        "currency_matches": policy["currency"] == evidence["currency"],
        "total_matches": amounts["total_cents"] == evidence["total_cents"],
    }
    # Apply the approval threshold only after all independently collected facts agree.
    if not all(checks.values()):
        decision = "evidence_mismatch"
    elif amounts["total_cents"] >= policy["review_threshold_cents"]:
        decision = "manager_review_required"
    else:
        decision = "ready_for_operator"
    packet: ReviewPacket = {
        "invoice": plan["invoice"], "decision": decision,
        "amounts": amounts, "policy": policy, "evidence": evidence, "checks": checks,
    }
    packet["evidence_id"] = review_evidence_id(packet)
    if state.get("require_review") and decision == "manager_review_required":
        packet["review"] = {"status": "pending"}
    return {"packet": packet}


def review_route(state: State) -> Literal["manager_review", "done"]:
    review = state["packet"].get("review")
    return "manager_review" if review and review["status"] == "pending" else "done"


def manager_review(state: State) -> State:
    packet = state["packet"]
    # LangGraph re-enters this node on resume. Keep the prompt free of side effects
    # and attach the response only after the checkpoint supplies it.
    response = interrupt(packet, response_schema=ReviewerResponse)
    if (
        not isinstance(response, dict)
        or response.get("decision") not in ("approve", "reject")
        or any(not isinstance(response.get(key), str) or not response[key].strip()
               for key in ("reviewer", "reason", "recorded_at"))
    ):
        raise ValueError("a review requires a decision, reviewer, reason and timestamp")
    fingerprint = review_evidence_id(packet, response.get("evidence_id"))
    review: ReviewRecord = {
        "status": "approved" if response["decision"] == "approve" else "rejected",
        "reviewer": response["reviewer"],
        "reason": response["reason"],
        "recorded_at": response["recorded_at"],
    }
    return {"packet": {**packet, "evidence_id": fingerprint, "review": review}}
