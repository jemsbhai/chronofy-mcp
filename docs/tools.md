# Tool reference for 0.1.0

Each tool evaluates one self-contained batch. The server keeps no
catalog between calls. Use MCP `tools/list` for discovery, or see the
[checked-in schemas](schemas.json) for each tool's `inputSchema` and
`outputSchema`. The client passes the tool name and an arguments object
to `tools/call`. Read the result's `structuredContent` after checking
for protocol and tool errors.

## Choose a tool

| I need to… | Tool | Read these fields |
| --- | --- | --- |
| Check availability, applicability and freshness | [`validate_as_of`](../examples/validate_as_of.json) | `results` |
| Select the strongest passing records | [`rank_evidence`](../examples/rank_evidence.json) | `ranked_ids` |
| Check the citations supporting each step | [`verify_reasoning_trace`](../examples/verify_reasoning_trace.json) | `satisfied`, `robustness`, `weakest_id` |
| Separate stale readings from unavailable versions | [`recommend_refresh`](../examples/recommend_refresh.json) | `refresh_ids`, `excluded_ids` |
| Inspect the exact boundary checks | [`explain_validity`](../examples/explain_validity.json) | `explanations` |

## Shared arguments

This complete call checks a single reading at its ten-minute expiry.

```json
{
  "name": "validate_as_of",
  "arguments": {
    "as_of": "2026-05-12T18:00:00Z",
    "valid_at": "2026-05-12T18:00:00Z",
    "evidence": [
      {
        "id": "west-1750",
        "source": "steward",
        "observed_at": "2026-05-12T17:50:00Z",
        "known_from": "2026-05-12T17:50:00Z",
        "valid_from": "2026-05-12T17:50:00Z"
      }
    ],
    "policy": { "curve": "ttl", "seconds": 600 }
  }
}
```

The corresponding entry in `results` is

```json
{
  "id": "west-1750",
  "source": "steward",
  "eligible": true,
  "score": 0.0,
  "accepted": false,
  "reasons": ["ttl_expired"]
}
```

All four arguments are required. `as_of` is the knowledge cutoff and
scoring instant. `valid_at` is the instant the question concerns.
`evidence` is an array of 1–64 records with distinct IDs. `policy` is
one object for the whole batch. Only ranking and trace verification
take additional arguments. Unknown fields are rejected at every level.

### Times and identifiers

Use an explicit RFC 3339 timestamp with a date, uppercase `T`, hours,
minutes, seconds and either uppercase `Z` or a signed offset `±HH:MM`.
Fractional seconds are optional and take 1–6 digits. For example,
`2026-05-12T14:00:00-04:00` and `2026-05-12T18:00:00Z` denote the
same instant. Results use UTC. Resolve local time and daylight saving
ambiguities in the host. Calendar dates alone, Unix numbers, missing
offsets, `-00:00`, leap seconds and times outside years 0001–9999
before or after UTC conversion are invalid.

Identifiers are case-sensitive ASCII tokens of 1–64 characters matching
`[A-Za-z0-9][A-Za-z0-9_-]{0,63}` in full. Use opaque IDs. Resolve
them to citations in the host, subject to the caller's permissions.

### Evidence record

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | Yes | Version identifier unique in this call |
| `source` | Yes | Source identifier, which may recur across versions |
| `observed_at` | Yes | Observation timestamp that starts the age clock |
| `known_from` | Yes | First knowledge instant for this version |
| `valid_from` | Yes | First target instant this version covers |
| `published_at` | No | Earliest release, if applicable |
| `known_until` | No | First instant this version has been superseded, strictly after `known_from` |
| `valid_to` | No | First instant outside the target interval, strictly after `valid_from` |
| `withdrawn_at` | No | First cutoff at which the version is retracted, independent of the other bounds |
| `source_quality` | No | Finite number from 0 through 1, default 1 |

Only the four optional timestamps accept explicit `null`. Omitting one
or sending `null` leaves that constraint open. Supply any applicable
embargo, correction or withdrawal yourself. No external lookup fills
in missing history.

### Policy and scoring

| Field | Value |
| --- | --- |
| `curve` | Required literal `"ttl"` or `"half_life"` |
| `seconds` | Required integer from 1 through 315360000 |
| `threshold` | Optional finite number greater than 0 and at most 1, default 0.5 |

For an eligible version let `a` be elapsed seconds from `observed_at`
to `as_of`, `q` be `source_quality` and `s` be `seconds`.

- `ttl` uses Chronofy's `TTLDecay`. The score is `q` if `a < s`,
  otherwise zero. Expiry includes the exact boundary.
