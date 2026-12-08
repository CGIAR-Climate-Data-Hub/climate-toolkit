"""Calendar-aware crop heat exposure and validity regression tests."""

import math

import pandas as pd
import pytest

from climate_toolkit.climatology.crop_heat_stress import (
    HEAT_TMAX_COLUMN,
    aggregate_crop_heat_spells,
    compare_crop_heat_spells,
    resolve_crop_heat_profile,
    summarize_crop_heat_spells,
)
from climate_toolkit.fetch_data.preprocess_data.preprocess_data import preprocess_transformed_data


@pytest.fixture
def profile():
    return resolve_crop_heat_profile("corn", {"moderate": 30, "severe": 35, "extreme": 40})


def frame(values, start="2020-02-27"):
    return pd.DataFrame(
        {"date": pd.date_range(start, periods=len(values)), HEAT_TMAX_COLUMN: values}
    )


def test_nested_runs_exact_thresholds_leap_day_and_ties(profile):
    df = frame([29, 30, 35, 40, 29, 30, 35, 40])
    result = summarize_crop_heat_spells(df, df.date.min(), df.date.max(), profile)
    assert [result[f"{band}_max_run_days"] for band in ("moderate", "severe", "extreme")] == [
        3,
        2,
        1,
    ]
    assert result["observed_runs"]["moderate"] == {
        "max_run_days": 3,
        "start_date": "2020-02-28",
        "end_date": "2020-03-01",
        "tie_count": 2,
    }
    assert result["profile"]["crop"] == "Maize"


def test_clips_spinup_and_cross_year_tail(profile):
    df = frame([40] * 10, "2020-12-27")
    result = summarize_crop_heat_spells(df, "2020-12-30", "2021-01-02", profile)
    assert result["extreme_max_run_days"] == 4
    assert result["observed_runs"]["extreme"]["end_date"] == "2021-01-02"


@pytest.mark.parametrize("missing", ["row", "nan", "inf"])
def test_gaps_break_runs_and_make_definitive_maximum_unavailable(profile, missing):
    df = frame([40] * 5)
    if missing == "row":
        df = df.drop(index=2)
    else:
        df.loc[2, HEAT_TMAX_COLUMN] = float(missing)
    result = summarize_crop_heat_spells(df, "2020-02-27", "2020-03-02", profile)
    assert result["moderate_max_run_days"] is None
    assert result["observed_runs"]["moderate"]["max_run_days"] == 2
    assert result["coverage"]["valid_days"] == 4


def test_zero_unavailable_and_unknown_are_distinct(profile):
    df = frame([20, 21])
    assert (
        summarize_crop_heat_spells(df, "2020-02-27", "2020-02-28", profile)["moderate_max_run_days"]
        == 0
    )
    unknown = summarize_crop_heat_spells(
        df.rename(columns={HEAT_TMAX_COLUMN: "tmax"}), "2020-02-27", "2020-02-28", profile
    )
    assert unknown["coverage"]["status"] == "unverified_tmax"
    assert unknown["moderate_max_run_days"] is None
    assert unknown["observed_runs"]["moderate"]["max_run_days"] is None


def test_duplicate_dates_rejected(profile):
    df = frame([40, 40])
    df.loc[1, "date"] = df.loc[0, "date"]
    with pytest.raises(ValueError, match="Duplicate"):
        summarize_crop_heat_spells(df, "2020-02-27", "2020-02-28", profile)


@pytest.mark.parametrize(
    "thresholds",
    [
        {},
        {"moderate": 40, "severe": 35, "extreme": 30},
        {"moderate": 30, "severe": 30, "extreme": 40},
        {"moderate": True, "severe": 35, "extreme": 40},
        {"moderate": 30, "severe": 35, "extreme": math.inf},
    ],
)
def test_bad_thresholds_rejected(thresholds):
    with pytest.raises(ValueError):
        resolve_crop_heat_profile("Maize", thresholds)


def test_preprocessing_cannot_manufacture_continuity(profile):
    df = frame([40, None, 40]).rename(columns={HEAT_TMAX_COLUMN: "max_temperature"})
    cleaned = preprocess_transformed_data(df, "nasa_power", verbose=False)
    assert cleaned.max_temperature.tolist() == [40, 40, 40]  # Existing behavior retained.
    assert pd.isna(cleaned.loc[1, HEAT_TMAX_COLUMN])
    result = summarize_crop_heat_spells(cleaned, "2020-02-27", "2020-02-29", profile)
    assert result["moderate_max_run_days"] is None
    assert result["observed_runs"]["moderate"]["max_run_days"] == 1


