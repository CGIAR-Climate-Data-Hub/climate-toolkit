"""
Season Analysis Module
Detects agricultural growing seasons from daily precipitation and temperature data.
Applies the Hargreaves ET0 method to identify planting season onset and cessation
based on whether precipitation meets or exceeds 50% of reference evapotranspiration.

Data source priority:
    Historical : CHIRPS v3 Daily RNL + ERA5-Land -> ERA5-Land -> ERA5 -> CHIRPS v3 + CHIRTS-ERA5
User guidance:
    Default historical daily path uses CHIRPS v3 Daily RNL precipitation plus ERA5-Land temperature.
    Prefer ERA5-Land for direct single-source historical daily runs. Keep ERA5 as secondary option.
Detection strategy:
    Per reference year: fetches a 1.5-year window (Jan-Dec + 6 extra months)
    to capture seasons that cross the year boundary.
    Post-processing: reassigns seasons to their onset year, filters to
    MAM/OND onset windows for equatorial climates, removes duplicates.
Perhumid guard (used internally during ETO detection):
    Raises ValueError for years where ALL three hold:
        1. Annual rainfall  > 1400 mm
        2. Months with total < 40 mm  <= 3
        3. Days with >= 1 mm precip    > 1
Humid test (displayed in output):
    A location/year is classified as "Humid" when BOTH hold:
        1. Annual rainfall > 1400 mm
        2. Months with total rainfall < 40 mm  <=  3
Fixed-season mode (--fixed-season):
    Bypasses automatic onset/cessation detection but:
      • Still fetches climate data via --source for rainfall statistics
      • Runs a full ETO-based onset/cessation analysis WITHIN each fixed window
        and reports the detected sub-season alongside the fixed-window stats
    Supply one or two season windows as "MM-DD:MM-DD" tokens separated by a comma.
    Year-crossing (cessation MM-DD < onset MM-DD) is handled automatically.
Per-season statistics (both modes):
    - Total rainfall (mm)
    - Rainy days  : days with precipitation >= 1 mm
    - Dry days    : days with precipitation <  1 mm
    - Dry spells  : count of distinct runs of 7+ consecutive dry days
Per-year summary (both modes):
    - Annual total rainfall (full calendar year)
    - Humid test result
Dependencies: pandas, numpy, climate_toolkit
"""

import pandas as pd
import numpy as np
import math
import argparse
import sys
from datetime import datetime, date, timedelta
from typing import Tuple, Dict, List, Any, Optional
from pathlib import Path

from climate_toolkit.fetch_data.preprocess_data.preprocess_data import preprocess_data
from climate_toolkit.fetch_data.runtime_notes import build_historical_cache_note
from climate_toolkit.fetch_data.source_data.sources.utils.models import (
    ClimateVariable,
    normalize_climate_dataset_name,
)
from climate_toolkit.crop_calendar.ggcmi import (
    CALENDAR_SYSTEM_CHOICES,
    resolve_calendar_preset,
)
from climate_toolkit.climatology import (
    DEFAULT_LIVESTOCK_CLIMATE_PROFILE,
    DEFAULT_LIVESTOCK_TYPE,
    compute_daily_thi,
    describe_thi_method,
    list_thi_livestock_profiles,
    resolve_thi_profile,
)
from climate_toolkit.weather_station.overrides import apply_custom_station_overrides

HISTORICAL_SOURCES = ['era5_land', 'era_5']
DEFAULT_AUTO_PRECIP_SOURCE = 'chirps_v3_daily_rnl'
DEFAULT_AUTO_TEMP_SOURCE = 'era5_land'
LEGACY_FALLBACK_COMBO = ('chirps_v2', 'chirts')
PAIRED_SOURCE_SENTINEL = 'paired'
PRECIP_ONLY_SOURCES = {'chirps_v2', 'chirps_v3_daily_rnl', 'imerg', 'tamsat'}
TEMP_ONLY_SOURCES = {'chirts', 'chirts_era5'}
CORE_CLIMATE_VARIABLES = [
    ClimateVariable.precipitation,
    ClimateVariable.max_temperature,
    ClimateVariable.min_temperature,
]
AUTO_COMPANION_VARIABLES = [
    ClimateVariable.precipitation,
    ClimateVariable.max_temperature,
    ClimateVariable.min_temperature,
    ClimateVariable.humidity,
    ClimateVariable.solar_radiation,
    ClimateVariable.wind_speed,
]
PRECIP_VARIABLES = [ClimateVariable.precipitation]
TEMP_VARIABLES = [
    ClimateVariable.max_temperature,
    ClimateVariable.min_temperature,
]


def _source_variables_for_request(source: Optional[str]):
    if source in {DEFAULT_AUTO_TEMP_SOURCE, 'nasa_power'}:
        return AUTO_COMPANION_VARIABLES
    return CORE_CLIMATE_VARIABLES

# Internal perhumid guard thresholds (detection)
PERHUMID_ANNUAL_MM      = 1400
PERHUMID_LOW_MONTH_MM   = 40
PERHUMID_MAX_LOW_MONTHS = 3
PERHUMID_MIN_RAINY_DAYS = 1

# Display humid-test thresholds
HUMID_ANNUAL_MM_THRESHOLD   = 1400
HUMID_LOW_MONTH_MM          = 40
HUMID_MAX_LOW_RAIN_MONTHS   = 3

# Humid test (display)
def check_humid(annual_rain_mm: float, year_df: pd.DataFrame) -> Dict[str, Any]:
    """
    Classify a year as humid or not:
        1. Annual rainfall > 1400 mm
        2. Count of months with total rainfall < 40 mm  <=  3
    Parameters
    ----------
    annual_rain_mm : full-year precipitation total
    year_df        : daily DataFrame (single calendar year) with 'date' & 'precip'
    Returns
    -------
    dict:  is_humid, low_rain_months, result_str
    """
    df_m = year_df.copy()
    df_m['month'] = df_m['date'].dt.month
    monthly_totals  = df_m.groupby('month')['precip'].apply(lambda x: x.fillna(0).sum())
    low_rain_months = int((monthly_totals < HUMID_LOW_MONTH_MM).sum())
    is_humid        = (annual_rain_mm > HUMID_ANNUAL_MM_THRESHOLD) and (low_rain_months <= HUMID_MAX_LOW_RAIN_MONTHS)

    if is_humid:
        result_str = (
            f"Humid  "
            f"(annual={annual_rain_mm:.1f} mm > {HUMID_ANNUAL_MM_THRESHOLD} mm, "
            f"low-rain months={low_rain_months} ≤ {HUMID_MAX_LOW_RAIN_MONTHS})"
        )
    else:
        reasons = []
        if annual_rain_mm <= HUMID_ANNUAL_MM_THRESHOLD:
            reasons.append(f"annual={annual_rain_mm:.1f} mm ≤ {HUMID_ANNUAL_MM_THRESHOLD} mm")
        if low_rain_months > HUMID_MAX_LOW_RAIN_MONTHS:
            reasons.append(f"low-rain months={low_rain_months} > {HUMID_MAX_LOW_RAIN_MONTHS}")
        result_str = f"Not humid  ({', '.join(reasons)})"

    return dict(is_humid=is_humid, low_rain_months=low_rain_months, result_str=result_str)

