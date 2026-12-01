"""Deterministic report generation. Every finding carries its evidence; reports are revisioned by input hash.

A report is regenerated only when its inputs hash differently. Old revisions are kept, so the
journal shows what was known at the time rather than re-deriving the past with current baselines.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from statistics import median, pstdev

from pymongo.errors import DuplicateKeyError

from .analytics import baseline as bl
from .analytics import running as rn
from .analytics.recommend import RULES_VERSION, recommend
from .connectors.base import GARMIN_PROPRIETARY, Samples
from .db import first_weekday, get_setting, many, next_id, one, plain, utc_now
from .db import week_start

REPORT_VERSION = "report-2.24"  # 2.24: run score summary wording; 2.23: a 1–100 durability score per run; 2.22: session durability on every run (endurance.py), athlete-reported fatigue onset, breathing and legs; 2.21: where a slowdown happened, decoupling suitability, pacing windows named; 2.20: Apple Watch runs and nights, heart-rate-reserve zones without Garmin's, insights on one HRV method; 2.19: Garmin only (no recording app or external sensor, no Samsung night); 2.18: overnight HRV shape and 7-day stability findings; 2.17: lap spread hill-adjusted on hilly runs; 2.16: one partial for a tail of short laps, pacing advice in context; 2.15: Garmin's in-run performance condition, stamina, threshold share; 2.14: the recording app and an external heart-rate sensor; 2.13: our VO2 max per run, the watch that recorded it; 2.12: step length; 2.11: a verdict on each run (verdict.py); 2.10: HR quality skips the warm-up, hill-adjusted; 2.9: heart-rate quality on each run; 2.8: last night with the Samsung watch; 2.7: heat-loosened bars, out-and-back pacing; 2.6: heat on each run; 2.5: "Aerobic decoupling" wording; 2.4: Garmin readiness on the run's day; 2.3: athlete context, intent-aware next focus, data classification; 2.0: plans, run intent, insight novelty/state; 2.1: R1e  # 1.1: boolean check-in flags, wording; 1.2: subjective-only rule R4s; 1.3: wording; 1.4: device eras ; 1.5: sparkline while learning; 1.6: best efforts, run story, GAP splits
ALGORITHMS = {"report": REPORT_VERSION, "baseline": bl.BASELINE_VERSION, "running": rn.RUNNING_VERSION, "rules": RULES_VERSION}

CORE_METRICS = ("sleep_duration", "resting_hr", "hrv_overnight_avg")
METRIC_TITLES = {"sleep_duration": "Sleep", "resting_hr": "Resting heart rate", "hrv_overnight_avg": "Overnight HRV"}
CATEGORY = {"sleep_duration": "sleep", "resting_hr": "recovery", "hrv_overnight_avg": "recovery"}


# ---------------------------------------------------------------- formatting for template statements

def fmt_duration(s: float) -> str:
    m = int(round(s / 60.0))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def fmt_value(metric: str, v: float) -> str:
    if metric == "sleep_duration":
        return fmt_duration(v)
    return f"{v:.0f} {'bpm' if metric == 'resting_hr' else 'ms'}"


def fmt_delta(metric: str, d: float) -> str:
    sign = "+" if d > 0 else "−" if d < 0 else "±"
    if metric == "sleep_duration":
        return f"{sign}{fmt_duration(abs(d))}"
    return f"{sign}{abs(d):.0f} {'bpm' if metric == 'resting_hr' else 'ms'}"


def fmt_duration_s(s: float) -> str:
    s = int(round(s))
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_pace(s_per_km: float) -> str:
    m, s = divmod(int(round(s_per_km)), 60)
    return f"{m}:{s:02d} /km"


# ---------------------------------------------------------------- queries

def series(conn, source: str, metric: str, until: str, method: str | None = None) -> dict[str, float]:
    q = {"source": source, "metric": metric, "state": "measured", "local_date": {"$lte": until}}
    if method:
        q["method"] = method
    return {r["local_date"]: r["value"] for r in conn.daily_observation.find(q, {"_id": 0, "local_date": 1, "value": 1})}


def hrv_series(conn, source: str, until: str) -> dict[str, float]:
    """Overnight HRV by day, in the measurement method of the latest night only (Garmin's, Apple's RMSSD or Apple's SDNN
    are never mixed)."""
    r = conn.daily_observation.find_one({"source": source, "metric": "hrv_overnight_avg", "state": "measured", "local_date": {"$lte": until}},
                                        sort=[("local_date", -1)])
    return series(conn, source, "hrv_overnight_avg", until, r["method"]) if r else {}


def daytime_rhr_days(conn, source: str, until: str) -> set[str]:
    """Days whose resting heart rate is Garmin's from a day it measured no sleep (the watch wasn't worn overnight): a
    daytime value, so it's never compared with the usual nor part of it."""
    off = [r["local_date"] for r in conn.daily_observation.find(
        {"source": source, "metric": "asleep_measured_s", "state": "measured", "value": 0, "local_date": {"$lte": until}}, {"local_date": 1})]
    return {r["local_date"] for r in conn.daily_observation.find(
        {"source": source, "metric": "resting_hr", "method": "garmin_daily_rhr", "local_date": {"$in": off}}, {"local_date": 1})}


def watch_family(method: str | None) -> str:
    """The watch a reading came from, by its method's prefix: "garmin", "apple", "samsung"..."""
    return (method or "").split("_", 1)[0]


def rhr_series(conn, source: str, until: str, all_watches: bool = False) -> dict[str, float]:
    """Resting heart rate by day, without the daytime-only days (see daytime_rhr_days). Only the current watch's
    readings (the watch of the newest one): watches define resting heart rate differently (Apple's read about 5 bpm above
    Garmin's for the same person), so medians, trends and baselines never mix them. all_watches: every reading, for
    charts and records."""
    skip = daytime_rhr_days(conn, source, until)
    q = {"source": source, "metric": "resting_hr", "state": "measured", "local_date": {"$lte": until}}
    rows = list(conn.daily_observation.find(q, {"_id": 0, "local_date": 1, "value": 1, "method": 1}))
    if not all_watches:
        latest = conn.daily_observation.find_one({"source": source, "metric": "resting_hr", "state": "measured"}, {"method": 1},
                                                 sort=[("local_date", -1)])
        fam = watch_family((latest or {}).get("method"))
        rows = [r for r in rows if watch_family(r.get("method")) == fam]
    return {r["local_date"]: r["value"] for r in rows if r["local_date"] not in skip}


def day_obs(conn, source: str, d: str) -> dict[str, dict]:
    return {r["metric"]: r for r in many(conn.daily_observation, {"source": source, "local_date": d})}


def checkin_for(conn, d: str) -> dict | None:
    return one(conn.checkin, {"local_date": d, "deleted": False}, sort=[("client_updated_at", -1)])


def activities(conn, source: str, start: str, end: str) -> list[dict]:
    return many(conn.activity, {"source": source, "local_date": {"$gte": start, "$lte": end}, "sport": {"$ne": "other"}},
                sort=[("start_utc", 1)])


def activity_by_source_id(conn, source: str, sid: str) -> dict | None:
    return one(conn.activity, {"source": source, "source_id": sid})


def laps_for(conn, aid: int) -> list[dict]:
    """The run's laps as stored, with a run of 1 km auto-laps ending in one partial (rn.merge_short_tail)."""
    return rn.merge_short_tail(many(conn.activity_lap, {"activity_id": aid}, sort=[("idx", 1)]))


def samples_for(conn, aid: int) -> Samples | None:
    r = one(conn.activity_samples, {"activity_id": aid})
    return Samples.from_json(r["samples"]) if r else None


def watch(conn) -> str:
    """The account's watch: "garmin" (default) or "apple" (the iPhone app uploads from Apple Health)."""
    return get_setting(conn, "watch", "garmin")


def watch_maker(conn) -> str:
    """The maker named on the watch's own numbers ("Garmin's VO2 max", "Apple's")."""
    return "Apple" if watch(conn) == "apple" else "Garmin"


def vo2_metric(conn) -> str:
    """The daily metric holding the watch's own VO2 max: Garmin's, or Apple's (its "Cardio Fitness")."""
    return "apple_vo2max_running" if watch(conn) == "apple" else "garmin_vo2max_running"


def garmin_setting(conn, key: str):
    """One of Garmin's own stored numbers (fitness snapshot, threshold, predictions), or None while the account's watch is
    Apple's: they'd only be Garmin's last values from before the switch."""
    return None if watch(conn) == "apple" else get_setting(conn, key, None)


def is_apple(r: dict | None) -> bool:
    """A record from the Apple Watch (a run, or a day's reading)."""
    return bool(r) and (r.get("manufacturer") == "Apple" or str(r.get("method") or "").startswith("apple_"))


