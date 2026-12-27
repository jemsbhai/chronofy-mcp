# Two clocks and one evidence policy

At 17:59 a visitor asks which dome will host the 19:00 tour. At 18:00
the desk corrects the schedule. A reliable assistant should be able to
give the updated answer and also reconstruct what it could have said a
minute earlier.

That takes two clocks. `valid_at` stays at 19:00 in both requests. The
knowledge cutoff, `as_of`, moves from 17:59 to 18:00. Keep both times
explicit even when they coincide. The same rule works in reverse when
a correction today changes the historical record for yesterday.

## Model the versions

Give each version an immutable ID. In the assistant's own catalog,
`tour-v1` points to the North Dome listing and `tour-v2` to the South
Dome correction. Both cover 18:30 through just before 20:00. The change
affects when each version was available to the assistant.

| Version | Known from | Known until | At 17:59 | At 18:00 |
| --- | --- | --- | --- | --- |
| `tour-v1` | 16:00 | 18:00 | Available | Superseded |
| `tour-v2` | 18:00 | Open | Unknown | Available |

All times here are UTC on 12 May 2026. The **start is inclusive** and
the **end is exclusive**. Setting the old version's `known_until` to
the new version's `known_from` lets exactly one pass at the boundary.
A withdrawal is different. Set `withdrawn_at` when the retraction became
known, even if there is no replacement. Once the cutoff reaches that
instant, the record fails for every target, including earlier ones.

The host supplies these boundaries. Shared sources, similar IDs and
newer timestamps never establish a correction on their own. If you
leave both knowledge windows open, two conflicting versions can pass.
Resolve the conflict in your catalog or ask for review.

## Decide which evidence to use

1. **Check eligibility.** The observation and any publication must be
   available by `as_of`. The knowledge interval must contain `as_of`,
   the record must survive withdrawal and the validity interval must
   contain `valid_at`. A failure produces `eligible: false` and a null
   score. Even a very high source weight cannot override these checks.
2. **Score the eligible records.** Age runs from `observed_at` to
   `as_of`. A late publication or database write does not reset it.
   A time to live gives the full source weight until expiry, then zero.
   A half-life reduces that weight by half in each period.
3. **Apply the threshold.** An eligible record passes when its score
   meets or exceeds the requested threshold. A zero score and a null
   score call for different responses. An old but eligible reading may
   need refreshing. An embargoed reading must stay out of the answer
   until it becomes available.

Use a fixed lifetime when a contract gives a firm expiry, such as a
queue estimate valid for ten minutes. Use a half-life when older
observations lose value gradually. If the schedule and queue change
at different rates, send separate batches with separate policies.
The numbers in the [worked examples](workflows.md) illustrate the rules.
Choose weights and durations from your own source guarantees and checks.

## Glossary

| Term | Meaning in a request or result |
| --- | --- |
| Evidence | Metadata for a particular version. The host retains the underlying text and citations. |
| Observation | The instant a value was measured or observed, used to calculate age. |
| Publication | An optional release time. An embargo can end after observation. |
| Knowledge time | When the host could use this version. A feed can arrive after publication. |
| Valid time | The period the assertion describes, such as the hours of a scheduled tour. |
| Source quality | A caller-supplied weight from zero to one. It is never inferred from the source identifier. |
| Policy | One curve, a duration in seconds and a positive acceptance threshold for this call. |
| Trace | Ordered groups of evidence IDs supporting steps in an answer. The host supplies the groups. |
| Robustness | The weakest referenced score minus the threshold. A negative value identifies a shortfall. |

## What a pass means

A pass says the supplied metadata clears the chosen time and score
checks. It cannot establish that a source is truthful, a citation
supports a sentence, or a reasoning step follows from its premises.
For a trace, provide the IDs behind each claim. Keep private reasoning,
source documents and credentials out of the arguments.

Chronofy MCP applies the released [Chronofy 0.2.0](https://pypi.org/project/chronofy/0.2.0/)
time windows, decay curves and trace verifier. The host owns retrieval,
access control, version history, policy selection and any follow-up work.
See the [tool reference](tools.md) for exact fields and limits.
