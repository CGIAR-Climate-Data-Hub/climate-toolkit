# Seasonal crop heat-spell duration

Status: implemented and validated locally; independent repair reviews report no open findings.
Date: 2026-12-03.

Architecture authority: [package architecture summary](../package_architecture_summary.md).
This note records this feature's scientific decisions and validation scope, not a
second package architecture.

## Accepted contract

Longest consecutive daily Tmax >= threshold within inclusive resolved season
bounds; cumulative moderate/severe/extreme thresholds, one-day runs allowed.
Return earliest tied run dates and tie count. Keep cross-year continuity, exclude
spin-up, and separate season slots. Missing dates or invalid original Tmax break
observed runs and make definitive seasonal maxima null. Zero is reserved for a
complete season without threshold exceedance. Lower bounds remain clearly marked.

Add opt-in `crop_heat_thresholds` to existing workflows, with explicit Celsius
values and optional reference. Existing count metrics, score thresholds, source
routing and stable exports remain intact. Mean seasonal maxima, largest observed
seasonal maximum and ensemble means are distinct; metadata are not averaged.

## Threshold evidence decision

No built-in universal daily Tmax profiles are registered. Custom profiles are
supported for crops in the shared registry; the hazard workflow retains its
existing additional crop support requirements. This is exposure screening, not
an injury or yield-loss prediction.

A targeted maize evidence check found context-specific methods:

- [Analysis on Heat Characteristics for Summer Maize Cropping in a Semi-Arid Region](https://www.mdpi.com/2073-4395/12/6/1435): regional thresholds are combined with duration and crop phase. The present run-length metric does not reproduce its severity grading.
- [Meteorological Pre-warning Grade of High Temperature During Flowering Stage for Summer Maize in North China Plain](https://link.springer.com/article/10.1007/s42106-023-00237-4): explicitly studies flowering-stage warning thresholds.
- [Maximum lethal temperature for flowering and seed set in maize with contrasting male and female flower sensitivities](https://onlinelibrary.wiley.com/doi/full/10.1111/jac.12506): controlled exposures around silking and two hybrids do not establish universal whole-season severity bands.

These observations support explicit, referenced profiles initially. They do not
establish that suitable profiles cannot be developed. A future preset needs its
own crop/stage/region scope and review; numeric examples in docs are demonstrations.

## Validation and release checklist

The adversarial review is recorded in
`outputs/validation/crop_heat_review_2026-12-03/review_report.json`.
The repair plan was challenged by code, guidance/translation and system agents,
then revised in `outputs/validation/crop_heat_fixes_2026-12-03/plan_v2.json`.
Repairs cover station-cache request compatibility, observed focal-year heat
propagation, singleton slot identity, explicit unavailable values and units,
metric-specific contributor counts, and EN/FR/ES null semantics. Profile copies
prevent cross-result relabeling. Rendering checks additionally caught unescaped
threshold references; the heat template now explicitly escapes them.

Coverage denominators count supplied seasonal/model blocks. Existing upstream
omission of empty seasons or rejection of incomplete source coverage remains;
the feature does not promise a result block for every requested calendar window.
Custom-station manifest checks rebuild incompatible local caches without changing
their path layout; no new concurrency or checksum guarantee is claimed.

Repair tests and independent re-review receipts are stored under
`outputs/validation/crop_heat_fixes_2026-12-03/`. Original feature validation remains
under `outputs/validation/crop_heat_spells/`; original review evidence is preserved.
The repair report is `outputs/validation/crop_heat_fixes_2026-12-03/final_report.json`.
Validation covers 830 regression tests plus four package build/install tests,
104 subtests, 4,500 independent threshold checks, all six enabled CLI/API/form
paths, actual two-process ensemble parity, and strict EN/FR/ES documentation.
Two tests remain skipped. An initial stdin-based test-runner spawn failure was
corrected with an importable runner and verified by rerunning the regression
suite. Live provider retrieval and visual browser layout remain outside this run.

- Calendar runs: equal-to-threshold days, nesting, zero/all-hot seasons, ties,
  leap day, cross-year boundaries, missing/invalid/duplicate dates.
- Observation lineage: legacy filling and rounding, direct sources, paired
  merges, station replacement/fallback and old unverified frames.
- Public statistics/hazards parity; opt-in propagation through pipeline,
  HTTP/forms, all CLI commands and model workers.
- LTM, auto/fixed season slots, equal model weighting, zero baseline percentages,
  profile mismatch rejection and unavailable contributions.
- Existing regression suite, import/package checks, wheel/sdist build.
- EN/FR/ES examples, source hashes, navigation and rendered documentation.
- Feature release uses normal `feat:` Conventional Commit and release-please;
  do not hand-edit version/changelog or publish as part of local implementation.