# Fixed-season helpers
def _parse_fixed_season_token(token: str) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Parse a single 'MM-DD:MM-DD' token into two (month, day) tuples."""
    parts = token.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Fixed-season token must be 'MM-DD:MM-DD', got: {token!r}")
    onset_str, cess_str = parts

    def _parse_md(s):
        try:
            m, d = s.strip().split("-")
            return int(m), int(d)
        except Exception:
            raise ValueError(f"Expected MM-DD, got: {s!r}")
    return _parse_md(onset_str), _parse_md(cess_str)

def parse_fixed_seasons(fixed_season_arg: str) -> List[Dict]:
    """
    Parse the full --fixed-season argument string.
    Returns [{'onset_md': (MM,DD), 'cessation_md': (MM,DD)}, ...].
    """
    tokens  = [t.strip() for t in fixed_season_arg.split(",") if t.strip()]
    seasons = []
    for token in tokens:
        onset_md, cess_md = _parse_fixed_season_token(token)
        seasons.append({"onset_md": onset_md, "cessation_md": cess_md})
    if not seasons:
        raise ValueError("--fixed-season produced no valid tokens.")
    if len(seasons) > 2:
        raise ValueError("At most two fixed seasons are supported.")
    return seasons

# Per-season statistics
def compute_season_stats(df: pd.DataFrame, onset, cessation) -> Dict[str, Any]:
    """
    Compute rainfall statistics for an onset-cessation window.
    Returns total_rainfall_mm, rainy_days, dry_days, dry_spells.
    A dry spell is counted once it reaches 7 consecutive dry days.
    """
    onset_ts  = pd.Timestamp(onset)
    cess_ts   = pd.Timestamp(cessation)
    season_df = df[(df['date'] >= onset_ts) & (df['date'] <= cess_ts)].copy()

    if season_df.empty:
        return dict(total_rainfall_mm=0.0, rainy_days=0, dry_days=0, dry_spells=0)
    precip         = season_df['precip'].fillna(0).to_numpy()
    total_rainfall = float(np.sum(precip))
    rainy_days     = int(np.sum(precip >= 1.0))
    dry_days       = int(np.sum(precip <  1.0))
    dry_spells  = 0
    consecutive = 0
    for p in precip:
        if p < 1.0:
            consecutive += 1
            if consecutive == 7:
                dry_spells += 1
        else:
            consecutive = 0
    return dict(
        total_rainfall_mm = round(total_rainfall, 1),
        rainy_days        = rainy_days,
        dry_days          = dry_days,
        dry_spells        = dry_spells,
    )
# Season analysis within a fixed window
def run_eto_in_window(
    df_with_et0: pd.DataFrame,
    onset,
    cessation,
    return_metadata: bool = False,
):
    """
    Slice df to [onset, cessation] and run the full ETO-based detection.
    Returns a list of detected seasons (may be empty if the window is too
    short, perhumid, or contains no wet spell).
    Each season dict already includes rainfall statistics via
    detect_onset_cessation -> compute_season_stats.
    """
    detection_note = None
    onset_ts  = pd.Timestamp(onset)
    cess_ts   = pd.Timestamp(cessation)
    window_df = (
        df_with_et0[(df_with_et0['date'] >= onset_ts) & (df_with_et0['date'] <= cess_ts)]
        .copy()
        .reset_index(drop=True)
    )
    if len(window_df) < 14:
        detection_note = "ETO window too short for detection (<14 days)."
        print(f"    [ETO] {detection_note}")
        return ([], detection_note) if return_metadata else []
    try:
        eto_seasons = detect_onset_cessation(window_df)
        for season in eto_seasons:
            if season.get('cessation') is None:
                onset_ts = pd.to_datetime(season['onset'])
                season['cessation'] = cess_ts
                season['length_days'] = int((cess_ts - onset_ts).days + 1)
        if not eto_seasons:
            detection_note = "No ETO sub-season detected within fixed window."
        return (eto_seasons, detection_note) if return_metadata else eto_seasons
    except ValueError as exc:
        detection_note = str(exc)
        print(f"    [ETO] Detection skipped: {detection_note}")
        return ([], detection_note) if return_metadata else []
    except Exception as exc:
        detection_note = f"ETO detection failed: {exc}"
        print(f"    [ETO] {detection_note}")
        return ([], detection_note) if return_metadata else []

# Data access
def get_climate_data(
    lat         : float,
    lon         : float,
    start_date  : str,
    end_date    : str,
    force_source: Optional[str] = None,
    precip_source: Optional[str] = None,
    temp_source: Optional[str] = None,
    model       : Optional[str] = None,
    scenario    : Optional[str] = None,
    custom_station_file: Optional[str] = None,
    custom_station_variables: Optional[List[str]] = None,
    custom_station_name: Optional[str] = None,
    custom_temp_unit: str = "c",
    custom_precip_unit: str = "mm",
    ee_project_id: Optional[str] = None,
    workers: int = 1,
) -> pd.DataFrame:
    """
    Fetch standardised daily climate data (date, tmax, tmin, precip).
    Source priority: chirps_v3_daily_rnl + era5_land → era5_land → era_5 → chirps_v3_daily_rnl+chirts_era5.
    Raises RuntimeError when all sources are exhausted.
    """
    date_from = date.fromisoformat(start_date)
    date_to   = date.fromisoformat(end_date)
    normalized_force_source = normalize_climate_dataset_name(force_source)
    if precip_source or temp_source:
        normalized_precip_source = normalize_climate_dataset_name(precip_source)
        normalized_temp_source = normalize_climate_dataset_name(temp_source)
        if not normalized_precip_source or not normalized_temp_source:
            raise RuntimeError("Provide both precip_source and temp_source together.")
        if normalized_precip_source in TEMP_ONLY_SOURCES:
            raise RuntimeError(f"precip_source '{precip_source}' is temperature-only.")
        if normalized_temp_source in PRECIP_ONLY_SOURCES:
            raise RuntimeError(f"temp_source '{temp_source}' is precipitation-only.")
        df = _merge_precip_temp(
            (lat, lon),
            date_from,
            date_to,
            normalized_precip_source,
            normalized_temp_source,
            ee_project_id=ee_project_id,
            workers=workers,
        )
    else:
        if normalized_force_source == PAIRED_SOURCE_SENTINEL:
            raise RuntimeError(
                "source='paired' requires both precip_source and temp_source. "
                "Example: --source paired --precip-source tamsat --temp-source era5_land"
            )
        df = _fetch_raw(
            lat,
            lon,
            date_from,
            date_to,
            normalized_force_source,
            model=model,
            scenario=scenario,
            ee_project_id=ee_project_id,
            workers=workers,
        )
    if df is None or df.empty or 'date' not in df.columns:
        if normalized_force_source:
            raise RuntimeError(f"No climate data returned from source '{normalized_force_source}'.")
        raise RuntimeError("All data sources exhausted.")
    if custom_station_file:
        df = apply_custom_station_overrides(
            df,
            lat=lat,
            lon=lon,
            date_from=date_from,
            date_to=date_to,
            custom_station_file=custom_station_file,
            custom_station_variables=custom_station_variables,
            custom_station_name=custom_station_name,
            custom_temp_unit=custom_temp_unit,
            custom_precip_unit=custom_precip_unit,
            rename_map={
                'precipitation': 'precipitation',
                'max_temperature': 'max_temperature',
                'min_temperature': 'min_temperature',
            },
            stage="preprocessed",
        )
        for row in df.attrs.get("custom_station_override_summary", []):
            print(
                "  [station] "
                f"{row.get('variable')}: custom_days={row.get('override_days', 0)}/"
                f"{row.get('total_days', 0)} | "
                f"gridded_fallback_days={row.get('fallback_days', 0)} | "
                f"status={row.get('status', 'unknown')}"
            )
        for warning in df.attrs.get("custom_station_warnings", []):
            print(f"  [WARN] {warning}")
    result           = pd.DataFrame()
    result['date']   = pd.to_datetime(df['date'])
    result['tmax']   = df.get('max_temperature')
    result['tmin']   = df.get('min_temperature')
    result['precip'] = df.get('precipitation')
    for column in ('humidity', 'solar_radiation', 'wind_speed', 'soil_moisture', '_heat_tmax_c'):
        if column in df.columns:
            result[column] = df[column]
    result.attrs.update(df.attrs)
    if 'precip' not in result.columns or result['precip'].notna().sum() == 0:
        source_label = normalized_force_source or "auto"
        if precip_source and temp_source:
            source_label = f"paired precip={normalized_precip_source} temp={normalized_temp_source}"
        raise RuntimeError(
            "Precipitation fetch returned no usable daily values "
            f"for {source_label} over {start_date}..{end_date}. "
            "Abort analysis instead of treating missing rainfall as zero."
        )
    return result

def _fetch_raw(
    lat,
    lon,
    date_from,
    date_to,
    force_source,
    model=None,
    scenario=None,
    ee_project_id=None,
    workers: int = 1,
) -> Optional[pd.DataFrame]:
    coord = (lat, lon)
    if force_source in {'chirps+chirts', 'chirps_v2+chirts'}:
        return _merge_chirps_chirts(
            coord,
            date_from,
            date_to,
            ee_project_id=ee_project_id,
            workers=workers,
        )
    if force_source == 'nex_gddp':
        return preprocess_data(
            source=force_source,
            location_coord=coord,
            variables=CORE_CLIMATE_VARIABLES,
            date_from=date_from,
            date_to=date_to,
            model=model,
            scenario=scenario,
            ee_project_id=ee_project_id,
            workers=workers,
        )
    if force_source:
        return preprocess_data(source=force_source, location_coord=coord,
                               variables=_source_variables_for_request(force_source),
                               date_from=date_from, date_to=date_to,
                               ee_project_id=ee_project_id,
                               workers=workers)
    from climate_toolkit.fetch_data.backend_policy import resolve_policy
    from climate_toolkit.fetch_data.direct_cloud import DataQualityError
    if not resolve_policy().allow_gee:
        return _merge_precip_temp(
            coord, date_from, date_to, DEFAULT_AUTO_PRECIP_SOURCE, "chirts_era5",
            ee_project_id=ee_project_id, workers=workers,
        )
    try:
        return _merge_precip_temp(
            coord,
            date_from,
            date_to,
            precip_source=DEFAULT_AUTO_PRECIP_SOURCE,
            temp_source=DEFAULT_AUTO_TEMP_SOURCE,
            ee_project_id=ee_project_id,
            workers=workers,
        )
    except DataQualityError:
        raise
    except Exception:
        pass
    for source in HISTORICAL_SOURCES:
        try:
            df = preprocess_data(source=source, location_coord=coord,
                                 variables=_source_variables_for_request(source),
                                 date_from=date_from, date_to=date_to,
                                 ee_project_id=ee_project_id,
                                 workers=workers)
            if not df.empty and 'precipitation' in df.columns:
                return df
        except DataQualityError:
            raise
        except Exception:
            continue
    return _merge_precip_temp(
        coord, date_from, date_to, DEFAULT_AUTO_PRECIP_SOURCE, "chirts_era5",
        ee_project_id=ee_project_id, workers=workers,
    )

def _merge_precip_temp(
    coord,
    date_from,
    date_to,
    precip_source,
    temp_source,
    ee_project_id=None,
    workers: int = 1,
) -> pd.DataFrame:
    df_p = preprocess_data(source=precip_source, location_coord=coord,
                           variables=PRECIP_VARIABLES,
                           date_from=date_from, date_to=date_to,
                           ee_project_id=ee_project_id,
                           workers=workers)
    temp_variables = (
        AUTO_COMPANION_VARIABLES
        if temp_source == DEFAULT_AUTO_TEMP_SOURCE
        else TEMP_VARIABLES
    )
    df_t = preprocess_data(source=temp_source, location_coord=coord,
                           variables=temp_variables,
                           date_from=date_from, date_to=date_to,
                           ee_project_id=ee_project_id,
                           workers=workers)
    if df_p is None or df_p.empty or 'date' not in df_p.columns:
        raise RuntimeError(f"No {precip_source} precipitation data returned.")
    if df_t is None or df_t.empty or 'date' not in df_t.columns:
        raise RuntimeError(f"No {temp_source} temperature data returned.")
    temp_keep_columns = [
        column for column in df_t.columns
        if column == 'date' or column != 'precipitation'
    ]
    merged = pd.merge(df_p[['date', 'precipitation']], df_t[temp_keep_columns], on='date', how='inner')
    from climate_toolkit.fetch_data.backend_policy import merge_provenance
    merged.attrs['data_provenance'] = merge_provenance(df_p, df_t)
    return merged

def _merge_chirps_chirts(
    coord,
    date_from,
    date_to,
    ee_project_id=None,
    workers: int = 1,
) -> pd.DataFrame:
    df_p = preprocess_data(source=LEGACY_FALLBACK_COMBO[0], location_coord=coord,
                           variables=PRECIP_VARIABLES,
                           date_from=date_from, date_to=date_to,
                           ee_project_id=ee_project_id,
                           workers=workers)
    df_t = preprocess_data(source=LEGACY_FALLBACK_COMBO[1], location_coord=coord,
                           variables=TEMP_VARIABLES,
                           date_from=date_from, date_to=date_to,
                           ee_project_id=ee_project_id,
                           workers=workers)
    if df_p is None or df_p.empty or 'date' not in df_p.columns:
        raise RuntimeError("No CHIRPS precipitation data returned.")
    if df_t is None or df_t.empty or 'date' not in df_t.columns:
        raise RuntimeError("No CHIRTS temperature data returned.")
    return pd.merge(df_p, df_t, on='date', how='inner')

# ET0 — Hargreaves
def deg2rad(deg):        return deg * math.pi / 180.0
def day_of_year(d):      return d.timetuple().tm_yday
def sol_dec(J):          return 0.409 * math.sin((2 * math.pi / 365) * J - 1.39)
def inv_rel_dist(J):     return 1 + 0.033 * math.cos((2 * math.pi / 365) * J)

def sunset_hour_angle(lat, sol_decl):
    val = -math.tan(lat) * math.tan(sol_decl)
    return math.acos(max(min(val, 1), -1))

def et_rad(lat, sol_decl, sha, ird):
    Gsc = 0.0820
    return ((24 * 60) / math.pi) * Gsc * ird * (
        sha * math.sin(lat) * math.sin(sol_decl) +
        math.cos(lat) * math.cos(sol_decl) * math.sin(sha)
    )

def hargreaves(tmin, tmax, Ra):
    if tmax is None or tmin is None or pd.isna(tmax) or pd.isna(tmin) or tmax < tmin:
        return None
    Tmean = (tmax + tmin) / 2
    return 0.0023 * math.sqrt(tmax - tmin) * (Tmean + 17.8) * Ra

def add_et0(df: pd.DataFrame, lat: float) -> pd.DataFrame:
    """Compute Hargreaves ET0 and add column ET0_mm_day."""
    lat_rad   = deg2rad(lat)
    et_values = []
    for _, row in df.iterrows():
        J        = day_of_year(row['date'].to_pydatetime())
        decl     = sol_dec(J)
        ird      = inv_rel_dist(J)
        sha      = sunset_hour_angle(lat_rad, decl)
        Ra       = et_rad(lat_rad, decl, sha, ird)
        et_values.append(hargreaves(row['tmin'], row['tmax'], Ra))
    df = df.copy()
    df['ET0_mm_day'] = et_values
    return df

# Perhumid guard (internal — used by detect_onset_cessation)
def is_perhumid_location(annual_rain, df, threshold_rain=1400,
                         threshold_low_rain_months=40, max_low_rain_months=3,
                         reference_year=None):
    if reference_year is None:
        reference_year = df['date'].dt.year.mode()[0]
    ref_year_df   = df[df['date'].dt.year == reference_year]
    rainy_days_yr = int(np.sum(ref_year_df['precip'].fillna(0) >= 1.0))
    df_monthly    = df.copy()
    df_monthly['year']  = df_monthly['date'].dt.year
    df_monthly['month'] = df_monthly['date'].dt.month
    monthly_precip      = df_monthly.groupby(['year', 'month'])['precip'].sum()
    ref_year_months     = monthly_precip[reference_year]
    num_low_rain_months = int(np.sum(ref_year_months < threshold_low_rain_months))
    is_perhumid = (
        annual_rain > threshold_rain and
        num_low_rain_months <= max_low_rain_months and
        rainy_days_yr > 1
    )
    return is_perhumid, num_low_rain_months, rainy_days_yr, monthly_precip

# Regime detection
def detect_regime(df):
    df = df.copy()
    df['year']  = df['date'].dt.year
    df['month'] = df['date'].dt.month
    monthly = df.groupby(['year', 'month'])['precip'].sum().reset_index()
    annual_totals           = monthly.groupby('year')['precip'].sum()
    monthly['annual_total'] = monthly['year'].map(annual_totals)
    monthly['is_peak'] = (
        (monthly['precip'] > 1.2 * monthly.groupby('year')['precip'].shift(1).fillna(0)) &
        (monthly['precip'] > 1.2 * monthly.groupby('year')['precip'].shift(-1).fillna(0)) &
        (monthly['precip'] > 0.2 * monthly['annual_total'])
    )
    yearly_peaks = monthly.groupby('year')['is_peak'].sum()
    peak_months  = monthly[monthly['is_peak']].groupby('year')['month'].apply(list)
    regime_dict  = {}
    for year in df['year'].unique():
        if year not in yearly_peaks.index:
            regime_dict[year] = 'unimodal'; continue
        n_peaks = yearly_peaks[year]
        if n_peaks == 2:
            regime_dict[year] = 'bimodal'
        elif n_peaks == 1:
            pm = peak_months[year][0] if year in peak_months.index else 6
            # Single late-year rainfall peak. This is not necessarily a calendar-year-crossing season.
            regime_dict[year] = 'late_peak_unimodal' if pm > 6 else 'unimodal'
        else:
            regime_dict[year] = 'erratic'
    return df['year'].map(regime_dict)

# Wet-spell confirmation
def has_wet_confirmation(precip_data, et0_data, start_idx, min_wet_days=3, annual_rain=800):
    if start_idx + 25 > len(precip_data):
        return False
    threshold     = 0.5 * et0_data[start_idx: start_idx + 25]
    precip_window = precip_data[start_idx: start_idx + 25]
    wet_streak    = 0
    for i, (p, t) in enumerate(zip(precip_window, threshold)):
        if p >= t:
            wet_streak += 1
            if wet_streak >= min_wet_days:
                return True
        else:
            wet_streak = 0
            max_dry_allowed = 3 if annual_rain < 600 else 2
            if i + max_dry_allowed <= len(precip_window):
                if sum(precip_window[i:i + max_dry_allowed] >= threshold[i:i + max_dry_allowed]) >= 1:
                    continue
            break
    return False

# Onset/cessation detection
def detect_onset_cessation(df, verbose=True):
    """Fully adaptive onset/cessation detection. Returns list of season dicts."""
    precip = df['precip'].fillna(0).to_numpy()
    et0    = df['ET0_mm_day'].fillna(0).to_numpy()
    dates  = df['date'].to_numpy()
    main_year   = df['date'].dt.year.mode()[0]
    year_df     = df[df['date'].dt.year == main_year]
    annual_rain = year_df['precip'].sum()

    is_perhumid, num_low_rain_months, rainy_days, monthly_precip = \
        is_perhumid_location(annual_rain, df, reference_year=main_year)
    if is_perhumid:
        raise ValueError(
            f"Perhumid location (annual rain={annual_rain:.0f}mm, "
            f"low-rain months={num_low_rain_months}, rainy days={rainy_days}). "
            "No clear onset/cessation."
        )
    if verbose:
        print(f"  ✓ Humidity guard passed: reference-slice rain={annual_rain:.0f} mm, "
              f"low-rain months={num_low_rain_months}, rainy days={rainy_days}")

    if annual_rain < 600:
        min_rainy_days     = max(25, int(annual_rain * 0.08))
        min_wet_confirm    = 2
        base_cess_days     = 18
        regime_multipliers = {'unimodal': 0.9, 'bimodal': 1.1, 'late_peak_unimodal': 0.8, 'erratic': 1.0}
    elif annual_rain > 1400:
        min_rainy_days     = max(90, int(annual_rain * 0.06))
        min_wet_confirm    = 3
        base_cess_days     = 15
        regime_multipliers = {'unimodal': 1.2, 'bimodal': 1.0, 'late_peak_unimodal': 1.1, 'erratic': 1.3}
    else:
        min_rainy_days     = 45
        min_wet_confirm    = 3
        base_cess_days     = 15
        regime_multipliers = {'unimodal': 1.0, 'bimodal': 1.15, 'late_peak_unimodal': 0.85, 'erratic': 1.0}

    if verbose:
        print(f"  ✓ Adaptive params: min_days={min_rainy_days} | "
              f"wet_confirm={min_wet_confirm} | base_cess={base_cess_days}")

    regime_series = detect_regime(df)
    regime_array  = regime_series.fillna('unimodal').to_numpy()
    threshold     = 0.5 * et0
    rainy_flags   = precip >= threshold

    results = []
    i, n    = 0, len(df)

    while i < n:
        if rainy_flags[i]:
            if not has_wet_confirmation(precip, et0, i, min_wet_confirm, annual_rain):
                i += 1; continue

            onset_date     = dates[i]
            onset_regime   = regime_array[i]
            cess_threshold = int(base_cess_days * regime_multipliers.get(onset_regime, 1.0))
            dry_counter    = 0
            j              = i + 1
            cessation_date = None

            while j < n:
                if not rainy_flags[j]:
                    dry_counter += 1
                    if dry_counter >= cess_threshold:
                        cessation_date = dates[j - cess_threshold]
                        break
                else:
                    dry_counter = 0
                j += 1

            end_for_duration = cessation_date if cessation_date else dates[-1]
            rainy_duration   = (
                pd.to_datetime(end_for_duration) - pd.to_datetime(onset_date)
            ).days + 1

            if rainy_duration >= min_rainy_days:
                stats = compute_season_stats(df, onset_date, end_for_duration)
                results.append({
                    'onset':          onset_date,
                    'cessation':      cessation_date,
                    'length_days':    rainy_duration,
                    'regime':         onset_regime,
                    'annual_rain_mm': annual_rain,
                    'params_used':    (
                        f"min_days={min_rainy_days},"
                        f"wet_confirm={min_wet_confirm},"
                        f"cess={cess_threshold}"
                    ),
                    **stats,
                })
            if cessation_date:
                try:
                    idx_after = next(
                        k for k, d in enumerate(dates)
                        if pd.to_datetime(d) == pd.to_datetime(cessation_date)
                    )
                    i = idx_after + cess_threshold + 1
                except StopIteration:
                    break
            else:
                break
        else:
            i += 1
    return results

# Reassignment & deduplication
def reassign_spillover_seasons(results_dict, lat=0, start_year=None,
                                end_year=None, hemisphere="NH", verbose=True):
    if 8 <= lat <= 20:
        return results_dict.copy()
    allowed_months = set(range(1, 6)) | set(range(8, 13))
    if start_year is None: start_year = min(results_dict.keys()) if results_dict else None
    if end_year   is None: end_year   = max(results_dict.keys()) if results_dict else None
    if start_year is None or end_year is None: return {}
    cleaned = {year: [] for year in range(start_year, end_year + 1)}
    for raw_year, seasons in sorted(results_dict.items()):
        for season in seasons or []:
            onset       = pd.to_datetime(season['onset'])
            onset_year  = onset.year
            onset_month = onset.month
            if onset_year < start_year or onset_year > end_year: continue
            if onset_month in allowed_months:
                cleaned[onset_year].append(season)
            else:
                if verbose:
                    print(f"  Dropped {onset_year} off-season: "
                          f"{onset.strftime('%Y-%m-%d')} (month {onset_month})")
    for year in cleaned:
        cleaned[year] = sorted(cleaned[year], key=lambda s: pd.to_datetime(s['onset']))
    return cleaned

def _season_end_for_dedup(season):
    cessation = season.get('cessation')
    if cessation is not None:
        return pd.to_datetime(cessation)
    return pd.to_datetime(season['onset']) + pd.Timedelta(days=max(season.get('length_days', 1) - 1, 0))

def _seasons_look_duplicate(candidate, kept):
    onset_a = pd.to_datetime(candidate['onset'])
    onset_b = pd.to_datetime(kept['onset'])
    if abs((onset_a - onset_b).days) > 5:
        return False

    end_a = _season_end_for_dedup(candidate)
    end_b = _season_end_for_dedup(kept)
    overlap_start = max(onset_a, onset_b)
    overlap_end = min(end_a, end_b)
    overlap_days = max((overlap_end - overlap_start).days + 1, 0)
    shorter = max(min(candidate.get('length_days', 0), kept.get('length_days', 0)), 1)

    if overlap_days / shorter >= 0.8:
        return True
    return abs((end_a - end_b).days) <= 7

def _prefer_duplicate_season(kept, candidate):
    kept_closed = kept.get('cessation') is not None
    cand_closed = candidate.get('cessation') is not None
    if kept_closed != cand_closed:
        return candidate if cand_closed else kept

    kept_end = _season_end_for_dedup(kept)
    cand_end = _season_end_for_dedup(candidate)
    if kept_end != cand_end:
        return candidate if cand_end > kept_end else kept

    kept_length = kept.get('length_days', 0)
    cand_length = candidate.get('length_days', 0)
    return candidate if cand_length > kept_length else kept

def remove_duplicate_seasons(refined_results, verbose=True):
    deduped = {}
    for year, seasons in refined_results.items():
        unique = []
        for season in seasons:
            onset = pd.to_datetime(season['onset'])
            dup    = False
            for idx, kept in enumerate(unique):
                if _seasons_look_duplicate(season, kept):
                    preferred = _prefer_duplicate_season(kept, season)
                    if preferred is season:
                        unique[idx] = season
                        if verbose:
                            print(f"  Duplicate replaced: {onset.strftime('%Y-%m-%d')}")
                    else:
                        if verbose:
                            print(f"  Duplicate dropped: {onset.strftime('%Y-%m-%d')}")
                    dup = True
                    break
            if not dup:
                unique.append(season)
        deduped[year] = unique
    return deduped

# Annual stats helper
def compute_annual_stats(df: pd.DataFrame, year: int) -> Tuple[float, Dict[str, Any]]:
    """
    Extract full-year precip from df, compute annual total and humid test.
    Returns (annual_rain_mm, humid_info_dict).
    """
    ref_df      = df[df['date'].dt.year == year].copy()
    annual_rain = float(ref_df['precip'].fillna(0).sum())
    humid_info  = check_humid(annual_rain, ref_df)
    return round(annual_rain, 1), humid_info

# 1.5-year window fetcher
def fetch_full_year_plus_cessation(
    lat,
    lon,
    year,
    source="auto",
    extra_months=6,
    precip_source=None,
    temp_source=None,
    model=None,
    scenario=None,
    custom_station_file=None,
    custom_station_variables=None,
    custom_station_name=None,
    custom_temp_unit="c",
    custom_precip_unit="mm",
    ee_project_id=None,
    workers: int = 1,
):
    force      = None if source == "auto" else source
    start_date = f"{year}-01-01"
    end_date   = f"{year + 1}-06-30"
    print(f"  Fetching {start_date} to {end_date} ...")
    df = get_climate_data(
        lat,
        lon,
        start_date,
        end_date,
        force_source=force,
        precip_source=precip_source,
        temp_source=temp_source,
        model=model,
        scenario=scenario,
        custom_station_file=custom_station_file,
        custom_station_variables=custom_station_variables,
        custom_station_name=custom_station_name,
        custom_temp_unit=custom_temp_unit,
        custom_precip_unit=custom_precip_unit,
        ee_project_id=ee_project_id,
        workers=workers,
    )
    df = add_et0(df, lat)
    return df.sort_values('date').reset_index(drop=True)


def fetch_master_range_with_tail(
    lat,
    lon,
    start_year,
    end_year,
    source="auto",
    extra_months=6,
    precip_source=None,
    temp_source=None,
    model=None,
    scenario=None,
    custom_station_file=None,
    custom_station_variables=None,
    custom_station_name=None,
    custom_temp_unit="c",
    custom_precip_unit="mm",
    ee_project_id=None,
    workers: int = 1,
):
    force = None if source == "auto" else source
    start_date = f"{start_year}-01-01"
    tail_end_dt = (date(end_year, 12, 31) + pd.DateOffset(months=extra_months)).date()
    end_date = tail_end_dt.strftime("%Y-%m-%d")
    print(f"  Fetching master fallback window {start_date} to {end_date} ...")
    df = get_climate_data(
        lat,
        lon,
        start_date,
        end_date,
        force_source=force,
        precip_source=precip_source,
        temp_source=temp_source,
        model=model,
        scenario=scenario,
        custom_station_file=custom_station_file,
        custom_station_variables=custom_station_variables,
        custom_station_name=custom_station_name,
        custom_temp_unit=custom_temp_unit,
        custom_precip_unit=custom_precip_unit,
        ee_project_id=ee_project_id,
        workers=workers,
    )
    df = add_et0(df, lat)
    return df.sort_values("date").reset_index(drop=True)


def analyze_years_fixed_on_prefetched_df(
    df: pd.DataFrame,
    fixed_seasons: List[Dict],
    start_year: int,
    end_year: int,
) -> Tuple[Dict[int, List[Dict]], Dict[int, Dict]]:
    seasons_dict: Dict[int, List[Dict]] = {y: [] for y in range(start_year, end_year + 1)}
    annual_dict: Dict[int, Dict] = {}

    for year in range(start_year, end_year + 1):
        print(f"\nFixed-season year {year} | using prefetched master window")
        yr_df = df[df['date'].dt.year == year]
        if yr_df.empty:
            annual_dict[year] = {}
            continue

        annual_rain, humid_info = compute_annual_stats(df, year)
        annual_dict[year] = {
            'annual_rain_mm': annual_rain,
            'is_humid': humid_info['is_humid'],
            'low_rain_months': humid_info['low_rain_months'],
            'result_str': humid_info['result_str'],
        }
        print(f"  Annual rainfall={annual_rain} mm | {humid_info['result_str']}")

        for sd in fixed_seasons:
            (o_m, o_d) = sd["onset_md"]
            (c_m, c_d) = sd["cessation_md"]
            cess_year = year + 1 if (c_m, c_d) < (o_m, o_d) else year
            onset_date = date(year, o_m, o_d)
            cessation_date = date(cess_year, c_m, c_d)
            length_days = (cessation_date - onset_date).days + 1
            window_df = (
                df[
                    (df['date'] >= pd.Timestamp(onset_date)) &
                    (df['date'] <= pd.Timestamp(cessation_date))
                ]
                .copy()
                .reset_index(drop=True)
            )
            stats = compute_season_stats(df, onset_date, cessation_date)
            eto_seasons, eto_detection_note = run_eto_in_window(
                df,
                onset_date,
                cessation_date,
                return_metadata=True,
            )
            if eto_seasons:
                print(
                    f"  Fixed window: {onset_date.strftime('%Y-%m-%d')} → "
                    f"{cessation_date.strftime('%Y-%m-%d')} | {length_days}d | "
                    f"ETO sub-seasons={len(eto_seasons)}"
                )
            else:
                print(
                    f"  Fixed window: {onset_date.strftime('%Y-%m-%d')} → "
                    f"{cessation_date.strftime('%Y-%m-%d')} | {length_days}d | "
                    f"ETO: {eto_detection_note or 'none detected'}"
                )
            seasons_dict[year].append(
                dict(
                    onset=pd.Timestamp(onset_date),
                    cessation=pd.Timestamp(cessation_date),
                    length_days=length_days,
                    regime="fixed",
                    annual_rain_mm=annual_dict[year].get('annual_rain_mm'),
                    params_used="fixed-season",
                    eto_seasons=eto_seasons,
                    eto_detection_note=eto_detection_note,
                    source_df=df,
                    window_df=window_df,
                    **stats,
                )
            )
    return seasons_dict, annual_dict


def analyze_years_auto_on_prefetched_df(
    df: pd.DataFrame,
    lat: float,
    start_year: int,
    end_year: int,
) -> Tuple[Dict[int, List[Dict]], Dict[int, Dict]]:
    seasons_dict: Dict[int, List[Dict]] = {}
    annual_dict: Dict[int, Dict] = {}

    for ref_year in range(start_year, end_year + 1):
        print(f"\nAnalyzing ref year {ref_year}")
        win_start = pd.Timestamp(f"{ref_year}-01-01")
        win_end = pd.Timestamp(f"{ref_year + 1}-06-30")
        df_window = (
            df[(df['date'] >= win_start) & (df['date'] <= win_end)]
            .copy()
            .reset_index(drop=True)
        )
        try:
            if df_window.empty:
                print(f"  Retrieved 0 days for {ref_year}")
                seasons_dict[ref_year] = []
                annual_dict[ref_year] = {
                    'error': 'No climate data returned for season detection window.'
                }
                continue
            print(f"  Retrieved {len(df_window)} days")

            annual_rain, humid_info = compute_annual_stats(df_window, ref_year)
            annual_dict[ref_year] = {
                'annual_rain_mm': annual_rain,
                'is_humid': humid_info['is_humid'],
                'low_rain_months': humid_info['low_rain_months'],
                'result_str': humid_info['result_str'],
            }
            print(f"  Annual rainfall={annual_rain} mm | {humid_info['result_str']}")

            seasons = detect_onset_cessation(df_window)
            if not seasons:
                print(f"  No seasons detected for {ref_year}")
            else:
                for idx, s in enumerate(seasons, 1):
                    onset = pd.to_datetime(s['onset']).strftime('%Y-%m-%d')
                    cess = (
                        pd.to_datetime(s['cessation']).strftime('%Y-%m-%d')
                        if s['cessation'] else f"→{df_window['date'].iloc[-1].strftime('%Y-%m-%d')}"
                    )
                    print(
                        f"  Season {idx}: {onset} → {cess} | "
                        f"{s['regime']} | {s['length_days']}d | "
                        f"rain={s.get('total_rainfall_mm')} mm | "
                        f"rainy={s.get('rainy_days')}d | "
                        f"dry={s.get('dry_days')}d | "
                        f"dry_spells={s.get('dry_spells')}"
                    )
            seasons_dict[ref_year] = seasons
        except ValueError as e:
            print(f"  ⚠ Perhumid error for {ref_year}: {e}")
            seasons_dict[ref_year] = []
            annual_dict[ref_year] = {}
        except Exception as e:
            print(f"  ✗ Error analyzing {ref_year}: {e}")
            seasons_dict[ref_year] = []
            annual_dict[ref_year] = {'error': str(e)}

    temp = reassign_spillover_seasons(
        seasons_dict,
        lat=lat,
        start_year=start_year,
        end_year=end_year,
    )
    final = remove_duplicate_seasons(temp)
    final_annual = {y: annual_dict.get(y, {}) for y in range(start_year, end_year + 1)}
    return final, final_annual

# Multi-year orchestrator — automatic detection
def fetch_and_analyze_years(
    lat, lon, start_year, end_year, extra_months=6, source="auto",
    precip_source=None, temp_source=None,
    model=None, scenario=None,
    custom_station_file=None,
    custom_station_variables=None,
    custom_station_name=None,
    custom_temp_unit="c",
    custom_precip_unit="mm",
    ee_project_id=None,
    workers: int = 1,
) -> Tuple[Dict[int, List[Dict]], Dict[int, Dict]]:
    """
    Returns
    -------
    seasons_dict : {year: [season_dict, ...]}
    annual_dict  : {year: {annual_rain_mm, is_humid, low_rain_months, result_str}}
    """
    seasons_dict : Dict[int, List[Dict]] = {}
    annual_dict  : Dict[int, Dict]       = {}
    cache_note = build_historical_cache_note(source)
    if cache_note:
        print(cache_note)

    for ref_year in range(start_year, end_year + 1):
        print(f"\nAnalyzing ref year {ref_year}")
        try:
            df_window = fetch_full_year_plus_cessation(
                lat, lon, ref_year, source=source, extra_months=extra_months,
                precip_source=precip_source, temp_source=temp_source,
                model=model, scenario=scenario,
                custom_station_file=custom_station_file,
                custom_station_variables=custom_station_variables,
                custom_station_name=custom_station_name,
                custom_temp_unit=custom_temp_unit,
                custom_precip_unit=custom_precip_unit,
                ee_project_id=ee_project_id,
                workers=workers,
            )
            if df_window is None or df_window.empty:
                print(f"  Retrieved 0 days for {ref_year}")
                seasons_dict[ref_year] = []
                annual_dict[ref_year]  = {
                    'error': 'No climate data returned for season detection window.'
                }
                continue
            print(f"  Retrieved {len(df_window)} days")

            # Annual stats (reference year only)
            annual_rain, humid_info = compute_annual_stats(df_window, ref_year)
            annual_dict[ref_year]   = {
                'annual_rain_mm':    annual_rain,
                'is_humid':          humid_info['is_humid'],
                'low_rain_months':   humid_info['low_rain_months'],
                'result_str':        humid_info['result_str'],
            }
            print(f"  Annual rainfall={annual_rain} mm | {humid_info['result_str']}")

            seasons = detect_onset_cessation(df_window)
            if not seasons:
                print(f"  No seasons detected for {ref_year}")
            else:
                for idx, s in enumerate(seasons, 1):
                    onset = pd.to_datetime(s['onset']).strftime('%Y-%m-%d')
                    cess  = (pd.to_datetime(s['cessation']).strftime('%Y-%m-%d')
                             if s['cessation'] else f"→{df_window['date'].iloc[-1].strftime('%Y-%m-%d')}")
                    print(
                        f"  Season {idx}: {onset} → {cess} | "
                        f"{s['regime']} | {s['length_days']}d | "
                        f"rain={s.get('total_rainfall_mm')} mm | "
                        f"rainy={s.get('rainy_days')}d | "
                        f"dry={s.get('dry_days')}d | "
                        f"dry_spells={s.get('dry_spells')}"
                    )
            seasons_dict[ref_year] = seasons
        except ValueError as e:
            print(f"  ⚠ Perhumid error for {ref_year}: {e}")
            seasons_dict[ref_year] = []
            annual_dict[ref_year]  = {}
        except Exception as e:
            print(f"  ✗ Error analyzing {ref_year}: {e}")
            seasons_dict[ref_year] = []
            annual_dict[ref_year]  = {
                'error': str(e),
            }
    temp    = reassign_spillover_seasons(seasons_dict, lat=lat,
                                         start_year=start_year, end_year=end_year)
    final   = remove_duplicate_seasons(temp)
    # Preserve annual_dict for any years that were filtered
    final_annual = {y: annual_dict.get(y, {}) for y in range(start_year, end_year + 1)}
    return final, final_annual

# Multi-year orchestrator — fixed season
def fixed_windows_for_year(
    year: int, definitions: List[Dict], onset_range: Optional[Tuple[date, date]] = None
) -> List[Tuple[int, date, date]]:
    """Resolve fixed dates and retain each definition's original one-based slot."""
    windows = []
    for slot, definition in enumerate(definitions, 1):
        start_md, end_md = definition["onset_md"], definition["cessation_md"]
        try:
            # Check calendar syntax even for windows outside the requested range.
            date(2000, *start_md)
            date(2000, *end_md)
            if onset_range is not None:
                first, last = onset_range
                start_key = (year, *start_md)
                first_key = (first.year, first.month, first.day)
                last_key = (last.year, last.month, last.day)
                if not first_key <= start_key <= last_key:
                    continue
            start = date(year, *start_md)
            end = date(year + (end_md < start_md), *end_md)
        except ValueError as exc:
            if onset_range is not None:
                raise ValueError(f"Invalid fixed season in {year}: {exc}") from exc
            print(f"  [WARNING] Invalid date: {exc}")
            continue
        windows.append((slot, start, end))
    return windows


