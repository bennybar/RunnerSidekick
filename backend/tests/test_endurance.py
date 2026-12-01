"""Endurance Progression and Session Durability (spec tests 1–17; test 18, cross-platform parity, holds by construction:
the server computes every number and both apps only display them, so the response shapes are checked against the
contract here). Reference runs: the owner's Apple Watch runs of 15 Nov 2026 (7.77 km, 45:17, 155 bpm, 232 W) and
30 Nov 2026 (10.05 km, 58:42, 161 bpm, 230 W, first 10K, fatigue from about 8.5 km)."""
import math
from datetime import date, timedelta

import pytest

from sidekick import endurance as en
from sidekick import progress, run_ai, run_export
from sidekick import reports as rp
from sidekick.analytics import running as rn
from sidekick.connectors.base import Samples
from sidekick.db import connect, user_db_name

from test_apple import TODAY, app, at

# ---------------------------------------------------------------- synthetic data


def samples(minutes, speed=lambda t: 3.0, hr=lambda t: 150.0, cad=lambda t: 170.0, power=None, elev=None, dyn=None):
    """One-second samples: speed (m/s), heart rate, cadence (spm), optional power (W), altitude and running dynamics,
    each a function of elapsed seconds."""
    n = int(minutes * 60)
    t = [float(i) for i in range(n)]
    sp = [speed(x) for x in t]
    dist, d = [], 0.0
    for v in sp:
        dist.append(round(d, 1))
        d += v
    return Samples(t, [hr(x) for x in t], sp, dist, [elev(x) if elev else 20.0 for x in t], [cad(x) for x in t],
                   [power(x) for x in t] if power else None, {k: [f(x) for x in t] for k, f in dyn.items()} if dyn else None)


def analyse(s, gain=0.0):
    """The session components for samples, as observe() builds them (without a database)."""
    p = en.prep(s)
    a = {"distance_m": s.dist[-1], "elevation_gain_m": gain}
    dc = rn.decoupling(s, [], s.dist[-1], gain)
    b = en.compute_basics({**a, "start_utc": "2026-11-30T05:00:00Z", "local_date": "2026-11-30", "moving_s": p["moving"],
                           "elapsed_s": s.t[-1] + 1, "avg_hr": 150}, s, p, {})
    structured = "rest/recovery" in dc["classification"].get("reason", "") or (dc["classification"].get("speed_cv") or 0) > 0.15
    return {"dc": dc, "basics": b, "aerobic": en.aerobic(a, s, p, [], dc, rn.hr_quality(s), False),
            "mechanical": en.mechanical(s, p, b["eligible_s"], False, "apple"),
            "late": en.late_run(s, p, b["eligible_s"], False, structured)}


def workout(d, uid, secs, km, hr_start=150.0, hr_end=160.0, power=232, cadence=170.0, hour=6, slow_after=None, slow=0.0):
    """An Apple Watch run as the iPhone app sends it: flat, steady, heart rate rising smoothly from hr_start to hr_end,
    the speed easing by `slow` (a fraction) after `slow_after` seconds."""
    start = at(d, hour)
    base = km * 1000 / secs
    if slow_after:  # keep the distance: a little quicker before, slower after
        base = km * 1000 / (slow_after + (secs - slow_after) * (1 - slow))
    v = lambda t: base * (1 - slow) if slow_after and t >= slow_after else base  # noqa: E731
    dist, cum = [], 0.0
    for t in range(secs + 1):
        if t % 3 == 0:
            dist.append([t, round(cum, 1)])
        cum += v(t)
    hr = [[t, round(hr_start - 25 * math.exp(-t / 120) + (hr_end - hr_start) * t / secs, 1)] for t in range(0, secs + 1, 5)]
    route = [[t, 51.48 + t * base / 111_320, -0.01, 20.0, round(v(t), 2)] for t in range(0, secs + 1, 2)]
    steps = [[t, round(cadence / 60 * t)] for t in range(0, secs + 1, 5)]
    pw = [[t, power] for t in range(0, secs + 1, 5)]
    return {"uuid": uid, "start": start.isoformat(), "end": (start + timedelta(seconds=secs)).isoformat(), "sport": "running",
            "indoor": False, "distance_m": round(km * 1000, 1), "moving_s": float(secs), "elapsed_s": float(secs),
            "energy_kcal": 600.0, "device": "Apple Watch Series 10", "events": [],
            "series": {"hr": hr, "distance": dist, "route": route, "power": pw, "steps": steps}}


def no_net(*a, **k):
    raise OSError("no network in tests")


def apple_client(tmp_path):
    client, h, _ = app(tmp_path)
    assert client.put("/v1/settings", json={"watch": "apple"}, headers=h).status_code == 200
    return client, h, connect(user_db_name(1, "fixture"))