- `half_life` uses `HalfLifeDecay`. The score is
  `q × 0.5^(a / s)`. One period halves the source weight, two periods
  quarter it.

Use JSON numbers for weights and thresholds, integers for counts and
durations. Quoted numbers and booleans are invalid. The policy accepts
data only. No fields select callbacks, scripts, files or URLs.

## Shared result

Every successful call returns `as_of`, `valid_at`, the effective
`policy`, `chronofy_version` and one entry per input in `results`, in
input order. Each entry carries the original `id` and `source`.

- `eligible` comes from `AsOfDecay.is_eligible` using a `TemporalWindow`.
  Its checks run independently of the curve.
- `score` is null if ineligible, otherwise the numeric curve result.
- `accepted` requires eligibility and `score >= threshold`. Compare the
  unrounded score. A displayed rounded score can obscure a shortfall.
- `reasons` is empty on acceptance. A failed gate gives every applicable
  reason in the following order. A failed score gives one reason.

| Eligibility reason | Condition | Failed check in `explain_validity` |
| --- | --- | --- |
| `observed_after_cutoff` | `observed_at > as_of` | `observed` |
| `published_after_cutoff` | `published_at > as_of` | `published` |
| `not_yet_known` | `known_from > as_of` | `known` |
| `superseded` | `known_until <= as_of` | `not_superseded` |
| `withdrawn` | `withdrawn_at <= as_of` | `not_withdrawn` |
| `not_yet_valid` | `valid_from > valid_at` | `valid_started` |
| `no_longer_valid` | `valid_to <= valid_at` | `valid_unended` |

For an eligible rejection the first applicable reason wins. A reached
TTL gives `ttl_expired`, a source weight of zero gives `zero_quality`
and any remaining shortfall gives `below_threshold`.

## Additional arguments and results

### `validate_as_of`

Returns the shared result alone. Use `eligible` to reconstruct historical
availability and applicability, and `accepted` to include the curve
and threshold in the decision.

### `rank_evidence`

Optional `limit` is an integer from 1 through 64, default 64.
`ranked_ids` contains accepted records ordered by descending score,
breaking ties by ascending ID, then truncated to the limit. It can
be empty. The full `results` array stays in input order. Select by
topic before calling this tool. Scores contain no semantic similarity.

### `verify_reasoning_trace`

Required `steps` contains 1–32 ordered arrays, each with 1–16 distinct
IDs from `evidence`. An ID can support multiple steps. Unreferenced
records still appear in `results` but do not affect verification.
For example, `[["west-1800", "west-1755"], ["west-1750"]]` describes
two steps supported by three citations.

Chronofy's `STLVerifier` uses zero for an ineligible reference during
verification while its diagnostic `results` entry keeps a null score.

| Output | Meaning |
| --- | --- |
| `steps` | The groups of cited IDs in the supplied order |
| `step_validity` | Minimum referenced score for each step |
| `output_confidence_bound` | Minimum across the cited evidence, a policy score without probabilistic calibration |
| `robustness` | Minimum step score minus the threshold |
| `satisfied` | True when robustness is at least zero |
| `weakest_step_index` | Zero-based position of the first weakest step |
| `weakest_id` | First weakest citation in traversal order |

### `recommend_refresh`

`refresh_ids` lists eligible records below the threshold.
`excluded_ids` lists records failing the temporal gate. Check the
reasons before acting. A zero-weight source may need replacement,
and a correction may already exist. No data is fetched or changed.

### `explain_validity`

`explanations` follows input order. Each entry contains the normalized
`record`, signed `age_seconds`, a human-readable `formula` and boolean
`checks` keyed as above. An observation after the cutoff has negative
age and fails eligibility. Branch on `results` and the booleans instead
of parsing the formula text.

## Precision and schema checks

The server also checks time offsets, calendar dates, interval ordering,
ID uniqueness and references at runtime. Passing a JSON Schema check alone
does not establish that a call is valid. Scores, margins and displayed
ages use floating point. A very small weight may underflow to zero.
Displayed ages over very long intervals can lose microseconds. Temporal
boundaries are checked before display rounding. The adapter identifies
the first minimum step score directly to keep it aligned with the weakest
citation even if distinct scores give identical rounded margins.

## Handling errors

An invalid timestamp, duplicate record ID, unknown step ID or malformed
policy invalidates the entire batch. Stop on an MCP error and correct
the arguments before retrying. A well-formed batch can legitimately
return no accepted records or a failed trace. Keep that outcome visible
to the caller. See the [worked examples](workflows.md) for handling
both stale and unavailable records.
