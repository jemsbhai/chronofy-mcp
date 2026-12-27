"""Temporal semantics and strict input contracts, independent of the transport."""

from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from chronofy_mcp.engine import (
    TOOLS,
    explain_validity,
    rank_evidence,
    recommend_refresh,
    validate_as_of,
    verify_reasoning_trace,
)
from chronofy_mcp.models import RankRequest, Request, TraceRequest

BEFORE = "2026-05-12T17:59:59.999999Z"
AT = "2026-05-12T18:00:00Z"
AFTER = "2026-05-12T18:00:00.000001Z"
TTL = {"curve": "ttl", "seconds": 300}


def record(key: str = "v1", **fields: object) -> dict[str, object]:
    return {
        "id": key,
        "source": "desk",
        "observed_at": BEFORE,
        "known_from": BEFORE,
        "valid_from": BEFORE,
        **fields,
    }


def batch(*rows: dict[str, object], **fields: object) -> dict[str, object]:
    return {
        "as_of": AT,
        "valid_at": AT,
        "policy": TTL,
        "evidence": list(rows) or [record()],
        **fields,
    }


@pytest.mark.parametrize("name", TOOLS)
def test_shipped_examples_follow_both_schemas(name: str) -> None:
    sample = Path(__file__).resolve().parents[1] / "examples" / f"{name}.json"
    payload = json.loads(sample.read_text(encoding="utf-8"))
    assert payload["name"] == name
    input_model, output_model, run, _ = TOOLS[name]
    arguments = payload["arguments"]
    Draft202012Validator(input_model.model_json_schema()).validate(arguments)
    report = run(input_model.model_validate(arguments))
    assert isinstance(report, output_model)
    schema = output_model.model_json_schema(mode="serialization")
    Draft202012Validator(schema).validate(report.model_dump(mode="json"))
    assert output_model.model_validate_json(report.model_dump_json()) == report


@pytest.mark.parametrize(
    ("field", "stamp", "reason"),
    [
        ("observed_at", AFTER, "observed_after_cutoff"),
        ("published_at", AFTER, "published_after_cutoff"),
        ("known_from", AFTER, "not_yet_known"),
        ("known_until", AT, "superseded"),
        ("withdrawn_at", AT, "withdrawn"),
        ("valid_from", AFTER, "not_yet_valid"),
        ("valid_to", AT, "no_longer_valid"),
    ],
)
def test_gate_boundaries(field: str, stamp: str, reason: str) -> None:
    failed = record(**{field: stamp})
    passed = record("v2", **{field: AT if stamp == AFTER else AFTER})
    report = validate_as_of(Request.model_validate(batch(failed, passed)))
    first, second = report.results
    assert not first.eligible and not first.accepted and first.score is None
    assert first.reasons == [reason]
    assert second.eligible and second.accepted and second.score == 1.0
    assert not second.reasons


def test_retroactive_correction_changes_only_at_knowledge_cutoff() -> None:
    target = "2024-01-01T00:00:00Z"
    versions = [
        record("old", valid_from=target, known_until=AT),
        record("new", valid_from=target, known_from=AT),
        record("notice", valid_from=target, withdrawn_at=AT),
    ]
    early = batch(*versions, valid_at=target, as_of=BEFORE)
    late = batch(*versions, valid_at=target, as_of=AT)
    assert rank_evidence(RankRequest.model_validate(early)).ranked_ids == ["notice", "old"]
    assert rank_evidence(RankRequest.model_validate(late)).ranked_ids == ["new"]


def test_explanation_includes_every_failed_gate_in_order() -> None:
    row = record(
        observed_at=AFTER, published_at=AFTER, known_from=AFTER, withdrawn_at=AT, valid_to=AT
    )
    report = explain_validity(Request.model_validate(batch(row)))
    assert report.chronofy_version == "0.2.0"
    assert report.results[0].reasons == [
        "observed_after_cutoff",
        "published_after_cutoff",
        "not_yet_known",
        "withdrawn",
        "no_longer_valid",
    ]
    details = report.explanations[0]
    assert details.age_seconds == -0.000001
    assert details.record.source == report.results[0].source == "desk"
    assert details.formula == "not scored: hard gate failed"
    assert details.checks.model_dump() == {
        "observed": False,
        "published": False,
        "known": False,
        "not_superseded": True,
        "not_withdrawn": False,
        "valid_started": True,
        "valid_unended": False,
    }


