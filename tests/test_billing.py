"""Tests for the free allowance / extra bill feature.   Run:  python -m pytest tests -q
They never touch Supabase, MQTT, the trained models' files or the data/ folder (temporary files only)."""
import json
import math

import numpy as np
import pandas as pd
import pytest

import billing
import config
from data_cleaning import clean_and_add_energy

TZ = config.TIMEZONE


def ts(s):
    return pd.Timestamp(s, tz=TZ)


def readings(start, end, watts=100.0, every=20, status="OK"):
    """Synthetic cleaned readings: one row every `every` s from start (inclusive) to end (inclusive)."""
    t = pd.date_range(ts(start), ts(end), freq=f"{every}s")
    return pd.DataFrame({"time": t, "status": status, "power": float(watts)})


def join(*parts):
    return pd.concat(parts, ignore_index=True).sort_values("time").reset_index(drop=True)


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "billing_settings.json"
    monkeypatch.setattr(config, "BILLING_SETTINGS_FILE", str(path))
    return path


SET = {"allowance_kwh": 30.0, "rate_per_kwh": 7.0, "updated_at": None, "error": None}


# ---------------------------------------------------------------- monthly bill: below / above / zero allowance
def test_below_allowance_no_extra_bill():
    r = billing.monthly_bill(20.0, 30.0, 7.0)
    assert r["excess_kwh"] == 0.0 and r["bill"] == 0.0
    assert r["remaining_kwh"] == pytest.approx(10.0)
    assert r["used_pct"] == pytest.approx(66.6667, rel=1e-4)


def test_above_allowance_bills_only_the_excess():
    r = billing.monthly_bill(42.5, 30.0, 7.0)
    assert r["remaining_kwh"] == 0.0
    assert r["excess_kwh"] == pytest.approx(12.5)
    assert r["bill"] == pytest.approx(87.5)
    assert r["used_pct"] == 100.0


def test_exactly_at_allowance():
    r = billing.monthly_bill(30.0, 30.0, 7.0)
    assert r["bill"] == 0.0 and r["remaining_kwh"] == 0.0


def test_zero_allowance_everything_is_billable():
    r = billing.monthly_bill(10.0, 0.0, 7.0)
    assert r["excess_kwh"] == pytest.approx(10.0) and r["bill"] == pytest.approx(70.0)
    assert r["used_pct"] == 100.0
    d = billing.daily_reference(1.5, 0.0, 7.0, 30)
    assert d["daily_allowance_kwh"] == 0.0 and d["indicative_cost"] == pytest.approx(10.5)


def test_daily_reference_below_and_above():
    below = billing.daily_reference(0.8, 30.0, 7.0, 30)           # 1 kWh/day reference
    assert below["daily_allowance_kwh"] == pytest.approx(1.0)
    assert below["excess_kwh"] == 0.0 and below["indicative_cost"] == 0.0
    above = billing.daily_reference(1.6, 30.0, 7.0, 30)
    assert above["excess_kwh"] == pytest.approx(0.6) and above["indicative_cost"] == pytest.approx(4.2)


def test_calculations_use_unrounded_values():
    r = billing.monthly_bill(30.004, 30.0, 7.0)                    # would show as 30.00 kWh
    assert r["excess_kwh"] == pytest.approx(0.004) and r["bill"] == pytest.approx(0.028)


# ---------------------------------------------------------------- calendar months
@pytest.mark.parametrize("day,expected", [("2026-02-10", 28), ("2028-02-10", 29), ("2026-04-15", 30),
                                          ("2026-12-05", 31), ("2100-02-01", 28)])
def test_days_in_month(day, expected):
    assert billing.days_in_month(ts(day)) == expected


def test_february_daily_reference_and_bounds():
    now = ts("2026-02-14 12:00")
    start, end = billing.month_bounds(now)
    assert start == ts("2026-02-01") and end == ts("2026-03-01")
    df = readings("2026-02-14 00:00", "2026-02-14 12:00", watts=100)
    s = billing.billing_state(df, {**SET, "allowance_kwh": 28.0}, now)
    assert s["today"]["days_in_month"] == 28
    assert s["today"]["daily_allowance_kwh"] == pytest.approx(1.0)    # 28 kWh / 28 days
    leap = billing.billing_state(df.assign(time=df["time"] + pd.DateOffset(years=2)),
                                 {**SET, "allowance_kwh": 29.0}, ts("2028-02-14 12:00"))
    assert leap["today"]["days_in_month"] == 29 and leap["today"]["daily_allowance_kwh"] == pytest.approx(1.0)


# ---------------------------------------------------------------- measured usage
def test_power_times_time_full_coverage():
    now = ts("2026-12-05 02:00")
    u = billing.period_usage(readings("2026-12-05 00:00", "2026-12-05 02:00", 100), *billing.day_bounds(now), now)
    assert u["wh"] == pytest.approx(200.0)
    assert u["coverage"] == pytest.approx(1.0) and not u["stale"]