def post(client, h, ws):
    for i in range(0, len(ws), 5):
        r = client.post("/v1/apple", json={"tz": "Asia/Jerusalem", "workouts": ws[i:i + 5]}, headers=h)
        assert r.status_code == 200, r.text


NOV15 = dict(secs=2717, km=7.77, hr_start=150.0, hr_end=160.0, power=232)  # average heart rate about 155
NOV30 = dict(secs=3522, km=10.05, hr_start=155.0, hr_end=167.0, power=230, slow_after=2950, slow=0.03)  # about 161


def steady_history(client, h, days=57, every=3, minutes=40):
    """Steady 40-minute flat runs every three days for eight weeks, as the same watch."""
    ws = [workout(TODAY - timedelta(days=k), f"h{k}", minutes * 60 + 13 * (k % 4), 6.9 + 0.05 * (k % 3),
                  hr_start=148.0 + k % 3, hr_end=156.0 + k % 3) for k in range(days, 0, -every)]
    post(client, h, ws)
    return ws


def has_keys(d, keys):
    missing = [k for k in keys if k not in d]
    assert not missing, f"missing {missing}"


# ---------------------------------------------------------------- contract shapes (and test 18: one server-side source)

SESSION_KEYS = ("version", "suitability", "suitability_why", "moving_s", "elapsed_s", "stops_s", "continuous", "eligible_s",
                "aerobic", "mechanical", "late_run", "duration", "athlete", "say")
ENDURANCE_KEYS = ("version", "as_of", "trend", "confidence", "status_say", "index", "components", "milestones", "curve",
                  "comparison", "limitations")


def check_session_shape(sd):
    has_keys(sd, SESSION_KEYS)
    assert sd["version"] == en.SESSION_VERSION and sd["suitability"] in ("good", "limited", "unsuitable", "insufficient")
    has_keys(sd["aerobic"], ("available", "why", "pace_hr_pct", "power_hr_pct", "suitability", "suitability_why", "per_hour_pct", "windows"))
    for w in sd["aerobic"]["windows"]:
        has_keys(w, ("from_min", "to_min", "pace_hr_pct", "power_hr_pct"))
        assert w["from_min"] == 10 and w["to_min"] - 10 in en.AEROBIC_WINDOWS_MIN
    has_keys(sd["mechanical"], ("available", "why", "comprehensive", "summary", "metrics"))
    for m in sd["mechanical"]["metrics"]:
        has_keys(m, ("id", "label", "unit", "early", "late", "change_pct", "speed_normalised", "note"))
        assert m["id"] in ("cadence", "step_length", "gct", "vo", "vr", "power")
    has_keys(sd["late_run"], ("available", "why", "reference", "reference_pace_s_per_km", "final_10min_pace_s_per_km", "fade_pct",
                              "slowdown_s_per_km", "final_20pct_fade_pct", "finishing_kick", "verdict", "say"))
    has_keys(sd["late_run"]["finishing_kick"], ("detected", "fade_excluding_kick_pct"))
    assert sd["late_run"]["verdict"] in (None, "no_clear_fade", "mild_slowing", "meaningful_fade", "faster_finish")
    has_keys(sd["duration"], ("moving_s", "continuous_s", "longest_steady_s", "milestones"))
    for m in sd["duration"]["milestones"]:
        has_keys(m, ("id", "title", "value"))
    has_keys(sd["athlete"], ("limiter", "fatigue_onset_km", "fatigue_onset_s", "breathing", "legs", "say"))
    assert isinstance(sd["say"], list) and all(isinstance(x, str) for x in sd["say"])


def check_endurance_shape(e):
    has_keys(e, ENDURANCE_KEYS)
    assert e["version"] == en.ENDURANCE_VERSION
    levels = ("insufficient", "low", "medium", "high")
    assert e["trend"] in ("improving", "stable", "declining", "insufficient") and e["confidence"] in levels
    has_keys(e["index"], ("value", "why", "included", "missing", "coverage_pct", "confidence", "version"))
    assert e["index"]["version"] == en.INDEX_VERSION
    assert [c["id"] for c in e["components"]] == ["aerobic", "mechanical", "duration", "late_run"]
    assert [c["title"] for c in e["components"]] == ["Aerobic durability", "Mechanical durability", "Sustainable duration",
                                                     "Late-run performance"]
    for c in e["components"]:
        has_keys(c, ("id", "title", "trend", "confidence", "evidence", "n_recent", "n_baseline", "device"))
        assert c["trend"] in ("improving", "stable", "declining", "insufficient") and c["confidence"] in levels
    for m in e["milestones"]:
        has_keys(m, ("date", "id", "title", "value", "source_id"))
    for c in e["curve"]:
        has_keys(c, ("bucket_min", "pace_s_per_km", "hr", "power_w", "device", "n", "latest", "confidence"))
    if e["comparison"]:
        has_keys(e["comparison"], ("previous", "current", "match", "reasons", "say"))
        for side in ("previous", "current"):
            has_keys(e["comparison"][side], ("date", "moving_s", "pace_s_per_km", "hr", "power_w"))
        assert e["comparison"]["match"] in ("high", "moderate", "low", "not_comparable")
    assert all(isinstance(x, str) for x in e["limitations"])


