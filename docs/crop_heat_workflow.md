# Crop heat-spell duration

Compute the longest run of consecutive days with daily maximum temperature (Tmax) **at or above** an explicit crop threshold, within each growing season. This is an exposure metric, not a prediction of damage or yield loss.

## Thresholds and interpretation

Supply `crop_heat_thresholds` with `moderate`, `severe`, and `extreme` values in °C. Values must be finite and strictly increasing. Supply `crop_name` (hazards already takes the crop), and optionally include a `reference` string in the mapping. Crop aliases use the shared registry. No built-in daily Tmax severity profiles are provided yet. Calendar or water-balance support does not imply heat-threshold support.

These thresholds are different from `custom_thresholds`, which controls hazard score bands. Existing `NTx35` and `NTx40` remain total counts of days at or above 35°C and 40°C. Existing seasonal mean-temperature bands cannot be reused as daily Tmax limits.

Threshold exceedance is cumulative: extreme days also count toward severe and moderate runs. One day qualifies. The calculation uses `>=`; it does not impose a multi-day warning rule. Do not transfer a flowering-stage threshold to whole-season damage assessment without supporting evidence. For example, [a regional maize study](https://www.mdpi.com/2073-4395/12/6/1435) defines heat grades using both Tmax and duration; this toolkit metric does not reproduce that grading system.

## Colab demonstration

Chapter 7 of the [main Colab notebook](https://colab.research.google.com/github/CGIAR-Climate-Data-Hub/climate-toolkit/blob/main/examples/climate_toolkit_colab.ipynb) demonstrates this workflow in English: editable thresholds, separate season slots, run dates and coverage, means versus largest maxima, a daily-temperature plot and CSV/JSON exports. It uses NASA POWER without Earth Engine credentials. Demonstration dates and thresholds are not a validated crop calendar or injury model.

While this feature remains unpublished, upload the local notebook and its feature wheel to Colab. Section 1 supports an **Uploaded wheel** installation; restart the runtime/session after replacing an imported package. Chapter 7 checks for `crop_heat_thresholds` before fetching. Older PyPI builds cannot run this chapter.

## Python

The following values demonstrate configuration only. Replace them with values and a reference appropriate to your crop, growth stage and location. The example uses the direct-cloud temperature/rainfall pair and requires the `cloud` extra on Python 3.12+.

```python
import climate_toolkit as ct

# Demonstration values only: choose thresholds supported for your crop/context.
thresholds = {"moderate": 30.0, "severe": 35.0, "extreme": 40.0,
              "reference": "Demonstration; replace with your threshold reference"}
result = ct.analyze_climate_statistics(
    location_coord=(-1.286, 36.817), start_year=2020, end_year=2020,
    source="paired", precip_source="chirps_v3_daily_rnl", temp_source="chirts_era5",
    fixed_season="03-01:06-30", crop_name="Maize",
    crop_heat_thresholds=thresholds,
)
if "error" in result:
    raise RuntimeError(result["error"])
heat = result["season_statistics"][0]["crop_heat_spells"]
print(heat["moderate_max_run_days"], heat["coverage"])
```


The same mapping is accepted by `evaluate_hazards`, `compare_climate_periods`, and `run_pipeline`, plus the statistics, hazards and period-comparison ensemble workflows. Existing unrelated input requirements remain in force: the full hazards workflow still requires its crop/water-balance support. Use seasonal statistics for crops supported by the crop registry but lacking full hazard support.

## Command line and HTTP

Save the demonstration JSON below as `heat-thresholds.json`. The CLI example uses NASA POWER and its existing direct access path.

```json
{"moderate": 30.0, "severe": 35.0, "extreme": 40.0, "reference": "Demonstration only"}
```

```bash
climate-toolkit stats --location=-1.286,36.817 \
  --start-year 2020 --end-year 2020 --source nasa_power \
  --fixed-season 03-01:06-30 --crop Maize \
  --crop-heat-thresholds-file heat-thresholds.json
```


`--crop-heat-thresholds-file` is accepted by `stats`, `hazards`, `periods`, and their ensemble commands, including standalone command aliases. Hazards takes the crop positionally; the other commands use `--crop`. JSON API requests accept `crop_heat_thresholds` and `crop_name` (hazards uses its existing `crop`). Web forms offer three optional numeric inputs. Leave all three empty to disable the feature.

## Output contract

Per-season `crop_heat_spells` contains:

| Field | Meaning |
|---|---|
| `moderate_max_run_days`, `severe_max_run_days`, `extreme_max_run_days` | Longest run, in days; `0` means a complete season with no exceedance; `null` means unavailable |
| `observed_runs` | Per threshold: observed longest run, earliest start/end when tied, and tie count; a lower bound when incomplete |
| `coverage` | Expected/valid/missing days, valid fraction, and `complete`, `incomplete`, or `unverified_tmax` status |
| `profile` | Canonical crop, actual thresholds, operator, temperature variable, user reference and method version |
| `aggregation` | Identifies a single season, mean of seasonal maxima, model aggregation, or comparison |

Bounds include onset and cessation. Runs cross 31 December when the season does, but stop at season boundaries. Soil-water spin-up is excluded. Dates are daily calendar dates; duplicate dates are rejected. Missing dates, invalid values and missing Tmax break observed runs. When a seasonal block is produced, incomplete Tmax evidence gives null definitive maxima and excludes that season from heat-duration means. Existing upstream source/season coverage checks may instead reject the request or omit an empty season. If original validity is unknown, the metric is unavailable rather than inferred from filled data.

Ingestion preserves `_heat_tmax_c`, an internal unfilled/unrounded Celsius observation column. Legacy filled temperatures continue serving existing metrics. Paired merges and station overrides retain the heat observation evidence. Data without this column cannot be certified by workflow calculations; rerun ingestion from source/transformed data. Provider routes and cache keys are unchanged. Custom-station caches now require a compatible request manifest and column schema before reuse; legacy or incompatible entries are regenerated from the original local file in the same cache layout.

## Long-term means, comparisons and ensembles

The same `*_max_run_days` keys in summary blocks represent **means of individual seasonal maxima**, identified by `aggregation`. `largest_seasonal_run_days` reports the largest contributing seasonal maximum separately. Dates and thresholds are not averaged. Coverage reports contribution counts. Separate season slots and scenarios stay separate; unstable season alignment follows existing review guards.

Each model is reduced independently before models receive equal weight. Durations are never computed from averaged daily temperatures. Period comparisons use matching threshold profiles and season slots and report differences in days. Percentage change is undefined (`null`) for a zero baseline. Ensemble comparison spread is calculated from paired within-model changes; failed models remain visible in existing failure metadata.

JSON retains detailed results. Pipeline summaries add last-season heat duration columns when enabled. Period ensemble HTML includes heat duration plots when present, with threshold profiles and downloadable model values. Annual climatology remains annual; no new annual heat-spell metric is implied.

A singleton season aggregate retains its `season_number`; comparisons reject conflicting known slots. Aggregates with several slots retain separate `windows`. The `coverage.requested` denominator counts the supplied seasonal blocks (`unit="seasons"`) or model blocks (`unit="models"`), including unavailable blocks supplied to the reducer. It does not count calendar windows omitted upstream. Contributor counts are per duration metric. Comparison coverage retains each side separately.

Observed focal-year ensemble comparisons include heat metrics in both `focal_vs_baseline` and `focal_vs_future`, for fixed and automatic seasons. `pct_ensemble_mean` is the mean of valid within-model percentage changes, not the percentage change between ensemble means. For example, model changes from 1 to 2 days and from 9 to 9 days give 50% mean model change, while the change between the means is 10%. Models with zero baselines do not contribute to the percentage; they can still contribute to durations and differences. `model_spread` records the contributor count `n` for each value. Restored ensemble means carry those counts into focal comparison coverage.

Web results label durations and differences in days and percentages with `%`, show unavailable values explicitly, and display coverage for each comparison side. Ensemble values show their own contributing-model counts.