def test_same_energy_as_project_cleaning():
    """Billing must agree with data_cleaning.add_energy (the project's existing approach)."""
    raw = pd.DataFrame({"time": pd.date_range(ts("2026-12-05 01:00"), periods=200, freq="20s"),
                        "voltage": 230.0, "current": 0.5, "power": np.linspace(10, 400, 200),
                        "energy": 0.0, "pf": 0.9, "frequency": 50.0})
    cleaned = clean_and_add_energy(raw)
    now = cleaned["time"].iloc[-1]
    u = billing.period_usage(cleaned, *billing.day_bounds(now), now)
    assert u["wh"] == pytest.approx(cleaned["energy_wh"].sum())


def test_meter_counter_reset_is_not_double_counted():
    """The PZEM cumulative counter resets to 0 -> it is ignored; energy comes from power x time only."""
    raw = pd.DataFrame({"time": pd.date_range(ts("2026-12-05 01:00"), periods=181, freq="20s"),
                        "voltage": 230.0, "current": 0.5, "power": 100.0, "pf": 0.9, "frequency": 50.0})
    raw["energy"] = np.r_[np.linspace(5.0, 5.05, 90), np.linspace(0.0, 0.05, 91)]   # counter reset half way
    cleaned = clean_and_add_energy(raw)
    now = cleaned["time"].iloc[-1]
    u = billing.period_usage(cleaned, *billing.day_bounds(now), now)
    assert u["wh"] == pytest.approx(100.0)                             # 100 W for exactly 1 h


def test_midnight_split_no_double_count():
    df = readings("2026-12-04 23:00", "2026-12-05 01:00", 100)
    now = ts("2026-12-05 01:00")
    today = billing.period_usage(df, *billing.day_bounds(now), now)
    yday = billing.period_usage(df, ts("2026-12-04"), ts("2026-12-05"), now)
    assert today["wh"] == pytest.approx(100.0) and yday["wh"] == pytest.approx(100.0)


