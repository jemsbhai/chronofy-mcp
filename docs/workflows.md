# An evening at the observatory

A fictional observatory has two data feeds. The visitor desk posts the
tour schedule, and staff and automated counters report the queue at the
west entrance. The assistant must answer from the information available
at a particular time. The examples use 12 May 2026 and UTC throughout.

Run these commands from the repository root after following the
[installation steps](../README.md). The example client starts a local
stdio server for each command. Each linked file is a complete tool call,
so you can also use its `name` and `arguments` with another MCP client.

## 1. Replay a correction and a withdrawal

The desk first lists a 19:00 tour in the North Dome. At 17:59 it
publishes a correction moving the tour to the South Dome. The booking
system receives the correction at 18:00. At that same instant a kiosk
withdraws its offer of an extra tour.

```sh
python examples/client.py examples/explain_validity.json examples/validate_as_of.json
```

Compare the [17:59 explanation](../examples/explain_validity.json) and
the [18:00 decision](../examples/validate_as_of.json). Both target
19:00. They use the same history and a four-hour TTL.

| Version | Decision at 17:59 | Decision at 18:00 |
| --- | --- | --- |
| `tour-v1`, North Dome | Accepted, score 1 | `superseded` |
| `tour-v2`, South Dome | `not_yet_known` | Accepted, score 0.95 |
| `tour-extra`, extra tour | Accepted, score 1 | `withdrawn` |

Inspect `explanations[1].checks` in the first call. The correction has
`published: true` and `known: false`. Publication alone did not put the
correction into the booking system. At 18:00 the only accepted ID is
`tour-v2`. Look it up in the host's catalog to answer “South Dome”.
The server never needed the room names.

This replay deliberately supplies the full synthetic history. In a
live system, send only records the caller may inspect. The results can
include rejected IDs, and explanations echo the supplied records. For a
historical answer, keep later metadata away from the generator and
provide only the sources accepted at the requested cutoff.

**Try another boundary.** Set `valid_at` in the second request to
`2026-05-12T20:00:00Z`. All three versions reach their exclusive end.
Even the new schedule fails with `no_longer_valid`.

## 2. Rank a batch of readings

The visitor next asks about the west entrance at 18:00. Both clocks
are now 18:00. The host already selected relevant readings from this
entrance and uses a five-minute half-life with a threshold of 0.5.

```sh
python examples/client.py examples/rank_evidence.json
```

The [ranking request](../examples/rank_evidence.json) contains five
candidates, including a pre-release reading and a withdrawn test.

| ID | Age in seconds | Calculation or reason | Outcome |
| --- | ---: | --- | --- |
| `west-1750` | 600 | 1 × 0.5² = 0.25 | Below threshold |
| `west-1755` | 300 | 1 × 0.5 = 0.5 | Rank 2 |
| `west-1800` | 0 | 0.8 × 1 = 0.8 | Rank 1 |
| `west-embargo` | 60 | `published_after_cutoff` | Excluded |
| `west-test` | 60 | `withdrawn` | Excluded |

Expect `ranked_ids` to equal `["west-1800", "west-1755"]`. Equality
at the threshold counts. Read the queue estimate from the host's
`west-1800` record and retain the citation. A score of 0.8 describes
the evidence weight. The actual wait in minutes lives in the host.

**Try a smaller limit.** Change `limit` to 1. Only `west-1800` appears
in `ranked_ids`, and all five entries remain in `results` for inspection.

## 3. Decide what to refresh

Suppose the desk instead contracts to replace queue readings every
ten minutes. The [refresh request](../examples/recommend_refresh.json)
checks the same five records under a fixed 600-second TTL.

```sh
python examples/client.py examples/recommend_refresh.json
```

- `refresh_ids` contains only `west-1750`. Its age is exactly 600
  seconds, so its score has dropped to zero. Before scheduling any
  work, check whether a newer accepted reading already covers the need.
- `excluded_ids` contains `west-embargo` and `west-test`. Leave the first
  out until its 18:02 publication and the second out permanently unless
  the source supplies a new version.
- `west-1755` still has its full weight of 1. The previous half-life
  policy gave it 0.5 at precisely the same cutoff.

No job runs and no source is contacted. A host can route a genuine gap
to a human or an approved source and then evaluate a new batch. Preserve
the original cutoff when replaying a historical decision.

## 4. Check a draft's citations

The draft compares the two newest estimates in its first claim and uses
the older reading for a second claim about the trend. The host submits
only the citation groups. This [trace](../examples/verify_reasoning_trace.json)
returns to the five-minute half-life from the ranking example.

```sh
python examples/client.py examples/verify_reasoning_trace.json
```

| Step index | Cited IDs | Minimum score |
| --- | --- | ---: |
| 0 | `west-1800`, `west-1755` | 0.5 |
| 1 | `west-1750` | 0.25 |

The result has `satisfied: false`, `weakest_step_index: 1` and
`weakest_id: "west-1750"`. The minimum of 0.25 minus the threshold of
0.5 gives `robustness: -0.25`. Withhold the trend claim until it has
adequate evidence. The first claim clears the temporal check, but still
needs a separate check that its wording matches the cited readings.

**Try a reduced draft.** Remove the second claim and its group from
`steps`. Leave the batch unchanged. Verification now succeeds with
robustness zero. The unreferenced reading still appears in `results`.

## Integrate with an agent

A host can use these checks before and after drafting. In a system that
already uses Pollard or MCP Edge, the following is one possible division
of responsibilities. Neither component is required or bundled.

```text
Visitor question
    |
Host or orchestrator (for example, a Pollard application)
    |-- resolve both times and choose a policy
    |-- retrieve authorized versions and retain the citation map
    |
    |   optional gateway (for example, MCP Edge)
    |       |-- enforce identity, permissions and request limits
    |       +-- forward bounded metadata to Chronofy MCP
    |
    |-- join ranked IDs to the local citation map
    |-- draft from accepted sources and check each citation group
    +-- answer, qualify the answer or request better evidence
```

Treat the policy and time bounds as host decisions. A document retrieved
from an index should never choose its own weight or relax the threshold.
Keep one snapshot for ranking and checking an answer. If the source
versions change between the two calls, repeat the checks on a consistent
snapshot. On a failed call, stop that decision or flag it for review.
On an empty ranking, say that the available records do not support an
answer at that cutoff.

For the exact fields and error conditions, see the [tool reference](tools.md).
For the difference between a correction and an expiry, see [two clocks
and one evidence policy](concepts.md).
