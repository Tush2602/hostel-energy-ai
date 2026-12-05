"""
billing.py - FREE ELECTRICITY ALLOWANCE and EXTRA BILL for the room.

The hostel manager sets a monthly free allowance (kWh) and a rate (Rs/kWh).
The student pays only for the energy used ABOVE the monthly allowance.

    TODAY      (student reference only)
        daily reference allowance = monthly allowance / days in this calendar month
        daily excess              = max(0, today's usage - daily reference allowance)
        indicative daily cost     = daily excess x rate          <- NOT a daily charge
    THIS MONTH (estimated bill)
        remaining free allowance  = max(0, monthly allowance - monthly usage)
        monthly excess            = max(0, monthly usage - monthly allowance)
        estimated extra bill      = monthly excess x rate
    The monthly bill is NEVER the sum of the daily indicative costs.

Energy is measured the same way as the rest of the project (data_cleaning.add_energy):
power x time between two readings, only when the earlier reading is OK and the gap is
<= MAX_GAP_SECONDS. The meter's cumulative 'energy' counter is not used, so counter
resets cannot double-count. Here the intervals are also clipped exactly at midnight /
month start, and we measure how much of the period actually has good readings
("coverage"), so a missing or partial period is never shown as a reliable Rs 0.

Manager settings are saved in config.BILLING_SETTINGS_FILE (survives restarts).
Change them from a terminal on the dashboard computer:
    python billing.py --show
    python billing.py --allowance 30 --rate 7
or from the dashboard form, which only works when MANAGER_PIN is set in .env.
"""
import argparse
import json
import math
import os
import threading
import time

import numpy as np
import pandas as pd

import config

MAX_ALLOWANCE_KWH = 10000.0          # sanity limits for what the manager can type
MAX_RATE_PER_KWH = 1000.0
MIN_PIN_LENGTH = 6


# ====================================================================== manager settings (saved to a JSON file)
class SettingsError(ValueError):
    pass


def _settings_path(path=None):
    return path or config.BILLING_SETTINGS_FILE


def validate_settings(allowance_kwh, rate_per_kwh):
    """Both values must be real numbers, >= 0 and below a sane maximum. Returns (allowance, rate) as floats."""
    out = []
    for name, value, top in (("Monthly free allowance", allowance_kwh, MAX_ALLOWANCE_KWH),
                             ("Rate", rate_per_kwh, MAX_RATE_PER_KWH)):
        if isinstance(value, bool):
            raise SettingsError(f"{name} must be a number")
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise SettingsError(f"{name} must be a number") from None
        if not math.isfinite(v) or v < 0:
            raise SettingsError(f"{name} must be 0 or more")
        if v > top:
            raise SettingsError(f"{name} must be at most {top:g}")
        out.append(v)
    return tuple(out)


def load_settings(path=None):
    """Settings the manager saved. If none were saved yet: allowance NOT SET (no bill is shown),
    rate = config.RATE_PER_KWH. An unreadable file is reported, never silently replaced by defaults."""
    path = _settings_path(path)
    default = {"allowance_kwh": config.FREE_ALLOWANCE_KWH, "rate_per_kwh": float(config.RATE_PER_KWH),
               "updated_at": None, "error": None}
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        allowance, rate = validate_settings(raw.get("allowance_kwh"), raw.get("rate_per_kwh"))
        return {"allowance_kwh": allowance, "rate_per_kwh": rate, "updated_at": raw.get("updated_at"), "error": None}
    except (OSError, ValueError, AttributeError) as err:
        return {"allowance_kwh": None, "rate_per_kwh": None, "updated_at": None,
                "error": f"Settings file {path} could not be read ({err}). Save the settings again."}


