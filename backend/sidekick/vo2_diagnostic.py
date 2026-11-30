"""VO2 max estimator investigation (endurance spec §19, phase 5): a read-only diagnostic, never shown in the app.

Does Runner Sidekick's own per-run VO2 max estimate (cardio.run_estimate) fall with elapsed running time, and why? For
every run the estimator accepts, the same formula (ACSM oxygen cost of the hill-adjusted speed over the share of
heart-rate reserve) is applied to fixed moving-time windows, minutes 10–30 and 30–50, and to the full eligible stretch
(minute 10 to the end, which is exactly what the estimator itself uses). Each window has to meet the estimator's own
stretch requirements on its own (heart-rate and gradient coverage, level overall, running pace, heart rate in the
reliable range). Nothing here changes the estimator, corrects for drift, picks a "best" window or writes anything.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import correlation, linear_regression, median, quantiles

from . import cardio
from . import reports as rp
from .analytics import running as rn
from .db import get_setting

DIAGNOSTIC_VERSION = "vo2diag-1.0"

# Windows in minutes of moving time (the estimator's own clock: stopped samples and gaps don't count). None = to the end.
WINDOWS = (("10-30", 10, 30), ("30-50", 30, 50), ("full", 10, None))
EARLY, LATE, FULL = "10-30", "30-50", "full"

MIN_PAIRS = 8          # runs with both windows before the paired difference is read as a pattern at all
MIN_GROUP = 5          # runs per subgroup (flat/hilly, progressive/steady, intensity band) before a subgroup median is reported
SIGN_TEST_ALPHA = 0.05 # a decline counts as systematic only if the sign test across runs is below this (two-sided)
MATERIAL_DIFF = 0.5    # ml/kg/min: a median paired difference smaller than this is reported as negligible in size
NEIGHBOUR_DAYS = 30    # a run's residual: its full estimate minus the median of the other qualifying runs within ±30 days
MIN_NEIGHBOURS = 3     # ...from at least 3 of them, else no residual (fitness changes over months; this keeps like with like)
LONG_RUN_S = 50 * 60.0 # moving time that covers the 30–50 window: the selection split between long and short runs
INTENSITY_BANDS = ((0.0, 0.65, "under 65% HRR"), (0.65, 0.75, "65–75% HRR"), (0.75, 1.01, "75% HRR and over"))  # by the 10–30 window's share
# Flat vs hilly: the estimator's own line (cardio.MAX_CLIMB_PER_KM, 10 m/km climb or descent per km); above it the
# hill adjustment does real work. Progressive: the app's own drift-suitability rule on the stretch after the warm-up
# (rn.STEADY_EFFORT_PCT: second half's hill-adjusted speed more than 3% above the first; rn.PROGRESSIVE_PCT: fitted
# minute-by-minute trend of 6% or more), read from the run's decoupling analysis.
FLAT_MAX_CLIMB_PER_KM = cardio.MAX_CLIMB_PER_KM
SAME_ESTIMATE_TOL = 1e-6  # the full window must reproduce cardio.run_estimate to this; a larger gap is reported as a mismatch


def run_windows(conn, a: dict, hr_rest: float | None, hrmax: float | None) -> dict:
    """One run: the estimator's own verdict, and the diagnostic windows when it accepts the run. Windows the run doesn't
    cover, or that fail a requirement on their own, are present as {"absent": why}."""
    km = (a.get("distance_m") or 0) / 1000
    climb = max(a["elevation_gain_m"], a["elevation_loss_m"]) / km if km and a.get("elevation_gain_m") is not None \
        and a.get("elevation_loss_m") is not None else None
    out = {"date": a["local_date"], "source_id": a["source_id"], "watch": "apple" if rp.is_apple(a) else "garmin",
           "moving_s": a.get("moving_s"), "climb_per_km": round(climb, 1) if climb is not None else None}
    est, why = cardio.run_estimate(conn, a, hr_rest, hrmax)
    if est is None:
        return {**out, "excluded": why}
    out["estimate"] = est["exact"]
    dc = rp.run_analysis(conn, a).get("decoupling") or {}
    ch, tr = dc.get("effort_change_pct"), dc.get("effort_trend_pct")
    out.update(hilly=climb is not None and climb > FLAT_MAX_CLIMB_PER_KM, effort_change_pct=ch, effort_trend_pct=tr,
               progressive=None if ch is None else (ch > rn.STEADY_EFFORT_PCT or (tr is not None and tr >= rn.PROGRESSIVE_PCT)))
    s = rp.samples_for(conn, a["id"])
    w, speeds, graded = rn._weights(s), rn.gap_speeds(s), rn.grades(s)
    total = sum(wi for wi in w if wi > 0)
    out["moving_s"] = total
    wins = {}
    for name, lo, hi in WINDOWS:
        if hi is not None and total < hi * 60:
            wins[name] = {"absent": f"run shorter than {hi} minutes of moving time"}
            continue
        wins[name] = window(s, w, speeds, graded, lo * 60.0, hi * 60.0 if hi is not None else math.inf, hr_rest, hrmax)
    out["windows"] = wins
    full = wins[FULL]
    out["same_as_estimator"] = "value" in full and abs(full["value"] - est["exact"]) <= SAME_ESTIMATE_TOL
    first = wins[EARLY]
    for x in wins.values():
        if "value" in x and "value" in first:
            x["hr_drift_bpm"] = x["hr"] - first["hr"]
    late = wins[LATE]
    if "value" in first and "value" in late:
        out["pair"] = pair(first, late)
    return out


def window(s, w, speeds, graded, lo: float, hi: float, hr_rest: float, hrmax: float) -> dict:
    """The estimate over moving time (lo, hi], with every stretch requirement of cardio._stretch_of and run_estimate
    applied to the window alone, in the same order and summed in the same order (the full window reproduces the
    estimator exactly). Plus the recorded speed, for how much the hill adjustment added."""
    moved, seg, with_hr, with_grade, sv, sh, sr = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    first = last = None
    hw = []
    for wi, v, h, d, e, g, raw in zip(w, speeds, s.hr, s.dist, s.elev, graded, s.speed):
        if wi <= 0:
            continue
        moved += wi
        if moved <= lo or moved - wi >= hi or v is None:
            continue
        if d is not None and e is not None:
            first = first or (d, e)
            last = (d, e)
        seg += wi
        with_grade += wi if g is not None else 0.0
        if h is not None:
            with_hr += wi
            sv += v * wi
            sh += h * wi
            sr += raw * wi
            hw.append((wi, h))
    if seg < cardio.MIN_SEGMENT_S:
        return {"absent": "under 20 minutes after the warm-up"}
    if not first or last[0] - first[0] < 1000:
        return {"absent": "elevation not recorded"}
    net = (last[1] - first[1]) / (last[0] - first[0])
    if abs(net) > cardio.MAX_NET_GRADE:
        return {"absent": "the stretch climbs or descends overall"}
    if with_hr < cardio.MIN_HR_COVERAGE * seg:
        return {"absent": "heart-rate gaps"}
    if with_grade < cardio.MIN_GRADE_COVERAGE * seg:
        return {"absent": "altitude missing for part of the run (needed to hill-adjust it)"}
    v, hr = sv / with_hr, sh / with_hr
    if v < cardio.MIN_RUN_SPEED:
        return {"absent": "walking pace"}
    inside = sum(wi for wi, h in hw if cardio.HRR_RANGE[0] <= (h - hr_rest) / (hrmax - hr_rest) <= cardio.HRR_RANGE[1])
    if inside < cardio.IN_RANGE_SHARE * with_hr:
        return {"absent": "heart rate outside the reliable range for much of the run"}
    share = (hr - hr_rest) / (hrmax - hr_rest)
    if share < cardio.HRR_RANGE[0]:
        return {"absent": "too easy for a reliable reading"}
    if share > cardio.HRR_RANGE[1]:
        return {"absent": "too hard for a reliable reading"}
    vo2 = 3.5 + 0.2 * v * 60
    raw = sr / with_hr
    return {"value": 3.5 + (vo2 - 3.5) / share, "speed_m_s": v, "raw_speed_m_s": raw, "hill_uplift_pct": 100 * (v / raw - 1),
            "hr": hr, "hrr_share": share, "in_range_share": inside / with_hr, "moving_s": seg, "net_grade": net}


def pair(e: dict, l: dict) -> dict:
    """Late minus early. Since estimate − 3.5 = 12 × speed / share, the difference splits exactly into a heart-rate part
    (the early speed at the late share) and a speed part (the speed change at the late share)."""
    hr_part = 12 * e["speed_m_s"] / l["hrr_share"] - 12 * e["speed_m_s"] / e["hrr_share"]
    speed_part = 12 * (l["speed_m_s"] - e["speed_m_s"]) / l["hrr_share"]
    return {"diff": l["value"] - e["value"], "hr_part": hr_part, "speed_part": speed_part, "hr_change_bpm": l["hr"] - e["hr"],
            "speed_change_pct": 100 * (l["speed_m_s"] / e["speed_m_s"] - 1), "uplift_change_pts": l["hill_uplift_pct"] - e["hill_uplift_pct"],
            "early_share": e["hrr_share"]}


def summary(vals: list[float]) -> dict:
    """Count, median, quartiles, range and how many are below zero; quartiles from 2 values."""
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return {"n": 0}
    q = quantiles(vals, n=4, method="inclusive") if len(vals) >= 2 else [vals[0]] * 3
    return {"n": len(vals), "median": median(vals), "q1": q[0], "q3": q[2], "min": vals[0], "max": vals[-1],
            "negative": sum(v < 0 for v in vals)}


def sign_test(neg: int, n: int) -> float | None:
    """Two-sided exact binomial sign test p-value (ties are the caller's to drop)."""
    if not n:
        return None
    k = min(neg, n - neg)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def fit(xs: list[float], ys: list[float]) -> dict | None:
    """Pearson r, r² and the least-squares slope of y on x, from MIN_PAIRS points with some spread in both."""
    if len(xs) < MIN_PAIRS or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    r = correlation(xs, ys)
    slope, intercept = linear_regression(xs, ys)
    return {"n": len(xs), "r": r, "r2": r * r, "slope": slope, "intercept": intercept}


def residuals(runs: list[dict]) -> None:
    """Each accepted run's full estimate minus the median of the other accepted runs within ±NEIGHBOUR_DAYS (in place)."""
    for r in runs:
        d = date.fromisoformat(r["date"])
        lo, hi = (d - timedelta(days=NEIGHBOUR_DAYS)).isoformat(), (d + timedelta(days=NEIGHBOUR_DAYS)).isoformat()
        near = [x["estimate"] for x in runs if x is not r and lo <= x["date"] <= hi]
        r["residual"] = r["estimate"] - median(near) if len(near) >= MIN_NEIGHBOURS else None


def run_diagnostic(conn, source: str, today: date) -> dict:
    """Every run up to today through the diagnostic, with today's maximum heart rate (as the VO2 tile's series uses) and
    each day's own resting heart rate (as the estimator does). Read-only."""
    hm = cardio.hr_max(conn, source, today)
    held = set(get_setting(conn, "vo2_held_out", []) or [])
    runs = []
    for a in rp.activities(conn, source, "0000-01-01", today.isoformat()):
        if a["source_id"] in held:
            runs.append({"date": a["local_date"], "source_id": a["source_id"], "moving_s": a.get("moving_s"), "excluded": "held out by you"})
            continue
        runs.append(run_windows(conn, a, cardio.rest_on(conn, source, a["local_date"]), hm.get("value")))
    ok = [r for r in runs if "estimate" in r]
    residuals(ok)
    pairs = [r for r in ok if "pair" in r]

    def pv(rs, k):
        return [r["pair"][k] for r in rs]

    # Selection: why runs are left out, for runs long enough for the 30–50 window and for shorter ones
    excluded = {"long": {}, "short": {}}
    for r in runs:
        if "excluded" in r:
            grp = excluded["long" if (r.get("moving_s") or 0) >= LONG_RUN_S else "short"]
            grp[r["excluded"]] = grp.get(r["excluded"], 0) + 1
    absent = {name: {} for name, _, _ in WINDOWS}
    for r in ok:
        for name, x in r["windows"].items():
            if "absent" in x:
                absent[name][x["absent"]] = absent[name].get(x["absent"], 0) + 1
    diffs = pv(pairs, "diff")
    nz = [d for d in diffs if d != 0]
    late_full = [r for r in ok if "value" in r["windows"][FULL] and "value" in r["windows"][EARLY]]
    bands = []
    for lo, hi, label in INTENSITY_BANDS:
        rs = [r for r in pairs if lo <= r["pair"]["early_share"] < hi]
        bands.append({"label": label, "diff": summary(pv(rs, "diff"))})
    return {
        "version": DIAGNOSTIC_VERSION, "today": today.isoformat(), "hr_max": hm,
        "counts": {"runs": len(runs), "accepted": len(ok), "excluded": len(runs) - len(ok),
                   "mismatch": sum(1 for r in ok if not r["same_as_estimator"]),
                   "windows": {name: sum(1 for r in ok if "value" in r["windows"][name]) for name, _, _ in WINDOWS},
                   "pairs": len(pairs)},
        "selection": {"excluded": excluded, "absent": absent,
                      "residual_with_late": summary([r["residual"] for r in ok if "value" in r["windows"][LATE]]),
                      "residual_without_late": summary([r["residual"] for r in ok if "value" not in r["windows"][LATE]])},
        "duration": {"diff": summary(diffs), "sign_p": sign_test(sum(d < 0 for d in nz), len(nz)),
                     "full_minus_early": summary([r["windows"][FULL]["value"] - r["windows"][EARLY]["value"] for r in late_full]),
                     "full_minus_early_vs_minutes": fit([r["windows"][FULL]["moving_s"] / 60 for r in late_full],
                                                        [r["windows"][FULL]["value"] - r["windows"][EARLY]["value"] for r in late_full])},
        "drift": {"hr_change": summary(pv(pairs, "hr_change_bpm")), "speed_change_pct": summary(pv(pairs, "speed_change_pct")),
                  "hr_part": summary(pv(pairs, "hr_part")), "speed_part": summary(pv(pairs, "speed_part")),
                  "diff_vs_hr_change": fit(pv(pairs, "hr_change_bpm"), diffs)},
        "hills": {"flat": summary(pv([r for r in pairs if not r["hilly"]], "diff")),
                  "hilly": summary(pv([r for r in pairs if r["hilly"]], "diff")),
                  "uplift_change_pts": summary(pv(pairs, "uplift_change_pts")),
                  "diff_vs_climb": fit([r["climb_per_km"] for r in pairs], diffs)},
        "progressive": {"count": sum(1 for r in ok if r["progressive"]), "unknown": sum(1 for r in ok if r["progressive"] is None),
                        "residual_progressive": summary([r["residual"] for r in ok if r["progressive"]]),
                        "residual_steady": summary([r["residual"] for r in ok if r["progressive"] is False]),
                        "residual_progressive_short": summary([r["residual"] for r in ok if r["progressive"]
                                                               and "value" not in r["windows"][LATE]]),
                        "diff_progressive": summary(pv([r for r in pairs if r["progressive"]], "diff")),
                        "diff_steady": summary(pv([r for r in pairs if r["progressive"] is False], "diff"))},
        "intensity": {"bands": bands, "diff_vs_early_share": fit(pv(pairs, "early_share"), diffs)},
        "runs": runs,
    }


def num(x, nd=1, sign=False) -> str:
    return "–" if x is None else (f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}")


def srow(label: str, s: dict, nd=1) -> str:
    if not s.get("n"):
        return f"| {label} | 0 | – | – | – | – |"
    return (f"| {label} | {s['n']} | {num(s['median'], nd, True)} | {num(s['q1'], nd, True)} to {num(s['q3'], nd, True)} | "
            f"{num(s['min'], nd, True)} to {num(s['max'], nd, True)} | {s['negative']} |")


def frow(label: str, x: dict | None) -> str:
    if not x:
        return f"| {label} | – | – | – | – |"
    return f"| {label} | {x['n']} | {x['r']:+.2f} | {x['r2']:.2f} | {x['slope']:+.3f} |"


def conclusions(res: dict) -> list[str]:
    """Only what the numbers support, with counts; 'not enough runs' below the minimums."""
    out = []
    c, du, dr = res["counts"], res["duration"], res["drift"]
    if c["mismatch"]:
        out.append(f"WARNING: the full window differs from the estimator's own value on {c['mismatch']} run(s); "
                   "the windows below are not a faithful replay for those.")
    n = c["pairs"]
    if n < MIN_PAIRS:
        out.append(f"Not enough runs: {n} run(s) have both the 10–30 and 30–50 windows (need {MIN_PAIRS}). "
                   "No conclusion about a duration effect.")
        return out
    d = du["diff"]
    p = du["sign_p"]
    size = "negligible in size" if abs(d["median"]) < MATERIAL_DIFF else f"{abs(d['median']):.1f} ml/kg/min"
    if p is not None and p < SIGN_TEST_ALPHA and d["median"] < 0:
        out.append(f"The 30–50 estimate is lower than the 10–30 estimate in {d['negative']} of {n} runs (median {d['median']:+.1f}, "
                   f"sign test p={p:.3f}): a systematic decline, {size}.")
    elif p is not None and p < SIGN_TEST_ALPHA:
        out.append(f"The 30–50 estimate is higher than the 10–30 estimate in {n - d['negative']} of {n} runs (median "
                   f"{d['median']:+.1f}, sign test p={p:.3f}): no decline with duration.")
    else:
        out.append(f"No consistent direction: lower in {d['negative']} of {n} runs (median {d['median']:+.1f}, sign test "
                   f"p={num(p, 3)}).")
    hp, sp = dr["hr_part"]["median"], dr["speed_part"]["median"]
    out.append(f"Between the windows heart rate changed by a median {dr['hr_change']['median']:+.1f} bpm while hill-adjusted "
               f"speed changed {dr['speed_change_pct']['median']:+.1f}%. Of the difference, the heart-rate part has median "
               f"{hp:+.1f} and the speed part {sp:+.1f} ml/kg/min.")
    x = dr["diff_vs_hr_change"]
    if x:
        out.append(f"Across runs, heart-rate change accounts for r²={x['r2']:.2f} of the variation in the difference "
                   f"({x['slope']:+.2f} ml/kg/min per bpm, n={x['n']}).")
    h = res["hills"]
    if h["flat"]["n"] >= MIN_GROUP and h["hilly"]["n"] >= MIN_GROUP:
        out.append(f"Flat runs: median difference {h['flat']['median']:+.1f} (n={h['flat']['n']}); hilly runs "
                   f"{h['hilly']['median']:+.1f} (n={h['hilly']['n']}). The hill adjustment's uplift changed by a median "
                   f"{h['uplift_change_pts']['median']:+.2f} points between the windows.")
    else:
        out.append(f"Not enough runs to compare flat ({h['flat']['n']}) and hilly ({h['hilly']['n']}) runs (need {MIN_GROUP} each).")
    pg = res["progressive"]
    if pg["residual_progressive"]["n"] >= MIN_GROUP and pg["residual_steady"]["n"] >= MIN_GROUP:
        out.append(f"Progressive runs' full estimates sit a median {pg['residual_progressive']['median']:+.1f} from their "
                   f"neighbours (n={pg['residual_progressive']['n']}), steady runs {pg['residual_steady']['median']:+.1f} "
                   f"(n={pg['residual_steady']['n']}).")
    else:
        out.append(f"Not enough progressive runs ({pg['residual_progressive']['n']} with a residual; need {MIN_GROUP}) to say "
                   "whether they read high.")
    bands = [b for b in res["intensity"]["bands"] if b["diff"]["n"] >= MIN_GROUP]
    if len(bands) >= 2:
        out.append("By intensity (10–30 window): " + "; ".join(f"{b['label']} median {b['diff']['median']:+.1f} (n={b['diff']['n']})"
                                                                for b in bands) + ".")
    else:
        out.append(f"Not enough runs in at least two intensity bands (need {MIN_GROUP} each) to separate intensity from duration.")
    sl = res["selection"]
    a, b = sl["residual_with_late"], sl["residual_without_late"]
    if a["n"] >= MIN_GROUP and b["n"] >= MIN_GROUP:
        out.append(f"Selection: accepted runs long enough for 30–50 sit a median {a['median']:+.1f} from their neighbours "
                   f"(n={a['n']}), shorter ones {b['median']:+.1f} (n={b['n']}).")
    else:
        out.append(f"Not enough long ({a['n']}) and short ({b['n']}) accepted runs with neighbours to compare (need {MIN_GROUP} each).")
    return out


def markdown(res: dict) -> str:
    c, sl = res["counts"], res["selection"]
    hm = res["hr_max"]
    L = [f"# VO2 max estimator diagnostic ({res['version']}, {res['today']})", "",
         f"Maximum heart rate {num(hm.get('value'), 0)} ({hm.get('source') or 'unknown'}); resting heart rate per run day. "
         "Estimates in ml/kg/min. Differences are 30–50 minus 10–30 (negative = the later window reads lower).", "",
         "## Sample", "",
         f"Runs {c['runs']}, accepted by the estimator {c['accepted']}, left out {c['excluded']}. "
         f"Windows computed: 10–30 {c['windows'][EARLY]}, 30–50 {c['windows'][LATE]}, full {c['windows'][FULL]}; "
         f"both 10–30 and 30–50: {c['pairs']}. Full window differing from the estimator: {c['mismatch']}.", "",
         "| Left out because | runs ≥ 50 min | shorter runs |", "|---|---|---|"]
    ex = sl["excluded"]
    for why in sorted(set(ex["long"]) | set(ex["short"])):
        L.append(f"| {why} | {ex['long'].get(why, 0)} | {ex['short'].get(why, 0)} |")
    L += ["", "| Window absent (accepted runs) | reason | runs |", "|---|---|---|"]
    for name, reasons in sl["absent"].items():
        for why, k in sorted(reasons.items()):
            L.append(f"| {name} | {why} | {k} |")
    hdr = ["| | n | median | IQR | range | below 0 |", "|---|---|---|---|---|---|"]
    du, dr, h, pg = res["duration"], res["drift"], res["hills"], res["progressive"]
    L += ["", "## Duration and drift", ""] + hdr + [
        srow("30–50 minus 10–30", du["diff"]), srow("full minus 10–30", du["full_minus_early"]),
        srow("heart-rate change (bpm)", dr["hr_change"]), srow("hill-adjusted speed change (%)", dr["speed_change_pct"]),
        srow("heart-rate part of difference", dr["hr_part"]), srow("speed part of difference", dr["speed_part"]),
        "", f"Sign test on 30–50 minus 10–30: p={num(du['sign_p'], 3)}.", "",
        "| Fit | n | r | r² | slope |", "|---|---|---|---|---|",
        frow("difference on heart-rate change (per bpm)", dr["diff_vs_hr_change"]),
        frow("full minus 10–30 on stretch minutes (per min)", du["full_minus_early_vs_minutes"]),
        frow("difference on climb (per m/km)", h["diff_vs_climb"]),
        frow("difference on 10–30 %HRR share (per 1.0)", res["intensity"]["diff_vs_early_share"]),
        "", "## Hills, progression, intensity, selection", ""] + hdr + [
        srow("difference, flat runs", h["flat"]), srow("difference, hilly runs", h["hilly"]),
        srow("hill uplift change (points)", h["uplift_change_pts"], 2),
        srow("difference, progressive runs", pg["diff_progressive"]), srow("difference, steady runs", pg["diff_steady"]),
        srow("residual, progressive runs", pg["residual_progressive"]), srow("residual, steady runs", pg["residual_steady"]),
        srow("residual, progressive and under 50 min", pg["residual_progressive_short"]),
        *[srow(f"difference, {b['label']}", b["diff"]) for b in res["intensity"]["bands"]],
        srow("residual, runs with 30–50", sl["residual_with_late"]), srow("residual, runs without 30–50", sl["residual_without_late"]),
        "", f"Progressive runs among accepted: {pg['count']} (unknown {pg['unknown']}). Residual = a run's full estimate minus the "
        f"median of other accepted runs within ±{NEIGHBOUR_DAYS} days (from {MIN_NEIGHBOURS}).", "",
        "## Runs", "", "| date | min | climb m/km | prog. | estimate | 10–30 | 30–50 | full | HR 10–30 → 30–50 | diff |",
        "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["runs"]:
        if "estimate" not in r:
            continue
        wv = {k: (num(x["value"]) if "value" in x else "–") for k, x in r["windows"].items()}
        e, l = r["windows"][EARLY], r["windows"][LATE]
        hr = f"{e['hr']:.0f} → {l['hr']:.0f}" if "value" in e and "value" in l else "–"
        L.append(f"| {r['date']} | {num(r['moving_s'] / 60, 0)} | {num(r['climb_per_km'])} | "
                 f"{'yes' if r['progressive'] else 'no' if r['progressive'] is False else '?'} | {num(r['estimate'])} | {wv[EARLY]} | "
                 f"{wv[LATE]} | {wv[FULL]} | {hr} | {num(r['pair']['diff'], 1, True) if 'pair' in r else '–'} |")
    L += ["", "## Conclusions", ""] + [f"- {x}" for x in conclusions(res)]
    return "\n".join(L) + "\n"
