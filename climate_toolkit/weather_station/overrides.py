"""Shared helpers for applying custom station overrides onto gridded data."""

from __future__ import annotations

from datetime import date
from typing import Iterable, Optional

import pandas as pd

from climate_toolkit.weather_station.custom_station import load_custom_station_data


_STATION_METADATA_COLUMNS = {
    "date",
    "station_id",
    "station_name",
    "station_lat",
    "station_lon",
    "station_elevation_m",
    "station_distance_km",
    "station_source",
}


def _attach_custom_station_warning(frame: pd.DataFrame, warning: str) -> pd.DataFrame:
    attached = frame.copy()
    warnings = list(attached.attrs.get("custom_station_warnings", []))
    if warning not in warnings:
        warnings.append(warning)
    attached.attrs["custom_station_warnings"] = warnings
    return attached


def _attach_custom_station_summary(
    frame: pd.DataFrame,
    summary_rows: list[dict],
) -> pd.DataFrame:
    attached = frame.copy()
    attached.attrs["custom_station_override_summary"] = summary_rows
    return attached


def apply_custom_station_overrides(
    base_df: pd.DataFrame,
    *,
    lat: float,
    lon: float,
    date_from: date,
    date_to: date,
    custom_station_file: Optional[str],
    custom_station_variables: Optional[Iterable[str]] = None,
    custom_station_name: Optional[str] = None,
    custom_temp_unit: str = "c",
    custom_precip_unit: str = "mm",
    rename_map: Optional[dict[str, str]] = None,
    stage: str = "preprocessed",
) -> pd.DataFrame:
    if not custom_station_file:
        return base_df

    requested = list(custom_station_variables or [
        "precipitation",
        "max_temperature",
        "min_temperature",
    ])
    try:
        station_df = load_custom_station_data(
            custom_station_file=custom_station_file,
            date_from=date_from,
            date_to=date_to,
            variables=requested,
            stage=stage,
            station_coord=(lat, lon),
            station_name=custom_station_name,
            custom_temp_unit=custom_temp_unit,
            custom_precip_unit=custom_precip_unit,
        )
    except ValueError as exc:
        if "no rows in requested window" in str(exc):
            warning = (
                "Custom station override skipped: uploaded station file has no rows in "
                f"requested window {date_from.isoformat()}..{date_to.isoformat()}. "
                "Using gridded data for that period."
            )
            summary_rows = [
                {
                    "variable": variable,
                    "override_days": 0,
                    "total_days": int(len(base_df)),
                    "fallback_days": int(len(base_df)),
                    "status": "skipped_no_overlap",
                }
                for variable in requested
            ]
            return _attach_custom_station_summary(
                _attach_custom_station_warning(base_df, warning),
                summary_rows,
            )
        raise
    if station_df.empty:
        warning = (
            "Custom station override skipped: uploaded station file returned no rows in "
            f"requested window {date_from.isoformat()}..{date_to.isoformat()}. "
            "Using gridded data for that period."
        )
        summary_rows = [
            {
                "variable": variable,
                "override_days": 0,
                "total_days": int(len(base_df)),
                "fallback_days": int(len(base_df)),
                "status": "skipped_empty",
            }
            for variable in requested
        ]
        return _attach_custom_station_summary(
            _attach_custom_station_warning(base_df, warning),
            summary_rows,
        )

    working = base_df.copy()
    station_working = station_df.copy()
    if rename_map:
        station_working = station_working.rename(columns=rename_map)
    working["date"] = pd.to_datetime(working["date"])
    station_working["date"] = pd.to_datetime(station_working["date"])

    # Independently track observed Tmax; never inherit gridded validity for a
    # station-filled value. Old station caches without this evidence stay unknown.
    heat_column = '_heat_tmax_c'
    tmax_column = (rename_map or {}).get('max_temperature', 'max_temperature')
    if tmax_column in station_working:
        original_station = load_custom_station_data(
            custom_station_file=custom_station_file, date_from=date_from, date_to=date_to,
            variables=requested, stage="transformed", station_coord=(lat, lon),
            station_name=custom_station_name, custom_temp_unit=custom_temp_unit,
            custom_precip_unit=custom_precip_unit,
        )
        original_station['date'] = pd.to_datetime(original_station['date'])
        observed = pd.to_numeric(
            original_station.get('max_temperature', pd.Series(float('nan'), index=original_station.index)),
            errors='coerce',
        )
        observed = observed.where(observed.between(-50, 60))
        heat_by_date = pd.Series(observed.to_numpy(), index=original_station['date'])
        station_working[heat_column] = station_working['date'].map(heat_by_date)
        if heat_column not in working:
            working[heat_column] = float('nan')

    override_columns = [
        column
        for column in station_working.columns
        if column in working.columns and column not in _STATION_METADATA_COLUMNS and column != heat_column
    ]
    if not override_columns:
        raise RuntimeError(
            "Custom station file did not provide any override columns after normalization."
        )

    merged = pd.merge(
        working,
        station_working[["date"] + override_columns + ([heat_column] if heat_column in station_working else [])],
        on="date",
        how="left",
        suffixes=("", "_station_override"),
    )
    summary_rows: list[dict] = []
    for column in override_columns:
        override_col = f"{column}_station_override"
        if override_col not in merged.columns:
            continue
        override_days = int(merged[override_col].notna().sum())
        total_days = int(len(merged))
        fallback_days = int(total_days - override_days)
        summary_rows.append(
            {
                "variable": column,
                "override_days": override_days,
                "total_days": total_days,
                "fallback_days": fallback_days,
                "status": "full_override" if fallback_days == 0 else "partial_override",
            }
        )
        if column == tmax_column and f"{heat_column}_station_override" in merged:
            replaces = merged[override_col].notna()
            merged.loc[replaces, heat_column] = merged.loc[replaces, f"{heat_column}_station_override"]
        merged[column] = merged[override_col].combine_first(merged.get(column))
        merged = merged.drop(columns=[override_col])
    merged = merged.drop(columns=[f"{heat_column}_station_override"], errors="ignore")
    result = merged.sort_values("date").reset_index(drop=True)
    result = _attach_custom_station_summary(result, summary_rows)
    for row in summary_rows:
        if row["fallback_days"] > 0:
            result = _attach_custom_station_warning(
                result,
                "Custom station override partial coverage for "
                f"{row['variable']}: {row['override_days']}/{row['total_days']} day(s) "
                f"overridden; remaining {row['fallback_days']} day(s) use gridded data.",
            )
    return result