def fetch_and_analyze_years_fixed(
    lat          : float,
    lon          : float,
    fixed_seasons: List[Dict],
    start_year   : int,
    end_year     : int,
    source       : str = "auto",
    precip_source: Optional[str] = None,
    temp_source  : Optional[str] = None,
    model        : Optional[str] = None,
    scenario     : Optional[str] = None,
    prefetch_pad_days: int = 0,
    custom_station_file: Optional[str] = None,
    custom_station_variables: Optional[List[str]] = None,
    custom_station_name: Optional[str] = None,
    custom_temp_unit: str = "c",
    custom_precip_unit: str = "mm",
    ee_project_id: Optional[str] = None,
    emit_fetch_errors: bool = True,
    workers: int = 1,
    windows_by_year: Optional[Dict[int, List[Tuple[int, date, date]]]] = None,
) -> Tuple[Dict[int, List[Dict]], Dict[int, Dict]]:
    """
    Apply fixed season windows to every year. Hazards can supply selected
    (definition number, onset, cessation) tuples by year to fetch only their
    required daily windows plus spin-up. Annual summaries apply to year mode.
    Fetches climate data via --source, computes:
      • Per-season rainfall statistics (fixed window)
      • ETO-based onset/cessation analysis WITHIN the fixed window
      • Annual total rainfall and humid test
    Returns
    -------
    seasons_dict : {year: [season_dict, ...]}
    annual_dict  : {year: {annual_rain_mm, is_humid, low_rain_months, result_str}}
    """
    seasons_dict : Dict[int, List[Dict]] = {y: [] for y in range(start_year, end_year + 1)}
    annual_dict  : Dict[int, Dict]       = {}
    force = None if source == "auto" else source
    cache_note = build_historical_cache_note(source)
    if cache_note:
        print(cache_note)

    for year in range(start_year, end_year + 1):
        # Resolve all season dates for this year
        resolved = (fixed_windows_for_year(year, fixed_seasons) if windows_by_year is None
                    else windows_by_year[year])
        if not resolved:
            annual_dict[year] = {}
            continue

        print(f"\nFixed-season year {year} | source={source}")
        # Batch this year's selected windows, including spin-up and cross-year tails.
        earliest_prefetch_start = min(
            onset_date - timedelta(days=max(prefetch_pad_days, 0))
            for _, onset_date, _ in resolved
        )
        fetch_start = earliest_prefetch_start.strftime("%Y-%m-%d")
        last_day = max(cessation for _, _, cessation in resolved)
        if windows_by_year is None:  # Year-based season reports also use calendar-year statistics.
            last_day = max(date(year, 12, 31), last_day)
        fetch_end = last_day.isoformat()
        print(f"  Fetching {fetch_start} to {fetch_end} ...")

        fetch_error = None
        try:
            df = get_climate_data(
                lat,
                lon,
                fetch_start,
                fetch_end,
                force_source=force,
                precip_source=precip_source,
                temp_source=temp_source,
                model=model,
                scenario=scenario,
                custom_station_file=custom_station_file,
                custom_station_variables=custom_station_variables,
                custom_station_name=custom_station_name,
                custom_temp_unit=custom_temp_unit,
                custom_precip_unit=custom_precip_unit,
                ee_project_id=ee_project_id,
                workers=workers,
            )
            if windows_by_year is not None:
                # A truncated season or spin-up would undercount hazards.
                dates = pd.DatetimeIndex(df["date"])
                for _, onset, cessation in resolved:
                    first_day = onset - timedelta(days=max(prefetch_pad_days, 0))
                    expected = pd.date_range(first_day, cessation)
                    observed = dates[(dates >= expected[0]) & (dates <= expected[-1])]
                    if len(observed) != len(expected) or not expected.isin(observed).all():
                        raise ValueError(
                            f"Expected one daily record per day for fixed season "
                            f"{onset}..{cessation}, including spin-up from {first_day}."
                        )
            df = add_et0(df, lat)
            print(f"  Retrieved {len(df)} days")
        except Exception as exc:
            fetch_error = str(exc)
            if emit_fetch_errors:
                print(f"  ✗ Data fetch failed: {exc} — stats will be n/a")
            df = None

        # Annual stats (calendar year only)
        if windows_by_year is None and df is not None and not df.empty:
            annual_rain, humid_info = compute_annual_stats(df, year)
            annual_dict[year] = {
                'annual_rain_mm':  annual_rain,
                'is_humid':        humid_info['is_humid'],
                'low_rain_months': humid_info['low_rain_months'],
                'result_str':      humid_info['result_str'],
                'fetch_error':     fetch_error,
            }
            print(f"  Annual rainfall={annual_rain} mm | {humid_info['result_str']}")
        else:
            annual_dict[year] = {'fetch_error': fetch_error}

        # Build each fixed season
        for slot, onset_date, cessation_date in resolved:
            length_days = (cessation_date - onset_date).days + 1
            cross_note  = " (year-crossing)" if cessation_date.year != year else ""
            window_df = None

            # Fixed-window rainfall stats
            if df is not None and not df.empty:
                stats = compute_season_stats(df, onset_date, cessation_date)
                window_df = (
                    df[
                        (df['date'] >= pd.Timestamp(onset_date)) &
                        (df['date'] <= pd.Timestamp(cessation_date))
                    ]
                    .copy()
                    .reset_index(drop=True)
                )
            else:
                stats = dict(total_rainfall_mm=None, rainy_days=None,
                             dry_days=None, dry_spells=None)

            # Season analysis within the fixed window
            if df is not None and not df.empty:
                print(f"  Running Season analysis within "
                      f"{onset_date.strftime('%Y-%m-%d')} → "
                      f"{cessation_date.strftime('%Y-%m-%d')}{cross_note} ...")
                eto_seasons, eto_detection_note = run_eto_in_window(
                    df,
                    onset_date,
                    cessation_date,
                    return_metadata=True,
                )
            else:
                eto_seasons = []
                eto_detection_note = "Climate data unavailable for ETO sub-season detection."
                if emit_fetch_errors:
                    print(
                        f"  Fixed window {onset_date.strftime('%Y-%m-%d')} → "
                        f"{cessation_date.strftime('%Y-%m-%d')}{cross_note} unavailable: "
                        "climate data fetch failed."
                    )

            if eto_seasons:
                for k, es in enumerate(eto_seasons, 1):
                    e_on  = pd.to_datetime(es['onset']).strftime('%Y-%m-%d')
                    e_off = (pd.to_datetime(es['cessation']).strftime('%Y-%m-%d')
                             if es['cessation'] else 'open')
                    print(
                        f"    ETO sub-season {k}: {e_on} → {e_off} | "
                        f"{es['regime']} | {es['length_days']}d | "
                        f"rain={es.get('total_rainfall_mm')} mm | "
                        f"rainy={es.get('rainy_days')}d | "
                        f"dry={es.get('dry_days')}d | "
                        f"dry_spells={es.get('dry_spells')}"
                    )
            else:
                if df is not None and not df.empty:
                    print(f"    ETO: {eto_detection_note or 'no sub-season detected within window'}")

            season_dict = dict(
                onset          = pd.Timestamp(onset_date),
                cessation      = pd.Timestamp(cessation_date),
                length_days    = length_days,
                regime         = "fixed",
                annual_rain_mm = annual_dict[year].get('annual_rain_mm'),
                params_used    = "fixed-season",
                eto_seasons    = eto_seasons,
                eto_detection_note = eto_detection_note,
                fetch_error    = fetch_error,
                source_df      = df,
                window_df      = window_df,
                **stats,
            )
            if windows_by_year is not None:
                season_dict["season_number"] = slot
            seasons_dict[year].append(season_dict)
            if df is not None and not df.empty:
                print(
                    f"  Fixed window: "
                    f"{onset_date.strftime('%Y-%m-%d')} → "
                    f"{cessation_date.strftime('%Y-%m-%d')}{cross_note} | "
                    f"{length_days}d | "
                    f"rain={stats['total_rainfall_mm']} mm | "
                    f"rainy={stats['rainy_days']}d | "
                    f"dry={stats['dry_days']}d | "
                    f"dry_spells={stats['dry_spells']}"
                )
    return seasons_dict, annual_dict