def test_offsets_are_compared_as_instants_even_when_wall_time_repeats() -> None:
    # The local time appears the same on both sides of a fall DST transition.
    earlier = "2026-11-01T01:15:00-04:00"
    later = "2026-11-01T01:15:00-05:00"
    row = record(observed_at=earlier, known_from=earlier, published_at=later)
    policy = {"curve": "half_life", "seconds": 3600}
    req = Request.model_validate(batch(row, as_of=later, valid_at=earlier, policy=policy))
    report = explain_validity(req)
    assert report.model_dump(mode="json")["as_of"] == "2026-11-01T06:15:00Z"
    assert report.explanations[0].age_seconds == 3600
    assert report.results[0].score == 0.5
    assert report.results[0].accepted


def test_refresh_excludes_unavailable_versions_and_separates_zero_scores() -> None:
    rows = [
        record("old", observed_at="2026-05-12T17:55:00Z", source_quality=0),
        record("fresh", observed_at="2026-05-12T17:55:00.000001Z"),
        record("low", source_quality=0.4),
        record("zero", source_quality=0),
        record("closed", withdrawn_at=AT),
    ]
    report = recommend_refresh(Request.model_validate(batch(*rows)))
    assert report.refresh_ids == ["old", "low", "zero"]
    assert report.excluded_ids == ["closed"]
    assert [r.score for r in report.results] == [0, 1, 0.4, 0, None]
    assert [r.reasons for r in report.results] == [
        ["ttl_expired"],
        [],
        ["below_threshold"],
        ["zero_quality"],
        ["withdrawn"],
    ]


def test_rank_filters_before_limit_and_uses_id_for_ties() -> None:
    rows = [
        record("withdrawn", withdrawn_at=AT),
        record("c", source_quality=0.7),
        record("a", source_quality=0.7),
        record("b", source_quality=0.8),
        record("low", source_quality=0.4),
    ]
    ranked = rank_evidence(RankRequest.model_validate(batch(*rows, limit=2)))
    assert ranked.ranked_ids == ["b", "a"]
    assert [r.id for r in ranked.results] == ["withdrawn", "c", "a", "b", "low"]
    assert rank_evidence(RankRequest.model_validate(batch(*reversed(rows)))).ranked_ids == [
        "b",
        "a",
        "c",
    ]


def test_trace_respects_order_reused_evidence_and_uncited_exclusions() -> None:
    rows = [
        record("a", source_quality=0.8),
        record("b", source_quality=0.5),
        record("c", withdrawn_at=AT),
    ]
    cited = [["a"], ["b", "a"], ["b"]]
    result = verify_reasoning_trace(TraceRequest.model_validate(batch(*rows, steps=cited)))
    assert result.steps == cited
    assert result.satisfied and result.robustness == 0
    assert result.step_validity == [0.8, 0.5, 0.5]
    assert result.weakest_step_index == 1 and result.weakest_id == "b"
    assert result.output_confidence_bound == 0.5
    invalid = batch(*rows, steps=[*cited, ["a", "c"]])
    failed = verify_reasoning_trace(TraceRequest.model_validate(invalid))
    assert not failed.satisfied and failed.robustness == -0.5
    assert failed.results[2].score is None and failed.step_validity[-1] == 0
    assert failed.weakest_step_index == 3 and failed.weakest_id == "c"
    assert failed.output_confidence_bound == 0


def test_threshold_never_rounds_up_across_verifier_boundary() -> None:
    row = record(source_quality=math.nextafter(0.5, 0.0))
    result = verify_reasoning_trace(TraceRequest.model_validate(batch(row, steps=[["v1"]])))
    assert result.results[0].eligible and not result.results[0].accepted
    assert not result.satisfied and result.robustness < 0


