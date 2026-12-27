"""Stateless adapters over Chronofy's released temporal gates, curves and verifier."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, TypedDict

import chronofy
from chronofy import (
    AsOfDecay,
    DecayFunction,
    HalfLifeDecay,
    ReasoningStep,
    ReasoningTrace,
    STLVerifier,
    TemporalFact,
    TemporalWindow,
    TTLDecay,
)
from pydantic import BaseModel

from .models import (
    Checks,
    Decision,
    Evidence,
    Explained,
    Explanation,
    Policy,
    Ranking,
    RankRequest,
    Reason,
    Refresh,
    Report,
    Request,
    TraceReport,
    TraceRequest,
)


class _Fields(TypedDict):
    as_of: datetime
    valid_at: datetime
    policy: Policy
    chronofy_version: str
    results: list[Decision]


def _checks(item: Evidence, request: Request) -> Checks:
    cutoff, target = request.as_of, request.valid_at
    return Checks(
        observed=item.observed_at <= cutoff,
        published=item.published_at is None or item.published_at <= cutoff,
        known=item.known_from <= cutoff,
        not_superseded=item.known_until is None or cutoff < item.known_until,
        not_withdrawn=item.withdrawn_at is None or cutoff < item.withdrawn_at,
        valid_started=item.valid_from <= target,
        valid_unended=item.valid_to is None or target < item.valid_to,
    )


def _failures(checks: Checks) -> list[Reason]:
    rules: tuple[tuple[bool, Reason], ...] = (
        (checks.observed, "observed_after_cutoff"),
        (checks.published, "published_after_cutoff"),
        (checks.known, "not_yet_known"),
        (checks.not_superseded, "superseded"),
        (checks.not_withdrawn, "withdrawn"),
        (checks.valid_started, "not_yet_valid"),
        (checks.valid_unended, "no_longer_valid"),
    )
    return [reason for passed, reason in rules if not passed]


def _curve(policy: Policy) -> DecayFunction:
    if policy.curve == "ttl":
        return TTLDecay(default_ttl=policy.seconds, time_unit="seconds")
    return HalfLifeDecay(default_half_life=policy.seconds, time_unit="seconds")


class _Evaluation:
    """Keep the version lookup local to one validated request."""

    def __init__(self, request: Request) -> None:
        self.request = request
        windows = {
            item.id: TemporalWindow(
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                known_from=item.known_from,
                known_until=item.known_until,
                withdrawn_at=item.withdrawn_at,
            )
            for item in request.evidence
        }
        # Content is an opaque version ID. Scoring never requires the claim text.
        self.facts = {
            item.id: TemporalFact(
                content=item.id,
                source=item.source,
                timestamp=item.observed_at,
                publication_timestamp=item.published_at,
                source_quality=item.source_quality,
            )
            for item in request.evidence
        }
        self.gate = AsOfDecay(
            _curve(request.policy),
            valid_at=request.valid_at,
            window_for=lambda fact: windows[fact.content],
        )
        self.fields: _Fields = {
            "as_of": request.as_of,
            "valid_at": request.valid_at,
            "policy": request.policy,
            "chronofy_version": chronofy.__version__,
            "results": [self._decide(item) for item in request.evidence],
        }

    def _decide(self, item: Evidence) -> Decision:
        cutoff, policy = self.request.as_of, self.request.policy
        fact = self.facts[item.id]
        eligible = self.gate.is_eligible(fact, cutoff)
        reasons = _failures(_checks(item, self.request))
        if eligible != (not reasons):
            raise RuntimeError("gate and explanation disagree")
        score = self.gate.compute(fact, cutoff) if eligible else None
        # Use the verifier's raw comparison, including exact ties. Its strictly
        # positive threshold prevents zero-valued gates from ever satisfying it.
        if score is not None and score < policy.threshold:
            if policy.curve == "ttl" and cutoff - item.observed_at >= timedelta(
                seconds=policy.seconds
            ):
                reasons.append("ttl_expired")
            elif item.source_quality == 0:
                reasons.append("zero_quality")
            else:
                reasons.append("below_threshold")
        return Decision(
            id=item.id,
            source=item.source,
            eligible=eligible,
            score=score,
            accepted=score is not None and score >= policy.threshold,
            reasons=reasons,
        )


def validate_as_of(request: Request) -> Report:
    return Report(**_Evaluation(request).fields)


def rank_evidence(request: RankRequest) -> Ranking:
    fields = _Evaluation(request).fields
    ranked = sorted(
        (-row.score, row.id) for row in fields["results"] if row.accepted and row.score is not None
    )
    return Ranking(**fields, ranked_ids=[key for _, key in ranked[: request.limit]])


def recommend_refresh(request: Request) -> Refresh:
    fields = _Evaluation(request).fields
    rows = fields["results"]
    return Refresh(
        **fields,
        refresh_ids=[row.id for row in rows if row.eligible and not row.accepted],
        excluded_ids=[row.id for row in rows if not row.eligible],
    )


def verify_reasoning_trace(request: TraceRequest) -> TraceReport:
    evaluation = _Evaluation(request)
    trace = ReasoningTrace(
        query_time=request.as_of,
        steps=[
            ReasoningStep(
                step_index=index, content="", facts_used=[evaluation.facts[key] for key in step]
            )
            for index, step in enumerate(request.steps)
        ],
    )
    result = STLVerifier(evaluation.gate, threshold=request.policy.threshold).verify(trace)
    if result.weakest_fact is None or result.weakest_step_index is None:
        raise RuntimeError("missing result for a nonempty trace")
    return TraceReport(
        **evaluation.fields,
        steps=request.steps,
        step_validity=result.step_validity,
        robustness=result.robustness,
        satisfied=result.satisfied,
        # Subtracting a threshold can round distinct small scores to the
        # same margin. Use the raw minimum to stay aligned with weakest_fact.
        weakest_step_index=result.step_validity.index(min(result.step_validity)),
        weakest_id=result.weakest_fact.content,
        output_confidence_bound=result.output_confidence_bound,
    )


def explain_validity(request: Request) -> Explained:
    fields = _Evaluation(request).fields
    formula = (
        "source_quality if age_seconds < seconds else 0"
        if request.policy.curve == "ttl"
        else "source_quality * 0.5 ** (age_seconds / seconds)"
    )
    return Explained(
        **fields,
        explanations=[
            Explanation(
                record=item,
                age_seconds=(request.as_of - item.observed_at).total_seconds(),
                checks=_checks(item, request),
                formula=formula if decision.eligible else "not scored: hard gate failed",
            )
            for item, decision in zip(request.evidence, fields["results"], strict=True)
        ],
    )


# Each callable takes the validated model in the first slot. Keep the registry
# closed: no user-supplied Python, plugins, factories or external data sources.
Tool = tuple[type[BaseModel], type[BaseModel], Callable[[Any], BaseModel], str]
TOOLS: dict[str, Tool] = {
    "validate_as_of": (
        Request,
        Report,
        validate_as_of,
        "Check observation, publication, knowledge, withdrawal and valid time at two explicit "
        "instants. Report eligibility separately from the score and threshold decision.",
    ),
    "rank_evidence": (
        RankRequest,
        Ranking,
        rank_evidence,
        "Rank only accepted evidence by source-weighted temporal score. Break ties by ID "
        "and apply the limit after filtering. No semantic search.",
    ),
    "verify_reasoning_trace": (
        TraceRequest,
        TraceReport,
        verify_reasoning_trace,
        "Verify ordered evidence ID lists using Chronofy STL. Rejected gates contribute zero. "
        "Checks temporal support only. Supply citation IDs without private reasoning text.",
    ),
    "recommend_refresh": (
        Request,
        Refresh,
        recommend_refresh,
        "Suggest eligible evidence to reassess below threshold. Separate hard exclusions. "
        "No records are retrieved or updated.",
    ),
    "explain_validity": (
        Request,
        Explained,
        explain_validity,
        "Show each version's UTC provenance, signed age, individual temporal checks, "
        "scoring formula and decision.",
    ),
}
