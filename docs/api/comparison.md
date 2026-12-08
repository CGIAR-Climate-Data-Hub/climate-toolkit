# Comparison & validation

## Compare gridded sources

Available as `climate_toolkit.compare_climate_sources`.

Supply a list of sources, a location and a common date window. The result maps each source to its daily DataFrame, which you can pass to `print_report` to compare the series.

::: climate_toolkit.compare_datasets.compare_datasets.compare_sources

## Download station data

Available as `climate_toolkit.download_station_data`.

Supply coordinates, dates and a station source. Use `selection_mode="list"` to inspect the ranked candidates. Automatic or specified selection returns daily observations. Public NOAA station archives are accessible without Earth Engine credentials.

::: climate_toolkit.weather_station.download.download_station_data

## Validate grids against stations

Available as `climate_toolkit.compare_station_to_grids`.

Specify a station source and the historical products in `grid_sources`. The comparison aligns observations and grid values by date. Inspect `metrics` for overlap, bias, MAE, RMSE and correlation, and `grid_failures` for unavailable sources. A product that incorporates station data may share observations with the validation station.

::: climate_toolkit.weather_station.compare.compare_station_to_grids

## Crop heat-spell duration

Opt in with `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` and a crop name in seasonal statistics, hazards, period comparisons, their ensembles, or the pipeline. Seasonal `crop_heat_spells` reports longest consecutive runs at or above explicit daily Tmax thresholds, dates and coverage. When a block is produced, incomplete Tmax evidence gives null definitive maxima; upstream coverage checks may reject the request or omit an empty season. Summaries average seasonal maxima and preserve season slots. Observed focal-year ensemble comparisons retain heat metrics. Differences use days; percentage changes are undefined (`null`) for a zero baseline. Existing `NTx35`/`NTx40` counts are unchanged. No universal crop defaults are supplied.

The source-comparison and station functions listed above do not accept this option. See [seasonal analysis API](analysis.md) and the crop heat workflow for supported calls.

[Crop heat-spell duration](../crop_heat_workflow.md).