def watch_switch_era(conn, source: str, d: date) -> date | None:
    """Where the latest watch switch on or before d starts a new era: the day after the previous watch's last data on or
    before the switch (Garmin's last run or reading before moving to Apple, or the reverse). None without a switch, or
    when the previous watch left no data (an account that started on Apple keeps its whole Apple Health history)."""
    ds = d.isoformat()
    sw = [x for x in get_setting(conn, "watch_switches", []) or [] if x["from"] <= ds]
    if not sw:
        return None
    to_apple = sw[-1]["watch"] == "apple"
    meth = {"$not": {"$regex": "^apple_"}} if to_apple else {"$regex": "^apple_"}
    maker = {"$ne": "Apple"} if to_apple else "Apple"
    o = conn.daily_observation.find_one({"source": source, "state": "measured", "method": meth, "local_date": {"$lte": sw[-1]["from"]}},
                                        {"local_date": 1}, sort=[("local_date", -1)])
    a = conn.activity.find_one({"source": source, "manufacturer": maker, "local_date": {"$lte": sw[-1]["from"]}},
                               {"local_date": 1}, sort=[("local_date", -1)])
    last = max([x["local_date"] for x in (o, a) if x], default=None)
    return date.fromisoformat(last) + timedelta(days=1) if last else None


def device_era_start(conn, source: str, d: date) -> date | None:
    """First day of the device era containing d. A switch between Garmin and the Apple Watch (Settings) starts one (see
    watch_switch_era); within a maker, it's inferred from activity device IDs (daily payloads carry none): the era starts
    the day after the last run recorded by a different device of the same maker. Precision is limited to the days
    between runs."""
    eras = [e for e in (runs_era_start(conn, source, d), watch_switch_era(conn, source, d)) if e is not None and e <= d]
    return max(eras) if eras else None


def runs_era_start(conn, source: str, d: date) -> date | None:
    """First day of the device era containing d, inferred from activity device IDs (daily payloads carry none).
    The era starts the day after the last run recorded by a different device of the same maker. Precision is limited
    to the days between runs."""
    rows = list(conn.activity.find({"source": source, "device_id": {"$ne": None}},
                                   {"_id": 0, "local_date": 1, "device_id": 1, "manufacturer": 1}, sort=[("start_utc", 1)]))
    if not rows:
        return None
    ds = d.isoformat()
    before = [r for r in rows if r["local_date"] <= ds]
    maker = lambda r: (r.get("manufacturer") or "garmin").lower()  # noqa: E731 (runs from before makers were kept are Garmin's)
    cur = before[-1] if before else rows[0]
    current = cur["device_id"]
    others = [r["local_date"] for r in before if r["device_id"] != current and maker(r) == maker(cur)
              and r["local_date"] > max([x["local_date"] for x in before if maker(x) != maker(cur)], default="")]
    if others:
        return date.fromisoformat(max(others)) + timedelta(days=1)
    # No change since switching makers: the era in force at the switch carries on
    prev = [r for r in before if maker(r) != maker(cur)]
    return runs_era_start(conn, source, date.fromisoformat(prev[-1]["local_date"])) if prev else None


def zone_source(conn) -> str:
    """The runner's choice: "shared" (one set for every watch), "per_watch", "custom" (their own numbers, every watch) or
    "none". The old "garmin" value is "shared": the zones it used stay exactly as they were."""
    v = get_setting(conn, "hr_zone_source", "shared")
    return "shared" if v == "garmin" else v


def garmin_hr_zones(conn) -> dict | None:
    """Garmin's own heart-rate zones (with its maximum), unless the runner chose not to use zones."""
    if zone_source(conn) == "none":
        return None
    return get_setting(conn, "source_hr_zones", None)


def custom_hr_zones(conn) -> dict | None:
    floors = get_setting(conn, "hr_zones_custom", None)
    return {"floors": floors, "method": "CUSTOM", "max_hr": None, "lthr": None, "profile": "CUSTOM", "source": "custom"} if floors else None


def is_garmin_run(a: dict | None) -> bool:
    # Garmin's own runs (the demo source stands in for Garmin); Apple, Samsung and Watchletic (Galaxy Watch) runs aren't
    return a is not None and not is_apple(a) and (a.get("manufacturer") or "garmin").lower() in ("garmin", "fixture")


def hr_zones(conn, a: dict | None = None) -> dict | None:
    """The heart-rate zones to use, for one run (a) or the account. Never a watch's zones on another watch's run without
    the runner choosing so:
    - custom: the runner's own numbers, for every watch;
    - shared: one set for every watch: their own numbers if entered, else the zones imported from Garmin, else derived;
    - per_watch: Garmin's zones for Garmin runs, derived ones (heart-rate reserve) for other watches' runs; without a run,
      the current watch's;
    - none: no zones."""
    src = zone_source(conn)
    if src == "none":
        return None
    garmin, derived = get_setting(conn, "source_hr_zones", None), get_setting(conn, "derived_hr_zones", None)
    if src in ("custom", "shared") and custom_hr_zones(conn):
        return custom_hr_zones(conn)
    if src == "per_watch":
        on_garmin = is_garmin_run(a) if a is not None else get_setting(conn, "watch", "garmin") == "garmin"
        return (garmin if on_garmin else derived) or derived or garmin
    return garmin or derived


def zone_label(z: dict | None) -> str | None:
    """Where zones come from, in plain words, for the apps and exports."""
    if not z:
        return None
    if z.get("source") == "custom":
        return "your own zones"
    if z.get("source") == "garmin":
        how = {"HR_MAX": f"% of max HR {z.get('max_hr')}", "LTHR": f"% of threshold HR {z.get('lthr')}", "HRR": "% of heart-rate reserve"}
        return "your zones, imported from your Garmin profile" + (f" ({how[z['method']]})" if z.get("method") in how else "")
    return f"worked out from your maximum ({z.get('max_hr')}) and resting heart rate ({z.get('resting_hr')})" if z.get("resting_hr") \
        else f"worked out from your maximum heart rate ({z.get('max_hr')})"


ZONE_FLOORS_PCT = (0.5, 0.6, 0.7, 0.8, 0.9)  # zones 1-5 start at 50/60/70/80/90%, Garmin's default split


def derive_hr_zones(conn, source: str, today: date) -> None:
    """Zones for an account without Garmin's: floors at 50–90% of heart-rate reserve (Karvonen) from the maximum the
    estimates use (yours, or the highest you've held for a minute; cardio.hr_max, which never reads these zones) and the
    28-day median resting heart rate; % of maximum while there's no resting heart rate yet. Stored as a setting so every
    reader gets the same zones without recomputing them."""
    from .cardio import hr_max, rest_on
    hm = hr_max(conn, source, today)["value"]
    if not hm:
        return
    rest = rest_on(conn, source, today.isoformat())
    floors = [round((rest or 0) + p * (hm - (rest or 0))) for p in ZONE_FLOORS_PCT]
    zones = {"floors": floors, "method": "HRR" if rest else "HR_MAX", "max_hr": round(hm), "resting_hr": round(rest) if rest else None,
             "lthr": None, "profile": "DERIVED", "source": "derived"}
    if get_setting(conn, "derived_hr_zones", None) != zones:
        from .db import set_setting
        set_setting(conn, "derived_hr_zones", zones)


def data_cutoff(conn, source: str) -> str | None:
    r = one(conn.source_connection, {"source": source})
    return r["last_success_at"] if r else None


# ---------------------------------------------------------------- revisioned storage

def input_hash(inputs: object) -> str:
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()[:20]


def save_report(conn, rtype: str, key: str, local_date: str, body: dict, ihash: str, cutoff: str | None) -> dict:
    prev = one(conn.report, {"type": rtype, "subject_key": key}, sort=[("revision", -1)])
    if prev and prev["input_hash"] == ihash:
        return prev["body"]
    rev = (prev["revision"] + 1) if prev else 1
    body.update(revision=rev, input_hash=ihash, generated_at=utc_now(), data_cutoff=cutoff, algorithm_version=ALGORITHMS)
    body["id"] = next_id(conn, "report")
    body = plain(body)
    try:
        conn.report.insert_one({"id": body["id"], "type": rtype, "subject_key": key, "local_date": local_date, "revision": rev,
                                "generated_at": body["generated_at"], "data_cutoff": cutoff or "", "input_hash": ihash,
                                "algorithm_version": ALGORITHMS, "body": body})
    except DuplicateKeyError:
        # Another process (the hourly sync, or a second request) wrote this revision a moment ago: use the newest one
        latest = one(conn.report, {"type": rtype, "subject_key": key}, sort=[("revision", -1)])
        return latest["body"]
    return body


