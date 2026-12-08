"""
NEX-GDDP CMIP6 Ensemble Climate Statistics
- Runs statistics.analyze_climate_statistics() once per NEX-GDDP CMIP6 model under a given SSP scenario, then ensemble-averages each model's output
into one cross-model result. Use for Future LTM season summaries that draw from the CMIP6 ensemble; for non-NEX-GDDP single-source LTMs, run
statistics.py directly.
- All climate fetch / season detection / per-season + LTM computation is delegated to statistics.py -- this module only loops over the 16 CMIP6 models
and ensemble-averages the per-model results, then renders them with statistics.py's display functions so the output mirrors statistics.py.

FUTURE LTM SEASON SUMMARY -- two-step pipeline (NOT annual ensemble / N years):
    Step 1 (per model, inside statistics.py):
        For each of the 16 CMIP6 models M:
            seasons_M  = analyze_climate_statistics(source='nex_gddp', model=M, ...)
                         -> per-year per-season metric values for the focal period.
            LTM_M      = statistics.ltm_season_summary(seasons_M, fixed_season)
                         -> for each season window, the long-term mean of each
                            metric averaged across the focal years (the same LTM statistics.py prints for a single source).
    Step 2 (cross-model, in this module):
        ensemble_LTM   = _ensemble_average_per_model_ltms([LTM_1, ..., LTM_16])
                         -> for each season window, the simple mean across theper-model LTMs (each model weighted equally).
The per-model LTMs feeding step 2 are exposed on the result dict under `per_model_ltm` so callers can verify the ensemble = mean of per-model values.

Output shape mirrors statistics.analyze_climate_statistics(): location, period, source='nex_gddp', mode, fixed_season, scenario, season_statistics,
ltm_season_summary, annual_summary, coverage_warning, analysis_date, methodology. Adds: ensemble=True, models_used, models_failed, n_models_ok,
per_model_ltm.
"""
import sys
from climate_toolkit.climatology.crop_heat_stress import (
    resolve_crop_heat_profile,
    aggregate_crop_heat_spells,
    add_crop_heat_cli_argument,
    load_crop_heat_thresholds_file,
)
import json
import argparse
import io
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from time import perf_counter
from typing import Tuple, Dict, List, Any, Optional

from climate_toolkit.climate_statistics.statistics import (
    analyze_climate_statistics,
    print_ltm_by_season,
    print_annual,
    BASELINE_DEFAULT_PERIOD,
    MIN_LTM_YEARS,
    _is_num,
    _avg,
)
from climate_toolkit.fetch_data.source_data.sources.nex_gddp import (
    AVAILABLE_MODELS as NEX_GDDP_MODELS,
    POLICY_PROFILE_CHOICES,
    POLICY_PROFILE_HELP,
    _validate_period_against_scenario,
    default_ensemble_models_for_location,
    policy_runtime_messages,
    resolve_ensemble_policy_for_location,
)

import pandas as pd

SSP_SCENARIOS: List[str] = ["ssp126", "ssp245", "ssp585", "historical"]
SCENARIO_ALIASES: Dict[str, str] = {
    "SSP1-2.6": "ssp126", "SSP2-4.5": "ssp245", "SSP5-8.5": "ssp585",
    "ssp126":   "ssp126", "ssp245":   "ssp245", "ssp585":   "ssp585",
    "historical": "historical",
}

def _normalize_scenario(s: str) -> Optional[str]:
    """Map any accepted SSP alias to the canonical scenario string, else None."""
    return SCENARIO_ALIASES.get(s.strip()) if isinstance(s, str) else None


