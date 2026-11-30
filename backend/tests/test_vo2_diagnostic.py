"""VO2 max estimator diagnostic (endurance spec §19): windows 10–30, 30–50 and the full stretch with the estimator's own
formula and requirements, read-only. Synthetic runs written over fixture runs' samples."""
import math
import uuid

from sidekick import cardio, vo2_diagnostic as vd
from sidekick import reports as rp
from sidekick.connectors.base import Samples
from sidekick.db import utc_now

from test_race import ANCHOR, synced

REST, MAX = 50.0, 185.0


def put_run(conn, a, minutes, speed, hr, elev=lambda d: 10.0):
    """Replace a fixture run's samples (1 s) with speed(t) and hr(t) over `minutes` of running, altitude elev(distance);
    a new content hash so nothing cached from the old samples is reused. Mild weather."""
    n = minutes * 60
    t, d, sp, h, e = [], [], [], [], []
    dist = 0.0
    for i in range(n + 1):
        v = speed(i)
        t.append(float(i)); sp.append(v); h.append(hr(i)); d.append(dist); e.append(elev(dist))
        dist += v
    gain = sum(max(0.0, b - x) for x, b in zip(e, e[1:]))
    loss = sum(max(0.0, x - b) for x, b in zip(e, e[1:]))
    s = Samples(t, h, sp, d, e, [170.0] * len(t))
    conn.activity_samples.replace_one({"activity_id": a["id"]}, {"activity_id": a["id"], "samples": s.to_json()}, upsert=True)
    upd = {"distance_m": d[-1], "moving_s": float(n), "elapsed_s": float(n), "timer_s": float(n), "elevation_gain_m": gain,
           "elevation_loss_m": loss, "content_hash": uuid.uuid4().hex, "sport": "running"}
    conn.activity.update_one({"id": a["id"]}, {"$set": upd})
    conn.run_weather.update_one({"source_id": a["source_id"]}, {"$set": {"checked_at": utc_now(), "weather": {
        "temperature_2m": 15.0, "dew_point_2m": 8.0, "apparent_temperature": 15.0}}}, upsert=True)
    return conn.activity.find_one({"id": a["id"]}, {"_id": 0})


def fixture_runs(conn):
    return rp.activities(conn, "fixture", "2026-09-01", ANCHOR.isoformat())


def drifting(i):
    return 140.0 + 20.0 * i / 3600  # +20 bpm an hour at an unchanged pace


def test_steady_run_with_rising_heart_rate_reads_lower_later_and_drift_explains_it():
    conn = synced()
    a = put_run(conn, fixture_runs(conn)[-2], 60, lambda i: 3.0, drifting)
    r = vd.run_windows(conn, a, REST, MAX)
    w = r["windows"]
    assert all("value" in w[k] for k in ("10-30", "30-50", "full")) and r["progressive"] is False and not r["hilly"]
    assert w["30-50"]["value"] < w["10-30"]["value"]
    p = r["pair"]
    assert p["diff"] < -1 and 6 < p["hr_change_bpm"] < 7 and abs(p["speed_change_pct"]) < 1e-9
    # The split is exact, and at an unchanged pace all of it is the heart-rate part
    assert abs(p["hr_part"] + p["speed_part"] - p["diff"]) < 1e-9 and abs(p["speed_part"]) < 1e-9
    assert abs(w["30-50"]["hr_drift_bpm"] - p["hr_change_bpm"]) < 1e-9 and w["10-30"]["hr_drift_bpm"] == 0
    # Recorded and hill-adjusted speed agree on the flat
    assert abs(w["10-30"]["hill_uplift_pct"]) < 1e-9