def test_missing_hour_gives_partial_warning_not_invented_energy():
    df = join(readings("2026-12-05 00:00", "2026-12-05 01:00"), readings("2026-12-05 02:00", "2026-12-05 03:00"))
    now = ts("2026-12-05 03:00")
    s = billing.billing_state(df, SET, now)
    assert s["today"]["kwh"] == pytest.approx(0.2)                     # only the 2 measured hours
    q = s["today"]["quality"]
    assert q["state"] == "partial" and q["coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert "available readings" in q["message"]


def test_sensor_fault_rows_are_not_counted():
    df = join(readings("2026-12-05 00:00", "2026-12-05 00:59:40"),
              readings("2026-12-05 01:00", "2026-12-05 02:00", watts=0, status="SENSOR_FAULT"))
    df.loc[df["time"] >= ts("2026-12-05 01:00"), "status"] = "SENSOR_FAULT"
    now = ts("2026-12-05 02:00")
    u = billing.period_usage(df, *billing.day_bounds(now), now)
    assert u["wh"] == pytest.approx(100.0, rel=1e-3) and u["coverage"] < 0.6


def test_no_data_is_not_shown_as_zero_rupees():
    old = readings("2026-11-28 00:00", "2026-11-28 01:00")         # only last month's readings
    now = ts("2026-12-05 10:00")
    s = billing.billing_state(old, SET, now)
    for part in ("today", "month"):
        assert s[part]["kwh"] is None
        assert s[part]["quality"]["state"] == "no_data"
    assert s["month"]["bill"] is None and s["today"]["indicative_cost"] is None
    assert s["month"]["remaining_kwh"] is None
    empty = billing.billing_state(old.iloc[0:0], SET, now)
    assert empty["month"]["bill"] is None and empty["month"]["quality"]["state"] == "no_data"


def test_stale_data_is_flagged():
    df = readings("2026-12-05 00:00", "2026-12-05 08:00")
    s = billing.billing_state(df, SET, ts("2026-12-05 10:00"))
    q = s["today"]["quality"]
    assert q["stale"] and q["state"] == "partial" and "No new reading" in q["message"]
    assert s["today"]["kwh"] == pytest.approx(0.8)


def test_month_started_before_data_shows_partial_month():
    df = readings("2026-12-03 00:00", "2026-12-05 00:00")            # nothing for 1-2 Dec
    s = billing.billing_state(df, SET, ts("2026-12-05 00:00"))
    assert s["month"]["quality"]["state"] == "partial"
    assert s["month"]["quality"]["coverage"] == pytest.approx(0.5, abs=1e-3)


def test_fresh_reading_pending_tail_is_not_missing():
    df = readings("2026-12-05 00:00", "2026-12-05 01:00")
    s = billing.billing_state(df, SET, ts("2026-12-05 01:00:30"))     # 30 s after the last reading
    assert s["today"]["quality"]["state"] == "ok"


# ---------------------------------------------------------------- daily indicative vs monthly bill
def test_monthly_bill_is_not_the_sum_of_daily_indicative_costs():
    """Heavy first day, light days after: daily indicative costs add up to > 0, but the month is under
    the allowance, so the monthly extra bill is Rs 0."""
    days = [readings("2026-11-01 00:00", "2026-11-01 23:59:40", watts=10000 / 24)]        # 10 kWh on 1 Nov
    days += [readings(f"2026-11-{d:02d} 00:00", f"2026-11-{d:02d} 23:59:40", watts=500 / 24) for d in range(2, 31)]
    df = join(*days)                                                    # 10 + 29 x 0.5 = 24.5 kWh
    now = ts("2026-11-30 23:59:50")
    daily_sum = 0.0
    for d in range(1, 31):
        day = ts(f"2026-11-{d:02d}")
        u = billing.period_usage(df, day, day + pd.DateOffset(days=1), now)
        daily_sum += billing.daily_reference(u["wh"] / 1000, 30.0, 7.0, 30)["indicative_cost"]
    s = billing.billing_state(df, SET, now)
    assert daily_sum == pytest.approx(9 * 7.0, rel=1e-3)                # day 1: 9 kWh over the 1 kWh reference
    assert s["month"]["kwh"] == pytest.approx(24.5, rel=1e-3)
    assert s["month"]["bill"] == 0.0 and s["month"]["remaining_kwh"] == pytest.approx(5.5, rel=1e-2)


def test_forecast_is_kept_separate_from_measured():
    df = readings("2026-12-01 00:00", "2026-12-05 00:00", watts=1000 / 24)   # 4 kWh measured
    s = billing.billing_state(df, {**SET, "allowance_kwh": 5.0}, ts("2026-12-05 00:00"), forecast_rest_kwh=27.0)
    assert s["month"]["kwh"] == pytest.approx(4.0, rel=1e-3) and s["month"]["bill"] == 0.0
    assert s["forecast"]["kwh"] == pytest.approx(31.0, rel=1e-3)
    assert s["forecast"]["extra_bill"] == pytest.approx(26 * 7.0, rel=1e-3)


# ---------------------------------------------------------------- settings
def test_allowance_not_set_gives_no_bill(settings_file):
    s = billing.billing_state(readings("2026-12-05 00:00", "2026-12-05 01:00"), billing.load_settings(),
                              ts("2026-12-05 01:00"))
    assert not s["settings"]["configured"] and s["settings"]["message"]
    assert s["month"]["bill"] is None and s["today"]["indicative_cost"] is None
    assert s["today"]["kwh"] == pytest.approx(0.1)                     # usage is still shown


def test_settings_persist(settings_file):
    billing.save_settings(30, "7.5")
    again = billing.load_settings()                                     # = after a restart
    assert again["allowance_kwh"] == 30.0 and again["rate_per_kwh"] == 7.5 and again["updated_at"]
    assert json.loads(settings_file.read_text())["allowance_kwh"] == 30.0


@pytest.mark.parametrize("allowance,rate", [(-1, 7), (30, -0.5), ("abc", 7), (math.nan, 7), (math.inf, 7),
                                            (True, 7), (None, 7), (30, 5000)])
def test_settings_rejects_bad_values(settings_file, allowance, rate):
    with pytest.raises(billing.SettingsError):
        billing.save_settings(allowance, rate)
    assert not settings_file.exists()


def test_corrupt_settings_file_is_reported(settings_file):
    settings_file.write_text("{not json")
    st = billing.load_settings()
    assert st["error"] and st["allowance_kwh"] is None
    s = billing.billing_state(readings("2026-12-05 00:00", "2026-12-05 01:00"), st, ts("2026-12-05 01:00"))
    assert s["month"]["bill"] is None and "could not be read" in s["settings"]["message"]


# ---------------------------------------------------------------- settings API (authorization)
@pytest.fixture
def client(settings_file, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module.time, "sleep", lambda s: None)
    monkeypatch.setattr(app_module, "monitor", None)
    return app_module.app.test_client()


def post(client, body, **kw):
    return client.post("/api/billing/settings", json=body, **kw)


def test_api_disabled_without_pin(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "")
    r = post(client, {"allowance_kwh": 30, "rate_per_kwh": 7, "pin": ""})
    assert r.status_code == 403 and not settings_file.exists()


def test_api_short_pin_stays_disabled(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "123")
    assert post(client, {"allowance_kwh": 30, "rate_per_kwh": 7, "pin": "123"}).status_code == 403


def test_api_wrong_pin_refused(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "s3cret-pin")
    r = post(client, {"allowance_kwh": 30, "rate_per_kwh": 7, "pin": "nope"})
    assert r.status_code == 403 and not settings_file.exists()


def test_api_right_pin_saves(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "s3cret-pin")
    r = post(client, {"allowance_kwh": "25.5", "rate_per_kwh": 8, "pin": "s3cret-pin"})
    assert r.status_code == 200 and r.get_json()["settings"]["allowance_kwh"] == 25.5
    assert billing.load_settings()["rate_per_kwh"] == 8.0


def test_api_rejects_invalid_value(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "s3cret-pin")
    assert post(client, {"allowance_kwh": -5, "rate_per_kwh": 7, "pin": "s3cret-pin"}).status_code == 400


def test_api_rejects_cross_site_and_form_posts(client, monkeypatch, settings_file):
    monkeypatch.setattr(config, "MANAGER_PIN", "s3cret-pin")
    body = {"allowance_kwh": 30, "rate_per_kwh": 7, "pin": "s3cret-pin"}
    assert post(client, body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/billing/settings", data=body).status_code == 400      # HTML form encoding
    assert not settings_file.exists()


# ---------------------------------------------------------------- older readings of the month (Supabase backfill)
class FakeSupabase:
    COLUMNS, PAGE = "id,created_at,voltage,current,power,energy,pf,frequency", 1000

    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    def _get(self, params):
        self.calls += 1
        p = dict(params)
        last = int(p["id"][3:]) if "id" in p else -1
        return [r for r in self.rows if r["id"] > last][: self.PAGE]


def test_month_history_backfill_fills_the_month():
    import time as _time
    old = readings("2026-12-01 00:00", "2026-12-03 00:00", watts=50)
    rows = [{"id": i, "created_at": t.isoformat(), "voltage": 230.0, "current": 0.3, "power": 50.0,
             "energy": 0.0, "pf": 0.9, "frequency": 50.0} for i, t in enumerate(old["time"])]
    reader = FakeSupabase(rows)
    hist = billing.MonthHistory(reader)
    live = readings("2026-12-03 00:00", "2026-12-05 00:00", watts=50)
    month_start = ts("2026-12-01")
    older, note = hist.get(month_start, live["time"].iloc[0])
    assert older is None and "loading" in note
    for _ in range(200):
        if hist.status == "done":
            break
        _time.sleep(0.05)
    older, note = hist.get(month_start, live["time"].iloc[0])
    assert note is None and len(older) > 0 and reader.calls >= 9      # paged, 1000 rows per request
    frame = billing.month_frame(live, older, month_start)
    s = billing.billing_state(frame, SET, ts("2026-12-05 00:00"))
    assert s["month"]["kwh"] == pytest.approx(0.05 * 96, rel=1e-3)    # 4 days x 24 h x 50 W
    assert s["month"]["quality"]["state"] == "ok"


def test_csv_source_cannot_backfill_and_says_so():
    hist = billing.MonthHistory(object())
    older, note = hist.get(ts("2026-12-01"), ts("2026-12-03"))
    assert older is None and "not available" in note


# ---------------------------------------------------------------- whole monitor (CSV mode, no MQTT, temp files)
def test_monitor_state_contains_billing(tmp_path, monkeypatch, settings_file):
    import monitor as monitor_module
    for name, value in {"MQTT_ENABLED": False, "LIVE_CSV": str(tmp_path / "live.csv"),
                        "EVENT_LOG": str(tmp_path / "events.csv"), "FORECAST_LOG": str(tmp_path / "fc.csv"),
                        "FORECAST_MODEL": str(tmp_path / "none.joblib"),
                        "ANOMALY_MODEL": str(tmp_path / "none.joblib")}.items():
        monkeypatch.setattr(config, name, value)
    now = pd.Timestamp.now(tz=TZ).floor("s")
    t = pd.date_range(now - pd.Timedelta(days=3), now, freq="20s")
    pd.DataFrame({"id": range(len(t)), "created_at": [x.isoformat() for x in t], "voltage": 230.0,
                  "current": 0.3, "power": 60.0, "energy": 0.0, "pf": 0.9, "frequency": 50.0}
                 ).to_csv(config.LIVE_CSV, index=False)
    billing.save_settings(1.0, 7.0)
    m = monitor_module.Monitor("csv")
    m.poll()
    b = m.get_state()["billing"]
    m0, _ = billing.month_bounds(now)
    hours = (t[-1] - max(m0, t[0])).total_seconds() / 3600
    assert b["month"]["kwh"] == pytest.approx(0.06 * hours, rel=1e-3)
    assert b["settings"]["allowance_kwh"] == 1.0
    assert b["month"]["bill"] == pytest.approx(max(0.0, 0.06 * hours - 1.0) * 7.0, rel=1e-3)