# ---------------------------------------------------------------- test 1 and 15: the 15 and 30 November runs

def test_longer_steady_run_is_a_qualified_milestone_with_the_athletes_fatigue_report(tmp_path):
    client, h, conn = apple_client(tmp_path)
    post(client, h, [workout(TODAY - timedelta(days=15), "nov15", **NOV15), workout(TODAY, "nov30", **NOV30)])
    r = client.put("/v1/activities/apple-nov30/intent", headers=h, json={
        "kind": "tempo", "limiter": "muscular_fatigue", "fatigue_onset_km": 8.5, "breathing": "comfortable",
        "client_updated_at": "2026-11-30T09:00:00Z"})
    assert r.status_code == 200, r.text
    assert r.json()["intent"]["fatigue_onset_km"] == 8.5 and 2900 < r.json()["intent"]["fatigue_onset_s"] < 3050  # derived
    rep = client.get("/v1/activities/apple-nov30", headers=h).json()["report"]
    sd = rep["session_durability"]
    check_session_shape(sd)
    # Session durability of the 30th: continuous, steady, aerobic measured from minute 10, cadence-only mechanics
    assert sd["continuous"] and sd["duration"]["continuous_s"] == 3522 and sd["eligible_s"] >= 2900
    assert sd["aerobic"]["available"] and sd["aerobic"]["pace_hr_pct"] == rep["decoupling"]["decoupling_pct"]  # reused, unchanged
    assert [w["to_min"] for w in sd["aerobic"]["windows"]] == [30, 40, 50]  # 60 isn't covered by 48 eligible minutes
    assert sd["mechanical"]["available"] and not sd["mechanical"]["comprehensive"]
    assert sd["mechanical"]["summary"].startswith("Cadence stability observed; insufficient data for a comprehensive")
    assert {m["id"] for m in sd["mechanical"]["metrics"]} <= {"cadence", "step_length", "power"}  # nothing synthesised
    assert sd["late_run"]["available"] and sd["late_run"]["slowdown_s_per_km"] > 0
    ids = {m["id"] for m in sd["duration"]["milestones"]}
    assert {"first_10k", "longest_continuous"} <= ids
    ten = next(m for m in sd["duration"]["milestones"] if m["id"] == "first_10k")
    assert ten["value"].startswith("58:") and ten["title"] == "First recorded 10K"
    # Test 15: the runner's own report, in context, never a diagnosis or a prediction
    ath = sd["athlete"]
    assert ath["limiter"] == "muscular_fatigue" and ath["breathing"] == "comfortable" and ath["legs"] is None
    assert "muscular fatigue from about 8.5 km" in ath["say"] and "ninth kilometre was slower" in ath["say"]
    assert "cadence stayed stable" in ath["say"]
    for bad in ("diagnos", "injur", "half marathon", "could run", "sustain a"):
        assert bad not in " ".join(sd["say"]).lower()
    # Test 1: the comparison is qualified, the heart-rate difference shown, no claim of equal effort or of a % gain
    e = client.get("/v1/endurance", headers=h).json()
    check_endurance_shape(e)
    cmp = e["comparison"]
    assert cmp["previous"]["date"] == (TODAY - timedelta(days=15)).isoformat() and cmp["current"]["date"] == TODAY.isoformat()
    assert cmp["match"] == "moderate" and any("heart rate 6 bpm higher" in x for x in cmp["reasons"])
    assert cmp["say"].startswith("58:42 of continuous running, about 30% longer than the 45:17 comparison run")
    assert "nearly the same pace and power" in cmp["say"] and "6 bpm higher" in cmp["say"]
    assert "improv" not in cmp["say"].lower() and "endurance" not in cmp["say"].lower()
    assert e["trend"] == "insufficient" and e["index"]["value"] is None  # two runs: a milestone, not a trend
    assert {m["source_id"] for m in e["milestones"] if m["id"] == "longest_continuous"} == {"apple-nov30"}
    # The curve never reaches past what was run (no 60-minute point from a 58-minute run)
    assert max(c["bucket_min"] for c in e["curve"]) == 45
    # The Markdown export carries both sections; the AI bundle has them as verified facts
    md = run_export.markdown(conn, "fixture", "apple-nov30", app_version="test", fetch=no_net)[1]
    assert "## Session durability" in md and "## Endurance progression" in md
    assert "Athlete-reported limiter: **Muscular fatigue**" in md and "Fatigue onset: **about 8.5 km · " in md
    assert "Milestone: **First recorded 10K**: 58:" in md and "Previous comparison run" in md
    if "## Recent trend" in md:
        assert md.index("## Recent trend") < md.index("## Endurance progression")
    b = run_ai.bundle(conn, "fixture", "apple-nov30", TODAY)
    assert b.items["run:durability"]["milestones"] and b.items["run:athlete"]["breathing"] == "comfortable"
    assert b.items["endurance:progression"]["trend"] == "insufficient" and "fatigue_onset" in b.facts


