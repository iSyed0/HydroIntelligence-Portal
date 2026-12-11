"""
Unit tests that need NO database: the cleaning rules, the leakage-free feature logic and the
pipeline's file handling. These run everywhere, including GitHub Actions (CI).

Run:  python -m pytest tests/test_unit.py -v
"""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def load(relative_path: str, name: str):
    """Import a pipeline script by path (its folder name contains a hyphen)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


silver = load("data-engineering/transformation/build_silver.py", "build_silver")
gold = load("data-engineering/feature_engineering/build_gold.py", "build_gold")
pipeline = load("scripts/run_pipeline.py", "run_pipeline")


def daily(values, start="2020-01-01", location="site"):
    dates = pd.date_range(start, periods=len(values), freq="D")
    return pd.DataFrame({"location_id": location, "obs_date": dates, "discharge_m3s": values,
                         "data_type": "modelled_reanalysis", "source": "test"})


def test_short_gaps_are_filled_and_flagged_long_gaps_are_not():
    values = [100.0, np.nan, np.nan, 130.0] + [140.0] + [np.nan] * 5 + [200.0]
    cleaned, report = silver.clean_table(daily(values), ["discharge_m3s"], "UTC")
    assert cleaned["discharge_m3s"].iloc[1:3].tolist() == [110.0, 120.0]       # 2-day gap interpolated
    assert cleaned["was_filled"].iloc[1:3].all()
    assert cleaned["discharge_m3s"].iloc[5:10].isna().all()                     # 5-day gap stays missing
    assert report["locations"]["site"]["columns"]["discharge_m3s"]["still_missing"] == 5


def test_impossible_values_become_missing():
    cleaned, report = silver.clean_table(daily([100.0, -5.0, 120.0]), ["discharge_m3s"], "UTC")
    assert report["locations"]["site"]["columns"]["discharge_m3s"]["invalid_set_missing"] == 1
    assert cleaned["discharge_m3s"].iloc[1] == 110.0 and cleaned["was_filled"].iloc[1]


def test_wapda_entry_errors_are_removed_but_real_changes_are_kept():
    days = pd.date_range("2018-08-19", periods=6, freq="D")
    wide = pd.DataFrame({
        "location_id": "tarbela", "obs_date": days,
        "inflow_m3s":        [5000, 0, 5100, 5200, 5300, 5400],          # isolated zero = typo
        "outflow_m3s":       [4000] * 6,
        "reservoir_level_m": [472.4, 472.4, 350.5, 472.4, 465.0, 458.0],  # one-day spike = typo; real drawdown kept
    })
    fixed, report = silver.remove_wapda_entry_errors(wide)
    assert np.isnan(fixed["inflow_m3s"].iloc[1]) and np.isnan(fixed["reservoir_level_m"].iloc[2])
    assert fixed["reservoir_level_m"].iloc[4:].tolist() == [465.0, 458.0]
    assert fixed["inflow_m3s_entry_error"].tolist() == [False, True, False, False, False, False]
    assert len(report["values_set_missing"]) == 2


def test_discharge_flags():
    cleaned, _ = silver.clean_table(daily([1000.0, 0.0, 1000.0, 2500.0]), ["discharge_m3s"], "UTC")
    flagged, _ = silver.flag_discharge(cleaned)
    assert flagged["flag_zero_flow"].tolist() == [False, True, False, False]
    assert flagged["flag_jump"].tolist() == [False, False, False, True]        # 1000 -> 2500 more than doubles


def test_features_use_only_the_past():
    q = pd.Series(np.arange(40, dtype=float), index=pd.date_range("2020-01-01", periods=40, freq="D"))
    f = gold.discharge_features(q, "q")
    day = f.index[35]
    assert f.loc[day, "q_t"] == 35 and f.loc[day, "q_lag1"] == 34 and f.loc[day, "q_lag7"] == 28
    assert f.loc[day, "q_mean_3d"] == np.mean([33, 34, 35])                     # window ends on day t
    assert f.loc[day, "q_change_1d"] == 1


def test_prune_keeps_only_the_newest_overlapping_download(tmp_path, monkeypatch):
    folder = tmp_path / "data" / "raw" / "open_meteo_weather"
    folder.mkdir(parents=True)
    for end in ("2026-12-07", "2026-12-08"):
        base = f"besham_2026-01-01_{end}"
        (folder / f"{base}.json").write_text("{}")
        (folder / f"{base}.meta.json").write_text(json.dumps({"raw_file": f"{base}.json"}))
    (folder / "besham_1997-01-01_2025-12-31.meta.json").write_text("{}")       # different start: kept
    monkeypatch.setattr(pipeline, "PROJECT_ROOT", tmp_path)
    assert pipeline.prune_superseded_downloads() == 1
    kept = sorted(p.name for p in folder.glob("*.meta.json"))
    assert kept == ["besham_1997-01-01_2025-12-31.meta.json", "besham_2026-01-01_2026-12-08.meta.json"]
    assert (folder / "superseded" / "besham_2026-01-01_2026-12-07.json").exists()


def test_retraining_is_separate_from_the_routine_run():
    routine = [name for name, _ in pipeline.steps(download=True, retrain=False)]
    assert not any("Train" in n for n in routine)
    assert routine[-2:] == ["Log forecasts + monitor model performance", "Live forecast for tomorrow"]
    assert routine.index("Download forecast inputs (ECMWF weather, GloFAS forecast)") < routine.index("Live forecast for tomorrow")
    # Without downloads there is no fresh forecast weather, so no live forecast step.
    offline = [name for name, _ in pipeline.steps(download=False, retrain=False)]
    assert offline[-1] == "Log forecasts + monitor model performance"
    assert any("Train" in n for n, _ in pipeline.steps(download=False, retrain=True))