def test_preprocessing_preserves_threshold_precision(profile):
    df = frame([29.999]).rename(columns={HEAT_TMAX_COLUMN: "max_temperature"})
    cleaned = preprocess_transformed_data(df, "nasa_power", verbose=False)
    assert cleaned.max_temperature.iloc[0] == 30
    assert (
        summarize_crop_heat_spells(cleaned, "2020-02-27", "2020-02-27", profile)[
            "moderate_max_run_days"
        ]
        == 0
    )


def test_aggregates_season_maxima_then_models_without_averaging_dates(profile):
    def run(n):
        df = frame([40] * n)
        return summarize_crop_heat_spells(df, df.date.min(), df.date.max(), profile)

    a = aggregate_crop_heat_spells([run(2), run(4)])
    b = aggregate_crop_heat_spells([run(8)])
    result = aggregate_crop_heat_spells([a, b], unit="models")
    assert result["moderate_max_run_days"] == 5.5
    assert result["largest_seasonal_run_days"]["moderate_max_run_days"] == 8
    assert "observed_runs" not in result
    zero = aggregate_crop_heat_spells(
        [summarize_crop_heat_spells(frame([20]), "2020-02-27", "2020-02-27", profile)]
    )
    assert (
        compare_crop_heat_spells(a, zero, "focal", "baseline")["moderate_max_run_days"]["pct"]
        is None
    )
    incompatible = {**a, "profile": {**a["profile"], "crop": "Beans"}}
    with pytest.raises(ValueError, match="different profiles"):
        aggregate_crop_heat_spells([a, incompatible])


def test_public_statistics_and_hazards_match(monkeypatch):
    from climate_toolkit import analyze_climate_statistics, evaluate_hazards
    from climate_toolkit.climate_statistics import statistics
    from climate_toolkit.season_analysis import seasons

    def daily(lat, lon, start, end, *args, **kwargs):
        dates = pd.date_range(start, end)
        tx = [40.0 if d.day <= 3 else 20.0 for d in dates]
        return pd.DataFrame(
            {"date": dates, "tmax": tx, "tmin": 15.0, "precip": 2.0, HEAT_TMAX_COLUMN: tx}
        )

    monkeypatch.setattr(statistics, "get_climate_data", daily)
    monkeypatch.setattr(seasons, "get_climate_data", daily)
    monkeypatch.setattr(statistics, "_xclim_references_block", lambda df: {})
    thresholds = {"moderate": 30, "severe": 35, "extreme": 40}
    st = analyze_climate_statistics(
        (50, 0),
        2020,
        2020,
        "nasa_power",
        fixed_season="01-01:01-31",
        crop_name="Maize",
        crop_heat_thresholds=thresholds,
        livestock_elevation_override_m=100,
    )
    hz = evaluate_hazards(
        "Maize",
        (50, 0),
        "2020-01-01",
        "2020-01-31",
        source="nasa_power",
        fixed_season="01-01:01-31",
        soilcp=101,
        livestock_elevation_override_m=100,
        crop_heat_thresholds=thresholds,
    )
    assert "error" not in st, st
    assert "error" not in hz, hz
    assert (
        st["season_statistics"][0]["crop_heat_spells"]
        == hz["season_statistics"]["crop_heat_spells"]
    )
    assert hz["season_statistics"]["crop_heat_spells"]["moderate_max_run_days"] == 3
    assert hz["season_statistics"]["NTx35"] == 3


def test_period_comparison_preserves_auto_season_slots(profile):
    from climate_toolkit.compare_periods.periods import _agg_seasons, _diff_block
    from climate_toolkit.compare_periods.ensemble_periods import (
        _aggregate_2level,
        _future_ltm_from_agg,
    )

    rows = []
    for slot, n in [(1, 2), (2, 5)]:
        df = frame([40] * n)
        rows.append(
            {
                "season_number": slot,
                "crop_heat_spells": summarize_crop_heat_spells(
                    df, df.date.min(), df.date.max(), profile
                ),
            }
        )
    aggregate = _agg_seasons(rows)
    compared = _diff_block(aggregate, aggregate, "future_avg", "baseline_avg", False)
    assert [
        w["moderate_max_run_days"]["future_avg"] for w in compared["crop_heat_spells"]["windows"]
    ] == [2, 5]
    ensemble = _aggregate_2level([compared, compared])
    restored = _future_ltm_from_agg(ensemble)
    assert [w["moderate_max_run_days"] for w in restored["crop_heat_spells"]["windows"]] == [2, 5]


def test_hazard_ensemble_weights_models_equally(profile):
    from climate_toolkit.calculate_hazards.ensemble_hazards import _avg_stats

    results = []
    for model, n in [("a", 2), ("a", 4), ("b", 8)]:
        df = frame([40] * n)
        results.append(
            {
                "projection": {"model": model},
                "season_statistics": {
                    "crop_heat_spells": summarize_crop_heat_spells(
                        df, df.date.min(), df.date.max(), profile
                    )
                },
            }
        )
    assert _avg_stats(results)["crop_heat_spells"]["moderate_max_run_days"] == 5.5