def test_full_window_is_the_estimators_own_value():
    conn = synced()
    runs = fixture_runs(conn)
    flat = put_run(conn, runs[-2], 60, lambda i: 3.0, drifting)
    # Rolling hills, 12 m of climb per km: hill-adjusted (between the 10 and 20 m/km lines), level overall
    hilly = put_run(conn, runs[-3], 55, lambda i: 3.1, lambda i: 145.0 + 10.0 * i / 3300,
                    elev=lambda d: 10.0 + 6.0 * math.sin(2 * math.pi * d / 1000))
    for a in (flat, hilly):
        est, why = cardio.run_estimate(conn, a, REST, MAX)
        assert est, why
        r = vd.run_windows(conn, a, REST, MAX)
        assert r["same_as_estimator"] and r["windows"]["full"]["value"] == est["exact"] == r["estimate"]
        assert r["windows"]["full"]["hr"] == est["hr"]
    assert vd.run_windows(conn, hilly, REST, MAX)["hilly"] and est["hill_adjusted"]


def test_run_too_short_for_the_later_window_says_why():
    conn = synced()
    a = put_run(conn, fixture_runs(conn)[-2], 40, lambda i: 3.0, drifting)
    r = vd.run_windows(conn, a, REST, MAX)
    assert r["windows"]["30-50"] == {"absent": "run shorter than 50 minutes of moving time"}
    assert "value" in r["windows"]["10-30"] and "value" in r["windows"]["full"] and "pair" not in r
    # A run the estimator refuses gets no windows at all, only its reason
    assert vd.run_windows(conn, a, None, MAX) == {**{k: r[k] for k in ("date", "source_id", "watch", "climb_per_km")},
                                                  "moving_s": a["moving_s"], "excluded": "resting or maximum heart rate not known yet"}


def test_progressive_run_is_flagged():
    conn = synced()
    a = put_run(conn, fixture_runs(conn)[-2], 60, lambda i: 3.0 + 0.3 * i / 3600, lambda i: 140.0 + 15.0 * i / 3600)
    r = vd.run_windows(conn, a, REST, MAX)
    assert r["progressive"] is True and r["effort_change_pct"] > 3
    assert r["pair"]["speed_change_pct"] > 3 and r["pair"]["speed_part"] > 0


def test_diagnostic_over_history_and_report_say_when_there_are_too_few_runs():
    conn = synced()
    runs = fixture_runs(conn)
    put_run(conn, runs[-2], 60, lambda i: 3.0, drifting)
    put_run(conn, runs[-3], 40, lambda i: 3.0, drifting)
    before = {n: conn[n].count_documents({}) for n in conn.list_collection_names()}
    res = vd.run_diagnostic(conn, "fixture", ANCHOR)
    assert {n: conn[n].count_documents({}) for n in conn.list_collection_names()} == before  # read-only
    c = res["counts"]
    assert c["accepted"] == 2 and c["pairs"] == 1 and c["mismatch"] == 0 and c["windows"] == {"10-30": 2, "30-50": 1, "full": 2}
    assert c["runs"] == len(rp.activities(conn, "fixture", "0000-01-01", ANCHOR.isoformat()))
    assert res["selection"]["absent"]["30-50"] == {"run shorter than 50 minutes of moving time": 1}
    assert sum(sum(g.values()) for g in res["selection"]["excluded"].values()) == c["excluded"]
    md = vd.markdown(res)
    assert "## Conclusions" in md and "Not enough runs: 1 run(s) have both" in md and "weather unknown" in md


def test_conclusions_read_a_systematic_decline_only_with_enough_runs():
    pairs = [{"pair": {"diff": -1.0 - i / 10, "hr_part": -1.0, "speed_part": -i / 10, "hr_change_bpm": 5.0 + i,
                       "speed_change_pct": 0.0, "uplift_change_pts": 0.0, "early_share": 0.7}} for i in range(10)]
    diffs = [p["pair"]["diff"] for p in pairs]
    s = vd.summary(diffs)
    assert s["n"] == 10 and s["negative"] == 10 and vd.sign_test(10, 10) < vd.SIGN_TEST_ALPHA
    assert vd.sign_test(5, 10) == 1.0
    fit = vd.fit([p["pair"]["hr_change_bpm"] for p in pairs], diffs)
    assert fit and abs(fit["r"] + 1) < 1e-9 and abs(fit["slope"] + 0.1) < 1e-9
    assert vd.fit([1.0] * 3, [1.0, 2.0, 3.0]) is None
