"""Season-bounded crop heat exposure; internal shared analytical helpers.

Thresholds are explicit user choices, not calibrated crop damage predictions.
No fetching, season detection, or water-balance calculations belong here.
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path
from typing import Mapping

import pandas as pd

from climate_toolkit.crop_calendar.registry import normalize_crop_name

BANDS = ("moderate", "severe", "extreme")
METRICS = tuple(f"{band}_max_run_days" for band in BANDS)
# Unfilled, unrounded Celsius Tmax preserved by ingestion. It is not another source.
HEAT_TMAX_COLUMN = "_heat_tmax_c"


def resolve_crop_heat_profile(crop_name, thresholds):
    """Validate opt-in daily Tmax thresholds, independently of hazard score bands."""
    if thresholds is None:
        return None
    if not crop_name:
        raise ValueError("crop_name is required with crop_heat_thresholds.")
    crop = normalize_crop_name(crop_name)
    if not isinstance(thresholds, Mapping) or set(thresholds) - {*BANDS, "reference"}:
        raise ValueError(
            "crop_heat_thresholds needs moderate, severe, extreme and optional reference."
        )
    if any(band not in thresholds for band in BANDS):
        raise ValueError(
            "crop_heat_thresholds requires all three thresholds: moderate, severe, extreme."
        )
    values = {}
    for band in BANDS:
        value = thresholds[band]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError(f"Crop heat threshold {band} must be a finite number in Celsius.")
        values[band] = float(value)
    if not values["moderate"] < values["severe"] < values["extreme"]:
        raise ValueError("Crop heat thresholds must satisfy moderate < severe < extreme.")
    reference = thresholds.get("reference")
    if reference is not None and (not isinstance(reference, str) or not reference.strip()):
        raise ValueError("Crop heat reference must be a nonempty string when supplied.")
    return {
        "crop": crop,
        "thresholds_c": values,
        "operator": ">=",
        "temperature_variable": "daily_tmax",
        "source": "user_defined",
        "reference": reference,
        "method_version": 1,
    }


def load_crop_heat_thresholds_file(path):
    """Load the same explicit threshold mapping accepted by Python workflows."""
    if path is None:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def add_crop_heat_cli_argument(parser):
    parser.add_argument(
        "--crop-heat-thresholds-file",
        default=None,
        help="JSON with moderate, severe, extreme daily Tmax thresholds (C), and optional reference; requires crop.",
    )


def _daily_date(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is not None or stamp != stamp.normalize():
        raise ValueError("Crop heat dates must be timezone-naive calendar dates at midnight.")
    return stamp


def _longest_run(values):
    longest = current = ties = 0
    first_start = first_end = start = None
    for day, hot in values.items():
        if hot:
            if current == 0:
                start = day
            current += 1
        else:
            if current > longest:
                longest, ties, first_start, first_end = (
                    current,
                    1,
                    start,
                    day - pd.Timedelta(days=1),
                )
            elif current and current == longest:
                ties += 1
            current = 0
    if current > longest:
        longest, ties, first_start, first_end = current, 1, start, values.index[-1]
    elif current and current == longest:
        ties += 1
    return {
        "max_run_days": longest,
        "start_date": first_start.strftime("%Y-%m-%d") if first_start is not None else None,
        "end_date": first_end.strftime("%Y-%m-%d") if first_end is not None else None,
        "tie_count": ties,
    }


def summarize_crop_heat_spells(frame, start, end, profile, *, tmax_col=HEAT_TMAX_COLUMN):
    """Compute longest runs on a daily grid, clipped to inclusive season bounds.

    Workflow callers use ingestion's unfilled Tmax column. Direct internal callers
    may explicitly name an already validated Celsius column. Missing days/values
    break observed runs; any incomplete season has null definitive maxima.
    """
    start, end = _daily_date(start), _daily_date(end)
    if end < start:
        raise ValueError("Crop heat season end must be on or after its start.")
    days = pd.date_range(start, end, freq="D")
    dates = pd.to_datetime(frame["date"], errors="raise")
    if dates.isna().any() or dates.dt.tz is not None or (dates != dates.dt.normalize()).any():
        raise ValueError("Crop heat input requires valid, timezone-naive daily dates.")
    selected = frame.loc[dates.between(start, end)].copy()
    selected.index = pd.DatetimeIndex(pd.to_datetime(selected["date"]))
    if selected.index.has_duplicates:
        raise ValueError("Duplicate daily dates in crop heat season; resolve them before analysis.")
    verified = tmax_col in selected.columns
    series = (
        pd.to_numeric(selected[tmax_col], errors="coerce").astype(float).reindex(days)
        if verified
        else pd.Series(float("nan"), index=days)
    )
    series = series.where(series.map(lambda x: math.isfinite(x)))
    valid = int(series.notna().sum())
    complete = valid == len(days)
    result = {
        "profile": deepcopy(profile),
        "aggregation": "single_season",
        "coverage": {
            "status": "complete" if complete else "incomplete" if verified else "unverified_tmax",
            "expected_days": len(days),
            "valid_days": valid,
            "missing_days": len(days) - valid,
            "valid_fraction": valid / len(days),
        },
        "observed_runs": {},
    }
    for band in BANDS:
        run = _longest_run(series.ge(profile["thresholds_c"][band]))
        result[f"{band}_max_run_days"] = run["max_run_days"] if complete else None
        result["observed_runs"][band] = (
            run
            if verified and valid
            else {
                "max_run_days": None,
                "start_date": None,
                "end_date": None,
                "tie_count": 0,
            }
        )
    return result


def _compatible(blocks):
    profiles = [b.get("profile") for b in blocks if isinstance(b, dict) and b.get("profile")]
    if profiles and any(profile != profiles[0] for profile in profiles[1:]):
        raise ValueError("Cannot combine crop heat results with different profiles or methods.")
    return deepcopy(profiles[0]) if profiles else None


def _compatible_season_number(blocks):
    """Preserve known slot identity; an absent identity remains unspecified."""
    slots = {b["season_number"] for b in blocks
             if isinstance(b, dict) and b.get("season_number") is not None}
    if len(slots) > 1:
        raise ValueError("Crop heat season slots differ; use matching seasons.")
    return {"season_number": next(iter(slots))} if slots else {}


def aggregate_crop_heat_spells(blocks, *, unit="seasons"):
    """Average complete seasonal maxima (or per-model means), preserving metadata.

    Metric keys retain their base name; aggregation explicitly identifies their
    meaning. Largest seasonal maxima are separate and never averaged as durations.
    """
    input_blocks = list(blocks)
    blocks = [b for b in input_blocks if isinstance(b, dict)]
    if not blocks:
        return None
    profile = _compatible(blocks)
    if any(b.get("windows") for b in blocks):
        if not all(b.get("windows") for b in blocks):
            raise ValueError("Crop heat season-slot layouts differ; use fixed seasons.")
        slots = sorted({w["season_number"] for b in blocks for w in b["windows"]})
        windows = []
        for sn in slots:
            members = [w for b in blocks for w in b["windows"] if w["season_number"] == sn]
            windows.append({**aggregate_crop_heat_spells(members, unit=unit), "season_number": sn})
        return {"profile": profile, "aggregation": "by_season_slot", "windows": windows}
    out = {
        **_compatible_season_number(blocks),
        "profile": profile,
        "aggregation": "mean_of_seasonal_maxima"
        if unit == "seasons"
        else "mean_of_model_seasonal_means",
        "coverage": {"unit": unit, "requested": len(input_blocks), "contributing": {}},
        "largest_seasonal_run_days": {},
    }
    for key in METRICS:
        values = [
            b[key] for b in blocks if isinstance(b.get(key), (int, float)) and math.isfinite(b[key])
        ]
        out[key] = sum(values) / len(values) if values else None
        out["coverage"]["contributing"][key] = len(values)
        largest = [b.get("largest_seasonal_run_days", {}).get(key, b.get(key)) for b in blocks]
        largest = [v for v in largest if isinstance(v, (int, float)) and math.isfinite(v)]
        out["largest_seasonal_run_days"][key] = max(largest) if largest else None
    return out


def compare_crop_heat_spells(focal, baseline, focal_label, baseline_label):
    """Compare only like-profile durations; a zero baseline has no percentage."""
    profile = _compatible([focal, baseline])
    identity = _compatible_season_number([focal, baseline])
    if focal.get("windows") or baseline.get("windows"):
        if not (focal.get("windows") and baseline.get("windows")):
            raise ValueError("Crop heat season-slot layouts differ; use fixed seasons.")
        a = {w["season_number"]: w for w in focal["windows"]}
        b = {w["season_number"]: w for w in baseline["windows"]}
        if a.keys() != b.keys():
            raise ValueError("Crop heat season slots differ; use fixed seasons.")
        return {
            "profile": profile,
            "aggregation": "by_season_slot",
            "windows": [
                {
                    **compare_crop_heat_spells(a[sn], b[sn], focal_label, baseline_label),
                    "season_number": sn,
                }
                for sn in sorted(a)
            ],
        }
    out = {
        **identity,
        "profile": profile,
        "aggregation": "difference_of_mean_seasonal_maxima",
    }
    out["coverage"] = {focal_label: focal.get("coverage"), baseline_label: baseline.get("coverage")}
    for key in METRICS:
        a, b = focal.get(key), baseline.get(key)
        diff = a - b if a is not None and b is not None else None
        out[key] = {
            focal_label: a,
            baseline_label: b,
            "diff": diff,
            "pct": 100 * diff / b if diff is not None and b else None,
        }
    return out


def print_crop_heat_spells(block, *, indent="    "):
    if not block:
        return
    if block.get("windows"):
        for window in block["windows"]:
            print(f"{indent}Season slot {window['season_number']}")
            print_crop_heat_spells(window, indent=indent + "  ")
        return
    print(f"{indent}Crop heat spells ({block.get('aggregation')}; days)")
    print(f"{indent}  Threshold profile: {json.dumps(block.get('profile'), ensure_ascii=False)}")
    for key in METRICS:
        print(f"{indent}  {key}: {block.get(key)}")
    print(f"{indent}  Coverage: {json.dumps(block.get('coverage'), ensure_ascii=False)}")


def aggregate_crop_heat_seasons(seasons):
    """Keep distinct season slots separate, including auto-detected seasons."""
    groups = {}
    for season in seasons:
        if season.get("crop_heat_spells") is not None:
            groups.setdefault(season.get("season_number", 1), []).append(season["crop_heat_spells"])
    if not groups:
        return None
    blocks = [
        aggregate_crop_heat_spells([
            {**b, **_compatible_season_number([b, {"season_number": sn}])}
            for b in groups[sn]
        ]) for sn in sorted(groups)
    ]
    if len(blocks) == 1:
        return blocks[0]
    return {"profile": _compatible(blocks), "aggregation": "by_season_slot", "windows": blocks}


def collect_crop_heat_blocks(payload, path="", label=""):
    """Collect report blocks for thin presentation layers; perform no science."""
    rows = []
    if isinstance(payload, dict):
        identity = payload.get("season_info") or payload
        context = [
            str(identity[k]) for k in ("year", "scenario", "model") if identity.get(k) is not None
        ]
        if identity.get("season_number") is not None:
            context.append(f"Season {identity['season_number']}")
        for key in ("onset", "cessation", "onset_date", "cessation_date"):
            if identity.get(key):
                context.append(str(identity[key]))
        label = " · ".join(filter(None, [label, *context]))
        for key, value in payload.items():
            child_path = f"{path}/{key}"
            if key == "crop_heat_spells" and isinstance(value, dict):
                if value.get("windows"):
                    for window in value["windows"]:
                        rows.append(
                            {
                                "path": child_path + f"/season_{window['season_number']}",
                                "block": window,
                                "label": f"{label} · Season {window['season_number']}",
                            }
                        )
                else:
                    block_label = label
                    if value.get("season_number") is not None:
                        slot_label = f"Season {value['season_number']}"
                        if slot_label not in label.split(" · "):
                            block_label = " · ".join(filter(None, [label, slot_label]))
                    rows.append(
                        {"path": child_path, "block": value, "label": block_label or "Seasonal summary"}
                    )
            elif isinstance(value, (dict, list)):
                rows.extend(collect_crop_heat_blocks(value, child_path, label))
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            rows.extend(collect_crop_heat_blocks(value, f"{path}/{index + 1}", label))
    return rows
