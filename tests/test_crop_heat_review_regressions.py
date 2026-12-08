"""Regressions from the adversarial crop heat integration review."""

from copy import deepcopy
from datetime import date
import json
import re

import pandas as pd
import pytest

from climate_toolkit.climatology.crop_heat_stress import (
    HEAT_TMAX_COLUMN, aggregate_crop_heat_seasons, aggregate_crop_heat_spells,
    compare_crop_heat_spells, resolve_crop_heat_profile, summarize_crop_heat_spells,
)
from climate_toolkit.compare_periods.ensemble_periods import (
    _aggregate_2level, _future_ltm_from_agg,
)
from climate_toolkit.weather_station import custom_station, overrides


@pytest.fixture
def heat():
    profile = resolve_crop_heat_profile('maize', {'moderate': 30, 'severe': 35, 'extreme': 40})

    def make(n, hot=40):
        df = pd.DataFrame({'date': pd.date_range('2020-01-01', periods=max(n, 1)),
                           HEAT_TMAX_COLUMN: hot if n else 20})
        return summarize_crop_heat_spells(df, df.date.min(), df.date.max(), profile)
    return make


@pytest.fixture
def station(tmp_path, monkeypatch):
    monkeypatch.setattr(custom_station, 'DEFAULT_CUSTOM_CACHE_ROOT', tmp_path / 'cache')
    path = tmp_path / 'station.csv'
    path.write_text('date,max_temperature,min_temperature,precipitation\n2020-01-01,86,68,1\n2020-01-02,86,68,0\n')
    return dict(custom_station_file=path, date_from=date(2020, 1, 1), date_to=date(2020, 1, 2))


def test_station_partial_cache_does_not_crash_disabled_heat(station):
    custom_station.load_custom_station_data(**station, variables=['precipitation'], stage='transformed')
    base = pd.DataFrame({'date': pd.date_range('2020-01-01', periods=2),
                         'max_temperature': 20., 'min_temperature': 10., 'precipitation': 2.})
    result = overrides.apply_custom_station_overrides(base, **station, lat=0, lon=0, custom_temp_unit='f')
    assert result.max_temperature.tolist() == [30, 30]
    assert result[HEAT_TMAX_COLUMN].tolist() == [30, 30]


def test_station_cache_validates_units_metadata_and_columns(station):
    kwargs = dict(station, variables=['max_temperature'], stage='transformed', station_coord=(0, 1))
    first = custom_station.load_custom_station_data(**kwargs)
    assert first.max_temperature.tolist() == [86, 86]
    converted = custom_station.load_custom_station_data(**kwargs, custom_temp_unit='f')
    assert not converted.attrs['cache_hit']
    assert converted.max_temperature.tolist() == [30, 30]
    kwargs['station_coord'] = [0, 1]
    assert custom_station.load_custom_station_data(**kwargs, custom_temp_unit=' F ').attrs['cache_hit']
    named = custom_station.load_custom_station_data(**kwargs, custom_temp_unit='f', station_name='Changed')
    assert not named.attrs['cache_hit'] and named.station_name.tolist() == ['Changed'] * 2
    path = named.attrs['cache_path']
    pd.read_csv(path).drop(columns=['max_temperature']).to_csv(path, index=False)
    rebuilt = custom_station.load_custom_station_data(**kwargs, custom_temp_unit='f', station_name='Changed')
    assert not rebuilt.attrs['cache_hit']
    assert rebuilt.max_temperature.tolist() == [30, 30]


def test_station_legacy_manifest_and_genuine_partial_source(station):
    from pathlib import Path
    station['custom_station_file'].write_text('date,precipitation\n2020-01-01,1\n2020-01-02,0\n')
    kwargs = dict(station, variables=['precipitation', 'max_temperature', 'min_temperature'])
    first = custom_station.load_custom_station_data(**kwargs)
    assert first.precipitation.tolist() == [1, 0]
    assert custom_station.load_custom_station_data(**kwargs).attrs['cache_hit']
    path = Path(first.attrs['cache_path']).with_suffix('.json')
    manifest = json.loads(path.read_text())
    manifest.pop('cache_schema')
    path.write_text(json.dumps(manifest))
    assert not custom_station.load_custom_station_data(**kwargs).attrs['cache_hit']


