"""Wire contracts. Only bounded metadata is needed to evaluate the evidence."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

# Python's ISO parser alone also accepts dates, week dates, arbitrary separators
# and offsets with seconds. This narrower profile avoids silent precision loss.
_STAMP = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]{1,6})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$"
)


def _utc(value: object) -> datetime:
    if (
        not isinstance(value, str)
        or len(value) > 32
        or not re.fullmatch(_STAMP, value)
        or value.endswith("-00:00")
    ):
        raise ValueError("use a timestamp with seconds and an explicit, known offset")
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError):
        raise ValueError("invalid instant or UTC conversion out of range") from None


Instant = Annotated[datetime, BeforeValidator(_utc), Field(json_schema_extra={"pattern": _STAMP})]
Identifier = Annotated[
    str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
]
Weight = Annotated[float, Field(ge=0, le=1)]
Step = Annotated[list[Identifier], Field(min_length=1, max_length=16)]
Reason = Literal[
    "observed_after_cutoff",
    "published_after_cutoff",
    "not_yet_known",
    "superseded",
    "withdrawn",
    "not_yet_valid",
    "no_longer_valid",
    "ttl_expired",
    "zero_quality",
    "below_threshold",
]


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True, frozen=True
    )


class Policy(_Model):
    """A single scoring curve for the entire batch. Durations use seconds."""

    curve: Literal["ttl", "half_life"]
    seconds: int = Field(ge=1, le=315_360_000, description="Lifetime or half-life, in seconds.")
    threshold: float = Field(
        default=0.5, gt=0, le=1, description="Inclusive minimum score after hard eligibility."
    )


class Evidence(_Model):
    """One independently identified version. Both intervals are start-inclusive, end-exclusive."""

    id: Identifier = Field(description="Unique version key for this request.")
    source: Identifier = Field(description="Opaque provenance label. Use a non-secret alias.")
    observed_at: Instant = Field(description="Observation time and origin for the age calculation.")
    known_from: Instant = Field(description="First cutoff at which this version is known.")
    valid_from: Instant = Field(description="First target instant this version applies to.")
    published_at: Instant | None = Field(default=None, description="Publication instant, if any.")
    known_until: Instant | None = Field(default=None, description="Cutoff of supersession.")
    valid_to: Instant | None = Field(default=None, description="End of applicability.")
    withdrawn_at: Instant | None = Field(default=None, description="Cutoff of retraction.")
    source_quality: Weight = Field(default=1.0, description="Caller-supplied weight before decay.")

    @model_validator(mode="after")
    def check_windows(self) -> Self:
        if self.known_until is not None and self.known_until <= self.known_from:
            raise ValueError("known_until must follow known_from")
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("valid_to must follow valid_from")
        return self


class Request(_Model):
    """Evaluate a bounded batch at two explicit instants with known UTC offsets."""

    as_of: Instant = Field(description="Knowledge cutoff and scoring instant.")
    valid_at: Instant = Field(description="Target of the question, independent of the cutoff.")
    policy: Policy
    evidence: list[Evidence] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_ids(self) -> Self:
        if len({item.id for item in self.evidence}) != len(self.evidence):
            raise ValueError("each version needs a distinct id")
        return self


class RankRequest(Request):
    limit: int = Field(default=64, ge=1, le=64, description="Maximum number of ranked IDs.")


class TraceRequest(Request):
    steps: list[Step] = Field(
        min_length=1, max_length=32, description="Ordered citation lists using evidence IDs only."
    )

    @model_validator(mode="after")
    def check_references(self) -> Self:
        ids = {item.id for item in self.evidence}
        for step in self.steps:
            if not ids.issuperset(step) or len(step) != len(set(step)):
                raise ValueError("each step must reference known IDs once each")
        return self


class Decision(_Model):
    id: Identifier
    source: Identifier
    eligible: bool = Field(description="Passes every hard temporal condition.")
    score: Weight | None = Field(description="Source-weighted decay score, null if ineligible.")
    accepted: bool = Field(description="Eligible and at or above the policy threshold.")
    reasons: list[Reason] = Field(description="All hard failures or the score failure, if any.")


class Report(_Model):
    as_of: AwareDatetime
    valid_at: AwareDatetime
    policy: Policy
    chronofy_version: str
    results: list[Decision] = Field(description="One decision per record, in request order.")


class Ranking(Report):
    ranked_ids: list[Identifier] = Field(description="Accepted IDs by decreasing score then ID.")


class Refresh(Report):
    refresh_ids: list[Identifier] = Field(description="Eligible records below threshold.")
    excluded_ids: list[Identifier] = Field(description="Hard failures. Seek applicable versions.")


class TraceReport(Report):
    steps: list[Step]
    step_validity: list[Weight]
    robustness: float = Field(description="Lowest step score minus the threshold.")
    satisfied: bool
    weakest_step_index: int = Field(
        ge=0, description="Zero-based index of the first minimum step score."
    )
    weakest_id: Identifier
    output_confidence_bound: Weight = Field(description="Minimum gated score over cited versions.")


class Checks(_Model):
    observed: bool
    published: bool
    known: bool
    not_superseded: bool
    not_withdrawn: bool
    valid_started: bool
    valid_unended: bool


class Explanation(_Model):
    record: Evidence
    age_seconds: float = Field(description="Signed elapsed seconds from observation to cutoff.")
    checks: Checks
    formula: str


class Explained(Report):
    explanations: list[Explanation]