# ---------------------------------------------------------------- test 2: progressive run

def test_progressive_run_isnt_rewarded_as_aerobic_durability():
    s = samples(50, speed=lambda t: 3.0 + 0.4 * t / 3000, hr=lambda t: 140 + 8 * t / 3000, power=lambda t: 220 + 30 * t / 3000)
    out = analyse(s)
    aer = out["aerobic"]
    assert aer["pace_hr_pct"] < 0 and aer["pace_hr_pct"] == out["dc"]["decoupling_pct"]  # negative, as calculated
    assert aer["suitability"] == "limited" and "progressive" in aer["suitability_why"] and not aer["comparable"]
    late = out["late"]
    assert late["available"] and late["verdict"] == "faster_finish" and late["value"] == 0.0  # no extra credit for speeding up
    assert out["basics"]["moving_s"] and out["basics"]["longest_steady_s"]  # pacing and duration observations stay valid


# ---------------------------------------------------------------- test 3: short run

def test_short_run_has_duration_but_no_fabricated_drift(tmp_path):
    client, h, _ = apple_client(tmp_path)
    post(client, h, [workout(TODAY - timedelta(days=1), "short", 25 * 60, 4.3)])
    sd = client.get("/v1/activities/apple-short", headers=h).json()["report"]["session_durability"]
    check_session_shape(sd)
    assert sd["suitability"] == "insufficient"
    assert not sd["aerobic"]["available"] and sd["aerobic"]["pace_hr_pct"] is None and "20 min" in sd["aerobic"]["why"]
    assert sd["aerobic"]["windows"] == [] and not sd["late_run"]["available"] and not sd["mechanical"]["available"]
    assert sd["duration"]["moving_s"] == 1500 and sd["duration"]["continuous_s"] == 1500
    assert {o["metric"] for o in sd["observations"]} == {"moving_duration", "continuous_duration", "longest_steady_segment"}


# ---------------------------------------------------------------- test 4: Garmin history, then an Apple Watch run

def test_device_change_keeps_distance_and_milestones_but_not_power(tmp_path):
    from test_cross_device import mixed_history
    client, h, conn, sid = mixed_history(tmp_path)
    e = client.get("/v1/endurance", headers=h).json()
    check_endurance_shape(e)
    cmp = e["comparison"]
    assert cmp and cmp["current"]["source_id"] == sid and cmp["current"]["device"] == "Apple Watch"
    assert cmp["previous"]["device"] == "Garmin" and cmp["previous"]["power_w"] is None  # Garmin's watts never compared
    assert cmp["match"] != "not_comparable" and any("Different watch" in x for x in cmp["reasons"])  # distance and time still are
    assert "power" not in cmp["say"].replace("power isn't compared", "")
    mech = next(c for c in e["components"] if c["id"] == "mechanical")
    assert mech["device"] == "Apple Watch" and mech["n_recent"] + mech["n_baseline"] <= 1  # its own baseline, from scratch
    garmin_runs = {a["source_id"] for a in conn.activity.find({"manufacturer": "FIXTURE"}, {"source_id": 1})}
    assert any(m["source_id"] in garmin_runs for m in e["milestones"])  # Garmin-era milestones preserved
    assert any("more than one watch" in x for x in e["limitations"])


# ---------------------------------------------------------------- test 5: heart-rate artefacts

def test_hr_artefacts_exclude_aerobic_durability_but_keep_the_rest():
    def hr(t):  # 90 s of a sensor reading ~55 bpm low every 5 minutes at a steady pace
        return 100.0 if 600 <= t and t % 300 < 90 else 155.0 + 5 * t / 3000
    s = samples(50, hr=hr, power=lambda t: 230)
    out = analyse(s)
    assert rn.hr_quality(s)["grade"] == "poor"
    aer = out["aerobic"]
    assert aer["suitability"] == "unsuitable" and "heart-rate recording" in aer["suitability_why"] and not aer["comparable"]
    assert aer["pace_hr_pct"] == out["dc"]["decoupling_pct"]  # the readings aren't corrected
    assert out["mechanical"]["available"] and out["late"]["available"] and out["basics"]["longest_steady_s"] > 0