# Summary printer
def _fmt(v, suffix=""): return f"{v}{suffix}" if v is not None else "n/a"

def _derive_year_regime_from_seasons(seasons):
    if not seasons:
        return "none"
    if len(seasons) == 1:
        return str(seasons[0].get("regime", "unimodal"))
    if len(seasons) == 2:
        return "bimodal"
    return "erratic"


def _summarize_livestock_thi(
    df: Optional[pd.DataFrame],
    *,
    thi_profile: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    if df is None or df.empty or "date" not in df.columns or "humidity" not in df.columns:
        return None
    thi_input = df.copy()
    for col in ("tmax", "tmin"):
        if col in thi_input.columns:
            series = pd.to_numeric(thi_input[col], errors="coerce")
            if series.dropna().mean() > 100:
                thi_input[col] = series - 273.15
            else:
                thi_input[col] = series
    try:
        thi_df = compute_daily_thi(
            thi_input,
            date_col="date",
            humidity_col="humidity",
            thresholds=(thi_profile or {}).get("thresholds"),
            livestock_type=(thi_profile or {}).get("livestock_type", DEFAULT_LIVESTOCK_TYPE),
            climate_profile=(thi_profile or {}).get("climate_profile_applied", DEFAULT_LIVESTOCK_CLIMATE_PROFILE),
            elevation_m=(thi_profile or {}).get("elevation_m"),
        )
    except ValueError:
        return None
    if "thi" not in thi_df.columns or thi_df["thi"].notna().sum() == 0:
        return None
    counts = thi_df["thi_class"].value_counts(dropna=True)
    method = describe_thi_method()
    return {
        "livestock_type": (thi_profile or {}).get("livestock_type", DEFAULT_LIVESTOCK_TYPE),
        "livestock_label": (thi_profile or {}).get("label", "Cattle (dairy)"),
        "climate_profile": (thi_profile or {}).get("climate_profile_applied", DEFAULT_LIVESTOCK_CLIMATE_PROFILE),
        "threshold_source": method.get("threshold_reference"),
        "method_note": "operational defaults | mean-temp+RH THI",
        "mean_thi": round(float(thi_df["thi"].mean()), 2),
        "max_thi": round(float(thi_df["thi"].max()), 2),
        "days_stress": int(counts.get("mild", 0) + counts.get("moderate", 0) + counts.get("severe", 0)),
        "days_mild": int(counts.get("mild", 0)),
        "days_moderate": int(counts.get("moderate", 0)),
        "days_severe": int(counts.get("severe", 0)),
    }


def _thi_profile_label(profile: Optional[Dict[str, Any]]) -> str:
    if not profile:
        return "Livestock THI"
    label = (
        profile.get("livestock_label")
        or profile.get("label")
        or profile.get("livestock_type")
        or "Livestock THI"
    )
    climate = profile.get("climate_profile") or profile.get("climate_profile_applied")
    if climate:
        return f"Livestock THI ({label}; {climate})"
    return f"Livestock THI ({label})"


def _thi_method_line(profile: Optional[Dict[str, Any]]) -> Optional[str]:
    if not profile:
        return None
    note = profile.get("method_note")
    threshold_source = profile.get("threshold_source")
    if note and threshold_source:
        return f"{note} | thresholds={threshold_source}"
    if note:
        return str(note)
    if threshold_source:
        return f"thresholds={threshold_source}"
    return None

def print_summary(
    seasons_dict : Dict[int, List[Dict]],
    annual_dict  : Dict[int, Dict],
    save_path    : Optional[str] = None,
    thi_profile: Optional[Dict[str, Any]] = None,
):
    """
    Print FINAL SEASONS SUMMARY.
    For each year:
        - Per-season block: fixed window (or auto-detected) stats
          + ETO sub-season analysis (fixed mode only)
        - Year footer: Annual total rainfall + Humid test
    Optionally saves to CSV.
    """
    print("\n" + "=" * 70)
    print("FINAL SEASONS SUMMARY")
    print("=" * 70)

    rows = []
    for year, seasons in sorted(seasons_dict.items()):
        ann       = annual_dict.get(year, {})
        ann_rain  = ann.get('annual_rain_mm')
        humid_str = ann.get('result_str')
        year_regime = _derive_year_regime_from_seasons(seasons)

        print(f"\nYear {year}: {len(seasons)} season(s) | year_regime={year_regime}")

        for i, s in enumerate(seasons, 1):
            onset = pd.to_datetime(s['onset']).strftime('%Y-%m-%d')
            cess  = (pd.to_datetime(s['cessation']).strftime('%Y-%m-%d')
                     if s.get('cessation') else 'open')
            print(
                f"\n  Season {i}: {onset} → {cess} | "
                f"{s['length_days']}d"
            )
            print(f"    Total rainfall : {_fmt(s.get('total_rainfall_mm'), ' mm')}")
            print(f"    Rainy days     : {_fmt(s.get('rainy_days'), ' days')}  (precip ≥ 1 mm)")
            print(f"    Dry days       : {_fmt(s.get('dry_days'),   ' days')}  (precip < 1 mm)")
            print(f"    Dry spells     : {_fmt(s.get('dry_spells'))}  (runs of ≥ 7 consecutive dry days)")
            heat = _summarize_livestock_thi(s.get("source_df"), thi_profile=thi_profile)
            if heat:
                print(
                    f"    {_thi_profile_label(heat)} : "
                    f"mean_thi={heat.get('mean_thi')} | "
                    f"max_thi={heat.get('max_thi')} | "
                    f"stress_days={heat.get('days_stress')} | "
                    f"mild={heat.get('days_mild')} | "
                    f"moderate={heat.get('days_moderate')} | "
                    f"severe={heat.get('days_severe')}"
                )
                note = _thi_method_line(heat)
                if note:
                    print(f"                    note: {note}")

            # ETO sub-season analysis (fixed mode only)
            eto_seasons = s.get('eto_seasons')
            if eto_seasons is not None:
                print(f"    {'─' * 50}")
                print(f"    Season analysis within fixed window:")
                if not eto_seasons:
                    print(f"      No ETO-based season detected within window")
                else:
                    for j, es in enumerate(eto_seasons, 1):
                        e_on  = pd.to_datetime(es['onset']).strftime('%Y-%m-%d')
                        e_off = (pd.to_datetime(es['cessation']).strftime('%Y-%m-%d')
                                 if es.get('cessation') else 'open')
                        print(
                            f"      ETO sub-season {j}: {e_on} → {e_off} | "
                            f"{es['regime']} | {es['length_days']}d"
                        )
                        print(f"        Total rainfall : {_fmt(es.get('total_rainfall_mm'), ' mm')}")
                        print(f"        Rainy days     : {_fmt(es.get('rainy_days'), ' days')}  (precip ≥ 1 mm)")
                        print(f"        Dry days       : {_fmt(es.get('dry_days'),   ' days')}  (precip < 1 mm)")
                        print(f"        Dry spells     : {_fmt(es.get('dry_spells'))}  (runs of ≥ 7 consecutive dry days)")
                        sub_df = s.get("source_df")
                        if sub_df is not None and not sub_df.empty:
                            mask = (
                                (pd.to_datetime(sub_df["date"]) >= pd.to_datetime(es["onset"]))
                                & (pd.to_datetime(sub_df["date"]) <= pd.to_datetime(es["cessation"]))
                            )
                            sub_heat = _summarize_livestock_thi(sub_df.loc[mask].copy(), thi_profile=thi_profile)
                            if sub_heat:
                                print(
                                    f"        {_thi_profile_label(sub_heat)} : "
                                    f"mean_thi={sub_heat.get('mean_thi')} | "
                                    f"max_thi={sub_heat.get('max_thi')} | "
                                    f"stress_days={sub_heat.get('days_stress')}"
                                )
                                note = _thi_method_line(sub_heat)
                                if note:
                                    print(f"                            note: {note}")
            # CSV row
            eto_summary = "; ".join(
                f"{pd.to_datetime(es['onset']).strftime('%Y-%m-%d')}"
                f"→{pd.to_datetime(es['cessation']).strftime('%Y-%m-%d') if es.get('cessation') else 'open'}"
                f" ({es['length_days']}d,{es['regime']})"
                for es in (eto_seasons or [])
            ) or ("n/a" if eto_seasons is not None else "")
            rows.append({
                'year':                year,
                'year_regime':         year_regime,
                'season_number':       i,
                'onset':               onset,
                'cessation':           cess,
                'regime':              s['regime'],
                'length_days':         s['length_days'],
                'total_rainfall_mm':   s.get('total_rainfall_mm'),
                'rainy_days':          s.get('rainy_days'),
                'dry_days':            s.get('dry_days'),
                'dry_spells':          s.get('dry_spells'),
                'annual_rain_mm':      ann_rain,
                'humid_result':        humid_str,
                'livestock_type':      (heat or {}).get('livestock_type'),
                'livestock_climate_profile': (heat or {}).get('climate_profile'),
                'mean_thi':            (heat or {}).get('mean_thi'),
                'max_thi':             (heat or {}).get('max_thi'),
                'thi_stress_days':     (heat or {}).get('days_stress'),
                'eto_seasons_summary': eto_summary if eto_summary else "",
                'params_used':         s.get('params_used', ''),
            })
        print(f"\n  {'─' * 48}")
        print(f"  Annual total rainfall : {_fmt(ann_rain, ' mm')}")
        print(f"  Humid test            : {humid_str if humid_str else 'n/a'}")

    if save_path and rows:
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(save_path, index=False)
        print(f"\n{'=' * 70}")
        print(f"✓ SAVED: {save_path}")

# CLI
def main() -> int:
    parser = argparse.ArgumentParser(
        description='Season analysis — auto, paired, or legacy historical source presets',
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument('--location',     required=True,
                        help='Coordinates as "lat,lon"  e.g. "-1.286,36.817"')
    parser.add_argument('--source',
                        choices=['era_5', 'era5_land', 'agera_5', 'agera5', 'chirps+chirts', 'chirps_v2+chirts', 'paired', 'auto'],
                        default='auto',
                        help=(
                            "Data source — used in both automatic and fixed-season modes.\n"
                            "  era5_land       -- ERA5-Land (agera_5 is a deprecated alias)\n"
                            "  era_5         -- ERA5 reanalysis\n"
                            "  chirps_v2+chirts -- CHIRPS v2 precipitation + CHIRTS temperature\n"
                            "  paired        -- explicit precip+temp pairing via --precip-source and --temp-source\n"
                            "  auto          -- tries chirps_v3_daily_rnl + era5_land -> era5_land -> era_5 -> chirps_v3_daily_rnl+chirts_era5  [default]\n"
                            "Default historical daily path: chirps_v3_daily_rnl + era5_land.\n"
                            "Cold-cache GEE/Xee historical runs can take noticeably longer than warm-cache reruns.\n"
                            "Recommended direct single-source fallback: era5_land."
                        ))
    parser.add_argument('--precip-source', default=None,
                        help='Optional paired precipitation source, e.g. tamsat, chirps_v3_daily_rnl, chirps_v2, or imerg')
    parser.add_argument('--temp-source', default=None,
                        help='Optional paired temperature source, e.g. era5_land or era_5')
    parser.add_argument('--start-year',   type=int, required=True)
    parser.add_argument('--end-year',     type=int, required=True)
    parser.add_argument('--extra-months', type=int, default=6,
                        help='Extra months beyond Dec for late cessations (auto mode, default: 6)')
    parser.add_argument(
        '--workers', type=int, default=1,
        help='Bounded historical GEE/Xee worker count for chunked fetches.',
    )
    parser.add_argument('--custom-station-file', default=None,
                        help='Optional custom station CSV/JSON used to override historical variables by date.')
    parser.add_argument('--custom-station-vars', default=None,
                        help='Comma-separated station override vars, e.g. precipitation,max_temperature,min_temperature')
    parser.add_argument('--custom-station-name', default=None,
                        help='Optional station name label for custom station input.')
    parser.add_argument('--custom-temp-unit', choices=['c', 'f', 'k'],
                        default='c',
                        help='Temperature unit in custom station file (default: c)')
    parser.add_argument('--custom-precip-unit', choices=['mm', 'inch', 'tenth_mm'],
                        default='mm',
                        help='Precipitation unit in custom station file (default: mm)')
    parser.add_argument('--livestock-type',
                        choices=list_thi_livestock_profiles(),
                        default=DEFAULT_LIVESTOCK_TYPE,
                        help='Livestock THI profile for optional humidity-backed heat-stress summaries.')
    parser.add_argument('--livestock-climate-profile',
                        choices=['auto', 'temperate', 'tropical'],
                        default=DEFAULT_LIVESTOCK_CLIMATE_PROFILE,
                        help='THI climate context. auto uses latitude plus highland elevation when available.')
    parser.add_argument('--livestock-elevation-override-m', '--livestock-elevation-m',
                        dest='livestock_elevation_override_m', type=float, default=None,
                        help='Optional site elevation override, meters above sea level, for THI climate-context selection.')
    parser.add_argument('--output-dir',   default='.',
                        help='Directory for CSV output (default: current dir)')
    parser.add_argument('--no-save',      action='store_true',
                        help='Skip saving the seasons CSV')
    parser.add_argument('--crop', default=None,
                        help='Optional crop name for crop-calendar fallback, e.g. maize or rice')
    parser.add_argument('--calendar-source', choices=['ggcmi'], default=None,
                        help='Optional crop-calendar preset source. Currently: ggcmi')
    parser.add_argument('--calendar-system', choices=list(CALENDAR_SYSTEM_CHOICES),
                        default='rf',
                        help="Crop-calendar management system for presets: rf, ir, or both (default: rf)")
    parser.add_argument(
        '--fixed-season',
        default=None,
        metavar='MM-DD:MM-DD[,MM-DD:MM-DD]',
        help=(
            "Force fixed calendar season windows.\n"
            "Climate data is still fetched via --source for statistics\n"
            "and ETO-based onset/cessation analysis within each window.\n\n"
            "Format : one or two 'onset:cessation' tokens as MM-DD:MM-DD,\n"
            "         separated by a comma for two seasons.\n\n"
            "Examples:\n"
            "  Single season : --fixed-season '03-01:05-31'\n"
            "  Two seasons   : --fixed-season '03-01:05-31,10-01:12-15'\n"
            "  Year-crossing : --fixed-season '11-01:02-28'\n\n"
            "Year-crossing windows are handled automatically."
        ),
    )
    args = parser.parse_args()

    try:
        lat, lon = map(float, args.location.split(','))
    except ValueError:
        print("Error: --location must be in 'lat,lon' format.")
        sys.exit(1)
    try:
        thi_profile = resolve_thi_profile(
            livestock_type=args.livestock_type,
            climate_profile=args.livestock_climate_profile,
            lat=lat,
            lon=lon,
            elevation_m=args.livestock_elevation_override_m,
            auto_fetch_elevation=True,
        )
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1
    requested_calendar_preset = None
    auto_fallback_applied = False
    total_detected = 0
    if args.crop or args.calendar_source:
        try:
            if not (args.crop and args.calendar_source):
                raise ValueError("Provide both --crop and --calendar-source together.")
            requested_calendar_preset = resolve_calendar_preset(
                lat,
                lon,
                args.crop,
                system=args.calendar_system,
            )
        except ValueError as exc:
            print(f"Error: {exc}")
            return 1
    if args.fixed_season:
        # Fixed-season path 
        print(
            f"Fixed-season mode | {lat:.4f}N, {lon:.4f}E | "
            f"{args.start_year}–{args.end_year} | source={args.source}"
        )
        try:
            fixed_defs = parse_fixed_seasons(args.fixed_season)
        except ValueError as exc:
            print(f"Error parsing --fixed-season: {exc}")
            return 1
        print(f"\nParsed {len(fixed_defs)} fixed season window(s):")
        for fd in fixed_defs:
            (o_m, o_d), (c_m, c_d) = fd["onset_md"], fd["cessation_md"]
            cross = " (year-crossing)" if (c_m, c_d) < (o_m, o_d) else ""
            print(f"  {o_m:02d}-{o_d:02d} → {c_m:02d}-{c_d:02d}{cross}")

        seasons_dict, annual_dict = fetch_and_analyze_years_fixed(
            lat, lon,
            fixed_seasons=fixed_defs,
            start_year=args.start_year,
            end_year=args.end_year,
            source=args.source,
            precip_source=args.precip_source,
            temp_source=args.temp_source,
            custom_station_file=args.custom_station_file,
            custom_station_variables=(
                [token.strip() for token in args.custom_station_vars.split(',') if token.strip()]
                if args.custom_station_vars else None
            ),
            custom_station_name=args.custom_station_name,
            custom_temp_unit=args.custom_temp_unit,
            custom_precip_unit=args.custom_precip_unit,
            workers=args.workers,
        )
    else:
        # Automatic detection path 
        print(f"Analyzing {lat:.4f}N, {lon:.4f}E | "
              f"{args.start_year}–{args.end_year} | source={args.source}")
        if requested_calendar_preset:
            master_df = fetch_master_range_with_tail(
                lat,
                lon,
                start_year=args.start_year,
                end_year=args.end_year,
                source=args.source,
                extra_months=args.extra_months,
                precip_source=args.precip_source,
                temp_source=args.temp_source,
                custom_station_file=args.custom_station_file,
                custom_station_variables=(
                    [token.strip() for token in args.custom_station_vars.split(',') if token.strip()]
                    if args.custom_station_vars else None
                ),
                custom_station_name=args.custom_station_name,
                custom_temp_unit=args.custom_temp_unit,
                custom_precip_unit=args.custom_precip_unit,
                workers=args.workers,
            )
            seasons_dict, annual_dict = analyze_years_auto_on_prefetched_df(
                master_df,
                lat,
                start_year=args.start_year,
                end_year=args.end_year,
            )
            total_detected = sum(len(v or []) for v in seasons_dict.values())
            if total_detected == 0:
                print(
                    "Auto detection returned no usable seasons. "
                    f"Applying {requested_calendar_preset['calendar_source']} preset "
                    f"for crop={requested_calendar_preset['crop_name']} "
                    f"system={requested_calendar_preset['calendar_system']} "
                    f"-> {requested_calendar_preset['fixed_season']}"
                )
                fixed_defs = parse_fixed_seasons(requested_calendar_preset['fixed_season'])
                seasons_dict, annual_dict = analyze_years_fixed_on_prefetched_df(
                    master_df,
                    fixed_defs,
                    start_year=args.start_year,
                    end_year=args.end_year,
                )
                auto_fallback_applied = True
        else:
            seasons_dict, annual_dict = fetch_and_analyze_years(
                lat, lon,
                start_year=args.start_year,
                end_year=args.end_year,
                extra_months=args.extra_months,
                source=args.source,
                precip_source=args.precip_source,
                temp_source=args.temp_source,
                custom_station_file=args.custom_station_file,
                custom_station_variables=(
                    [token.strip() for token in args.custom_station_vars.split(',') if token.strip()]
                    if args.custom_station_vars else None
                ),
                custom_station_name=args.custom_station_name,
                custom_temp_unit=args.custom_temp_unit,
                custom_precip_unit=args.custom_precip_unit,
                workers=args.workers,
            )
    # Save & print 
    save_path = None
    if not args.no_save:
        mode     = "fixed" if (args.fixed_season or auto_fallback_applied) else args.source
        filename = (f"seasons_{lat:.4f}_{lon:.4f}_"
                    f"{args.start_year}_{args.end_year}_{mode}.csv")
        save_path = str(Path(args.output_dir) / filename)
    print_summary(seasons_dict, annual_dict, save_path=save_path, thi_profile=thi_profile)
    print("\nAnalysis complete!")
    return 0

if __name__ == '__main__':
    sys.exit(main())

# Automatic detection:
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2018 --end-year 2020 --source era_5
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2018 --end-year 2020 --source era5_land
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2015 --end-year 2016 --source chirps_v2+chirts
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2015 --end-year 2020 --source era5_land --output-dir ./results

# Fixed season:
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2015 --end-year 2022 --fixed-season "03-01:05-31" --source era_5

# Fixed two seasons:
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2015 --end-year 2022 --fixed-season "03-01:05-31,10-01:12-15" --source era5_land

# Fixed year-crossing season:
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2015 --end-year 2022 --fixed-season "11-01:02-28" --source chirps_v2+chirts

# Fixed season, auto source selection, no CSV:
# python climate_toolkit/season_analysis/seasons.py --location="-1.286,36.817" --start-year 2018 --end-year 2022 --fixed-season "04-15:07-10" --source auto --no-save