def _format_elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, sec = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m{sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{sec:02d}s"


def _build_ensemble_model_task(
    *,
    location_coord: Tuple[float, float],
    start_year: int,
    end_year: int,
    scenario: str,
    fixed_season: Optional[str],
    model: str,
    extra_months: int,
    suppress_child_stdout: bool,
    ee_project_id: Optional[str],
    crop_heat_thresholds: Optional[Dict[str, Any]] = None,
    crop_name: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        **({"crop_heat_thresholds": crop_heat_thresholds, "crop_name": crop_name} if crop_heat_thresholds is not None else {}),
        "location_coord": location_coord,
        "start_year": start_year,
        "end_year": end_year,
        "scenario": scenario,
        "fixed_season": fixed_season,
        "model": model,
        "extra_months": extra_months,
        "suppress_child_stdout": suppress_child_stdout,
        "ee_project_id": ee_project_id,
    }


def _run_ensemble_model_task(task: Dict[str, Any]) -> Dict[str, Any]:
    started = perf_counter()
    model = task["model"]
    suppress_child_stdout = bool(task.get("suppress_child_stdout", False))
    kwargs = {k: v for k, v in task.items() if k != "suppress_child_stdout"}
    try:
        if suppress_child_stdout:
            with redirect_stdout(io.StringIO()):
                result = analyze_climate_statistics(
                    source="nex_gddp",
                    **kwargs,
                )
        else:
            result = analyze_climate_statistics(
                source="nex_gddp",
                **kwargs,
            )
        elapsed = perf_counter() - started
        if isinstance(result, dict):
            result["_elapsed_seconds"] = round(elapsed, 3)
        return {
            "model": model,
            "result": result,
            "elapsed_seconds": round(elapsed, 3),
        }
    except Exception as exc:
        elapsed = perf_counter() - started
        return {
            "model": model,
            "error": str(exc),
            "elapsed_seconds": round(elapsed, 3),
        }


def _summarize_all_model_failures(failed: List[Dict[str, str]]) -> str:
    errors = [str(item.get("error", "")).strip() for item in failed if item.get("error")]
    if not errors:
        return "All models failed."
    unique_errors = sorted(set(errors))
    if len(unique_errors) == 1:
        return f"All models failed. Common cause: {unique_errors[0]}"
    if len(unique_errors) <= 3:
        return "All models failed. Causes: " + " | ".join(unique_errors)
    return (
        "All models failed. "
        f"Observed {len(unique_errors)} distinct failure causes; inspect failed_models for details."
    )


def _print_worker_progress(
    *,
    done: int,
    total: int,
    model: str,
    ok: bool,
    elapsed_seconds: float,
    run_started: float,
    error: Optional[str] = None,
) -> None:
    elapsed = perf_counter() - run_started
    avg = elapsed / done if done else 0.0
    eta = avg * max(total - done, 0)
    message = (
        f"  [{done:02d}/{total:02d}] {model} | "
        f"{'ok' if ok else 'failed'} | "
        f"model={_format_elapsed(elapsed_seconds)} | "
        f"total={_format_elapsed(elapsed)} | "
        f"eta={_format_elapsed(eta)}"
    )
    if error:
        message += f" | error={error}"
    print(message, flush=True)

# Cross-model aggregation helpers
def _ensemble_seasons(per_model_seasons: List[List[Dict[str, Any]]]
                      ) -> List[Dict[str, Any]]:
    """
    Match per-model season entries by (year, season_number) and ensemble-average each numeric metric. Onset/cessation/regime are copied from the
    first model (they match exactly for fixed seasons; for auto-detected runs they may vary slightly so this is a representative pick).
    Returns a season_statistics list shaped like statistics.py's output.
    """
    pool: Dict[Tuple[Any, Any], List[Dict[str, Any]]] = {}
    for ms in per_model_seasons:
        for s in (ms or []):
            key = (s.get('year'), s.get('season_number'))
            pool.setdefault(key, []).append(s)

    out: List[Dict[str, Any]] = []
    for key in sorted(pool, key=lambda k: (k[0] or 0, k[1] or 0)):
        bucket = pool[key]
        first  = bucket[0]
        length_avg = _avg([b.get('length_days') for b in bucket], 1)
        entry: Dict[str, Any] = {
            'year':          key[0],
            'season_number': key[1],
            'regime':        first.get('regime'),
            'onset':         first.get('onset'),
            'cessation':     first.get('cessation'),
            'length_days':   int(round(length_avg)) if length_avg is not None else 0,
            'n_models':      len(bucket),
        }
        for cat in ('precipitation', 'temperature', 'water_balance'):
            cat_pool: Dict[str, List[float]] = {}
            for b in bucket:
                for k, v in (b.get(cat) or {}).items():
                    if _is_num(v):
                        cat_pool.setdefault(k, []).append(float(v))
            if cat_pool:
                entry[cat] = {k: _avg(vs, 2) for k, vs in cat_pool.items()}

        # overall_statistics: top-level total_days is an int, the rest are nested dicts
        ov_nested: Dict[str, Dict[str, List[float]]] = {}
        td_pool:   List[float]                       = []
        for b in bucket:
            ov = b.get('overall_statistics') or {}
            if _is_num(ov.get('total_days')):
                td_pool.append(float(ov['total_days']))
            for cat, mets in ov.items():
                if not isinstance(mets, dict):
                    continue
                for k, v in mets.items():
                    if _is_num(v):
                        ov_nested.setdefault(cat, {}).setdefault(k, []).append(float(v))
        if ov_nested or td_pool:
            ov_entry: Dict[str, Any] = {}
            if td_pool:
                td_mean = _avg(td_pool, 0)
                ov_entry['total_days'] = int(round(td_mean)) if td_mean is not None else 0
            for cat, mets in ov_nested.items():
                ov_entry[cat] = {k: _avg(vs, 2) for k, vs in mets.items()}
            entry['overall_statistics'] = ov_entry

        # raw_climate_summary
        raw_pool: Dict[str, Dict[str, List[float]]] = {}
        for b in bucket:
            for row in (b.get('raw_climate_summary') or []):
                var = row.get('Variable')
                if not var:
                    continue
                for stat in ('Mean', 'Min', 'Max', 'Std'):
                    v = row.get(stat)
                    if _is_num(v):
                        raw_pool.setdefault(var, {}).setdefault(stat, []).append(float(v))
        if raw_pool:
            entry['raw_climate_summary'] = [
                {'Variable': var,
                 'Mean':     _avg(mets.get('Mean', []), 3),
                 'Min':      _avg(mets.get('Min',  []), 3),
                 'Max':      _avg(mets.get('Max',  []), 3),
                 'Std':      _avg(mets.get('Std',  []), 3)}
                for var, mets in raw_pool.items()
            ]
        heat = aggregate_crop_heat_spells([b.get("crop_heat_spells") for b in bucket], unit="models")
        if heat is not None:
            entry["crop_heat_spells"] = heat
        out.append(entry)
    return out

def _ensemble_annual(per_model_annual: List[Dict[str, Dict]]) -> Dict[str, Dict]:
    """
    Ensemble-average annual_summary across models. Averages annual_rain_mm; reports humid-model count as 'X/N models humid'.
    """
    year_pool: Dict[str, List[Dict]] = {}
    for m in per_model_annual:
        for year, info in (m or {}).items():
            if info:
                year_pool.setdefault(str(year), []).append(info)
    out: Dict[str, Dict] = {}
    for year in sorted(year_pool):
        bucket = year_pool[year]
        n = len(bucket)
        humid_count = sum(1 for v in bucket if v.get('is_humid'))
        out[year] = {
            'annual_rain_mm':  _avg([v.get('annual_rain_mm') for v in bucket], 1),
            'is_humid':        f"{humid_count}/{n} models",
            'low_rain_months': 'n/a',
            'humid_test':      f"{humid_count}/{n} humid",
        }
    return out

def _ensemble_average_per_model_ltms(per_model_ltms: List[Dict[str, Any]]
                                     ) -> Dict[str, Any]:
    """
    STEP 2 of the FUTURE LTM SEASON SUMMARY pipeline.
    Average per-model LTM windows across models. This function does NOT touch year-level data -- each input element is one model's
    `ltm_season_summary` output from statistics.py (already collapsed over the focal years for that model). Each model is weighted equally
    (1 / n_models); models are paired by season_number so fixed-season windows stay aligned. Returns the cross-model ensemble LTM with the same
    window shape statistics.py uses.
    """
    win_pool: Dict[int, List[Dict[str, Any]]] = {}
    mode = 'fixed'
    for ltm in per_model_ltms:
        mode = ltm.get('mode', mode) if isinstance(ltm, dict) else mode
        for w in (ltm or {}).get('windows', []) or []:
            win_pool.setdefault(w.get('season_number', 1), []).append(w)

    windows: List[Dict[str, Any]] = []
    for sn in sorted(win_pool):
        bucket = win_pool[sn]
        first  = bucket[0]
        agg: Dict[str, Any] = {
            'window':            first.get('window'),
            'season_number':     sn,
            'n_models':          len(bucket),
            'n_years_per_model': first.get('n_years'),
            'length_days_avg':   _avg([w.get('length_days_avg') for w in bucket], 1),
        }
        for cat in ('precipitation', 'temperature', 'water_balance'):
            pool: Dict[str, List[float]] = {}
            for w in bucket:
                for k, v in (w.get(cat) or {}).items():
                    if _is_num(v):
                        pool.setdefault(k, []).append(float(v))
            if pool:
                agg[cat] = {k: _avg(vs, 2) for k, vs in pool.items()}

        ov_pool: Dict[str, Dict[str, List[float]]] = {}
        for w in bucket:
            for cat, metrics in (w.get('overall_statistics') or {}).items():
                if not isinstance(metrics, dict):
                    continue
                for k, v in metrics.items():
                    if _is_num(v):
                        ov_pool.setdefault(cat, {}).setdefault(k, []).append(float(v))
        if ov_pool:
            agg['overall_statistics'] = {
                cat: {k: _avg(vs, 2) for k, vs in mets.items()}
                for cat, mets in ov_pool.items()
            }

        raw_pool: Dict[str, Dict[str, List[float]]] = {}
        for w in bucket:
            for row in (w.get('raw_climate_summary') or []):
                var = row.get('Variable')
                if not var:
                    continue
                for stat in ('Mean', 'Min', 'Max', 'Std'):
                    v = row.get(stat)
                    if _is_num(v):
                        raw_pool.setdefault(var, {}).setdefault(stat, []).append(float(v))
        if raw_pool:
            agg['raw_climate_summary'] = [
                {'Variable': var,
                 'Mean':     _avg(mets.get('Mean', []), 3),
                 'Min':      _avg(mets.get('Min',  []), 3),
                 'Max':      _avg(mets.get('Max',  []), 3),
                 'Std':      _avg(mets.get('Std',  []), 3)}
                for var, mets in raw_pool.items()
            ]
        heat = aggregate_crop_heat_spells([w.get("crop_heat_spells") for w in bucket], unit="models")
        if heat is not None:
            agg["crop_heat_spells"] = heat
        windows.append(agg)

    return {'mode': mode, 'windows': windows}


def _ensemble_season_slot_warning(
    per_model_results: List[Tuple[str, Dict[str, Any]]],
) -> Optional[str]:
    affected_models = [
        model for model, result in per_model_results
        if isinstance(result, dict) and result.get("season_slot_warning")
    ]
    if not affected_models:
        return None
    return (
        "One or more per-model auto-detected runs had unstable season-slot counts, "
        "so ensemble LTM season windows are suppressed in auto mode. "
        f"Affected models: {', '.join(affected_models)}. "
        "Use --fixed-season for a stable multi-year seasonal ensemble LTM."
    )


def _aggregate_ensemble_season_detection(
    per_model_results: List[Tuple[str, Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    summaries = []
    for model, result in per_model_results:
        detection = (result or {}).get("season_detection")
        if isinstance(detection, dict):
            summaries.append((model, detection))
    if not summaries:
        return None

    counts: Dict[str, int] = {}
    model_statuses: Dict[str, str] = {}
    guidance: List[str] = []
    model_reasons: Dict[str, List[str]] = {}
    for model, detection in summaries:
        status = detection.get("status")
        if status:
            counts[status] = counts.get(status, 0) + 1
            model_statuses[model] = status
        reasons = detection.get("reasons") or []
        if reasons:
            model_reasons[model] = reasons
        for item in detection.get("guidance") or []:
            if item and item not in guidance:
                guidance.append(item)

    if counts.get("prompt_required"):
        compare_status = "prompt_required"
    elif counts.get("warn"):
        compare_status = "warn"
    else:
        compare_status = "ok"

    return {
        "compare_status": compare_status,
        "counts_by_status": counts,
        "n_models": len(summaries),
        "human_review_recommended": compare_status in {"warn", "prompt_required"},
        "fixed_season_recommended": compare_status == "prompt_required",
        "guidance": guidance,
        "baseline": {
            "status": compare_status,
            "reasons": [],
        },
        "focal": {},
        "model_statuses": model_statuses,
        "model_reasons": model_reasons,
    }


def _print_ensemble_season_detection_summary(summary: Optional[Dict[str, Any]]) -> None:
    if not summary:
        return
    print(f"  Season detect : {summary.get('compare_status', 'n/a')}")
    counts = summary.get("counts_by_status") or {}
    if counts:
        counts_text = ", ".join(
            f"{status}={count}" for status, count in sorted(counts.items())
        )
        print(f"    model_statuses={counts_text}")
    guidance = summary.get("guidance") or []
    if guidance:
        print("    guidance:")
        for item in guidance:
            print(f"      - {item}")

# Main API
def analyze_ensemble_nex_gddp(
    location_coord: Tuple[float, float],
    start_year:     int,
    end_year:       int,
    scenario:       str,
    fixed_season:   Optional[str] = None,
    models:         Optional[List[str]] = None,
    exclude_models: Optional[List[str]] = None,
    policy_profile: Optional[str] = None,
    extra_months:   int = 6,
    verbose:        bool = True,
    model_workers:  int = 1,
    ee_project_id:  Optional[str] = None,
    crop_heat_thresholds: Optional[Dict[str, Any]] = None,
    crop_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Future LTM via NEX-GDDP CMIP6 ensemble.
    Delegates each per-model run to statistics.analyze_climate_statistics() with source='nex_gddp', then ensemble-averages the per-model season /
    LTM / annual outputs. Default model set is the 16 CMIP6 models in NEX_GDDP_MODELS; pass `models` to subset or `exclude_models` to drop.
    """
    try:
        resolve_crop_heat_profile(crop_name, crop_heat_thresholds)
    except ValueError as exc:
        return {'error': str(exc)}
    canon = _normalize_scenario(scenario)
    if not canon:
        return {'error': (f"scenario '{scenario}' not recognised. "
                          f"Accepted: {sorted(SCENARIO_ALIASES)}")}
    scenario = canon
    years_span = end_year - start_year + 1
    if years_span < 2:
        return {
            'error': (
                "NEX-GDDP ensemble LTM/statistics analysis requires a multi-year period. "
                f"Got {start_year}-{end_year} ({years_span} year(s)). "
                "Single-year NEX-GDDP future/baseline summary runs are not allowed here."
            )
        }
    try:
        _validate_period_against_scenario(
            scenario,
            date(start_year, 1, 1),
            date(end_year, 12, 31),
        )
    except ValueError as exc:
        return {'error': str(exc)}

    ensemble_policy = resolve_ensemble_policy_for_location(
        location_coord,
        models=models,
        exclude_models=exclude_models,
        policy_profile=policy_profile,
    )
    active = ensemble_policy["models"]
    if not active:
        return {'error': 'No models selected after filtering.'}

    if verbose:
        print(f"\n{'=' * 60}")
        print("NEX-GDDP CMIP6 Ensemble Climate Statistics")
        print(f"  Location : {location_coord[0]}, {location_coord[1]}")
        print(f"  Period   : {start_year}-{end_year}")
        print(f"  Scenario : {scenario}")
        print(f"  Policy   : {ensemble_policy.get('policy_id')}")
        if ensemble_policy.get('regional_context'):
            print(f"  Context  : {ensemble_policy.get('regional_context')}")
        for line in policy_runtime_messages(ensemble_policy):
            print(f"  Warning  : {line}")
        if fixed_season:
            print(f"  Seasons  : {fixed_season}")
        print(f"  Models   : {len(active)}")
        print(f"{'=' * 60}")

    requested_model_workers = max(1, int(model_workers))
    effective_model_workers = max(1, min(requested_model_workers, len(active)))
    run_started = perf_counter()
    if verbose:
        mode = "parallel" if effective_model_workers > 1 else "serial"
        worker_suffix = f" | workers={effective_model_workers}" if effective_model_workers > 1 else ""
        print(f"  Execution: {mode}{worker_suffix}")

    # Per-model collection. The LTM list is keyed by model name so callers can verify the ensemble = mean of per-model values.
    per_model_seasons: List[List[Dict[str, Any]]] = []
    per_model_ltm_list: List[Dict[str, Any]]     = []  # ordered, used for step 2 below
    per_model_ltm_by_name: Dict[str, Dict[str, Any]] = {}
    per_model_annual:  List[Dict[str, Dict]]     = []
    per_model_results: List[Tuple[str, Dict[str, Any]]] = []
    models_ok: List[str]            = []
    failed:    List[Dict[str, str]] = []
    attempted_results: List[Tuple[str, Dict[str, Any]]] = []
    tasks = [
        _build_ensemble_model_task(
            location_coord=location_coord,
            start_year=start_year,
            end_year=end_year,
            scenario=scenario,
            fixed_season=fixed_season,
            model=model,
            extra_months=extra_months,
            suppress_child_stdout=effective_model_workers > 1,
            ee_project_id=ee_project_id,
            **({"crop_heat_thresholds": crop_heat_thresholds} if crop_heat_thresholds is not None else {}),
            **({"crop_name": crop_name} if crop_name is not None else {}),
        )
        for model in active
    ]

    def _consume_outcome(outcome: Dict[str, Any], done: int) -> None:
        model = outcome["model"]
        if "error" in outcome:
            failed.append({'model': model, 'error': outcome['error']})
            if verbose:
                _print_worker_progress(
                    done=done,
                    total=len(active),
                    model=model,
                    ok=False,
                    elapsed_seconds=float(outcome.get("elapsed_seconds", 0.0)),
                    run_started=run_started,
                    error=outcome["error"],
                )
            return
        r = outcome["result"]
        child_error = ""
        if isinstance(r, dict) and r.get("error"):
            child_error = str(r.get("error")).strip()
        if child_error:
            failed.append({'model': model, 'error': child_error})
            if verbose:
                _print_worker_progress(
                    done=done,
                    total=len(active),
                    model=model,
                    ok=False,
                    elapsed_seconds=float(outcome.get("elapsed_seconds", 0.0)),
                    run_started=run_started,
                    error=child_error,
                )
            return
        attempted_results.append((model, r))
        seasons = r.get('season_statistics') or []
        ltm_model = r.get('ltm_season_summary') or {}
        annual = r.get('annual_summary') or {}
        if not seasons and not ltm_model.get('windows'):
            failed.append({'model': model, 'error': 'no seasons or LTM produced'})
            if verbose:
                _print_worker_progress(
                    done=done,
                    total=len(active),
                    model=model,
                    ok=False,
                    elapsed_seconds=float(outcome.get("elapsed_seconds", 0.0)),
                    run_started=run_started,
                    error='no seasons or LTM produced',
                )
            return
        per_model_seasons.append(seasons)
        per_model_ltm_list.append(ltm_model)
        per_model_ltm_by_name[model] = ltm_model
        per_model_annual.append(annual)
        models_ok.append(model)
        per_model_results.append((model, r))
        if verbose:
            _print_worker_progress(
                done=done,
                total=len(active),
                model=model,
                ok=True,
                elapsed_seconds=float(outcome.get("elapsed_seconds", 0.0)),
                run_started=run_started,
            )

    if effective_model_workers == 1:
        for done, task in enumerate(tasks, 1):
            _consume_outcome(_run_ensemble_model_task(task), done)
    else:
        try:
            future_map = {}
            with ProcessPoolExecutor(max_workers=effective_model_workers) as executor:
                for task in tasks:
                    from climate_toolkit.fetch_data.backend_policy import run_with_backend_policy, resolve_policy
                    from functools import partial
                    future = executor.submit(partial(run_with_backend_policy, _run_ensemble_model_task, policy=resolve_policy()), task)
                    future_map[future] = task["model"]
                for done, future in enumerate(as_completed(future_map), 1):
                    model = future_map[future]
                    try:
                        outcome = future.result()
                    except Exception as exc:
                        outcome = {
                            "model": model,
                            "error": str(exc),
                            "elapsed_seconds": 0.0,
                        }
                    _consume_outcome(outcome, done)
        except (OSError, PermissionError) as exc:
            if verbose:
                print(
                    "  Warning  : parallel model workers unavailable in this environment "
                    f"({exc}); falling back to serial execution."
                )
            effective_model_workers = 1
            for done, task in enumerate(tasks, 1):
                _consume_outcome(_run_ensemble_model_task(task), done)

    season_detection = _aggregate_ensemble_season_detection(attempted_results)

    if not models_ok:
        return {
            'error': _summarize_all_model_failures(failed),
            'failed_models': failed,
            'season_detection': season_detection,
        }

    season_slot_warning = _ensemble_season_slot_warning(per_model_results)

    # STEP 2 of the FUTURE LTM pipeline (cross-model):
    if season_slot_warning:
        ltm_summary = {'mode': 'auto', 'windows': [], 'warning': season_slot_warning}
    else:
        ltm_summary = _ensemble_average_per_model_ltms(per_model_ltm_list)

    season_statistics = _ensemble_seasons(per_model_seasons)
    annual_summary    = _ensemble_annual(per_model_annual)

    coverage_warning = (
        f"LTM coverage is {years_span} year(s); recommended ≥ {MIN_LTM_YEARS}."
        if years_span < MIN_LTM_YEARS else None
    )
    total_elapsed = perf_counter() - run_started

    return {
        'location':           {'lat': location_coord[0],
                               'lon': location_coord[1]},
        'period':             {'start_year': start_year,
                               'end_year':   end_year},
        'source':             'nex_gddp',
        'mode':               'fixed' if fixed_season else 'auto',
        'fixed_season':       fixed_season,
        'scenario':           scenario,
        'ensemble':           True,
        'models_used':        models_ok,
        'models_failed':      failed,
        'n_models_ok':        len(models_ok),
        'season_statistics':  season_statistics,
        'ltm_season_summary': ltm_summary,
        'per_model_ltm':      per_model_ltm_by_name,
        **({'per_model_crop_heat_seasons': {m: r.get('season_statistics', []) for m, r in per_model_results}} if crop_heat_thresholds is not None else {}),
        'annual_summary':     annual_summary,
        'season_detection':   season_detection,
        'coverage_warning':   coverage_warning,
        'season_slot_warning': season_slot_warning,
        'ensemble_policy':    ensemble_policy,
        'metadata':           {
            'timing': {
                'total_seconds': round(total_elapsed, 3),
                'mean_model_seconds': round(
                    sum(
                        float(r.get('_elapsed_seconds', 0.0))
                        for _, r in per_model_results
                    ) / len(per_model_results),
                    3,
                ) if per_model_results else 0.0,
                'model_workers_requested': requested_model_workers,
                'model_workers_used': effective_model_workers,
            }
        },
        'analysis_date':      datetime.now().isoformat(),
        'methodology':        ('FUTURE LTM SEASON SUMMARY computed as: '
                               'Step 1 -- statistics.ltm_season_summary per model '
                               '(per-window mean across focal years); '
                               'Step 2 -- simple mean across models of those per-model '
                               'LTMs. No annual / N-years shortcut is used. '
                               'SEASON STATISTICS / RAW / OVERALL sections are '
                               'per-(year, season_number) ensemble means across models.'),
    }

# Display -- mirrors statistics.py's print_pandas with an ensemble preamble
def _ltm_header_ensemble(result: Dict[str, Any]) -> str:
    """Pick FUTURE / BASELINE / generic ensemble LTM header by scenario + run window."""
    end          = (result.get('period') or {}).get('end_year',   0)
    start        = (result.get('period') or {}).get('start_year', 0)
    scenario     = _normalize_scenario(result.get('scenario', '')) or result.get('scenario')
    if scenario == "historical" and end <= 2014:
        return "BASELINE LTM SEASON SUMMARY (NEX-GDDP CMIP6 ensemble)"
    if scenario != "historical" and start >= 2015:
        return "FUTURE LTM SEASON SUMMARY (NEX-GDDP CMIP6 ensemble)"
    return "LTM SEASON SUMMARY (NEX-GDDP CMIP6 ensemble)"

def _print_indented_table(df: pd.DataFrame, indent: str = "    ") -> None:
    for line in df.to_string(index=False).splitlines():
        print(f"{indent}{line}")

def _window_header(w: Dict[str, Any]) -> str:
    """One-line header for an LTM window, e.g. 'Window 03-01:05-31 (season #1, n_models=16, n_years_per_model=21)'."""
    bits = [f"season #{w.get('season_number')}"]
    if 'n_models' in w:
        bits.append(f"n_models={w['n_models']}")
    if w.get('n_years_per_model') is not None:
        bits.append(f"n_years_per_model={w['n_years_per_model']}")
    elif w.get('n_years') is not None:
        bits.append(f"n_years={w['n_years']}")
    return f"Window {w.get('window')} ({', '.join(bits)})"

def _print_overall_raw_summary(ensemble_ltm: Dict[str, Any]) -> None:
    """One mean/min/max/std table per LTM window (overall, no per-year repetition)."""
    print("\n" + "=" * 70)
    print("RAW CLIMATE SUMMARY (overall, ensemble of models × years)")
    print("=" * 70)
    windows = (ensemble_ltm or {}).get('windows') or []
    if not windows:
        print("(no LTM windows)")
        return
    for w in windows:
        print(f"\n  {_window_header(w)}")
        rows = w.get('raw_climate_summary') or []
        if not rows:
            print("    (no data)")
            continue
        _print_indented_table(pd.DataFrame(rows).fillna("n/a"))

def _print_overall_statistics(ensemble_ltm: Dict[str, Any]) -> None:
    """One category/metric table per LTM window (overall, no per-year repetition)."""
    print("\n" + "=" * 70)
    print("OVERALL STATISTICS (overall, ensemble of models × years)")
    print("=" * 70)
    windows = (ensemble_ltm or {}).get('windows') or []
    if not windows:
        print("(no LTM windows)")
        return
    for w in windows:
        print(f"\n  {_window_header(w)}")
        stats = w.get('overall_statistics') or {}
        if not stats:
            print("    (no data)")
            continue
        if 'total_days' in stats:
            print(f"    Total days: {stats['total_days']}")
        rows = []
        for var_key, var_label in [
            ('precipitation', 'Precipitation'),
            ('temperature',   'Temperature'),
            ('et0',           'ET0'),
            ('water_balance', 'Water Balance'),
        ]:
            block = stats.get(var_key)
            if not isinstance(block, dict):
                continue
            for metric, value in block.items():
                rows.append({
                    'Variable': var_label,
                    'Metric':   metric,
                    'Value':    value if value is not None else "n/a",
                })
        if rows:
            _print_indented_table(pd.DataFrame(rows))

def _print_per_model_ltm_breakdown(per_model_ltm: Dict[str, Dict[str, Any]],
                                   ensemble_ltm:  Dict[str, Any]) -> None:
    """
    For each season window, print one row per model showing that model's LTM
    metrics, then the ensemble mean at the bottom. This makes the 2-step pipeline
    inspectable: the reader can verify the ensemble row equals the column means
    of the per-model rows.
    """
    if not per_model_ltm or not ensemble_ltm.get('windows'):
        return
    print("\n" + "─" * 70)
    print("PER-MODEL LTM BREAKDOWN (Step 1) feeding the ensemble (Step 2)")
    print("─" * 70)
    for ens_w in ensemble_ltm.get('windows') or []:
        sn = ens_w.get('season_number')
        print(f"\n  Window {ens_w.get('window')} (season #{sn})")
        rows = []
        for model_name, m_ltm in per_model_ltm.items():
            target_w = next((w for w in (m_ltm or {}).get('windows', []) or []
                             if w.get('season_number') == sn), None)
            if target_w is None:
                continue
            p  = target_w.get('precipitation') or {}
            t  = target_w.get('temperature')   or {}
            wb = target_w.get('water_balance') or {}
            rows.append({
                'Model':       model_name,
                'n_years':     target_w.get('n_years'),
                'precip_mm':   p.get('total_mm'),
                'rainy_days':  p.get('rainy_days'),
                'mean_tmax_c': t.get('mean_tmax'),
                'mean_tmin_c': t.get('mean_tmin'),
                'wb_total':    wb.get('total_balance'),
            })
        # ensemble row
        ep  = ens_w.get('precipitation') or {}
        et_ = ens_w.get('temperature')   or {}
        ewb = ens_w.get('water_balance') or {}
        rows.append({
            'Model':       f"ENSEMBLE (mean of {len(per_model_ltm)})",
            'n_years':     ens_w.get('n_years_per_model'),
            'precip_mm':   ep.get('total_mm'),
            'rainy_days':  ep.get('rainy_days'),
            'mean_tmax_c': et_.get('mean_tmax'),
            'mean_tmin_c': et_.get('mean_tmin'),
            'wb_total':    ewb.get('total_balance'),
        })
        _print_indented_table(pd.DataFrame(rows).fillna('n/a'))

def print_report(result: Dict[str, Any]) -> None:
    """Render the ensemble result with the same section layout as statistics.print_pandas."""
    if 'error' in result:
        print(f"\nError: {result['error']}")
        _print_ensemble_season_detection_summary(result.get('season_detection'))
        for f in result.get('failed_models', []) or []:
            print(f"  - {f.get('model')}: {f.get('error')}")
        return

    n_ok   = result.get('n_models_ok', 0)
    n_fail = len(result.get('models_failed') or [])
    print(f"\n{'=' * 70}")
    print(f"ENSEMBLE: NEX-GDDP CMIP6 "
          f"({result['period']['start_year']}-{result['period']['end_year']})  "
          f"| scenario={result['scenario']}  | {n_ok}/{n_ok + n_fail} models ok")
    print(f"{'=' * 70}")
    print(f"  Location  : {result['location']['lat']:.4f}, "
          f"{result['location']['lon']:.4f}")
    print(f"  Source    : {result['source']}  | mode={result['mode']}")
    if result.get('fixed_season'):
        print(f"  Fixed     : {result['fixed_season']}")
    if result.get('models_failed'):
        failed_names = ', '.join(f['model']
                                 for f in result['models_failed'])
        print(f"  Failed    : {failed_names}")
    if result.get('coverage_warning'):
        print(f"  Coverage  : [WARN] {result['coverage_warning']}")
    if result.get('season_slot_warning'):
        print(f"  Season LTM: [WARN] {result['season_slot_warning']}")
    _print_ensemble_season_detection_summary(result.get('season_detection'))
    print(f"  Note      : per-season tables below are OVERALL values "
          f"(ensemble means across {n_ok} models × focal years), "
          f"not per-year repetitions.")
    print(f"              FUTURE LTM SEASON SUMMARY is the 2-step pipeline -- "
          f"per-model LTM (over focal years) then mean across {n_ok} models.")

    ltm = result.get('ltm_season_summary') or {}
    _print_overall_raw_summary(ltm)
    _print_overall_statistics(ltm)
    print_ltm_by_season(ltm, header=_ltm_header_ensemble(result))
    _print_per_model_ltm_breakdown(result.get('per_model_ltm') or {}, ltm)
    print_annual(result.get('annual_summary', {}))

# CLI
def main() -> int:
    if "--list-models" in sys.argv:
        print("Available NEX-GDDP CMIP6 models:")
        for i, m in enumerate(NEX_GDDP_MODELS, 1):
            print(f"  {i:02d}. {m}")
        print("\nAvailable scenarios (canonical -> accepted aliases):")
        for canon in SSP_SCENARIOS:
            aliases = sorted(a for a, c in SCENARIO_ALIASES.items()
                             if c == canon and a != canon)
            extras = f"  (also: {', '.join(aliases)})" if aliases else ""
            print(f"  - {canon}{extras}")
        return 0

    p = argparse.ArgumentParser(
        description=("NEX-GDDP CMIP6 ensemble climate statistics. "
                     "Delegates per-model runs to climate_statistics.statistics "
                     "and averages each model's season / LTM / annual output "
                     "across the ensemble."),
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("--location",   required=True,
                   help='Coordinates as "lat,lon" e.g. "-1.286,36.817"')
    p.add_argument("--start-year", type=int, required=True)
    p.add_argument("--end-year",   type=int, required=True)
    p.add_argument("--scenarios",  default="ssp245",
                   metavar="ssp245[,ssp585]",
                   help=("Comma-separated SSP scenarios. Canonical: "
                         f"{', '.join(SSP_SCENARIOS)}.\n"
                         "Aliases also accepted: SSP1-2.6, SSP2-4.5, SSP5-8.5."))
    p.add_argument("--fixed-season", default=None,
                   metavar="MM-DD:MM-DD[,MM-DD:MM-DD]",
                   help=("Optional. Same syntax as statistics.py.\n"
                         "  Single        : '03-01:05-31'\n"
                         "  Two seasons   : '03-01:05-31,10-01:12-15'\n"
                         "  Year-crossing : '11-01:02-28'"))
    p.add_argument("--extra-months", type=int, default=6,
                   help='Extra months past Dec for late cessations '
                        '(auto mode, default: 6)')
    p.add_argument("--models",         default=None,
                   help="Comma-separated subset of CMIP6 models "
                        "(default: all 16)")
    p.add_argument("--exclude-models", default=None,
                   help="Comma-separated CMIP6 models to drop from the ensemble")
    p.add_argument("--policy-profile", choices=POLICY_PROFILE_CHOICES, default="default",
                   help=POLICY_PROFILE_HELP)
    p.add_argument("--list-models",    action="store_true",
                   help="Print available CMIP6 models + scenarios and exit")
    p.add_argument("--format", choices=['json', 'pandas'],
                   default='pandas',
                   help='Output format (default: pandas)')
    p.add_argument("--output",     default=None,
                   help='Output JSON file path (overrides auto-save)')
    p.add_argument("--output-dir", default='.',
                   help='Directory for default JSON output (default: cwd)')
    p.add_argument("--no-save",    action='store_true',
                   help='Skip saving the JSON output')
    p.add_argument("--model-workers", type=int, default=8,
                   help=("Parallel NEX-GDDP model workers for ensemble runs. "
                         "8=safe default, 12=heavier jobs, 16=aggressive upper practical setting. "
                         "Use 1 for serial deep debugging."))
    p.add_argument("--project-id", default=None,
                   help="Optional Earth Engine / GCP project ID for NEX-GDDP access.")
    p.add_argument("--quiet",      action='store_true',
                   help='Suppress per-model progress prints')
    p.add_argument("--crop", default=None, help="Crop name for explicit crop heat thresholds")
    add_crop_heat_cli_argument(p)
    args = p.parse_args()
    crop_heat_thresholds = load_crop_heat_thresholds_file(args.crop_heat_thresholds_file)

    try:
        lat, lon = (float(x) for x in
                    args.location.replace(' ', ',').split(','))
    except ValueError:
        print("Error: --location must be 'lat,lon'.")
        return 1

    sub_models = ([m.strip() for m in args.models.split(',')]
                  if args.models else None)
    excl       = ([m.strip() for m in args.exclude_models.split(',')]
                  if args.exclude_models else None)

    # Parse + validate scenarios up front
    raw_scenarios = [s.strip() for s in args.scenarios.split(',') if s.strip()]
    scenarios: List[str] = []
    invalid:   List[str] = []
    for s in raw_scenarios:
        canon = _normalize_scenario(s)
        if canon and canon not in scenarios:
            scenarios.append(canon)
        elif not canon:
            invalid.append(s)
    if invalid:
        print(f"Error: invalid scenario(s) {invalid}. "
              f"Accepted: {sorted(SCENARIO_ALIASES)}")
        return 1
    if not scenarios:
        print("Error: no scenarios provided.")
        return 1

    all_results: Dict[str, Any] = {}
    any_ok = False
    for scenario in scenarios:
        result = analyze_ensemble_nex_gddp(
            location_coord=(lat, lon),
            start_year=args.start_year,
            end_year=args.end_year,
            scenario=scenario,
            fixed_season=args.fixed_season,
            models=sub_models,
            exclude_models=excl,
            policy_profile=None if args.policy_profile == "default" else args.policy_profile,
            extra_months=args.extra_months,
            verbose=not args.quiet,
            model_workers=args.model_workers,
            ee_project_id=args.project_id,
                     **({"crop_name": args.crop} if args.crop is not None else {}),
            **({"crop_heat_thresholds": crop_heat_thresholds} if crop_heat_thresholds is not None else {}),
        )
        all_results[scenario] = result

        if args.format == 'pandas':
            print_report(result)
        if 'error' not in result:
            any_ok = True

    # JSON dump (single -> bare result, multiple -> {scenario: result})
    payload = (all_results[scenarios[0]] if len(scenarios) == 1
               else all_results)
    if args.format == 'json':
        out = json.dumps(payload, indent=2, default=str)
        if args.output:
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            with open(args.output, 'w') as f:
                f.write(out)
            if any_ok:
                print(f"Saved to {args.output}")
            else:
                print(f"Saved error report to {args.output}")
                raise SystemExit(1)
        else:
            print(out)
            if not any_ok:
                raise SystemExit(1)
    elif args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, 'w') as f:
            json.dump(payload, f, indent=2, default=str)
        if any_ok:
            print(f"\n✓ SAVED: {args.output}")
        else:
            print(f"\nSaved error report to: {args.output}")
            raise SystemExit(1)
    elif not args.no_save:
        sc_tag = scenarios[0] if len(scenarios) == 1 else 'multi'
        fname = (f"ensemble_stats_{lat:.4f}_{lon:.4f}_"
                 f"{args.start_year}_{args.end_year}_{sc_tag}.json")
        path = Path(args.output_dir) / fname
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w') as f:
            json.dump(payload, f, indent=2, default=str)
        if any_ok:
            print(f"\n✓ SAVED: {path}")
        else:
            print(f"\nSaved error report to: {path}")
            raise SystemExit(1)
    return 0

if __name__ == "__main__":
    sys.exit(main())

# NOTE: the 1st command in a section includes all models/scenarios while the 2nd allows selection

# List available NEX-GDDP models and scenarios:
# python -m climate_toolkit.climate_statistics.ensemble_statistics --list-models

# Fixed single season:
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "03-01:05-31" --scenarios ssp245,ssp585 --output ensemble_mam_all.json
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "03-01:05-31" --models "ACCESS-CM2,EC-Earth3,MRI-ESM2-0" --scenarios ssp585 --output ensemble_mam.json

# Fixed two seasons:
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "03-01:05-31,10-01:12-15" --scenarios ssp245,ssp585 --output ensemble_mam_ond_all.json
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "03-01:05-31,10-01:12-15" --models "ACCESS-CM2,EC-Earth3,MRI-ESM2-0" --scenarios ssp245,ssp585 --output ensemble_mam_ond.json

# Fixed year-crossing season:
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "11-01:02-28" --scenarios ssp245,ssp585 --output ensemble_njf_all.json
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --fixed-season "11-01:02-28" --models "ACCESS-CM2,EC-Earth3,MRI-ESM2-0" --scenarios ssp585 --output ensemble_njf.json

# Auto-detected season (no --fixed-season) -- all models, pick scenarios:
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --scenarios ssp245,ssp585 --output ensemble_auto_all.json
# python -m climate_toolkit.climate_statistics.ensemble_statistics --location="-1.286,36.817" --start-year 2040 --end-year 2060 --models "ACCESS-CM2,EC-Earth3,MRI-ESM2-0" --scenarios ssp245,ssp585 --output ensemble_auto.json