def test_station_invalid_manifest_field_rebuilds(station):
    from pathlib import Path
    kwargs = dict(station, variables=['precipitation'], stage='transformed')
    first = custom_station.load_custom_station_data(**kwargs)
    path = Path(first.attrs['cache_path']).with_suffix('.json')
    manifest = json.loads(path.read_text())
    manifest['available_variables'] = 42
    path.write_text(json.dumps(manifest))
    result = custom_station.load_custom_station_data(**kwargs)
    assert not result.attrs['cache_hit']
    assert result.precipitation.tolist() == [1, 0]


def test_unavailable_station_evidence_clears_only_replaced_days(monkeypatch):
    dates = pd.date_range('2020-01-01', periods=2)
    base = pd.DataFrame({'date': dates, 'max_temperature': [20., 21.], HEAT_TMAX_COLUMN: [20., 21.]})

    def loader(**kwargs):
        if kwargs['stage'] == 'transformed':
            return pd.DataFrame({'date': dates, 'precipitation': [1., 0.]})
        return pd.DataFrame({'date': dates, 'max_temperature': [40., None]})

    monkeypatch.setattr(overrides, 'load_custom_station_data', loader)
    result = overrides.apply_custom_station_overrides(
        base, lat=0, lon=0, date_from=date(2020, 1, 1), date_to=date(2020, 1, 2),
        custom_station_file='unused.csv', custom_station_variables=['max_temperature'])
    assert result.max_temperature.tolist() == [40., 21.]
    assert pd.isna(result[HEAT_TMAX_COLUMN].iloc[0])
    assert result[HEAT_TMAX_COLUMN].iloc[1] == 21.


def test_singleton_identity_survives_comparison_ensemble_and_restoration(heat):
    a = aggregate_crop_heat_seasons([{'season_number': 2, 'crop_heat_spells': heat(3)}])
    b = aggregate_crop_heat_seasons([{'season_number': 1, 'crop_heat_spells': heat(3)}])
    with pytest.raises(ValueError, match='season slots differ'):
        compare_crop_heat_spells(a, b, 'future_avg', 'baseline_avg')
    compared = {'crop_heat_spells': compare_crop_heat_spells(a, a, 'future_avg', 'baseline_avg')}
    ensemble = _aggregate_2level([compared, compared])
    restored = _future_ltm_from_agg(ensemble)['crop_heat_spells']
    assert restored['season_number'] == 2
    assert restored['moderate_max_run_days'] == 3
    assert restored['coverage']['contributing']['moderate_max_run_days'] == 2
    with pytest.raises(ValueError, match='season slots differ'):
        aggregate_crop_heat_spells([a, b], unit='models')
    wrong = deepcopy(compared)
    wrong['crop_heat_spells']['season_number'] = 1
    with pytest.raises(ValueError, match='season slots differ'):
        _aggregate_2level([compared, wrong])


def test_multiple_windows_remain_distinct_after_identity_propagation(heat):
    a = aggregate_crop_heat_seasons([
        {'season_number': sn, 'crop_heat_spells': heat(n)} for sn, n in [(1, 2), (2, 5)]])
    combined = aggregate_crop_heat_spells([a, a], unit='models')
    compared = {'crop_heat_spells': compare_crop_heat_spells(combined, a, 'future_avg', 'baseline_avg')}
    restored = _future_ltm_from_agg(_aggregate_2level([compared]))['crop_heat_spells']
    assert [(w['season_number'], w['moderate_max_run_days']) for w in restored['windows']] == [(1, 2), (2, 5)]