# ---------------------------------------------------------------- tests 6, 7, 10: mechanics

def gct(t, v):
    return 300 - 50 * (v - 2.0)


def test_speed_dependent_mechanics_are_not_read_as_improvement():
    # Faster second half: shorter ground contact and longer steps, purely from speed
    sp = lambda t: 3.0 if t < 1500 else 3.4  # noqa: E731  (the change at the eligible segment's midpoint)
    cadf = lambda t: 165 + 10 * (sp(t) - 3.0)  # noqa: E731
    dyn = {"gct": lambda t: gct(t, sp(t)), "vo": lambda t: 8.5, "vr": lambda t: 7.0}
    m = analyse(samples(40, speed=sp, cad=cadf, dyn=dyn, hr=lambda t: 150 + 5 * t / 2400))["mechanical"]
    by = {x["id"]: x for x in m["metrics"]}
    assert by["gct"]["status"] == "not_comparable" and not by["gct"]["speed_normalised"] and by["gct"]["change_pct"] < 0
    assert by["step_length"]["status"] == "not_comparable" and m["value"] is None  # nothing for a trend to count as better
    assert "improv" not in (m["summary"] + " ".join(x["note"] or "" for x in m["metrics"])).lower()
    # The same speed-dependent mechanics with both speeds in both halves: compared at matching speeds, nothing changed
    sp2 = lambda t: 3.0 if (t // 120) % 2 == 0 else 3.4  # noqa: E731
    m2 = analyse(samples(40, speed=sp2, cad=lambda t: 165 + 10 * (sp2(t) - 3.0), hr=lambda t: 150.0,
                         dyn={"gct": lambda t: gct(t, sp2(t)), "vo": lambda t: 8.5, "vr": lambda t: 7.0}))["mechanical"]
    by2 = {x["id"]: x for x in m2["metrics"]}
    assert m2["comprehensive"] and all(by2[k]["speed_normalised"] and by2[k]["status"] == "stable" for k in ("cadence", "gct", "step_length"))
    assert m2["value"] == 0.0


def test_stable_cadence_with_slower_late_pace_isnt_called_preserved_mechanics():
    sp = lambda t: 3.0 if t < 2280 else 2.85  # noqa: E731  (slower for the last 12 minutes)
    out = analyse(samples(50, speed=sp, cad=lambda t: 170.0, hr=lambda t: 150 + 4 * t / 3000))
    m = out["mechanical"]
    cad = next(x for x in m["metrics"] if x["id"] == "cadence")
    assert cad["status"] == "stable" and cad["early"] == cad["late"] == 170
    assert m["summary"] == "Cadence stability observed; insufficient data for a comprehensive mechanical durability assessment."
    assert not m["comprehensive"] and out["late"]["fade_pct"] > 0
    raw_steps = next(x for x in m["metrics"] if x["id"] == "step_length")
    assert raw_steps["late"] <= raw_steps["early"]  # shorter steps late are shown as they were


def test_missing_running_dynamics_stay_missing():
    out = analyse(samples(45, power=lambda t: 232, hr=lambda t: 150 + 5 * t / 2700))
    m = out["mechanical"]
    assert {x["id"] for x in m["metrics"]} == {"cadence", "step_length", "power"}  # no ground contact or oscillation invented
    assert not m["comprehensive"] and "insufficient data for a comprehensive" in m["summary"]
    assert next(x for x in m["metrics"] if x["id"] == "step_length")["note"].startswith("Derived from speed")


# ---------------------------------------------------------------- test 8: finishing sprint

def test_finishing_sprint_doesnt_hide_the_earlier_slowing():
    sp = lambda t: 3.0 if t < 37 * 60 else 3.4 if t >= 44 * 60 else 2.85  # noqa: E731
    late = analyse(samples(45, speed=sp, hr=lambda t: 150.0))["late"]
    fk = late["finishing_kick"]
    assert fk["detected"] and fk["minutes"] == 1
    assert fk["fade_excluding_kick_pct"] > late["fade_pct"] > 0  # the window without the kick shows more slowing
    assert late["value"] == pytest.approx(fk["fade_excluding_kick_pct"], abs=0.05) and late["verdict"] != "faster_finish"
    assert "finishing kick" in late["say"] and "without it" in late["say"]


# ---------------------------------------------------------------- test 9: weather mismatch

def row(sid, d, family="apple", hr=155, gap=345, temp=None, dew=None, moving=2700, gain=5, continuous=True, power=232):
    return {"sid": sid, "date": d, "family": family, "structured": False, "walking": False, "hot": False,
            "basics": {"moving_s": moving, "continuous_s": moving, "continuous": continuous},
            "ctx": {"avg_hr": hr, "gap_pace_s_per_km": gap, "pace_s_per_km": gap + 3, "power_w": power, "gain_per_km": gain,
                    "temperature_c": temp, "dew_point_c": dew}}


def test_weather_mismatch_lowers_comparability_without_correcting():
    cool, hot = row("a", "2026-11-10", temp=12, dew=6), row("b", "2026-11-20", temp=29, dew=22, moving=3300)
    similar = row("c", "2026-11-20", temp=13, dew=7, moving=3300)
    assert en.match(similar, cool)[0] == "high"
    lvl, why = en.match(hot, cool)
    assert lvl == "moderate" and any("Warmer and more humid" in x and "not corrected" in x for x in why)
    cmp = en.comparison([cool, hot])
    assert cmp["current"]["gap_pace_s_per_km"] == 345 and cmp["previous"]["hr"] == 155  # numbers as recorded


# ---------------------------------------------------------------- tests 11, 12, 16: trends

def pts(today, ref, recent, hr_ref=150, hr_recent=150, gap=345):
    """Observations: `ref` values 30–55 days back and `recent` values in the last 27 days."""
    out = [{"date": (today - timedelta(days=30 + 3 * i)).isoformat(), "value": v, "family": "apple", "band": "all",
            "hr": hr_ref, "gap": gap} for i, v in enumerate(ref)]
    return out + [{"date": (today - timedelta(days=1 + 3 * i)).isoformat(), "value": v, "family": "apple", "band": "all",
                   "hr": hr_recent, "gap": gap} for i, v in enumerate(recent)]


def test_one_exceptional_run_moves_the_trend_conservatively():
    today = date(2026, 11, 30)
    d = en.duration_component(pts(today, [2700, 2760, 2640, 2700, 2730, 2680], [2700, 2720, 2690, 2710, 2680, 5400]), today)
    assert d["trend"] == "stable" and d["recent_median"] < 2800  # one 90-minute run is a milestone, not a trend
    assert "%" not in d["evidence"] and "improv" not in d["evidence"]


def test_repeated_longer_runs_build_a_confident_trend():
    today = date(2026, 11, 30)
    few = en.duration_component(pts(today, [2400, 2460, 2380, 2420], [3300, 3360, 3280, 3320]), today)
    many = en.duration_component(pts(today, [2400, 2460, 2380, 2420, 2440, 2410, 2390, 2430],
                                     [3300, 3360, 3280, 3320, 3340, 3310, 3290, 3330]), today)
    assert few["trend"] == many["trend"] == "improving"
    assert few["confidence"] == "low" and many["confidence"] == "high"
    aer = {"id": "aerobic", "trend": "improving", "confidence": "medium"}
    late = {"id": "late_run", "trend": "stable", "confidence": "medium"}
    assert en.overall_trend([many, aer, late]) == ("improving", "medium")
    assert en.overall_trend([many, {**aer, "trend": "stable"}, late]) == ("improving", "low")  # one moving: low confidence
    # Confidence never follows the direction: the mirror-image decline has the same confidence
    down = en.duration_component(pts(today, [3300, 3360, 3280, 3320, 3340, 3310, 3290, 3330],
                                     [2400, 2460, 2380, 2420, 2440, 2410, 2390, 2430]), today)
    assert down["trend"] == "declining" and down["confidence"] == many["confidence"]


def test_longer_at_a_higher_heart_rate_isnt_a_duration_improvement():
    today = date(2026, 11, 30)
    d = en.duration_component(pts(today, [2400, 2460, 2380, 2420], [3300, 3360, 3280, 3320], hr_ref=150, hr_recent=158), today)
    assert d["trend"] == "stable" and "higher heart rate" in d["evidence"]
    lvl, why = en.match(row("b", "2026-11-30", hr=167, moving=3500), row("a", "2026-11-10", hr=155))
    assert lvl == "low" and any("12 bpm higher" in x for x in why)


# ---------------------------------------------------------------- test 13: composite coverage

def test_index_needs_three_components_and_says_why():
    comps = [{"id": "aerobic", "trend": "stable", "normalized_change": 0.2, "confidence": "medium"},
             {"id": "mechanical", "trend": "insufficient", "normalized_change": None, "confidence": "insufficient"},
             {"id": "duration", "trend": "improving", "normalized_change": 1.4, "confidence": "low"},
             {"id": "late_run", "trend": "insufficient", "normalized_change": None, "confidence": "insufficient"}]
    ix = en.personal_index({c["id"]: c for c in comps}, comps, "improving", "low")
    # Two components: a provisional score, low confidence, saying what it's from and what a full score needs
    assert ix["value"] == round((54 * 0.30 + 78 * 0.25) / 0.55) and ix["provisional"] and ix["confidence"] == "low"
    assert ix["included"] == ["aerobic", "duration"] and ix["missing"] == ["mechanical", "late_run"]
    assert ix["coverage_pct"] == 55 and "3 components" in ix["why"] and "70%" in ix["why"]
    assert ix["summary"] == "Above your baseline: sustainable duration improving."
    comps[3].update(trend="stable", normalized_change=-0.3, confidence="medium")
    ix = en.personal_index({c["id"]: c for c in comps}, comps, "stable", "medium")
    assert ix["coverage_pct"] == 75 and ix["value"] == round((54 * 0.30 + 78 * 0.25 + 44 * 0.20) / 0.75)
    assert not ix["provisional"] and ix["why"] is None
    # The scale reaches 1–100: far beyond the baseline either way clips inside it
    for c in comps:
        if c["normalized_change"] is not None:
            c["normalized_change"] = 9.0
    assert en.personal_index({c["id"]: c for c in comps}, comps, "improving", "high")["value"] == 99
    for c in comps:
        if c["normalized_change"] is not None:
            c["normalized_change"] = -9.0
    ix = en.personal_index({c["id"]: c for c in comps}, comps, "declining", "high")
    assert ix["value"] == 1 and ix["summary"].startswith("Well below your baseline")
    # No component with a trend: no number at all
    for c in comps:
        c.update(trend="insufficient", normalized_change=None)
    ix = en.personal_index({c["id"]: c for c in comps}, comps, "insufficient", "insufficient")
    assert ix["value"] is None and ix["confidence"] == "insufficient"


def test_run_score_anchors_parts_and_summary():
    aer = {"available": True, "pace_hr_pct": 4.53}
    late = {"available": True, "value": 5.2, "slowdown_s_per_km": 18}
    mech = {"available": True, "value": 0.1}
    b = {"longest_steady_s": 2520}
    sc = en.run_score("good", False, False, aer, mech, late, True, b)
    # aerobic 100 − 7×2.53 = 82, late 100 − 8×4.2 = 66, duration 42/60 = 70, form 100
    assert [p["score"] for p in sc["parts"]] == [82, 66, 70, 100]
    assert sc["value"] == round(0.35 * 82 + 0.30 * 66 + 0.20 * 70 + 0.15 * 100) and not sc["provisional"]
    assert sc["summary"] == "Held up well: the final 10 minutes were 18 s/km slower."
    # Short run with no late or form data: provisional, from what it has
    sc = en.run_score("insufficient", False, False, {"available": False}, {"available": False}, {"available": False}, False,
                      {"longest_steady_s": 900})
    assert sc["value"] == 25 and sc["provisional"] and "steady duration only" in sc["why"]
    assert sc["summary"] == "Too short to judge drift or a late fade: 15 min of steady running."
    # Held up, just short: said as short, never "only" after "held up"
    sc = en.run_score("good", False, False, {"available": True, "pace_hr_pct": 1.0}, {"available": True, "value": 0.5},
                      {"available": True, "value": 0.5, "slowdown_s_per_km": 2}, True, {"longest_steady_s": 1500})
    assert sc["summary"] == "Held up very well over 25 min of steady running; a longer steady run would score higher."
    # A flawless long run scores 100; walking and intervals get no number
    sc = en.run_score("good", False, False, {"available": True, "pace_hr_pct": -1.0}, {"available": True, "value": 0.5},
                      {"available": True, "value": 0.0, "slowdown_s_per_km": 0}, True, {"longest_steady_s": 4000})
    assert sc["value"] == 100 and sc["summary"] == "Held up very well: drift, pace and form all held."
    assert en.run_score("unsuitable", True, False, aer, mech, late, False, b)["value"] is None
    assert en.run_score("unsuitable", False, True, aer, mech, late, False, b)["value"] is None


# ---------------------------------------------------------------- tests 14, 17 and the history as a whole

def test_history_index_is_baseline_centred_stable_across_versions_and_duplicates(tmp_path, monkeypatch):
    client, h, conn = apple_client(tmp_path)
    ws = steady_history(client, h)
    e = client.get("/v1/endurance", headers=h).json()
    check_endurance_shape(e)
    comps = {c["id"]: c for c in e["components"]}
    assert all(c["trend"] != "insufficient" for c in comps.values()), [c["evidence"] for c in comps.values()]
    assert comps["mechanical"]["device"] == "Apple Watch" and comps["mechanical"]["confidence"] != "high"  # cadence-only
    assert e["index"]["value"] is not None and 40 <= e["index"]["value"] <= 60 and e["index"]["coverage_pct"] == 100
    assert any("Apple Watch records no per-second ground contact" in x for x in e["limitations"])
    # The Fitness-progress signal is the same aerobic durability (one definition)
    sig = progress.drift_signal(conn, "fixture", TODAY)
    assert sig["title"] == "Aerobic durability" and sig["say"] == comps["aerobic"]["evidence"]
    assert sig["direction"] == (None if comps["aerobic"]["trend"] == "insufficient" else comps["aerobic"]["trend"])
    # Test 14: a new calculation version recomputes the whole series, with no artificial change
    monkeypatch.setattr(en, "SESSION_VERSION", "session-durability-test")
    e2 = client.get("/v1/endurance", headers=h).json()
    versions = {(rp.latest_body(conn, "post_run", {"subject_key": f"apple-{w['uuid']}"}) or {}).get("session_durability", {}).get("version")
                for w in ws}
    assert versions == {"session-durability-test"}
    strip = lambda x: [{k: c[k] for k in ("trend", "recent_median", "baseline_median", "n_recent", "n_baseline")} for c in x["components"]]  # noqa: E731
    assert strip(e2) == strip(e) and e2["index"]["value"] == e["index"]["value"]
    # Test 17: the same run imported twice counts once
    before = {c["id"]: (c["n_recent"], c["n_baseline"]) for c in e2["components"]}
    dup = {**ws[-1], "uuid": "dup-of-last"}
    post(client, h, [dup])
    e3 = client.get("/v1/endurance", headers=h).json()
    assert {c["id"]: (c["n_recent"], c["n_baseline"]) for c in e3["components"]} == before
    assert all(m["source_id"] != "apple-dup-of-last" for m in e3["milestones"]) and e3["milestones"] == e2["milestones"]
    # Test 1/11 at history scale: one much longer run is a milestone; the index barely moves
    post(client, h, [workout(TODAY, "long", 85 * 60, 14.6, hr_start=150.0, hr_end=158.0, hour=17)])
    e4 = client.get("/v1/endurance", headers=h).json()
    assert any(m["source_id"] == "apple-long" and m["id"] == "longest_continuous" for m in e4["milestones"])
    assert abs(e4["index"]["value"] - e2["index"]["value"]) <= 3
    assert next(c for c in e4["components"] if c["id"] == "duration")["trend"] != "improving"


def test_duplicates_are_recognised():
    a = {"start_utc": "2026-11-30T05:00:00Z", "distance_m": 10050.0}
    assert en.duplicate_of({"start_utc": "2026-11-30T05:01:00Z", "distance_m": 10010.0}, a)
    assert not en.duplicate_of({"start_utc": "2026-11-30T05:30:00Z", "distance_m": 10050.0}, a)
    assert len(en.dedup([{**a, "id": 1}, {**a, "id": 2}, {"start_utc": "2026-12-01T05:00:00Z", "distance_m": 5000.0}])) == 2


# ---------------------------------------------------------------- the API, the AI rules

def test_intent_fields_are_validated(tmp_path):
    client, h, _ = apple_client(tmp_path)
    post(client, h, [workout(TODAY - timedelta(days=1), "x", 1800, 5.2)])
    base = {"kind": "easy", "client_updated_at": "2026-11-30T09:00:00Z"}
    assert client.put("/v1/activities/apple-x/intent", headers=h, json={**base, "fatigue_onset_km": 150}).status_code == 422
    assert client.put("/v1/activities/apple-x/intent", headers=h, json={**base, "breathing": "fine"}).status_code == 422
    assert client.put("/v1/activities/apple-x/intent", headers=h, json={**base, "legs": "sore"}).status_code == 422
    r = client.put("/v1/activities/apple-x/intent", headers=h, json={**base, "fatigue_onset_s": 1200, "legs": "mild",
                                                                       "client_updated_at": "2026-11-30T09:01:00Z"})
    it = r.json()["intent"]
    assert r.status_code == 200 and it["fatigue_onset_s"] == 1200 and it["fatigue_onset_derived"] == "km"
    assert 3.3 < it["fatigue_onset_km"] < 3.6 and it["legs"] == "mild" and "breathing" not in it


@pytest.mark.parametrize("text", ["Your endurance improved by {fact:x} since the last run.",
                                  "You are ready to run a half marathon.", "You could now run much longer.",
                                  "Stable cadence shows your mechanics held up well.",
                                  "Negative decoupling shows excellent aerobic endurance.",
                                  "Your VO2 max estimate is wrong because you ran farther.",
                                  "Your muscles are the only remaining limitation."])
def test_ai_endurance_overreach_is_rejected(text):
    assert run_ai.overreach(text)


def test_ai_acceptable_endurance_reading_passes():
    ok = ("You demonstrated a substantially longer continuous run while keeping nearly the same pace and device power. "
          "Heart rate was higher and mild late slowing showed; repeated comparable runs are needed to establish a trend.")
    assert run_ai.overreach(ok) is None