def test_ensemble_statistics_propagates_to_workers_and_reduces(profile):
    from climate_toolkit.climate_statistics.ensemble_statistics import (
        _build_ensemble_model_task,
        _ensemble_seasons,
        _ensemble_average_per_model_ltms,
    )

    mapping = profile["thresholds_c"]
    task = _build_ensemble_model_task(
        location_coord=(50, 0),
        start_year=2020,
        end_year=2021,
        scenario="ssp245",
        fixed_season="01-01:01-31",
        model="test",
        extra_months=6,
        suppress_child_stdout=True,
        ee_project_id=None,
        crop_name="Maize",
        crop_heat_thresholds=mapping,
    )
    assert task["crop_heat_thresholds"] == mapping
    assert task["crop_name"] == "Maize"
    blocks = []
    for n in [2, 4]:
        df = frame([40] * n)
        heat = summarize_crop_heat_spells(df, df.date.min(), df.date.max(), profile)
        blocks.append(
            {"year": 2020, "season_number": 1, "length_days": n, "crop_heat_spells": heat}
        )
    assert (
        _ensemble_seasons([[blocks[0]], [blocks[1]]])[0]["crop_heat_spells"][
            "moderate_max_run_days"
        ]
        == 3
    )
    ltms = [
        {
            "windows": [
                dict(
                    season_number=1,
                    crop_heat_spells=aggregate_crop_heat_spells([b["crop_heat_spells"]]),
                )
            ]
        }
        for b in blocks
    ]
    assert (
        _ensemble_average_per_model_ltms(ltms)["windows"][0]["crop_heat_spells"][
            "moderate_max_run_days"
        ]
        == 3
    )


def test_api_profile_validation_and_form_input():
    pytest.importorskip("fastapi")
    from apis.schemas.responses import StatisticsRequest
    from apis.main import _crop_heat_form_kwargs

    kwargs = dict(lat=50, lon=0, date_from="2020-01-01", date_to="2020-12-31", source="nasa_power")
    thresholds = {"moderate": 30, "severe": 35, "extreme": 40}
    with pytest.raises(ValueError, match="crop_name"):
        StatisticsRequest(**kwargs, crop_heat_thresholds=thresholds)
    assert (
        StatisticsRequest(
            **kwargs, crop_name="maize", crop_heat_thresholds=thresholds
        ).crop_heat_thresholds
        == thresholds
    )
    assert (
        _crop_heat_form_kwargs(
            {
                "heat_moderate": "30",
                "heat_severe": "35",
                "heat_extreme": "40",
                "heat_crop_name": "maize",
            }
        )["crop_heat_thresholds"]
        == thresholds
    )


def test_station_override_does_not_certify_filled_station_tmax(monkeypatch, profile):
    from climate_toolkit.weather_station import overrides
    from datetime import date

    dates = pd.date_range("2020-02-27", periods=3)
    base = pd.DataFrame(
        {"date": dates, "max_temperature": [20.0, 20.0, 20.0], HEAT_TMAX_COLUMN: [20.0, 20.0, 20.0]}
    )

    def station(**kwargs):
        values = [40.0, None, 40.0] if kwargs["stage"] == "transformed" else [40.0, 40.0, 40.0]
        return pd.DataFrame({"date": dates, "max_temperature": values})

    monkeypatch.setattr(overrides, "load_custom_station_data", station)
    result = overrides.apply_custom_station_overrides(
        base,
        lat=50,
        lon=0,
        date_from=date(2020, 2, 27),
        date_to=date(2020, 2, 29),
        custom_station_file="unused.csv",
        custom_station_variables=["max_temperature"],
    )
    assert result.max_temperature.tolist() == [40, 40, 40]
    heat = summarize_crop_heat_spells(result, dates.min(), dates.max(), profile)
    assert heat["moderate_max_run_days"] is None
    assert heat["observed_runs"]["moderate"]["max_run_days"] == 1


def test_direct_and_paired_paths_keep_original_tmax(monkeypatch, profile):
    from climate_toolkit.climate_statistics import statistics

    tx = pd.DataFrame(
        {"date": pd.date_range("2020-02-27", periods=3), "max_temperature": [40.0, 29.999, 40.0]}
    )
    tx.attrs["data_provenance"] = [{"source": "chirts_era5"}]
    tx = preprocess_transformed_data(tx, "chirts_era5", verbose=False)
    pr = pd.DataFrame({"date": tx.date, "precipitation": 1.0})
    monkeypatch.setattr(
        statistics,
        "_call_preprocess",
        lambda source, *a, **kw: pr if source == "chirps_v3_daily_rnl" else tx,
    )
    merged = statistics._fetch_paired_sources(
        50, 0, tx.date.min(), tx.date.max(), "chirps_v3_daily_rnl", "chirts_era5"
    )
    assert (
        summarize_crop_heat_spells(merged, tx.date.min(), tx.date.max(), profile)[
            "moderate_max_run_days"
        ]
        == 1
    )