def latest_body(conn, rtype: str, filt: dict | None = None) -> dict | None:
    """Body of the newest report of a type (by date, then revision)."""
    r = one(conn.report, {"type": rtype, **(filt or {})}, sort=[("local_date", -1), ("revision", -1)])
    return r["body"] if r else None


# ---------------------------------------------------------------- morning report

def metric_finding(conn, source: str, metric: str, d: date, obs_row) -> dict | None:
    ds = d.isoformat()
    fid = f"m:{ds}:{metric}"
    if obs_row is None or obs_row["state"] != "measured":
        # Today's value isn't in yet: point to the most recent measured one (last 3 days) so it doesn't look lost
        prior = {k: v for k, v in series(conn, source, metric, (d - timedelta(days=1)).isoformat()).items()
                 if k >= (d - timedelta(days=3)).isoformat()}
        last = {"date": max(prior), "value": prior[max(prior)]} if prior else None
        return {"id": fid, "last": last, "category": CATEGORY[metric], "metric": metric, "title": METRIC_TITLES[metric], "status": "missing",
                "statement": f"No {METRIC_TITLES[metric].lower()} recorded for {ds}" + (" (not yet synced)." if obs_row is None else "."),
                "observed": None, "comparison": None, "delta": None, "priority": 9,
                "evidence": {"record_ids": [], "date_range": [ds, ds]}, "sample_size": 0, "coverage": None,
                "limitations": ["Missing data is shown as missing, never as zero."], "interpretation": None,
                "algorithm_version": bl.BASELINE_VERSION, "derived": False}
    value, method = obs_row["value"], obs_row["method"]
    # HRV comparability: only compare measurements of the same method
    s = rhr_series(conn, source, ds) if metric == "resting_hr" else series(conn, source, metric, ds, method if metric == "hrv_overnight_avg" else None)
    era = device_era_start(conn, source, d)
    b = bl.compute_baseline(s, d, era_start=era)
    window_days = bl.WINDOW_DAYS
    base = {
        "id": fid, "category": CATEGORY[metric], "metric": metric, "title": METRIC_TITLES[metric],
        "observed": {"value": value, "unit": obs_row["unit"], "date": ds, "method": method, "label": obs_row["label"]},
        "evidence": {"record_ids": [obs_row["source_record_id"] or f"{source}:{ds}:{metric}"] + [f"{source}:{x}:{metric}" for x in b.dates],
                     "date_range": [b.window_start, ds]},
        "sample_size": b.n, "coverage": {"valid_days": b.n, "window_days": window_days},
        "algorithm_version": bl.BASELINE_VERSION, "derived": True,
        "limitations": [], "interpretation": None,
    }
    if metric == "hrv_overnight_avg":
        base["limitations"].append("Compared only with overnight HRV of the same measurement type.")
    if era is not None and era > d - timedelta(days=window_days):
        base["limitations"].append(f"Your watch changed around {era.isoformat()}; earlier days aren't compared, "
                                   "because different devices measure differently.")
        base["device_era_start"] = era.isoformat()
    # Raw 14-day trend (descriptive), shown even while the personal range is still being learned
    base["sparkline"] = [{"date": k, "value": s[k]} for k in sorted(s)
                         if k >= (d - timedelta(days=13)).isoformat() and (era is None or k >= era.isoformat())]
    if metric == "resting_hr" and ds not in s:  # today's is a daytime value (no night on the watch): shown, not compared
        base.update(status="not_compared", priority=8, comparison=None, delta=None,
                    statement=f"{METRIC_TITLES[metric]} {fmt_value(metric, value)}, a daytime value: the watch wasn't worn "
                              "overnight, so it isn't compared with your usual.")
        base["limitations"].append("Garmin's resting heart rate from a day without a night on the watch is left out of your usual and of comparisons.")
        return base
    if not b.sufficient:
        base.update(status="learning", priority=8, comparison=None, delta=None,
                    statement=f"{METRIC_TITLES[metric]} {fmt_value(metric, value)}. Still learning your usual range ({b.n} of {bl.MIN_VALID} days needed).")
        base["limitations"].append(f"Personal range needs at least {bl.MIN_VALID} valid days in the previous {window_days}.")
        return base
    dev = bl.deviation(metric, value, b)
    sus = dev.beyond_threshold and bl.sustained(metric, s, d, era_start=era)
    th = bl.THRESHOLDS[metric]
    base["comparison"] = {"kind": "personal_reference_range", "median": b.median, "q1": b.q1, "q3": b.q3, "n": b.n,
                          "window": [b.window_start, b.window_end],
                          "threshold": {k: th[k] for k in ("abs", "pct") if k in th}, "concern_direction": th["concern"]}
    base["delta"] = {"abs": round(dev.delta_abs, 2), "pct": round(dev.delta_pct, 1) if dev.delta_pct is not None else None}
    rel = "above" if dev.direction == "up" else "below" if dev.direction == "down" else "at"
    if dev.beyond_threshold:
        base.update(status="sustained" if sus else "outside", priority=1 if sus else 2)
        base["statement"] = (f"{METRIC_TITLES[metric]} {fmt_value(metric, value)}, {fmt_delta(metric, dev.delta_abs)} vs your usual "
                             f"{fmt_value(metric, b.median)}" + (f" — {bl.SUSTAINED_DAYS} days in a row." if sus else "."))
        base["interpretation"] = "Outside your personal range in the direction that may deserve attention. One reading alone is often noise."
    else:
        base.update(status="within", priority=5)
        base["statement"] = f"{METRIC_TITLES[metric]} {fmt_value(metric, value)}, {rel} your usual {fmt_value(metric, b.median)}." if rel != "at" else \
            f"{METRIC_TITLES[metric]} {fmt_value(metric, value)}, right at your usual level."
        base["interpretation"] = "Within your usual variation."
    base["limitations"].append("Personal reference range (28-day median and interquartile range), not a clinical norm.")
    return base


def load_finding(conn, source: str, d: date) -> dict | None:
    end = d - timedelta(days=1)  # completed days only
    acts = activities(conn, source, (d - timedelta(days=35)).isoformat(), end.isoformat())
    last7 = rn.workload(acts, (end - timedelta(days=6)).isoformat(), end.isoformat())
    prior = rn.workload(acts, (end - timedelta(days=34)).isoformat(), (end - timedelta(days=7)).isoformat())
    if prior["runs"] < 4:
        return None
    weekly_mean = prior["moving_s"] / 4.0
    ratio = last7["moving_s"] / weekly_mean if weekly_mean else None
    fid = f"m:{d.isoformat()}:load7"
    high = ratio is not None and ratio > 1.5
    return {
        "id": fid, "category": "training_load", "metric": "running_moving_time_7d", "title": "Running time, last 7 days",
        "observed": {"value": last7["moving_s"], "unit": "s", "runs": last7["runs"], "distance_m": last7["distance_m"]},
        "comparison": {"kind": "prior_4_week_weekly_mean", "value": round(weekly_mean), "window": [prior["start"], prior["end"]], "n": prior["runs"]},
        "delta": {"abs": round(last7["moving_s"] - weekly_mean), "pct": round(100 * (ratio - 1), 1) if ratio else None},
        "status": "outside" if high else "within", "priority": 3 if high else 6,
        "statement": (f"{fmt_duration(last7['moving_s'])} of running in the last 7 days ({last7['runs']} runs), "
                      f"vs a weekly average of {fmt_duration(weekly_mean)} over the previous 4 weeks."),
        "interpretation": "Noticeably more than your recent weekly average." if high else "Similar to your recent weeks.",
        "evidence": {"record_ids": last7["activity_ids"] + prior["activity_ids"], "date_range": [prior["start"], last7["end"]]},
        "sample_size": last7["runs"] + prior["runs"], "coverage": None,
        "limitations": ["Trailing 7 completed days, not the calendar week.", "Describes volume only; not an injury-risk estimate."],
        "algorithm_version": rn.RUNNING_VERSION, "derived": True,
    }