def test_largest_supported_batch_and_trace() -> None:
    rows = [record(str(i), source="a" * 64) for i in range(64)]
    steps = [[str(i) for i in range(16)] for _ in range(32)]
    result = verify_reasoning_trace(TraceRequest.model_validate(batch(*rows, steps=steps)))
    assert len(result.results) == 64
    assert result.step_validity == [1.0] * 32
    assert result.weakest_id == "0"


def test_concurrent_calls_cannot_share_a_version_lookup() -> None:
    def query(withdrawn: bool) -> bool:
        row = record(withdrawn_at=AT if withdrawn else None)
        return validate_as_of(Request.model_validate(batch(row))).results[0].eligible

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(query, [True, False] * 20)) == [False, True] * 20


@pytest.mark.parametrize(
    "stamp",
    [
        "2026-05-12",
        "2026-05-12T18:00:00",
        "2026-05-12T18:00Z",
        "2026-05-12 18:00:00Z",
        "2026-05-12T18:00:00.1234567Z",
        "2026-05-12T18:00:00-00:00",
        "2026-05-12T18:00:00+24:00",
        "2026-05-12T18:00:00+00:60",
        "2026-05-12T18:00:60Z",
        "2026-02-29T18:00:00Z",
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
        None,
        0,
        True,
    ],
)
def test_rejects_ambiguous_or_unrepresentable_clocks(stamp: object) -> None:
    with pytest.raises(ValidationError):
        Request.model_validate(batch(as_of=stamp))


@pytest.mark.parametrize(
    "fields",
    [
        {"known_until": BEFORE},
        {"valid_to": BEFORE},
        {"source": ""},
        {"id": "../../secret"},
        {"source": "https://example.invalid"},
        {"id": "a" * 65},
        {"id": "record\n"},
        {"source_quality": math.nan},
        {"source_quality": math.inf},
        {"source_quality": -0.1},
        {"source_quality": True},
        {"source_quality": "0.8"},
        {"source_quality": 1.1},
        {"metadata": {"token": "never-echo"}},
    ],
)
def test_invalid_evidence_is_rejected(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as error:
        Request.model_validate(batch(record(**fields)))
    assert "never-echo" not in str(error.value)


@pytest.mark.parametrize(
    "fields",
    [
        {"seconds": True},
        {"seconds": 1.0},
        {"seconds": "100"},
        {"seconds": 0},
        {"seconds": 315_360_001},
        {"curve": "custom"},
        {"callback": "user_function"},
        {"threshold": 0},
        {"threshold": -1},
        {"threshold": 2},
        {"threshold": "1"},
        {"threshold": True},
        {"threshold": math.inf},
        {"threshold": math.nan},
    ],
)
def test_invalid_policy_is_rejected(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Request.model_validate(batch(policy={**TTL, **fields}))


@pytest.mark.parametrize(
    "fields",
    [
        {"evidence": []},
        {"evidence": [record(), record()]},
        {"evidence": [record(str(i)) for i in range(65)]},
        {"limit": 0},
        {"limit": 65},
        {"limit": True},
        {"limit": 2.0},
        {"callback": "user_function"},
    ],
)
def test_batch_shape_and_limit(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RankRequest.model_validate(batch(**fields))


@pytest.mark.parametrize("field", ["as_of", "valid_at", "policy", "evidence"])
def test_explicit_clocks_policy_and_evidence_are_mandatory(field: str) -> None:
    payload = batch()
    del payload[field]
    with pytest.raises(ValidationError):
        Request.model_validate(payload)


@pytest.mark.parametrize(
    "steps",
    [[], [[]], [["unknown"]], [["1", "1"]], [["1"]] * 33, [[str(i) for i in range(17)]]],
)
def test_invalid_trace_fails_closed(steps: list[list[str]]) -> None:
    with pytest.raises(ValidationError):
        TraceRequest.model_validate(batch(*(record(str(i)) for i in range(17)), steps=steps))


def test_weakest_step_and_citation_agree_even_when_margins_round_to_a_tie() -> None:
    report = verify_reasoning_trace(
        TraceRequest.model_validate(
            batch(
                record("faint", source_quality=1e-20),
                record("zero", source_quality=0),
                steps=[["faint"], ["zero"]],
            )
        )
    )
    assert report.robustness == -0.5
    assert report.weakest_step_index == 1
    assert report.weakest_id == "zero"