def test_nullable_values_and_duplicate_row_indices(profile):
    df = frame([40.0, None, 40.0])
    df[HEAT_TMAX_COLUMN] = df[HEAT_TMAX_COLUMN].astype("Float64")
    df.index = [0, 0, 1]
    heat = summarize_crop_heat_spells(df, df.date.min(), df.date.max(), profile)
    assert heat["moderate_max_run_days"] is None
    assert heat["observed_runs"]["moderate"]["max_run_days"] == 1


@pytest.mark.parametrize(
    "route_module,route_name,schema_name,library_module,library_name,extra",
    [
        (
            "statistics",
            "analyze_climate_statistics",
            "StatisticsRequest",
            "climate_statistics.statistics",
            "analyze_climate_statistics",
            {"date_from": "2020-01-01", "date_to": "2020-12-31", "source": "nasa_power"},
        ),
        (
            "statistics",
            "analyze_ensemble_statistics",
            "EnsembleStatisticsRequest",
            "climate_statistics.ensemble_statistics",
            "analyze_ensemble_nex_gddp",
            {"start_year": 2041, "end_year": 2060},
        ),
        (
            "hazards",
            "calculate_hazards",
            "HazardsRequest",
            "calculate_hazards.hazards",
            "calculate_hazards",
            {
                "crop": "Maize",
                "date_from": "2020-01-01",
                "date_to": "2020-12-31",
                "source": "nasa_power",
            },
        ),
        (
            "hazards",
            "calculate_ensemble_hazards",
            "EnsembleHazardsRequest",
            "calculate_hazards.ensemble_hazards",
            "calculate_ensemble",
            {"crop": "Maize", "start_year": 2041, "end_year": 2060},
        ),
        (
            "compare",
            "compare_periods",
            "ComparePeriodsRequest",
            "compare_periods.periods",
            "compare",
            {
                "source": "nasa_power",
                "period1_from": "1991-01-01",
                "period1_to": "2020-12-31",
                "period2_from": "2023-01-01",
                "period2_to": "2023-12-31",
            },
        ),
        (
            "compare",
            "compare_ensemble_periods",
            "EnsembleCompareRequest",
            "compare_periods.ensemble_periods",
            "ensemble_compare",
            {
                "baseline_start": 1991,
                "baseline_end": 2010,
                "future_start": 2041,
                "future_end": 2060,
            },
        ),
    ],
)
def test_api_routes_forward_profile(
    monkeypatch, route_module, route_name, schema_name, library_module, library_name, extra
):
    pytest.importorskip("fastapi")
    import asyncio
    import importlib

    schemas = importlib.import_module("apis.schemas.responses")
    route = getattr(importlib.import_module("apis.routes." + route_module), route_name)
    library = importlib.import_module("climate_toolkit." + library_module)
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(library, library_name, fake)
    thresholds = {"moderate": 30.0, "severe": 35.0, "extreme": 40.0}
    request = getattr(schemas, schema_name)(
        lat=50, lon=0, crop_name="Maize", crop_heat_thresholds=thresholds, **extra
    )
    response = asyncio.run(route(request, settings=None))
    assert response.status_code == 200, response
    assert seen["crop_heat_thresholds"] == thresholds


def test_heat_uncertainty_table_and_html_keep_profile(tmp_path, profile):
    from climate_toolkit.visualization.ensemble import _period_table, write_ensemble_uncertainty

    a = summarize_crop_heat_spells(frame([40.0, 40.0]), "2020-02-27", "2020-02-28", profile)
    compared = compare_crop_heat_spells(a, a, "future_avg", "baseline_avg")
    report = {
        "baseline_period": "1991-2010",
        "future_period": "2041-2060",
        "scenario": "ssp245",
        "fixed_season": "02-01:03-31",
        "models_used": ["A"],
        "models_failed": [],
        "per_model_results": [
            {
                "model": "A",
                "season_statistics": {
                    "windows": [
                        {
                            "season_number": 1,
                            "window": "02-01:03-31",
                            "diff": {"crop_heat_spells": compared},
                        }
                    ]
                },
            }
        ],
    }
    table = _period_table(report)
    heat = table[table.metric.str.contains("heat:")]
    assert len(heat) == 3
    assert heat.baseline.tolist() == [2, 2, 2]
    path = tmp_path / "heat.html"
    write_ensemble_uncertainty(report, path)
    html = path.read_text()
    assert "Maize" in html and "thresholds_c" in html
    assert "data:image/png;base64," in html