def build_morning(conn, source: str, d: date, synthetic: bool) -> dict:
    ds = d.isoformat()
    obs = day_obs(conn, source, ds)
    checkin = checkin_for(conn, ds)
    findings = [metric_finding(conn, source, m, d, obs.get(m)) for m in CORE_METRICS]
    lf = load_finding(conn, source, d)
    if lf:
        findings.append(lf)
    signals: dict[str, list[str]] = {}
    for f in findings:
        if f["status"] in ("outside", "sustained"):
            group = {"sleep_duration": "sleep", "running_moving_time_7d": "load"}.get(f["metric"], "overnight_autonomic")
            signals.setdefault(group, []).append(f["id"])
            if f["status"] == "sustained":
                signals.setdefault("sustained", []).append(f["id"])
    if checkin and ((checkin.get("energy") or 5) <= 2 or (checkin.get("recovery") or 5) <= 2 or (checkin.get("soreness") or 1) >= 4):
        signals["subjective"] = ["checkin"]
    has_overnight = any(f["metric"] in CORE_METRICS and f["status"] != "missing" for f in findings)
    any_baseline = any(f.get("comparison") and f["metric"] in CORE_METRICS for f in findings)
    rec = recommend(signals, checkin, has_overnight, any_baseline)
    running_days = get_setting(conn, "running_days", [0, 2, 4, 5])
    rec["planned_run_day"] = d.weekday() in running_days
    plan_row = one(conn.day_plan, {"local_date": ds})
    plan = {"kind": plan_row["kind"], "minutes": plan_row["minutes"]} if plan_row else None
    zones = hr_zones(conn)
    rec["plan"] = plan
    rec["suggestion"] = suggestion_text(rec, plan, zones["floors"][2] if zones else None, get_setting(conn, "available_minutes", None))
    # Garmin's 5-minute overnight HRV: the night's shape and the 7-day trend, after the advice (they inform, never change it)
    from . import hrv_detail
    findings += hrv_detail.findings(conn, source, d)
    findings.sort(key=lambda f: f["priority"])
    top = [f for f in findings if f["status"] not in ("missing",)][:3]
    garmin_ctx = []
    for m in sorted(GARMIN_PROPRIETARY):
        r = obs.get(m)
        if r is not None and r["state"] == "measured":
            label = r["label"]
            if m == "garmin_training_readiness":  # say what it was built from (a score can come without a night's data)
                basis = readiness_basis(conn, garmin_day(conn, source, ds))
                label = " · ".join(x for x in ((label or "").replace("_", " ").lower(), basis) if x) or None
            garmin_ctx.append({"metric": m, "value": r["value"], "unit": r["unit"], "label": label, "origin": "Garmin"})
    completeness = {m: (obs[m]["state"] if m in obs else "not_synced") for m in CORE_METRICS}
    completeness["checkin"] = checkin is not None
    recent = activities(conn, source, (d - timedelta(days=7)).isoformat(), ds)
    recent_run = None
    if recent:
        a = recent[-1]
        recent_run = {k: a[k] for k in ("source_id", "local_date", "name", "distance_m", "moving_s", "avg_hr", "start_utc")}
    # The app no longer asks how you feel: Garmin's data drives the advice (a check-in, if one exists, still counts)
    checkin_prompt = {"ask": False, "reason": None}
    body = {
        "type": "morning", "local_date": ds, "synthetic": synthetic, "checkin_prompt": checkin_prompt,
        "provisional": completeness["sleep_duration"] != "measured",
        "headline": headline(rec, findings, checkin), "recommendation": rec,
        "top_finding_ids": [f["id"] for f in top], "findings": findings, "garmin_context": garmin_ctx,
        "completeness": completeness, "checkin": checkin, "recent_run": recent_run, "narrative": None,
    }
    inputs = {"findings": [{k: f.get(k) for k in ("id", "observed", "comparison", "status", "last")} for f in findings],
              "checkin": checkin, "running_days": running_days, "garmin": garmin_ctx, "recent": recent_run, "v": ALGORITHMS,
              "plan": plan, "available": get_setting(conn, "available_minutes", None), "zones": zones,
              # everything displayed, so no input that changes the text can leave an old revision in place
              "shown": [body["headline"], rec["suggestion"], rec["reason"], checkin_prompt]}
    return save_report(conn, "morning", ds, ds, body, input_hash(inputs), data_cutoff(conn, source))


def headline(rec: dict, findings: list[dict], checkin: dict | None) -> str:
    st, rule = rec["state"], rec["rule_id"]
    if rule == "R0":
        return "You reported feeling unwell or in pain."
    if st == "insufficient_data":
        return {"R1b": "Still learning your usual ranges.", "R1d": "Still learning your usual ranges, and you feel fine.",
                "R1c": "No overnight data yet, but you feel fine."}.get(rule, "Waiting for today's data.")
    if rule == "R4s":
        # Only call readings typical when there are comparable readings
        typical = any(f["status"] == "within" and f.get("comparison") for f in findings if f["metric"] in CORE_METRICS)
        return "Readings look typical, but you feel less recovered." if typical else "You feel less recovered today."
    if rule == "R1e":
        return "Recent running is well above your usual." if "load" in rec.get("reason", "") or "running" in rec.get("reason", "") \
            else "One reading stands out; ranges still being learned."
    off = [f for f in findings if f["status"] in ("outside", "sustained")]
    within = [f for f in findings if f["status"] == "within"]
    if st == "consider_easier":
        return "Mixed recovery signals today." if within else "Several recovery signals are off today."
    if rule == "R3":
        return f"{off[0]['title']} is outside your usual range." if off else "One reading is outside your usual range."
    if rule == "R4":
        return "Mostly typical, with one reading to watch."
    return "Recovery signals look typical today."


HARD_KINDS = {"tempo", "intervals", "race"}
PLAN_NAMES = {"easy": "easy run", "long": "long run", "tempo": "tempo run", "intervals": "interval session", "race": "race",
              "other": "planned session"}


def suggestion_text(rec: dict, plan: dict | None = None, easy_ceiling: float | None = None, available_min: int | None = None) -> str:
    """What to do today. With a plan, the advice speaks to that session; numbers come only from the runner's own
    settings (planned minutes, usual time) and Garmin zones."""
    st, suppress = rec["state"], rec["suppress_intensity"]
    if plan:
        kind = plan["kind"]
        name = PLAN_NAMES.get(kind, "planned session")
        mins = f" of about {plan['minutes']} min" if plan.get("minutes") else ""
        easy_hint = f" Keep it below {round(easy_ceiling)} bpm to stay easy." if easy_ceiling else ""
        if kind == "rest":
            return "Rest day planned. That fits." if st != "usual_plan" or suppress else "Rest day planned. Enjoy it."
        if st == "consider_easier":
            return (f"Consider swapping the {name} for an easy run or rest." if kind in HARD_KINDS else
                    f"Consider keeping the {name} short and easy, or resting.") + (easy_hint if kind != "race" else "")
        if st == "insufficient_data" or suppress:
            return (f"Keep the {name} conditional on how you feel; make the hard parts optional." if kind in HARD_KINDS else
                    f"An {name}{mins} by feel fits." if kind == "easy" else f"Your {name}{mins} is fine; keep the effort comfortable.")
        return f"Go ahead with your {name}{mins}." + (easy_hint if kind == "easy" else "")
    if not rec["planned_run_day"] and st != "consider_easier":
        return "Not a planned running day. Rest or easy movement fits."
    if st == "usual_plan" and rec["suppress_intensity"]:
        return "Your usual plan is fine, but keep the effort easy or moderate today."
    if st == "usual_plan" and available_min:
        return f"Go ahead with your planned session (your usual is about {available_min} min)."
    return {
        "usual_plan": "Go ahead with your planned session.",
        "consider_easier": "Consider an easier or shorter session, or a rest day.",
        "insufficient_data": "Train by feel. Keep any hard session conditional on how you feel.",
    }[st]


# ---------------------------------------------------------------- post-run report