def save_settings(allowance_kwh, rate_per_kwh, path=None):
    """Validate, then write atomically (temp file + rename), so a crash never leaves half a file."""
    allowance, rate = validate_settings(allowance_kwh, rate_per_kwh)
    path = _settings_path(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {"allowance_kwh": allowance, "rate_per_kwh": rate,
            "updated_at": pd.Timestamp.now(tz=config.TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")}
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)
    return load_settings(path)


def web_editing():
    """(enabled, note). The dashboard has NO user accounts, so web editing is only allowed with a manager PIN."""
    pin = config.MANAGER_PIN or ""
    if not pin:
        return False, ("Editing from the dashboard is off (no MANAGER_PIN in .env). "
                       "Change settings on the dashboard computer:  python billing.py --allowance <kWh> --rate <Rs>")
    if len(pin) < MIN_PIN_LENGTH:
        return False, f"MANAGER_PIN in .env is shorter than {MIN_PIN_LENGTH} characters, so web editing stays off."
    return True, "Changes need the manager PIN."


# ====================================================================== calendar (project timezone)
def day_bounds(now):
    start = now.normalize()
    return start, start + pd.DateOffset(days=1)


def month_bounds(now):
    start = now.normalize().replace(day=1)
    return start, start + pd.DateOffset(months=1)


def days_in_month(ts):
    return int(pd.Timestamp(ts).days_in_month)


# ====================================================================== measured usage in a period
def period_usage(df, start, end, now, max_gap=None, fresh_seconds=None):
    """Energy (Wh) measured between `start` and `end` (clipped at `now`), and how much of that time had good data.

    df : columns time (tz-aware), status ('OK' / ...), power (W); sorted by time.
    Each interval between two readings counts as power(previous) x seconds, only if the previous reading
    is OK and the gap is <= max_gap - exactly the project's rule. Intervals crossing `start`/`end` are split.
    The last few seconds after a FRESH last reading are 'pending', not missing.
    Returns dict: wh (None if nothing measurable), covered_s, expected_s, coverage (0..1), readings, last.
    """
    max_gap = config.MAX_GAP_SECONDS if max_gap is None else max_gap
    fresh_seconds = config.NO_DATA_SECONDS if fresh_seconds is None else fresh_seconds
    horizon = min(end, now)
    out = {"wh": None, "covered_s": 0.0, "expected_s": 0.0, "coverage": None, "readings": 0,
           "last": None, "stale": True}
    if horizon <= start:
        return out
    last = df["time"].iloc[-1] if len(df) else None
    out["last"] = last
    fresh = last is not None and (now - last).total_seconds() <= fresh_seconds
    out["stale"] = not fresh
    cov_end = max(start, min(horizon, last)) if fresh else horizon
    out["expected_s"] = (cov_end - start).total_seconds()
    if df.empty:
        out["coverage"] = 0.0 if out["expected_s"] > 0 else 1.0
        return out

    rel = (df["time"] - start).dt.total_seconds().to_numpy(dtype=float)     # seconds since period start
    prev = np.r_[np.nan, rel[:-1]]
    gap = rel - prev
    prev_ok = np.r_[False, (df["status"].to_numpy() == "OK")[:-1]]
    prev_power = np.r_[np.nan, df["power"].to_numpy(dtype=float)[:-1]]
    usable = prev_ok & (gap > 0) & (gap <= max_gap) & np.isfinite(prev_power)
    window = (horizon - start).total_seconds()
    overlap = np.clip(np.minimum(rel, window) - np.maximum(prev, 0.0), 0.0, None)
    overlap = np.where(usable, overlap, 0.0)
    covered = float(overlap.sum())

    out["readings"] = int(((rel >= 0) & (rel < window)).sum())
    out["covered_s"] = covered
    if out["expected_s"] <= 0:
        out["coverage"] = 1.0
    else:
        out["coverage"] = min(1.0, covered / out["expected_s"])
    if covered > 0 or out["expected_s"] <= 0:
        out["wh"] = float(np.nansum(np.where(usable, prev_power, 0.0) * overlap) / 3600.0)
    return out


def data_quality(usage, period_name, extra_note=None):
    """ok / partial / no_data, with a message a student understands."""
    cov = usage["coverage"]
    last = usage["last"]
    last_txt = f" Last reading: {last:%d %b %H:%M}." if last is not None else ""
    if usage["wh"] is None:
        msg = f"No usable readings {period_name} - usage cannot be calculated.{last_txt}"
        return {"state": "no_data", "coverage": cov, "stale": usage["stale"], "message": msg}
    notes = []
    if usage["stale"]:
        notes.append(f"No new reading recently - figures stop at the last reading.{last_txt}")
    if cov is not None and cov < config.BILL_MIN_COVERAGE:
        notes.append(f"Readings cover only {cov:.0%} of the time {period_name} (missing data, sensor fault or "
                     f"supply off). Figures are based on available readings; real usage may be higher.")
    if extra_note:
        notes.append(extra_note)
    state = "partial" if notes else "ok"
    return {"state": state, "coverage": cov, "stale": usage["stale"], "message": " ".join(notes)}


# ====================================================================== the two calculations
def daily_reference(today_kwh, allowance_kwh, rate, days):
    """TODAY - for the student's reference only. Not a charge."""
    if allowance_kwh is None or rate is None:
        return {"daily_allowance_kwh": None, "excess_kwh": None, "indicative_cost": None}
    daily_allowance = allowance_kwh / days
    if today_kwh is None:
        return {"daily_allowance_kwh": daily_allowance, "excess_kwh": None, "indicative_cost": None}
    excess = max(0.0, today_kwh - daily_allowance)
    return {"daily_allowance_kwh": daily_allowance, "excess_kwh": excess, "indicative_cost": excess * rate}


def monthly_bill(month_kwh, allowance_kwh, rate):
    """THIS MONTH - computed directly from total monthly usage vs the monthly allowance
    (never by adding up daily indicative costs)."""
    empty = {"remaining_kwh": None, "excess_kwh": None, "bill": None, "used_pct": None}
    if allowance_kwh is None or rate is None or month_kwh is None:
        return empty
    remaining = max(0.0, allowance_kwh - month_kwh)
    excess = max(0.0, month_kwh - allowance_kwh)
    used_pct = 100.0 if allowance_kwh == 0 else min(100.0, 100.0 * month_kwh / allowance_kwh)
    return {"remaining_kwh": remaining, "excess_kwh": excess, "bill": excess * rate, "used_pct": used_pct}


def billing_state(df, settings, now, history_note=None, forecast_rest_kwh=None):
    """Everything the dashboard shows for the allowance / bill. df: time, status, power (whole month if available)."""
    allowance, rate = settings.get("allowance_kwh"), settings.get("rate_per_kwh")
    d0, d1 = day_bounds(now)
    m0, m1 = month_bounds(now)
    days = days_in_month(now)
    today_u = period_usage(df, d0, d1, now)
    month_u = period_usage(df, m0, m1, now)
    today_kwh = None if today_u["wh"] is None else today_u["wh"] / 1000.0
    month_kwh = None if month_u["wh"] is None else month_u["wh"] / 1000.0

    configured = allowance is not None and rate is not None
    editable, edit_note = web_editing()
    if settings.get("error"):
        setup_msg = settings["error"]
    elif not configured:
        setup_msg = "The manager has not set the monthly free allowance yet, so no extra bill can be estimated."
    else:
        setup_msg = None

    month = {"label": f"{m0:%B %Y}", "kwh": month_kwh, "allowance_kwh": allowance,
             **monthly_bill(month_kwh, allowance, rate),
             "quality": data_quality(month_u, "this month", history_note)}
    forecast = None
    if configured and month_kwh is not None and forecast_rest_kwh is not None:
        projected = month_kwh + forecast_rest_kwh
        forecast = {"kwh": projected, "extra_bill": max(0.0, projected - allowance) * rate}
    return {
        "settings": {"allowance_kwh": allowance, "rate_per_kwh": rate, "updated_at": settings.get("updated_at"),
                     "configured": configured, "message": setup_msg, "editable": editable, "edit_note": edit_note},
        "today": {"label": f"{d0:%d %b %Y}", "kwh": today_kwh, "days_in_month": days,
                  **daily_reference(today_kwh, allowance, rate, days),
                  "quality": data_quality(today_u, "today")},
        "month": month,
        "forecast": forecast,
        "computed_at": now.strftime("%d %b %Y, %H:%M"),
    }


# ====================================================================== older readings of this month (Supabase)
class MonthHistory:
    """The monitor loads only HISTORY_DAYS days at start. When the current month began earlier than that,
    this loads the missing older readings of the month ONCE, in the background, with the same Supabase
    REST read the monitor already uses (same table, same key, read-only, no schema change).
    In CSV mode the whole file is already in memory, so nothing is needed."""
    RETRY_SECONDS = 60

    def __init__(self, reader):
        self.reader = reader
        self.lock = threading.Lock()
        self.span = None            # (start, end) that the rows below cover
        self.rows = None            # DataFrame: time, status, power
        self.status = "idle"        # idle / loading / done / error
        self.error, self.failed_at, self.loaded = None, 0.0, 0

    def can_fetch(self):
        return hasattr(self.reader, "_get") and hasattr(self.reader, "COLUMNS")

    def get(self, month_start, first_in_memory):
        """Returns (rows or None, note or None). Starts a background load when needed."""
        if first_in_memory <= month_start:
            return None, None                                      # memory already covers the whole month
        if not self.can_fetch():
            return None, (f"Readings before {first_in_memory:%d %b %H:%M} are not available in "
                          f"{getattr(self.reader, 'file', 'the data source')}.")
        span = (month_start - pd.Timedelta(seconds=config.MAX_GAP_SECONDS), first_in_memory)
        with self.lock:
            if self.span == span and self.status == "done":
                return self.rows, None
            busy = self.status == "loading"
            retry = self.status != "error" or time.time() - self.failed_at > self.RETRY_SECONDS
            if not busy and retry and (self.span != span or self.status != "done"):
                self.span, self.status, self.rows, self.loaded = span, "loading", None, 0
                threading.Thread(target=self._load, args=(span,), daemon=True).start()
                busy = True
            if busy:
                return None, (f"Older readings of this month (before {first_in_memory:%d %b}) are still loading "
                              f"from Supabase ({self.loaded:,} rows so far) - month figures will rise when done.")
            return None, (f"Could not load this month's readings before {first_in_memory:%d %b} ({self.error}). "
                          f"Retrying every minute.")

    def _load(self, span):
        start, end = span
        rows, last_id = [], None
        try:
            while True:
                params = [("select", self.reader.COLUMNS), ("order", "id.asc"), ("limit", self.reader.PAGE),
                          ("created_at", f"gte.{start.isoformat()}"), ("created_at", f"lt.{end.isoformat()}")]
                if last_id is not None:
                    params.append(("id", f"gt.{last_id}"))
                page = self.reader._get(params)
                if not page:
                    break
                rows += page
                last_id = page[-1]["id"]
                with self.lock:
                    self.loaded = len(rows)
                if len(page) < self.reader.PAGE:
                    break
            from data_cleaning import clean, prepare_columns       # same cleaning as the live data
            if rows:
                df = clean(prepare_columns(pd.DataFrame(rows)))[["time", "status", "power"]]
            else:
                df = pd.DataFrame({"time": pd.Series(dtype=f"datetime64[ns, {config.TIMEZONE}]"),
                                   "status": pd.Series(dtype=object), "power": pd.Series(dtype=float)})
            with self.lock:
                if self.span == span:
                    self.rows, self.status, self.error = df, "done", None
            print(f"[billing] loaded {len(df):,} older readings of this month ({start:%d %b} - {end:%d %b %H:%M})")
        except Exception as err:                                   # never break the dashboard
            with self.lock:
                if self.span == span:
                    self.status, self.error, self.failed_at = "error", str(err)[:160], time.time()
            print(f"[billing] could not load older readings of this month: {err}")


def month_frame(data, history_rows, month_start):
    """time/status/power for the current month: older Supabase rows (if any) + rows in memory."""
    cut = month_start - pd.Timedelta(seconds=config.MAX_GAP_SECONDS)
    live = data.loc[data["time"] >= cut, ["time", "status", "power"]]
    if history_rows is None or history_rows.empty:
        return live.reset_index(drop=True)
    older = history_rows[history_rows["time"] < data["time"].iloc[0]]
    return pd.concat([older, live], ignore_index=True)


# ====================================================================== command line (manager, on the dashboard computer)
def main():
    ap = argparse.ArgumentParser(description="Show or change the room's free allowance and rate.")
    ap.add_argument("--allowance", type=float, help="monthly free allowance in kWh")
    ap.add_argument("--rate", type=float, help="rate in Rs per kWh")
    ap.add_argument("--show", action="store_true", help="only show the current settings")
    a = ap.parse_args()
    current = load_settings()
    if a.allowance is None and a.rate is None:
        print(json.dumps(current, indent=2))
        return
    allowance = a.allowance if a.allowance is not None else current["allowance_kwh"]
    rate = a.rate if a.rate is not None else current["rate_per_kwh"]
    if allowance is None:
        raise SystemExit("Set the allowance too:  python billing.py --allowance <kWh> --rate <Rs per kWh>")
    try:
        saved = save_settings(allowance, rate)
    except SettingsError as err:
        raise SystemExit(f"Not saved: {err}")
    print(f"Saved to {config.BILLING_SETTINGS_FILE}: allowance {saved['allowance_kwh']:g} kWh/month, "
          f"rate Rs {saved['rate_per_kwh']:g}/kWh. The running dashboard picks this up within a minute.")


if __name__ == "__main__":
    main()