def test_profile_mutations_do_not_relabel_peer_results(heat):
    a, b = heat(3), heat(3)
    agg = aggregate_crop_heat_spells([a, b])
    comp = compare_crop_heat_spells(a, b, 'future_avg', 'baseline_avg')
    ens = _aggregate_2level([{'crop_heat_spells': comp}])
    restored = _future_ltm_from_agg(ens)['crop_heat_spells']
    for block in [a, agg, comp, ens['crop_heat_spells']]:
        block['profile']['thresholds_c']['moderate'] = 99
    assert b['profile']['thresholds_c']['moderate'] == 30
    assert restored['profile']['thresholds_c']['moderate'] == 30


@pytest.mark.parametrize('parent_identity', [{}, {'season_number': 2}])
def test_singleton_season_label_is_visible_once(heat, parent_identity):
    from climate_toolkit.climatology.crop_heat_stress import collect_crop_heat_blocks
    block = aggregate_crop_heat_seasons([{'season_number': 2, 'crop_heat_spells': heat(3)}])
    rows = collect_crop_heat_blocks({'long_term_mean': {**parent_identity, 'crop_heat_spells': block}})
    assert len(rows) == 1
    assert rows[0]['label'].count('Season 2') == 1


@pytest.mark.parametrize('fixed_season', [None, '01-01:01-31', '01-01:01-31,07-01:07-31'])
def test_observed_focal_summary_keeps_heat(monkeypatch, heat, fixed_season):
    from climate_toolkit.compare_periods import ensemble_periods as ep
    rows = [{'season_number': sn, 'crop_heat_spells': heat(n)} for sn, n in [(1, 2), (2, 5)]]
    monkeypatch.setattr(ep, '_run_stats_call', lambda **kwargs: {'season_statistics': rows})
    result = ep._build_focal_summary((50, 0), 2020, 'nasa_power', fixed_season=fixed_season)
    if fixed_season:
        blocks = [w['block']['crop_heat_spells'] for w in result['seasons']['windows']]
    else:
        blocks = result['seasons']['block']['crop_heat_spells']['windows']
    assert [(b['season_number'], b['moderate_max_run_days']) for b in blocks] == [(1, 2), (2, 5)]


def render(heat_block):
    pytest.importorskip('fastapi')
    from apis.main import templates
    html = templates.env.get_template('_crop_heat_results.html').render(
        result={'data': {'crop_heat_spells': heat_block}})
    return re.sub(r'\s+', ' ', html)


def test_ui_nulls_coverage_units_and_escaping(heat):
    unavailable = heat(2, hot=float('nan'))
    comp = compare_crop_heat_spells(unavailable, unavailable, 'focal', 'baseline')
    comp['profile']['reference'] = '<script>alert(1)</script>'
    html = render(comp)
    assert html.count('Unavailable') == 12
    assert 'Coverage — focal: incomplete; 0 of 2 days valid' in html
    assert 'Coverage — baseline: incomplete' in html
    assert '<script>' not in html and '&lt;script&gt;' in html
    zero = render(compare_crop_heat_spells(heat(2), heat(0), 'focal', 'baseline'))
    assert 'Percentage change: Unavailable' in zero
    assert 'focal: 2 days' in zero and 'baseline: 0 days' in zero


def test_ui_ensemble_percent_semantics_and_metric_specific_contributors(heat):
    blocks = [{'crop_heat_spells': compare_crop_heat_spells(heat(f), heat(b), 'future_avg', 'baseline_avg')}
              for f, b in [(2, 1), (9, 9)]]
    ensemble = _aggregate_2level(blocks)['crop_heat_spells']
    assert ensemble['moderate_max_run_days']['pct_ensemble_mean'] == 50
    assert 'Mean per-model percentage change: 50.0%' in render(ensemble)
    blocks.append({'crop_heat_spells': compare_crop_heat_spells(heat(2), heat(0), 'future_avg', 'baseline_avg')})
    html = render(_aggregate_2level(blocks)['crop_heat_spells'])
    assert 'contributing models: 3' in html and 'contributing models: 2' in html
    null_percent = _aggregate_2level([blocks[-1]])['crop_heat_spells']
    assert null_percent['moderate_max_run_days']['pct_ensemble_mean'] is None
    assert 'Mean per-model percentage change: Unavailable' in render(null_percent)
    assert 'contributing models: 0' in render(null_percent)