class Bounded(dict):
    """A dict that forgets its oldest entries past a size (the per-run analysis caches would otherwise grow forever)."""
    def __init__(self, size: int = 4000):
        super().__init__()
        self.size = size

    def __setitem__(self, k, v):
        if k not in self and len(self) >= self.size:
            for old in list(self)[: self.size // 4]:
                self.pop(old, None)  # another request's thread may have evicted it already
        super().__setitem__(k, v)


_class_cache: dict[tuple, dict] = Bounded()


def run_key(conn, a: dict) -> tuple:
    """Cache key for anything computed from a run's samples: per user database and per revision of the run (a re-read
    run, e.g. with corrected samples, gets a new updated_at)."""
    return conn.name, a["id"], a["content_hash"], a.get("updated_at")


def run_analysis(conn, a: dict) -> dict:
    key = run_key(conn, a)
    if key not in _class_cache:
        laps = laps_for(conn, a["id"])
        s = samples_for(conn, a["id"])
        dc = rn.decoupling(s, laps, a["distance_m"], a["elevation_gain_m"])
        # One classification for the whole report: the grade-adjusted one the drift analysis used
        _class_cache[key] = {"classification": dc["classification"], "decoupling": dc}
    return _class_cache[key]


_effort_cache: dict[tuple, dict] = Bounded()

EFFORT_LABELS = {"1k": "1 km", "5k": "5 km", "10k": "10 km", "half": "half marathon"}


def efforts_for(conn, a: dict) -> dict:
    key = run_key(conn, a)
    if key not in _effort_cache:
        _effort_cache[key] = rn.best_efforts(samples_for(conn, a["id"]))
    return _effort_cache[key]


def records(conn, source: str) -> dict:
    """Best effort per distance across synced history, with the progression of bests over time."""
    out: dict[str, dict] = {}
    for a in activities(conn, source, "0000-01-01", "9999-12-31"):
        for k, e in efforts_for(conn, a).items():
            r = out.setdefault(k, {"label": EFFORT_LABELS[k], "best": None, "progression": []})
            if r["best"] is None or e["elapsed_s"] < r["best"]["elapsed_s"]:
                r["best"] = {**e, "date": a["local_date"], "source_id": a["source_id"]}
                r["progression"].append({"date": a["local_date"], "elapsed_s": e["elapsed_s"], "source_id": a["source_id"]})
    return out


def build_post_run(conn, source: str, sid: str, synthetic: bool) -> dict | None:
    from .readiness import run_load  # readiness imports this module
    a = activity_by_source_id(conn, source, sid)
    if a is None or a["sport"] == "other":
        return None
    d = date.fromisoformat(a["local_date"])
    laps = laps_for(conn, a["id"])
    an = run_analysis(conn, a)
    splits = rn.splits_from_laps(laps)
    findings = []
    pace = rn.moving_pace(a["distance_m"], a["moving_s"])
    complete = [s for s in splits if s.complete and s.pace_s_per_km]
    if len(complete) >= 4 and an["classification"]["kind"] == "steady":
        paces = [s.pace_s_per_km for s in complete]
        first, second = rn.halves(paces)  # the app's one definition of the halves; recorded pace for the numbers shown
        gap = {d["idx"]: d.get("gap_pace_s_per_km") for d in rn.split_details(samples_for(conn, a["id"]), laps, None)}
        adj_paces = [gap.get(s.idx) or s.pace_s_per_km for s in complete]
        adj = rn.fade(adj_paces)  # and hill-adjusted for the verdict, as everywhere
        # The spread between laps hill-adjusted too, when any lap had a gradient: an uphill lap is slower by terrain, not pacing
        graded = any(gap.get(s.idx) for s in complete)
        spread = adj_paces if graded else paces
        cv = pstdev(spread) / (sum(spread) / len(spread))
        findings.append({
            "id": f"r:{sid}:pacing", "category": "running", "metric": "split_consistency", "title": "Pacing",
            "observed": {"value": round(100 * cv, 1), "unit": "%", "first_half_pace_s_per_km": round(first, 1),
                         "second_half_pace_s_per_km": round(second, 1)},
            "comparison": None, "delta": {"abs": round(second - first, 1), "pct": None},
            "status": "info", "priority": 3,
            "statement": (f"Splits varied by {100 * cv:.1f}% ({'hill-adjusted' if graded else 'moving'} pace). "
                          + (f"Second half was {abs(adj):.0f} s/km faster than the first (hill-adjusted)." if adj < -rn.FADE_S_PER_KM else
                             f"Second half was {abs(adj):.0f} s/km slower than the first (hill-adjusted)." if adj > rn.FADE_S_PER_KM else
                             "Both halves were about even.")
                          + ({"opening": " The difference comes from a quicker start; after it the pace held steady.",
                              "final": " The slowing came at the end.", "throughout": " The slowing was gradual."}
                             .get((rn.pacing_shape(adj_paces) or {}).get("where"), ""))),
            "interpretation": ("Describes pacing over the whole run's complete kilometres (halves of the run, warm-up included); "
                               "the drift analysis uses a different window (after the first 10 minutes). Hills are adjusted "
                               "for, stops are not."),
            "evidence": {"record_ids": [f"{source}:{sid}:lap{s.idx}" for s in complete], "date_range": [a["local_date"]] * 2},
            "sample_size": len(complete), "coverage": {"complete_splits": len(complete), "total_splits": len(splits)},
            "limitations": ["Incomplete final split excluded."] if len(complete) < len(splits) else [],
            "algorithm_version": rn.RUNNING_VERSION, "derived": True,
        })
    dc = an["decoupling"]
    # Heart-rate quality: when parts look unreliable, what's read from heart rate says so (the readings stay as recorded)
    hrq = rn.hr_quality(samples_for(conn, a["id"]))
    if hrq and hrq["grade"] != "good":
        dc = {**dc, "hr_caveat": f"The heart-rate recording looked {hrq['grade']} in parts of this run, so read this loosely."}
    if dc["eligible"]:
        v = dc["decoupling_pct"]
        findings.append({
            "id": f"r:{sid}:decoupling", "category": "running", "metric": "pace_hr_decoupling", "title": "Aerobic decoupling",
            "observed": {"value": v, "unit": "%"}, "comparison": {"kind": "heuristic", "value": 5.0},
            "delta": None, "status": "outside" if v > 5 else "within", "priority": 2,
            "statement": (f"Efficiency (speed per heartbeat) was {abs(v):.1f}% "
                          + ("lower" if v > 0 else "higher") + " in the second half of the steady segment."),
            "interpretation": ("Heart rate rose relative to pace. One run is not a trend." if v > 5 else
                               "Heart rate stayed stable relative to pace."),
            "evidence": {"record_ids": [f"{source}:{sid}:samples"], "date_range": [a["local_date"]] * 2},
            "sample_size": None, "coverage": {"hr_coverage": dc["hr_coverage"], "segment_moving_s": dc["segment_moving_s"]},
            "limitations": ["5% is a common coaching heuristic, not a validated threshold.", dc["method"]],
            "algorithm_version": rn.RUNNING_VERSION, "derived": True,
        })
    prior = activities(conn, source, (d - timedelta(days=120)).isoformat(), a["local_date"])
    cands = []
    for c in prior:
        if c["start_utc"] >= a["start_utc"]:
            continue
        cands.append({**c, "classification": run_analysis(conn, c)["classification"]["kind"]})
    comp = rn.similar_runs({**a, "classification": an["classification"]["kind"]}, cands) \
        if an["classification"]["kind"] == "steady" and a["distance_m"] else {"n": 0, "runs": [], "summary": None, "criteria": None}
    if comp["summary"]:
        sm = comp["summary"]
        hd = sm.get("avg_hr_delta")
        hr_part = "" if hd is None else " at a similar average HR" if abs(hd) < 1 else \
            f" at {abs(hd):.0f} bpm {'higher' if hd > 0 else 'lower'} average HR"
        findings.append({
            "id": f"r:{sid}:comparable", "category": "running", "metric": "comparable_runs", "title": "Compared with similar runs",
            "observed": {"value": pace, "unit": "s/km"}, "comparison": {"kind": "median_of_similar", "value": sm["median_pace_s_per_km"], "n": comp["n"]},
            "delta": {"abs": sm["pace_delta_s_per_km"], "pct": None}, "status": "info", "priority": 1,
            "statement": ((f"{abs(sm['pace_delta_s_per_km']):.0f} s/km {'faster' if sm['pace_delta_s_per_km'] < 0 else 'slower'} than"
                           if abs(sm["pace_delta_s_per_km"]) >= 1 else "About the same pace as")
                          + f" the median of {comp['n']} similar steady runs{hr_part}."),
            "interpretation": "Descriptive comparison; a few runs do not establish a fitness change.",
            "evidence": {"record_ids": [r["source_id"] for r in comp["runs"]],
                         "date_range": [comp["runs"][-1]["local_date"], a["local_date"]]},
            "sample_size": comp["n"], "coverage": None,
            "limitations": ["Matched on distance (±20%), elevation gain per km (±8 m) and steady effort. Weather is not considered."],
            "algorithm_version": rn.RUNNING_VERSION, "derived": True,
        })
    # Best efforts in this run, compared with every earlier run in synced history
    mine = efforts_for(conn, a)
    earlier = [x for x in activities(conn, source, "0000-01-01", a["local_date"]) if x["start_utc"] < a["start_utc"]]
    best_efforts = {}
    for k, e in mine.items():
        prev = [efforts_for(conn, x)[k]["elapsed_s"] for x in earlier if k in efforts_for(conn, x)]
        best_efforts[k] = {**e, "label": EFFORT_LABELS[k], "previous_best_s": min(prev) if prev else None,
                           "is_best": bool(prev) and e["elapsed_s"] < min(prev), "compared_runs": len(prev)}
    new_bests = [k for k, e in best_efforts.items() if e["is_best"]]
    if new_bests:
        k = max(new_bests, key=lambda x: rn.BEST_EFFORT_DISTANCES[x])
        e = best_efforts[k]
        findings.append({
            "id": f"r:{sid}:best_{k}", "category": "running", "metric": "best_effort", "title": f"New best {e['label']}",
            "observed": {"value": e["elapsed_s"], "unit": "s"}, "comparison": {"kind": "previous_best", "value": e["previous_best_s"], "n": e["compared_runs"]},
            "delta": {"abs": round(e["elapsed_s"] - e["previous_best_s"], 1), "pct": None}, "status": "info", "priority": 0,
            "statement": (f"Your fastest {e['label']} in synced history: {fmt_duration_s(e['elapsed_s'])}, "
                          f"{abs(e['elapsed_s'] - e['previous_best_s']):.0f} s faster than your previous best."),
            "interpretation": "Fastest continuous segment of this distance inside a run, by elapsed time.",
            "evidence": {"record_ids": [sid], "date_range": [a["local_date"]] * 2}, "sample_size": e["compared_runs"] + 1, "coverage": None,
            "limitations": ["Only runs synced to Runner Sidekick count; GPS distance has some error."],
            "algorithm_version": rn.RUNNING_VERSION, "derived": True,
        })
    zones = hr_zones(conn, a)  # this run's zones (its watch's, when the runner chose per-watch zones)
    details = rn.split_details(samples_for(conn, a["id"]), laps, zones["floors"] if zones else None)
    story = rn.run_story(splits, details, fmt_pace)
    intent = run_intent(conn, a)
    if intent and intent["kind"] in ("easy", "recovery") and intent["source"] != "inferred" and zones:
        from .focus import easy_share
        es = easy_share(conn, a, zones["floors"])
        if es is not None and es < 0.5:
            findings.append({
                "id": f"r:{sid}:intent", "category": "running", "metric": "intent_vs_actual", "title": "Meant to be easy",
                "observed": {"value": round(100 * (1 - es)), "unit": "%"}, "comparison": {"kind": "intent", "value": None},
                "delta": None, "status": "outside", "priority": 0,
                "statement": (f"You planned this as {'an easy' if intent['kind'] == 'easy' else 'a recovery'} run, but "
                              f"{round(100 * (1 - es))}% of it was at or above {zones['floors'][2]} bpm (zone 3+)."),
                "interpretation": "Easy running only does its job when it's actually easy.",
                "evidence": {"record_ids": [sid], "date_range": [a["local_date"]] * 2}, "sample_size": 1, "coverage": None,
                "limitations": [f"{'Garmin' if zones.get('source') != 'derived' else 'Heart-rate reserve'} zones; wrist heart rate can read high early in a run."],
                "algorithm_version": rn.RUNNING_VERSION, "derived": True,
            })
    # The watch's own VO2 max estimate (from the watch that recorded the run)
    apple = is_apple(a)
    vo2_series = series(conn, source, "apple_vo2max_running" if apple else "garmin_vo2max_running", a["local_date"])
    recent_vo2 = [k for k in vo2_series if k >= (d - timedelta(days=7)).isoformat()]
    vo2_day = {"value": vo2_series[max(recent_vo2)], "date": max(recent_vo2)} if recent_vo2 else None
    # Garmin's training readiness on the morning of the run (that day only)
    tr = one(conn.daily_observation, {"source": source, "metric": "garmin_training_readiness", "local_date": a["local_date"], "state": "measured"})
    readiness_day = {"value": tr["value"], "date": a["local_date"], "label": tr.get("label")} if tr and tr.get("value") is not None else None
    week_begin = week_start(d, first_weekday(conn))
    week_acts = activities(conn, source, week_begin.isoformat(), a["local_date"])
    from . import weather as wx
    heat = wx.heat(wx.stored(conn, sid))  # the kept estimate only; looking it up happens during sync
    rpe = one(conn.activity_effort, {"activity_source_id": sid})
    effort = None
    if rpe and a["moving_s"]:
        effort = {"rpe": rpe["rpe"], "session_rpe_load": round(rpe["rpe"] * a["moving_s"] / 60.0),
                  "note": "Session-RPE load = RPE × moving minutes. A separate measure; not combined with Garmin load."}
    body = {
        "type": "post_run", "local_date": a["local_date"], "synthetic": synthetic,
        "activity": {k: a[k] for k in ("source_id", "name", "sport", "start_utc", "utc_offset_s", "local_date", "distance_m",
                                        "elapsed_s", "moving_s", "timer_s", "avg_hr", "max_hr", "elevation_gain_m",
                                        "elevation_loss_m", "avg_cadence_spm")},
        "pace_moving_s_per_km": pace, "pace_basis": "moving",
        "garmin_metrics": a["garmin_metrics"],
        # Garmin's headline (smoothed, one decimal) VO2 max as of the run's day; the run's own vO2MaxValue is a separate,
        # whole-number per-run estimate and often differs by a point
        "garmin_vo2max_day": vo2_day, "garmin_readiness_day": readiness_day,
        "splits": [{**rn.as_dict(s), **{k: v for k, v in dt.items() if k != "idx"}}
                   for s, dt in zip(splits, details or [{}] * len(splits))],
        "story": story, "best_efforts": best_efforts,
        # The app's own training load for the run (Edwards: minutes per heart-rate zone × 1–5), what load and readiness use
        "load": round(run_load(conn, a, zones["floors"] if zones else None)),
        "classification": an["classification"], "decoupling": dc, "hr_quality": hrq,
        "step_length_m": rn.step_length(samples_for(conn, a["id"])),
        "comparable": comp, "calendar_week": rn.workload(week_acts, week_begin.isoformat(), a["local_date"]),
        "findings": sorted(findings, key=lambda f: f["priority"]), "effort": effort,
        "next_focus": next_focus(an, dc, comp, splits, details, intent, zones["floors"][2] if zones else None, a.get("avg_hr"), heat),
        "heat": heat,
        # What the data alone says, kept beside a stated intent (never in its place)
        "intent": intent, "classified": intent if intent and intent["source"] == "inferred" else infer_intent(conn, a),
        "narrative": None,
    }
    from . import cardio, verdict
    body["verdict"] = verdict.build(conn, source, body, a, laps, d)  # how it went against what it was meant to be
    body["watch"] = "Apple Watch" if apple else "Garmin"  # which watch recorded it (kept for the apps)
    body["vo2_ours"] = cardio.estimate_for_run(conn, source, a)  # Runner Sidekick's VO2 max from this run, beside the watch's
    body["garmin_extra"] = garmin_extra(conn, a, samples_for(conn, a["id"]))  # Garmin's own reads of the run, when it has them
    from . import endurance
    # How well the run held up as it went on (observations; Endurance Progression reads the trends from these)
    body["session_durability"] = endurance.session(conn, source, a, intent, heat, hrq, splits, details)
    plan = one(conn.day_plan, {"local_date": a["local_date"]})
    inputs = {"a": a["content_hash"], "comp": [r["source_id"] for r in comp["runs"]], "rpe": rpe["rpe"] if rpe else None, "v": ALGORITHMS,
              "plan": (plan or {}).get("kind"), "plan_minutes": (plan or {}).get("minutes"), "vo2_ours": body["vo2_ours"],
              "garmin_extra": body["garmin_extra"],
              "prev_bests": {k: e["previous_best_s"] for k, e in best_efforts.items()}, "zones": zones, "intent": intent,
              "week_first": first_weekday(conn), "vo2_day": vo2_day, "readiness_day": readiness_day, "heat": heat,
              "durability": body["session_durability"]}
    return save_report(conn, "post_run", sid, a["local_date"], body, input_hash(inputs), data_cutoff(conn, source))


GARMIN_DAY_METRICS = ("garmin_training_readiness", "garmin_readiness_inputs", "garmin_recovery_time_min", "hrv_overnight_avg",
                      "hrv_baseline_low", "hrv_baseline_high", "asleep_measured_s", "resting_hr")


def garmin_day(conn, source: str, day: str) -> dict:
    """Garmin's readings for a day that need their context: readiness and what fed it, recovery time, HRV and Garmin's
    baseline band, how much of the night the watch measured, resting HR. Measured rows only, by metric."""
    return {r["metric"]: r for r in conn.daily_observation.find(
        {"source": source, "local_date": day, "state": "measured", "metric": {"$in": list(GARMIN_DAY_METRICS)}}, {"_id": 0})}


def readiness_basis(conn, rows: dict) -> str | None:
    """What Garmin's readiness was built from, in words: when it was taken, whether it had a night's sleep and HRV, and
    the recovery time Garmin gave then. None when Garmin didn't say."""
    inp = rows.get("garmin_readiness_inputs")
    if not inp:
        return None
    fed = dict(x.split(":", 1) for x in (inp.get("label") or "").split(",") if ":" in x)
    missing = [w for k, w in (("sleep", "sleep"), ("hrv", "HRV")) if fed.get(k) == "NONE"]
    parts = []
    if inp.get("observed_end"):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        at = datetime.fromisoformat(inp["observed_end"].replace("Z", "+00:00")).astimezone(ZoneInfo(get_setting(conn, "timezone", "UTC")))
        parts.append(f"at {at:%H:%M}")
    parts.append(f"without {' or '.join(missing)} (no night on this watch)" if len(missing) == 2 else
                 f"without {missing[0]}" if missing else "with your sleep and HRV")
    rec = rows.get("garmin_recovery_time_min")
    if rec and rec.get("value") is not None:
        parts.append(f"recovery time then {round(rec['value'] / 60)} h")
    return ", ".join(parts)


def garmin_extra(conn, a: dict, s: Samples | None) -> list[dict]:
    """Garmin's own reads of a run, as label/value rows: how its in-run Performance Condition went (it starts after
    about 6 minutes), the stamina left at the end, and the run's average heart rate against Garmin's lactate threshold
    as of that day. All Garmin estimates; whichever exists (none on an Apple Watch run)."""
    out = []
    if is_apple(a):
        return out
    dyn = (s.dyn or {}) if s is not None else {}
    pc = [x for x in dyn.get("pc") or [] if x is not None]
    if pc:
        out.append({"label": "Performance condition (Garmin)", "value": f"{pc[0]:+.0f} → {pc[-1]:+.0f}" + (f" (lowest {min(pc):+.0f})" if min(pc) < min(pc[0], pc[-1]) else "")})
    st = [x for x in dyn.get("stamina") or [] if x is not None]
    if st:
        out.append({"label": "Stamina left at the end (Garmin)", "value": f"{st[-1]:.0f}%"})
    lt = [p for p in (get_setting(conn, "garmin_threshold", None) or {}).get("points") or [] if p.get("hr") and p["date"] <= a["local_date"]]
    if lt and a.get("avg_hr"):
        p = lt[-1]
        out.append({"label": "Average HR vs Garmin's threshold", "value": f"{a['avg_hr'] / p['hr']:.0%} of {p['hr']:.0f} bpm"})
    return out


CONTEXT_FIELDS = ("target", "effort", "feel", "limiter", "limiter2", "health")  # the runner's own report on a run, all optional
# ...and how fatigue showed (all optional, never inferred): onset by distance (km) or moving time (s; the other derived from
# the samples when they allow, marked in fatigue_onset_derived), breathing comfort and leg fatigue
ATHLETE_FIELDS = ("fatigue_onset_km", "fatigue_onset_s", "fatigue_onset_derived", "breathing", "legs")


def run_intent(conn, a: dict) -> dict | None:
    """User-stated intent (with whatever the runner added about the run), else pre-filled from the day's plan (marked as
    such), else inferred from the data. Explicit intent always wins: nothing downstream re-infers over it."""
    r = one(conn.run_intent, {"activity_source_id": a["source_id"]})
    if r:
        return {"kind": r["kind"], "note": r["note"], "source": r["source"], **{k: r[k] for k in CONTEXT_FIELDS if r.get(k)},
                **{k: r[k] for k in ATHLETE_FIELDS if r.get(k) is not None}}
    p = one(conn.day_plan, {"local_date": a["local_date"]})
    if p and p["kind"] != "rest":
        return {"kind": "easy" if p["kind"] == "easy" else p["kind"], "note": None, "source": "plan"}
    return infer_intent(conn, a)


def infer_intent(conn, a: dict) -> dict | None:
    """What the run looks like from the data alone (labelled 'inferred', with a confidence and the reason; never used to
    flag 'meant to be easy')."""
    zones = hr_zones(conn, a)
    an = run_analysis(conn, a)
    cls = an["classification"]
    out = lambda kind, conf, why: {"kind": kind, "note": None, "source": "inferred", "confidence": conf, "reason": why}  # noqa: E731
    if "rest/recovery" in cls.get("reason", ""):
        return out("intervals", "high", "laps alternate work and rest")
    if (cls.get("speed_cv") or 0) > 0.15:
        return out("intervals", "medium", f"pace varied a lot (variation {100 * cls['speed_cv']:.0f}%)")
    recent = [x["moving_s"] for x in activities(conn, a["source"], (date.fromisoformat(a["local_date"]) - timedelta(days=42)).isoformat(),
                                                   a["local_date"]) if x["moving_s"]]
    if a["moving_s"] and recent and a["moving_s"] >= max(3600, 1.3 * median(recent)):
        return out("long", "medium", f"{a['moving_s'] / 60:.0f} min, well above your usual {median(recent) / 60:.0f} min")
    if zones:
        from .focus import zone_shares
        z = zone_shares(conn, a, zones["floors"])
        if z is not None:
            easy, hard = round(100 * z["easy"]), round(100 * z["hard"])
            if z["easy"] >= 0.7:
                return out("easy", "high" if z["easy"] >= 0.85 else "medium", f"{easy}% of moving time below HR zone 3")
            if z["easy"] < 0.4:
                return out("tempo", "high" if z["hard"] >= 0.6 else "medium", f"{hard}% of moving time in HR zones 4–5")
            return out("other", "low", f"mixed: {easy}% below zone 3, {hard}% in zones 4–5")
    return None


STEADY_KINDS = {"easy", "recovery", "steady", "long"}  # explicit intents where pace is meant to follow effort, not lead it


def hr_cap(target: str | None) -> int | None:
    """A heart-rate cap from the runner's target text ("HR <= 160", "below 150 bpm"), or None."""
    m = re.search(r"(?:hr|heart|bpm|≤|<=|<|below|under)\D{0,12}(\d{3})|(\d{3})\s*bpm", (target or "").lower())
    v = int(m.group(1) or m.group(2)) if m else None
    return v if v and 100 <= v <= 210 else None


def next_focus(an: dict, dc: dict, comp: dict, splits=None, details=None, intent: dict | None = None,
               easy_ceiling: float | None = None, avg_hr: float | None = None, heat: dict | None = None) -> str:
    """One practical focus from this run, most specific first, judged against what the runner meant the run to be when
    they said so. No pace or HR prescriptions beyond the run's own numbers and the runner's own target."""
    pairs = [(s, d) for s, d in zip(splits or [], details or [{}] * len(splits or [])) if s.complete and s.pace_s_per_km]
    zones = [d.get("zone") for d in (details or []) if d.get("zone") is not None]
    hard_share = (sum(1 for z in zones if z >= 4) / len(zones)) if zones else 0
    said = intent if intent and intent.get("source") != "inferred" else None  # the runner's (or the plan's) intent
    kind = said["kind"] if said else None
    if kind in ("easy", "recovery") and hard_share >= 0.5 and easy_ceiling:
        return f"This was meant to be easy. Next time, keep heart rate below {round(easy_ceiling)} bpm, even if that means a slower pace."
    if kind == "intervals":
        return "Interval session: compare the repeated efforts with each other rather than with steady runs."
    cap = hr_cap(said.get("target")) if said else None
    if cap and avg_hr:
        if avg_hr <= cap + 2:
            return (f"The heart-rate cap worked ({round(avg_hr)} bpm average against {cap}). Keep heart rate as the governor on "
                    "hills and let pace vary; on the next comparable run, watch whether the same heart rate gives a faster pace "
                    "or lower drift.")
        return (f"Heart rate averaged {round(avg_hr)} bpm, above your {cap} bpm cap. Next time, start slower and let pace drop "
                "on the climbs to stay under it.")
    cls = an["classification"]
    structured = "rest/recovery" in cls.get("reason", "") or (cls.get("speed_cv") or 0) > 0.15
    if cls["kind"] == "variable" and structured:
        return "Interval-style session: drift analysis doesn't apply. Compare the repeated efforts with each other instead."
    if dc.get("eligible") and dc["decoupling_pct"] > 5:
        if heat and heat.get("hot"):
            return (f"Heart rate drifted on a warm, humid day ({heat['say']}); heat alone raises it at the same effort. "
                    "Compare with your next cooler steady run before reading anything into it.")
        return "See whether aerobic decoupling stays above 5% on your next comparable steady run before reading much into it."
    if kind in STEADY_KINDS:
        return ("Pace follows effort on a run like this. On the next comparable run, watch whether the same heart rate gives "
                "a faster pace or lower drift.")
    if len(pairs) >= 4 and kind not in ("progression",):
        # Hill-adjusted pace where the samples allow it, so a climb late in the run doesn't read as a fade
        paces = [d.get("gap_pace_s_per_km") or s.pace_s_per_km for s, d in pairs]
        first = rn.halves(paces)[0]
        fade = rn.fade(paces)
        odd = rn.uneven_halves([{"distance_m": s.distance_m, "elevation_gain_m": s.elevation_gain_m,
                                 "elevation_loss_m": d.get("elevation_loss_m")} for s, d in pairs])
        shape = rn.pacing_shape(paces) or {}
        if fade > rn.FADE_S_PER_KM and not odd and shape.get("where") == "opening":
            # Not a fade: a quick start, then a steady effort (the halves read slower only because of the opening)
            n = shape["laps"]
            return (f"The second half reads {fade:.0f} s/km slower, but that's the start: the first {n} km went at "
                    f"{fmt_pace(shape['opening'])} (hill-adjusted), then you held {fmt_pace(shape['after_opening'])} steadily. "
                    f"If you want even splits, let the first km settle at the pace you held after it.")
        if fade > rn.FADE_S_PER_KM and not odd:
            # A slower second half is a pacing problem only when nothing else explains it: heat, the runner's own report
            # of a good run, or km-to-km variation as big as the fade itself
            spread = pstdev(paces)
            felt_fine = said and said.get("feel") in ("great", "good") and said.get("effort") not in ("hard", "very_hard")
            if heat and heat.get("hot"):
                return (f"The second half was about {fade:.0f} s/km slower (hill-adjusted) on a warm, humid day ({heat['say']}); "
                        "heat makes the same pace cost more as a run goes on, so this isn't clearly a pacing problem. "
                        "Compare with your next cooler run of the same kind.")
            if felt_fine:
                return (f"The second half was about {fade:.0f} s/km slower (hill-adjusted), but you felt "
                        f"{said['feel']} at a {said.get('effort', 'moderate').replace('_', '-')} effort: no change needed. "
                        "Watch whether the same pattern shows on your next run of this kind.")
            if fade <= spread:
                return (f"The second half was about {fade:.0f} s/km slower (hill-adjusted), within this run's usual "
                        f"km-to-km variation (±{spread:.0f} s/km): not a clear fade.")
            return (f"You faded by about {fade:.0f} s/km (hill-adjusted). Next time, try starting 5–10 s/km slower than "
                    f"{fmt_pace(first)} and see if the second half holds.")
    if zones and sum(1 for z in zones if z >= 4) >= 0.8 * len(zones):
        if kind in ("tempo", "threshold", "race"):
            return "Hard all the way, as a run like this should be. Compare it with your next one of the same kind."
        return "Almost the whole run was in zone 4 or higher. If it was meant to be easy, it wasn't; if it was a hard run, that fits."
    if cls["kind"] == "variable":
        return "Pace was uneven enough that drift and similar-run comparisons were skipped. A steadier effort makes them possible."
    if comp.get("n", 0) < 3:
        return "A few more similar runs will make comparisons meaningful."
    return "Nothing stands out. Keep building consistent, comparable runs."


# ---------------------------------------------------------------- insights

def pattern_key(i: dict) -> tuple[str, str]:
    """An insight's verdict and which way it points: its headline with the numbers masked ("Faster at the same heart rate:
    about # s/km per month" and "Slower at the same heart rate recently" are both patterns, but not the same one)."""
    return i["verdict"], re.sub(r"[\d.,]+", "#", i.get("headline") or "")


def build_insights(conn, source: str, today: date, synthetic: bool) -> dict:
    from datetime import datetime as _dt
    from .analytics import insights as ins

    acts = activities(conn, source, (today - timedelta(days=120)).isoformat(), today.isoformat())
    runs, drifts = [], []
    from .weather import unusually_hot
    too_hot = unusually_hot(conn)
    for a in acts:
        an = run_analysis(conn, a)
        local = _dt.fromisoformat(a["start_utc"].replace("Z", "+00:00")) + timedelta(seconds=a["utc_offset_s"] or 0)
        runs.append(ins.RunData(a["source_id"], a["local_date"], local.replace(tzinfo=None), a.get("device_id"), a["distance_m"],
                                a["moving_s"], (a["garmin_metrics"] or {}).get("activityTrainingLoad"),
                                samples_for(conn, a["id"]), rn.splits_from_laps(laps_for(conn, a["id"])), an["classification"]["kind"]))
        # Runs clearly hotter than your usual are left out: heat raises drift, so they'd read as lost durability
        if an["decoupling"]["eligible"] and a["source_id"] not in too_hot:
            drifts.append((a["local_date"], a["source_id"], an["decoupling"]["decoupling_pct"]))
    since = (today - timedelta(days=120)).isoformat()
    obs: dict[str, dict[str, float]] = {}
    for r in conn.daily_observation.find({"source": source, "state": "measured", "local_date": {"$gte": since}},
                                         {"_id": 0, "local_date": 1, "metric": 1, "value": 1}):
        obs.setdefault(r["metric"], {})[r["local_date"]] = r["value"]
    obs["hrv_overnight_avg"] = {k: v for k, v in hrv_series(conn, source, today.isoformat()).items() if k >= since}  # one method
    bedtimes = {}
    for r in many(conn.sleep_session, {"source": source, "is_nap": False, "wake_date": {"$gte": since}}):
        st = _dt.fromisoformat(r["start_utc"].replace("Z", "+00:00")) + timedelta(seconds=r["utc_offset_s"] or 0)
        bedtimes[r["wake_date"]] = st.hour + st.minute / 60 + (24 if st.hour < 12 else 0)
    zones = hr_zones(conn)
    items = ins.compute_all(runs, obs, bedtimes, zones, drifts, today, first_weekday(conn))
    # Confidence: "consistent" only if an insights report from >= 14 days earlier reached the same verdict pointing the
    # same way ("faster" vs "slower" are both patterns): the headline with its numbers masked is that direction
    prev = latest_body(conn, "insights", {"local_date": {"$lte": (today - timedelta(days=14)).isoformat()}})
    prev_v = {i["id"]: pattern_key(i) for i in prev["insights"]} if prev else {}
    for i in items:
        i["confidence"] = None if i["verdict"] == "not_enough_data" else ("consistent" if prev_v.get(i["id"]) == pattern_key(i) else "emerging")
    # Novelty vs the most recent earlier snapshot, and the runner's own dismissals / "working on it"
    last = latest_body(conn, "insights", {"local_date": {"$lt": today.isoformat()}})
    last_i = {i["id"]: i for i in last["insights"]} if last else {}
    states = {r["insight_id"]: r for r in many(conn.insight_state)}
    for i in items:
        p = last_i.get(i["id"])
        i["novelty"] = ("new" if p is None or (p["verdict"] != "pattern" and i["verdict"] == "pattern") else
                        "changed" if p["verdict"] != i["verdict"] or p["headline"] != i["headline"] else "continuing")
        st = states.get(i["id"])
        # A dismissal lapses when the verdict changes, so a new development is never hidden
        i["user_state"] = st["state"] if st and st["verdict_at_dismissal"] == i["verdict"] else None
    body = {"type": "insights", "local_date": today.isoformat(), "synthetic": synthetic, "insights": items, "narrative": None,
            "window": [since, today.isoformat()]}
    inputs = {"items": [{k: i.get(k) for k in ("id", "verdict", "effect", "sample_size", "confidence", "novelty", "user_state", "headline", "detail",
                                                "practical")} for i in items], "v": ALGORITHMS,
              "iv": ins.INSIGHTS_VERSION}
    return save_report(conn, "insights", today.isoformat(), today.isoformat(), body, input_hash(inputs), data_cutoff(conn, source))


def regenerate(conn, source: str, synthetic: bool, changed_dates: set[str], changed_activities: list[str], today: date,
               morning_lookback_days: int = 7) -> None:
    """Regenerate reports affected by new/changed inputs. Morning reports older than the lookback stay as they were,
    except on first generation (backfill), so the journal reflects what was known at the time."""
    derive_hr_zones(conn, source, today)  # zones from your own heart rate when Garmin has none (before anything uses them)
    existing = set(conn.report.distinct("subject_key", {"type": "morning"}))
    dates = set(changed_dates) | {today.isoformat()}
    # A changed day also changes the baseline of the following days within the lookback
    for ds in sorted(dates):
        dd = date.fromisoformat(ds)
        if dd > today:
            continue
        recent = (today - dd).days <= morning_lookback_days
        if recent or ds not in existing:
            build_morning(conn, source, dd, synthetic)
    for i in range(morning_lookback_days + 1):
        dd = today - timedelta(days=i)
        if dd.isoformat() in existing or dd.isoformat() in dates:
            build_morning(conn, source, dd, synthetic)
    for sid in changed_activities:
        build_post_run(conn, source, sid, synthetic)
    if changed_dates or changed_activities or not conn.report.find_one({"type": "insights", "subject_key": today.isoformat()}):
        build_insights(conn, source, today, synthetic)
    from .weekly import regenerate_weeklies
    regenerate_weeklies(conn, source, today, synthetic)
