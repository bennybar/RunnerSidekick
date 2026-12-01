"""Endurance Progression and Session Durability: how well a runner sustains running as duration and accumulated
fatigue grow. Two layers, never interchangeable:

- Session Durability (one run, observations): aerobic durability (the existing pace:HR and power:HR decoupling, plus
  fixed windows from minute 10), mechanical durability (cadence, step length, ground contact, vertical oscillation and
  ratio, power: second half against first, compared at matching speed and gradient), late-run performance (the first
  eligible 10 minutes against the final 10 minutes and the final 20%, hill-adjusted, with and without a finishing kick)
  and the demonstrated duration (moving, continuous, longest steady segment, milestones).
- Endurance Progression (many runs, trends): each component's recent 28 days against the 28 before (reaching back to
  120 days for enough runs), medians and median absolute deviation, a confidence that never depends on the direction, a
  duration–performance curve that never extrapolates, a comparison of the latest run with its best comparable earlier
  run, and the Personal Endurance Index (a baseline-centred heuristic, only with enough component coverage).

Every threshold below is a named, versioned product default, not a physiological boundary. Nothing is inferred from
athlete-reported fields, missing data stays missing (with why), and device-dependent metrics (power, ground contact,
vertical oscillation and ratio) are compared only within one watch family. Reuses the run analysis in
analytics/running.py (decoupling and its suitability, hill-adjusted speed, weights, warm-up exclusion, best efforts);
no second decoupling or pacing implementation.

Persistence: a run's observation is part of its post-run report (`session_durability`, revisioned by input hash with
the version below), so unchanged runs aren't reprocessed; `rebuild-reports` after a version bump recalculates history,
and Endurance Progression rebuilds any report still on an older session version before reading it."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from statistics import median

from . import reports as rp
from .analytics import running as rn
from .connectors.base import Samples

SESSION_VERSION = "session-durability-1.1"  # 1.1: a 1–100 run score with a one-line summary
ENDURANCE_VERSION = "endurance-1.0"
INDEX_VERSION = "endurance-index-2.0"  # 2.0: 1–100 (20 points per robust unit), a provisional score from fewer components, a summary

# ---------------------------------------------------------------- eligibility (engineering defaults)
WARMUP_S = rn.WARMUP_EXCLUDE_S          # 600 s: the existing warm-up exclusion (moving time)
AEROBIC_MIN_ELIGIBLE_S = rn.MIN_SEGMENT_S  # 1200 s after the warm-up: the existing decoupling minimum
MECH_MIN_ELIGIBLE_S = 1200.0            # mechanical durability: 20 min after the warm-up
LATE_MIN_ELIGIBLE_S = 1200.0            # late-run performance: 20 min after the warm-up (first and final 10 min never overlap)
EXTENDED_MIN_ELIGIBLE_S = 2400.0        # "extended" durability assessment: 40 min after the warm-up
AEROBIC_WINDOWS_MIN = (20, 30, 40, 50, 60)  # fixed windows starting at minute 10 (10–30, 10–40, ...), only when covered
WALK_PACE_S_PER_KM = 600.0              # a run slower than 10:00 /km on average is treated as walking: duration only
CONTINUOUS_MAX_STOP_S = 60.0            # continuous: no single stop longer than 60 s...
CONTINUOUS_MAX_STOP_SHARE = 0.02        # ...and stops under 2% of elapsed time

# ---------------------------------------------------------------- mechanical durability
MECH_METRICS = (("cadence", "Cadence", "spm"), ("step_length", "Step length", "m"), ("gct", "Ground contact time", "ms"),
                ("vo", "Vertical oscillation", "cm"), ("vr", "Vertical ratio", "%"), ("power", "Power", "W"))
DYNAMICS = ("gct", "vo", "vr")          # a dedicated running-dynamics measurement: needed for a comprehensive assessment
DEVICE_DEPENDENT = ("power", "gct", "vo", "vr")  # compared only within the same watch family
MECH_DURABILITY_METRICS = ("cadence", "step_length", "gct", "vo", "vr")  # power is effort, not form: left out of the trend value
MECH_MIN_COVERAGE = 0.5                 # a metric needs readings over half of each half's moving time
MECH_CAD_MIN = 120.0                    # spm; lower cadence readings (walking steps, sensor glitches) are left out
MECH_SPEED_BAND_MPS = 0.2               # speed bands (recorded speed) for comparing like with like (~10 s/km at 5:50 /km)
MECH_GRADE_BAND = 0.02                  # gradient bands: below −2%, −2…+2%, above +2%
MECH_BIN_MIN_S = 60.0                   # a speed/gradient band is matched when both halves spent 60 s+ in it
MECH_MATCHED_MIN_SHARE = 0.5            # speed-normalised when matched bands hold half the halves' time
MECH_SPEED_CONFOUND_PCT = 3.0           # halves whose speed differs more than this aren't compared raw
MECH_STABLE_PCT = {"cadence": 2.0, "step_length": 3.0, "gct": 3.0, "vo": 5.0, "vr": 5.0, "power": 3.0}  # ± change read as stable
MECH_MODEL_MIN_RUNS = 3                 # personal expected-value model: a band's median needs 3+ runs of the same watch family
MECH_MODEL_BIN_MIN_S = 30.0             # bands kept per run for the model
MECH_ROUND = {"cadence": 0, "step_length": 2, "gct": 0, "vo": 1, "vr": 1, "power": 0}

# ---------------------------------------------------------------- late-run performance
LATE_WINDOW_S = 600.0                   # first eligible 10 min (minutes 10–20) and the final 10 min of moving time
LATE_FINAL_SHARE = 0.2                  # and the final 20% of eligible moving time
KICK_PCT = 8.0                          # a finishing kick: a final minute 8%+ quicker than the final window's other minutes
KICK_MAX_MIN = 2                        # at most the last two minutes count as the kick
MIN_EXCL_KICK_S = 300.0                 # the "excluding the kick" window needs 5 min
LATE_FASTER_PCT = 2.0                   # 2%+ quicker at the end: a faster finish
LATE_MILD_PCT = 2.0                     # under 2% slower (~7 s/km at 5:50 /km): no clear fade
LATE_MEANINGFUL_PCT = 5.0               # 5%+ slower and beyond the run's own minute-to-minute spread: a meaningful fade
STEADY_BLOCK_PCT = rn.SURGE_PCT         # longest steady segment: every minute within ±10% (the existing surge bar)

# ---------------------------------------------------------------- duration
CURVE_BUCKETS_MIN = (20, 30, 40, 45, 60, 75, 90, 120)
FIRST_DISTANCES = (("5k", "first_5k", "First recorded 5K"), ("10k", "first_10k", "First recorded 10K"),
                   ("half", "first_half", "First recorded half marathon"))
SUB60_10K_S = 3600.0
LONGEST_STEADY_MIN_S = 1200.0           # a steady segment counts as a milestone from 20 min
DUP_START_S = 120.0                     # the same workout imported twice: starts within 2 min...
DUP_DIST_SHARE = 0.02                   # ...and distances within 2% (or 100 m)
MILESTONES_MAX = 10

# ---------------------------------------------------------------- comparability (provisional matching parameters)
COMP_HR_BPM = 5.0
COMP_HR_BPM_FAR = 10.0                  # beyond this the efforts aren't treated as equivalent (two steps down)
COMP_PACE_PCT = 5.0                     # hill-adjusted pace
COMP_PACE_MAX_PCT = 15.0                # beyond this: not comparable
COMP_GAIN_PER_KM = 5.0
COMP_DEW_C = 4.0
COMP_TEMP_C = 5.0

# ---------------------------------------------------------------- baselines, trends, confidence
RECENT_DAYS = 28
REFERENCE_DAYS = 56                     # reference period: 28–56 days back...
LOOKBACK_DAYS = 120                     # ...reaching back to 120 days when it has too few runs
MIN_RECENT = 4
MIN_REFERENCE = 4
MAD_K = 1.4826                          # MAD → standard-deviation scale
TREND_Z = 1.0                           # a standardised change of 1 (robust scale) is a direction; less is stable
MIN_SCALE = {"aerobic": 1.0, "mechanical": 1.0, "duration": 300.0, "late_run": 1.0}  # scale floors: %, %, s, %
CONF_MEDIUM_N = 6                       # runs in each period for medium confidence
CONF_HIGH_N = 8                         # ...and for high
LEVELS = ("insufficient", "low", "medium", "high")

# ---------------------------------------------------------------- Personal Endurance Index (heuristic, versioned)
INDEX_WEIGHTS = {"aerobic": 0.30, "mechanical": 0.25, "duration": 0.25, "late_run": 0.20}
INDEX_MIN_COMPONENTS = 3
INDEX_MIN_COVERAGE = 0.70
INDEX_POINTS_PER_Z = 20.0               # 50 = your baseline; each robust standard unit moves a component 20 points
INDEX_Z_CLIP = 2.45                     # ...clipped at ±2.45 (component scores stay within 1–99)
INDEX_BANDS = ((75, "Well above your baseline"), (58, "Above your baseline"), (43, "At your baseline"),
               (26, "Below your baseline"), (0, "Well below your baseline"))  # score → the summary's opening words

# Run score (1–100, this run on its own, absolute anchors; no history): each part scores 100 up to its free allowance,
# then loses points per % beyond it; duration scores its share of an hour of steady running
RUN_WEIGHTS = {"aerobic": 0.35, "late_run": 0.30, "duration": 0.20, "mechanical": 0.15}
RUN_AEROBIC_FREE_PCT, RUN_AEROBIC_PER_PCT = 2.0, 7.0      # pace:HR drift: ≤2% → 100, 5% → 79, 10% → 44
RUN_LATE_FREE_PCT, RUN_LATE_PER_PCT = 1.0, 8.0            # hill-adjusted late fade: ≤1% → 100, 3% → 84, 5% → 68
RUN_MECH_FREE_PCT, RUN_MECH_PER_PCT = 1.0, 10.0           # mean speed-normalised form change: ≤1% → 100, 3% → 80
RUN_DURATION_FULL_S = 3600.0                              # longest steady segment: 60 min → 100, 30 min → 50
RUN_PART_GOOD = 70                                        # a part under this is named in the summary as the weak point
RUN_MIN_PARTS = 3                                         # fewer parts (or a run not "good" to assess) → provisional
RUN_BANDS = ((80, "Held up very well"), (65, "Held up well"), (50, "Some fade late on"), (35, "A clear fade"),
             (0, "A strong fade"))
INDEX_CORR_LIMIT = 0.7                  # aerobic and late-run observations this correlated (6+ runs with both) share a
INDEX_CORR_MIN_PAIRS = 6                # phenomenon: the late-run weight is halved so it isn't counted twice
INDEX_CORR_WEIGHT_FACTOR = 0.5

TITLES = {"aerobic": "Aerobic durability", "mechanical": "Mechanical durability", "duration": "Sustainable duration",
          "late_run": "Late-run performance"}
FAMILY_LABELS = {"apple": "Apple Watch", "garmin": "Garmin", "samsung": "Samsung watch", "development": "Phone app"}
LIMITER_WORDS = {"none": "no particular limiter", "cardio": "cardio", "breathing": "breathing", "legs": "legs", "feet": "feet",
                 "muscular_fatigue": "muscular fatigue", "heat": "heat", "humidity": "humidity", "hills": "hills",
                 "illness": "illness", "pain": "pain", "gi": "stomach (GI)", "motivation": "motivation", "other": "another limiter"}
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
            "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth")


# ---------------------------------------------------------------- small helpers

def family(a: dict) -> str:
    """The watch family that recorded a run: apple, garmin (the demo source counts as Garmin), samsung, ..."""
    if rp.is_apple(a):
        return "apple"
    f = (a.get("manufacturer") or "garmin").lower()
    return "garmin" if f == "fixture" else f


def family_label(f: str | None) -> str | None:
    return None if f is None else FAMILY_LABELS.get(f, f.capitalize())


def clock(sec: float | None) -> str | None:
    if sec is None:
        return None
    t = int(round(sec))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def rnd(v, k: int = 1):
    return None if v is None else round(v, k) if k else round(v)


def wmedian(pairs: list[tuple[float, float]]) -> float | None:
    """Time-weighted median of (weight, value) pairs."""
    pairs = sorted((v, w) for w, v in pairs if w > 0 and v is not None)
    tot = sum(w for _, w in pairs)
    if not tot:
        return None
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= tot / 2:
            return v
    return pairs[-1][0]


def mad(xs: list[float]) -> float:
    m = median(xs)
    return median(abs(x - m) for x in xs)


def prep(s: Samples) -> dict:
    """Per-sample moving weights (rn._weights), the moving time before each sample, and hill-adjusted speed."""
    w = rn._weights(s)
    mt, acc = [], 0.0
    for x in w:
        mt.append(acc)
        acc += x
    graded = any(e is not None for e in s.elev)
    return {"w": w, "mt": mt, "moving": acc, "gap": rn.gap_speeds(s) if graded else list(s.speed), "graded": graded}


def span(p: dict, lo: float, hi: float) -> list[int]:
    return [i for i, (x, m) in enumerate(zip(p["w"], p["mt"])) if x > 0 and lo <= m < hi]


def wmean(p: dict, idx: list[int], vals: list) -> float | None:
    pairs = [(p["w"][i], vals[i]) for i in idx if vals[i] is not None]
    tw = sum(w for w, _ in pairs)
    return sum(w * v for w, v in pairs) / tw if tw else None


def blocks(p: dict, s: Samples, start: float, end: float = math.inf, size: float = 60.0) -> list[dict]:
    """Consecutive blocks of `size` seconds of moving time from `start`: time-weighted hill-adjusted speed, heart rate and
    power each. Blocks with under half their time (the tail) are left out."""
    acc: dict[int, list[float]] = {}
    for i, (x, m) in enumerate(zip(p["w"], p["mt"])):
        if x <= 0 or m < start or m >= end:
            continue
        b = acc.setdefault(int((m - start) // size), [0.0] * 7)
        b[0] += x
        if p["gap"][i] is not None:
            b[1] += x * p["gap"][i]
            b[2] += x
        if s.hr[i] is not None:
            b[3] += x * s.hr[i]
            b[4] += x
        if s.power is not None and s.power[i]:
            b[5] += x * s.power[i]
            b[6] += x
    return [{"k": k, "secs": b[0], "gap": b[1] / b[2] if b[2] else None, "hr": b[3] / b[4] if b[4] else None,
             "power": b[5] / b[6] if b[6] else None} for k, b in sorted(acc.items()) if b[0] >= size / 2]


def truncate(s: Samples, p: dict, moving_s: float) -> Samples | None:
    """The samples up to `moving_s` of moving time (one sample past it, so the last stretch keeps its weight)."""
    k = next((i for i, m in enumerate(p["mt"]) if m >= moving_s), None)
    if k is None:
        return None
    cut = lambda xs: xs[:k + 1] if xs is not None else None  # noqa: E731
    return Samples(cut(s.t), cut(s.hr), cut(s.speed), cut(s.dist), cut(s.elev), cut(s.cad), cut(s.power),
                   {n: cut(v) for n, v in s.dyn.items()} if s.dyn else None)


def parse_utc(x: str) -> datetime:
    return datetime.fromisoformat(x.replace("Z", "+00:00"))


def duplicate_of(a: dict, b: dict) -> bool:
    """The same workout imported twice (e.g. from two sources): starts within 2 min and distances within 2% (100 m)."""
    try:
        if abs((parse_utc(a["start_utc"]) - parse_utc(b["start_utc"])).total_seconds()) > DUP_START_S:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    da, db = a.get("distance_m") or 0, b.get("distance_m") or 0
    return abs(da - db) <= max(DUP_DIST_SHARE * max(da, db), 100.0)


def dedup(runs: list[dict]) -> list[dict]:
    """Runs in start order with duplicate imports left out (the first import is kept)."""
    kept: list[dict] = []
    for a in sorted(runs, key=lambda x: x["start_utc"]):
        if not any(duplicate_of(a, k) for k in kept[-5:]):
            kept.append(a)
    return kept


# ---------------------------------------------------------------- per-run basics (cheap; used across history)

_basic_cache: dict[tuple, dict] = rp.Bounded()
_obs_cache: dict[tuple, dict] = rp.Bounded()


def compute_basics(a: dict, s: Samples | None, p: dict | None, efforts: dict) -> dict:
    """Durations, stops, the longest steady segment, the best hill-adjusted pace per curve bucket and the run's context.
    From the activity and its samples only (no history)."""
    moving, elapsed = a.get("moving_s"), a.get("elapsed_s")
    stops = max(0.0, elapsed - moving) if moving is not None and elapsed is not None else None
    pace = rn.moving_pace(a.get("distance_m"), moving)
    km = (a.get("distance_m") or 0) / 1000
    out = {"moving_s": rnd(moving, 0), "elapsed_s": rnd(elapsed, 0), "stops_s": rnd(stops, 0), "longest_stop_s": None,
           "continuous": None, "continuous_s": None, "longest_steady_s": None, "eligible_s": None,
           "walking": bool(pace and pace > WALK_PACE_S_PER_KM), "curve": {},
           "efforts": {k: e["elapsed_s"] for k, e in efforts.items()},
           "context": {"start_utc": a["start_utc"], "local_date": a["local_date"], "distance_m": a.get("distance_m"),
                       "family": family(a), "avg_hr": a.get("avg_hr"), "pace_s_per_km": rnd(pace),
                       "gap_pace_s_per_km": None, "power_w": None,
                       "gain_per_km": rnd((a.get("elevation_gain_m") or 0) / km) if km else None}}
    if s is None or p is None or len(s.t) < 10:
        if stops is not None and elapsed:
            out["continuous"] = stops <= CONTINUOUS_MAX_STOP_S and stops < CONTINUOUS_MAX_STOP_SHARE * elapsed
            out["continuous_s"] = rnd(elapsed if out["continuous"] else None, 0)
        return out
    # Stops from the samples: the longest, and the longest stretch without a stop over 60 s (short stops included)
    longest = cur = stretch = best = 0.0
    for i in range(len(s.t) - 1):
        dt = s.t[i + 1] - s.t[i]
        if dt <= 0:
            continue
        if p["w"][i] > 0:
            stretch = 0.0 if cur > CONTINUOUS_MAX_STOP_S else stretch + cur
            cur = 0.0
            stretch += dt
            best = max(best, stretch)
        else:
            cur += dt
            longest = max(longest, cur)
    stop_total = stops if stops is not None else sum(s.t[i + 1] - s.t[i] for i in range(len(s.t) - 1) if p["w"][i] <= 0)
    el = elapsed or (s.t[-1] - s.t[0])
    cont = longest <= CONTINUOUS_MAX_STOP_S and stop_total < CONTINUOUS_MAX_STOP_SHARE * el if el else None
    out.update(longest_stop_s=round(longest), continuous=cont, continuous_s=round(el if cont else best),
               eligible_s=round(max(0.0, p["moving"] - WARMUP_S)))
    allb = blocks(p, s, 0.0)
    # Longest steady segment after the warm-up: consecutive minutes, every one within ±10% of the others' middle
    post = [b for b in allb if b["k"] * 60.0 >= WARMUP_S]
    ratio = (1 + STEADY_BLOCK_PCT / 100) / (1 - STEADY_BLOCK_PCT / 100)
    steady = 0.0
    for i in range(len(post)):
        if post[i]["gap"] is None:
            continue
        lo = hi = post[i]["gap"]
        secs = 0.0
        for j in range(i, len(post)):
            g = post[j]["gap"]
            if g is None or (j > i and post[j]["k"] != post[j - 1]["k"] + 1):
                break
            lo, hi = min(lo, g), max(hi, g)
            if hi > lo * ratio:
                break
            secs += post[j]["secs"]
        steady = max(steady, secs)
    out["longest_steady_s"] = round(steady)
    # Best hill-adjusted pace sustained for each curve bucket the run covers (never beyond it)
    for bmin in CURVE_BUCKETS_MIN:
        if len(allb) < bmin:
            continue
        best_w = None
        for i in range(len(allb) - bmin + 1):
            win = allb[i:i + bmin]
            gw = [(b["secs"], b["gap"]) for b in win if b["gap"] is not None]
            tw = sum(x for x, _ in gw)
            if not tw:
                continue
            sp = sum(x * g for x, g in gw) / tw
            if best_w is None or sp > best_w[0]:
                best_w = (sp, win)
        if best_w:
            sp, win = best_w
            hw = [(b["secs"], b["hr"]) for b in win if b["hr"] is not None]
            pw = [(b["secs"], b["power"]) for b in win if b["power"] is not None]
            out["curve"][str(bmin)] = {"pace_s_per_km": round(1000.0 / sp, 1),
                                       "hr": round(sum(x * h for x, h in hw) / sum(x for x, _ in hw)) if hw else None,
                                       "power_w": round(sum(x * v for x, v in pw) / sum(x for x, _ in pw)) if pw else None}
    mov = [i for i, x in enumerate(p["w"]) if x > 0]
    g = wmean(p, mov, p["gap"])
    out["context"]["gap_pace_s_per_km"] = round(1000.0 / g, 1) if g else None
    if s.power is not None:
        pw = wmean(p, mov, [v if v else None for v in s.power])
        out["context"]["power_w"] = rnd(pw, 0)
    return out


def basics(conn, a: dict) -> dict:
    """compute_basics for a run, from memory, else from its stored report when that's current, else computed."""
    key = (*rp.run_key(conn, a), SESSION_VERSION)
    if key in _basic_cache:
        return _basic_cache[key]
    sd = stored(conn, a)
    if sd:
        out = sd["detail"]["basics"]
    else:
        s = rp.samples_for(conn, a["id"])
        out = compute_basics(a, s, prep(s) if s is not None and len(s.t) >= 10 else None, rp.efforts_for(conn, a))
    _basic_cache[key] = out
    return out


def stored(conn, a: dict) -> dict | None:
    """The run's session durability from its newest report, when it was made from this revision of the run with this
    version (so an unchanged run is never reprocessed)."""
    r = conn.report.find_one({"type": "post_run", "subject_key": a["source_id"]}, {"body.session_durability": 1},
                             sort=[("revision", -1)])
    sd = ((r or {}).get("body") or {}).get("session_durability")
    return sd if sd and sd.get("key") == run_tag(a) else None


def run_tag(a: dict) -> list:
    return [a.get("content_hash"), a.get("updated_at"), SESSION_VERSION]


# ---------------------------------------------------------------- session components

def aerobic(a: dict, s: Samples | None, p: dict | None, laps: list[dict], dc: dict, hrq: dict | None, walking: bool) -> dict:
    """The existing decoupling (unchanged numbers and suitability, lowered for a poor heart-rate recording or a run that
    isn't steady/flat enough), per hour (descriptive), and fixed windows from minute 10."""
    out = {"available": False, "why": None, "pace_hr_pct": None, "power_hr_pct": None, "suitability": None,
           "suitability_why": None, "per_hour_pct": None, "eligible_s": None, "windows": [], "comparable": False}
    if walking:
        out["why"] = "walking pace: aerobic durability doesn't apply"
        return out
    if dc.get("decoupling_pct") is None:
        out["why"] = "; ".join(dc.get("reasons") or ["not enough heart-rate data"])
        return out
    seg = dc.get("segment_moving_s") or 0
    suit = dc.get("suitability") or "unsuitable"
    why = (dc.get("suitability_why") or [None])[0]
    if suit == "good" and not dc.get("eligible"):
        suit, why = "limited", "; ".join(dc.get("reasons") or [])
    grade = (hrq or {}).get("grade")
    if grade == "poor":
        suit, why = "unsuitable", "the heart-rate recording looked poor in parts (dropouts or jumps), so drift isn't read from it"
    elif grade == "questionable" and suit == "good":
        suit, why = "limited", "the heart-rate recording looked questionable in parts"
    out.update(available=True, pace_hr_pct=dc["decoupling_pct"], power_hr_pct=dc.get("power_decoupling_pct"), suitability=suit,
               suitability_why=why, per_hour_pct=round(dc["decoupling_pct"] / (seg / 3600.0), 2) if seg else None,
               eligible_s=seg, comparable=suit == "good" and bool(dc.get("eligible")))
    if s is not None and p is not None:
        for wmin in AEROBIC_WINDOWS_MIN:
            if seg < wmin * 60:
                break
            t = truncate(s, p, WARMUP_S + wmin * 60)
            d = rn.decoupling(t, laps, a.get("distance_m"), a.get("elevation_gain_m")) if t is not None else {}
            if d.get("decoupling_pct") is not None:
                out["windows"].append({"from_min": 10, "to_min": 10 + wmin, "pace_hr_pct": d["decoupling_pct"],
                                       "power_hr_pct": d.get("power_decoupling_pct"), "suitability": d.get("suitability")})
    return out


def mechanical(s: Samples | None, p: dict | None, eligible_s: float | None, walking: bool, fam: str) -> dict:
    """Each recorded mechanics metric, second half of the eligible segment against the first (time-weighted medians),
    compared within matching speed and gradient bands where the halves share enough of them. Nothing is synthesised:
    a metric the watch didn't record isn't there."""
    out = {"available": False, "why": None, "comprehensive": False, "summary": None, "metrics": [], "value": None,
           "device": family_label(fam), "bins": {}}
    if walking:
        out["why"] = "walking pace: mechanical durability doesn't apply"
        return out
    if s is None or p is None:
        out["why"] = "no per-second data"
        return out
    if (eligible_s or 0) < MECH_MIN_ELIGIBLE_S:
        out["why"] = f"under {MECH_MIN_ELIGIBLE_S / 60:.0f} minutes after the {WARMUP_S / 60:.0f}-minute warm-up"
        return out
    n = len(s.t)
    w, mt = p["w"], p["mt"]
    seg = [i for i in range(n) if w[i] > 0 and mt[i] >= WARMUP_S]
    half = WARMUP_S + (p["moving"] - WARMUP_S) / 2
    early, late = [i for i in seg if mt[i] < half], [i for i in seg if mt[i] >= half]
    gr = rn.grades(s) if p["graded"] else [None] * n
    dyn = s.dyn or {}
    cad = [c if c and c >= MECH_CAD_MIN else None for c in s.cad]
    series = {"cadence": cad,
              "step_length": [s.speed[i] * 60.0 / cad[i] if cad[i] and s.speed[i] and s.speed[i] >= rn.MOVING_SPEED else None
                              for i in range(n)],
              "gct": [v if v else None for v in dyn.get("gct") or []] or None,
              "vo": [v if v else None for v in dyn.get("vo") or []] or None,
              "vr": [v if v else None for v in dyn.get("vr") or []] or None,
              "power": [v if v else None for v in s.power] if s.power is not None else None}

    def band(i):
        g = gr[i]
        gb = 0 if g is None or abs(g) <= MECH_GRADE_BAND else (1 if g > 0 else -1)
        return f"{int((s.speed[i] or 0) / MECH_SPEED_BAND_MPS)}:{gb}"
    bands = [band(i) if w[i] > 0 else None for i in range(n)]
    sp_e, sp_l = wmean(p, early, s.speed), wmean(p, late, s.speed)
    sp_change = 100 * (sp_l - sp_e) / sp_e if sp_e and sp_l else None
    for mid, label, unit in MECH_METRICS:
        vals = series.get(mid)
        if not vals or len(vals) != n:
            continue
        te, tl = sum(w[i] for i in early), sum(w[i] for i in late)
        ce = sum(w[i] for i in early if vals[i] is not None)
        cl = sum(w[i] for i in late if vals[i] is not None)
        if not te or not tl or ce / te < MECH_MIN_COVERAGE or cl / tl < MECH_MIN_COVERAGE:
            continue
        e_med = wmedian([(w[i], vals[i]) for i in early])
        l_med = wmedian([(w[i], vals[i]) for i in late])
        if not e_med or l_med is None:
            continue
        raw = 100 * (l_med - e_med) / e_med
        by: list[dict[str, list]] = [{}, {}]
        for h, idx in enumerate((early, late)):
            for i in idx:
                if vals[i] is not None:
                    by[h].setdefault(bands[i], []).append((w[i], vals[i]))
        secs = [{b: sum(x for x, _ in v) for b, v in d.items()} for d in by]
        matched = [b for b in by[0] if b in by[1] and secs[0][b] >= MECH_BIN_MIN_S and secs[1][b] >= MECH_BIN_MIN_S]
        share = (sum(secs[0][b] + secs[1][b] for b in matched) / (ce + cl)) if ce + cl else 0
        norm, note, status = None, None, None
        if share >= MECH_MATCHED_MIN_SHARE:
            tot = num = 0.0
            for b in matched:
                m0, m1 = wmedian(by[0][b]), wmedian(by[1][b])
                if m0:
                    k = min(secs[0][b], secs[1][b])
                    num += k * 100 * (m1 - m0) / m0
                    tot += k
            norm = num / tot if tot else None
        change = norm if norm is not None else raw
        if norm is None and sp_change is not None and abs(sp_change) > MECH_SPEED_CONFOUND_PCT:
            status = "not_comparable"
            note = (f"Speed differed between the halves ({sp_change:+.0f}%) and too little time was spent at matching speeds, "
                    "so this change isn't read as a change in mechanics")
        elif norm is None:
            note = "Compared on the whole halves (similar speed, too few matching speed and gradient bands)"
        if status is None:
            status = "stable" if abs(change) <= MECH_STABLE_PCT[mid] else "higher" if change > 0 else "lower"
        if mid == "step_length":
            note = "; ".join(x for x in ("Derived from speed ÷ cadence", note) if x)
        elif mid == "power":
            note = "; ".join(x for x in (f"{family_label(fam)}'s own estimate", note) if x)
        out["metrics"].append({"id": mid, "label": label, "unit": unit, "early": rnd(e_med, MECH_ROUND[mid]),
                               "late": rnd(l_med, MECH_ROUND[mid]), "change_pct": round(change, 1),
                               "speed_normalised": norm is not None, "status": status, "note": note})
        out["bins"][mid] = [{b: [round(wmedian(v), 3), round(secs[h][b])] for b, v in by[h].items()
                             if secs[h][b] >= MECH_MODEL_BIN_MIN_S} for h in (0, 1)]
    if not out["metrics"]:
        out["why"] = "no cadence or running dynamics recorded over enough of the run"
        return out
    have = {m["id"]: m for m in out["metrics"]}
    out["available"] = True
    out["comprehensive"] = "cadence" in have and "step_length" in have and any(k in have for k in DYNAMICS)
    c = have.get("cadence")
    if not out["comprehensive"]:
        lead = ("Cadence stability observed" if c and c["status"] == "stable" else
                f"Cadence changed {c['change_pct']:+.1f}%" if c and c["status"] in ("higher", "lower") else
                "Cadence couldn't be compared at matching speeds" if c else "No cadence recorded")
        out["summary"] = lead + "; insufficient data for a comprehensive mechanical durability assessment."
    else:
        changed = [m for m in out["metrics"] if m["status"] in ("higher", "lower") and m["id"] != "power"]
        out["summary"] = ("Cadence, step length and running dynamics held between the halves at matching speed and gradient"
                          if not changed else "Second half against the first: " +
                          ", ".join(f"{m['label'].lower()} {m['change_pct']:+.1f}%" for m in changed)) + \
            " (indirect indicators of form, not a measure of muscular fatigue)."
    vals = [abs(m["change_pct"]) for m in out["metrics"] if m["id"] in MECH_DURABILITY_METRICS and m["speed_normalised"]]
    out["value"] = round(sum(vals) / len(vals), 2) if vals else None
    return out


def late_run(s: Samples | None, p: dict | None, eligible_s: float | None, walking: bool, structured: bool) -> dict:
    """Hill-adjusted speed: the final 10 minutes and the final 20% of eligible moving time against the first eligible 10
    minutes (positive fade = slower), with a finishing kick detected and the window without it reported too."""
    out = {"available": False, "why": None, "reference": "first eligible 10 minutes", "hill_adjusted": bool(p and p["graded"]),
           "reference_pace_s_per_km": None, "middle_pace_s_per_km": None, "final_10min_pace_s_per_km": None, "fade_pct": None,
           "slowdown_s_per_km": None, "final_20pct_fade_pct": None,
           "finishing_kick": {"detected": False, "minutes": 0, "fade_excluding_kick_pct": None, "slowdown_excluding_kick_s_per_km": None},
           "noise_pct": None, "value": None, "verdict": None, "say": None}
    if walking:
        out["why"] = "walking pace: late-run performance doesn't apply"
        return out
    if structured:
        out["why"] = "an interval-style session: late-run fade isn't read from it"
        return out
    if s is None or p is None:
        out["why"] = "no per-second data"
        return out
    if (eligible_s or 0) < LATE_MIN_ELIGIBLE_S:
        out["why"] = f"under {LATE_MIN_ELIGIBLE_S / 60:.0f} minutes after the {WARMUP_S / 60:.0f}-minute warm-up"
        return out
    m_end, e = p["moving"], p["moving"] - WARMUP_S
    gap = p["gap"]
    ref = wmean(p, span(p, WARMUP_S, WARMUP_S + LATE_WINDOW_S), gap)
    fin = wmean(p, span(p, m_end - LATE_WINDOW_S, m_end + 1), gap)
    f20 = wmean(p, span(p, m_end - LATE_FINAL_SHARE * e, m_end + 1), gap)
    if not ref or not fin:
        out["why"] = "no speed recorded in the compared windows"
        return out
    if e >= 3 * LATE_WINDOW_S:
        c = WARMUP_S + e / 2
        mid = wmean(p, span(p, c - LATE_WINDOW_S / 2, c + LATE_WINDOW_S / 2), gap)
        out["middle_pace_s_per_km"] = rnd(1000.0 / mid) if mid else None
    fade = 100 * (ref - fin) / ref
    slow = 1000.0 / fin - 1000.0 / ref
    out.update(available=True, reference_pace_s_per_km=round(1000.0 / ref, 1), final_10min_pace_s_per_km=round(1000.0 / fin, 1),
               fade_pct=round(fade, 1), slowdown_s_per_km=round(slow), final_20pct_fade_pct=rnd(100 * (ref - f20) / ref) if f20 else None)
    post = [b["gap"] for b in blocks(p, s, WARMUP_S) if b["gap"]]
    noise = 100 * MAD_K * mad(post) / median(post) if len(post) >= 5 else None
    out["noise_pct"] = rnd(noise)
    # A finishing kick: the last minute or two well quicker than the final window's other minutes
    fb = [b["gap"] for b in blocks(p, s, m_end - LATE_WINDOW_S, m_end + 1) if b["gap"]]
    kick = 0
    if len(fb) >= 5:
        base = median(fb[:-KICK_MAX_MIN])
        for v in reversed(fb[-KICK_MAX_MIN:]):
            if v < base * (1 + KICK_PCT / 100):
                break
            kick += 1
    v = fade
    if kick:
        ks = kick * 60.0
        lo, hi = max(WARMUP_S + LATE_WINDOW_S, m_end - ks - LATE_WINDOW_S), m_end - ks
        ex = wmean(p, span(p, lo, hi), gap) if hi - lo >= MIN_EXCL_KICK_S else None
        out["finishing_kick"] = {"detected": True, "minutes": kick,
                                 "fade_excluding_kick_pct": round(100 * (ref - ex) / ref, 1) if ex else None,
                                 "slowdown_excluding_kick_s_per_km": round(1000.0 / ex - 1000.0 / ref) if ex else None}
        # The sprint never makes the late run look better: without a window excluding it, a quicker finish isn't credited
        v = 100 * (ref - ex) / ref if ex else max(fade, 0.0)
    verdict = ("faster_finish" if v <= -LATE_FASTER_PCT else "no_clear_fade" if v < LATE_MILD_PCT else
               "mild_slowing" if v < LATE_MEANINGFUL_PCT else "meaningful_fade")
    within_noise = noise is not None and verdict in ("mild_slowing", "meaningful_fade") and v <= noise
    if within_noise:
        verdict = "no_clear_fade" if verdict == "mild_slowing" else "mild_slowing"
    out["verdict"] = verdict
    out["value"] = round(max(v, 0.0), 2)  # a quicker finish counts as no fade, never as extra durability
    how = "Hill-adjusted, the" if out["hill_adjusted"] else "The"
    word = {"no_clear_fade": "no clear significant fade", "mild_slowing": "mild late-run slowing",
            "meaningful_fade": "a meaningful late-run fade", "faster_finish": "a faster finish"}[verdict]
    say = (f"{how} final 10 minutes were {abs(slow):.0f} s/km {'slower' if slow > 0 else 'quicker'} than the first eligible 10"
           if round(abs(slow)) else f"{how} final 10 minutes matched the first eligible 10") + f": {word}."
    if within_noise:
        say += f" Within this run's usual minute-to-minute variation (±{noise:.0f}%)."
    if kick:
        fk = out["finishing_kick"]
        say += (f" A finishing kick in the last {kick} min" + (f"; without it, the final 10 minutes were "
                f"{abs(fk['slowdown_excluding_kick_s_per_km'])} s/km {'slower' if fk['slowdown_excluding_kick_s_per_km'] > 0 else 'quicker'} "
                f"({fk['fade_excluding_kick_pct']:+.1f}%)." if fk["fade_excluding_kick_pct"] is not None else "."))
    out["say"] = say
    return out


def observe(conn, a: dict, hrq: dict | None = None) -> dict:
    """The run's own durability observations (no history, no athlete report), cached per run revision and version: from
    memory, else the stored report when current, else calculated."""
    key = (*rp.run_key(conn, a), SESSION_VERSION)
    if key in _obs_cache:
        return _obs_cache[key]
    sd = stored(conn, a)
    if sd:
        obs = {k: sd[k] for k in ("aerobic", "mechanical", "late_run", "eligible_s")}
        obs["mechanical"] = {**sd["mechanical"], "bins": sd["detail"]["mechanical_bins"]}
        obs.update(basics=sd["detail"]["basics"], structured=sd["detail"]["structured"], hr_quality=sd["detail"]["hr_quality"],
                   classification=sd["detail"]["classification"])
        _obs_cache[key] = obs
        return obs
    s = rp.samples_for(conn, a["id"])
    s = s if s is not None and len(s.t) >= 10 else None
    p = prep(s) if s is not None else None
    laps = rp.laps_for(conn, a["id"])
    an = rp.run_analysis(conn, a)
    dc, cls = an["decoupling"], an["classification"]
    b = compute_basics(a, s, p, rp.efforts_for(conn, a))
    _basic_cache[key] = b
    if hrq is None and s is not None:
        hrq = rn.hr_quality(s)
    structured = "rest/recovery" in cls.get("reason", "") or (cls.get("speed_cv") or 0) > 0.15 or \
        any("interval-like" in x for x in dc.get("suitability_why") or [])
    obs = {"eligible_s": b["eligible_s"], "basics": b, "structured": structured, "hr_quality": (hrq or {}).get("grade"),
           "classification": cls.get("kind"),
           "aerobic": aerobic(a, s, p, laps, dc, hrq, b["walking"]),
           "mechanical": mechanical(s, p, b["eligible_s"], b["walking"], family(a)),
           "late_run": late_run(s, p, b["eligible_s"], b["walking"], structured)}
    _obs_cache[key] = obs
    return obs


# ---------------------------------------------------------------- milestones (history)

def milestone_events(conn, source: str, until: dict | None = None) -> list[dict]:
    """Every duration milestone in synced history, oldest first (duplicate imports counted once): the first recorded
    5K/10K/half marathon (best efforts), the first sub-60-minute 10K, the longest continuous run, the longest run by moving
    time (the same measure as the trophies' "Longest time running") and the longest steady segment. A run only sets a
    "longest" milestone against at least one earlier run. With `until`, history stops at that run."""
    runs = dedup(rp.activities(conn, source, "0000-01-01", "9999-12-31"))
    out: list[dict] = []
    best = {"cont": None, "moving": None, "steady": None}
    seen_first: set[str] = set()
    sub60 = False
    for a in runs:
        if until is not None and a["start_utc"] > until["start_utc"]:
            break
        b = basics(conn, a)
        here = []
        eff = b.get("efforts") or {}
        if not b["walking"]:
            for k, mid, title in FIRST_DISTANCES:
                if k in eff and k not in seen_first:
                    here.append((mid, title, clock(eff[k])))
                    seen_first.add(k)
            if eff.get("10k") is not None and eff["10k"] < SUB60_10K_S and not sub60:
                sub60 = True
                if not any(m[0] == "first_10k" for m in here):
                    here.append(("first_sub60_10k", "First recorded sub-60-minute 10K", clock(eff["10k"])))
            c = b.get("continuous_s")
            if c is not None and best["cont"] is not None and c > best["cont"]:
                here.append(("longest_continuous", "Longest continuous run", clock(c)))
            if c is not None:
                best["cont"] = max(best["cont"] or 0, c)
            st = b.get("longest_steady_s")
            if st and st >= LONGEST_STEADY_MIN_S and best["steady"] is not None and st > best["steady"]:
                here.append(("longest_steady", "Longest steady segment", clock(st)))
            if st is not None:
                best["steady"] = max(best["steady"] or 0, st)
        mv = b.get("moving_s")
        if mv and best["moving"] is not None and mv > best["moving"] and not any(m[0] == "longest_continuous" for m in here):
            here.append(("longest_moving", "Longest run by moving time", clock(mv)))
        if mv:
            best["moving"] = max(best["moving"] or 0, mv)
        out += [{"date": a["local_date"], "id": mid, "title": t, "value": v, "source_id": a["source_id"]} for mid, t, v in here]
    return out


# ---------------------------------------------------------------- the run's session durability (report section)

def athlete_block(intent: dict | None, obs: dict, splits: list | None, details: list | None) -> dict:
    """Only what the runner entered (never inferred), with a factual note on the data around a reported fatigue onset."""
    said = intent if intent and intent.get("source") == "user" else {}
    out = {"limiter": said.get("limiter"), "limiter2": said.get("limiter2"), "fatigue_onset_km": said.get("fatigue_onset_km"),
           "fatigue_onset_s": said.get("fatigue_onset_s"), "fatigue_onset_derived": said.get("fatigue_onset_derived"),
           "breathing": said.get("breathing"), "legs": said.get("legs"), "say": None}
    parts = []
    lim = LIMITER_WORDS.get(out["limiter"]) if out["limiter"] and out["limiter"] != "none" else None
    km = out["fatigue_onset_km"]
    if km is not None:
        parts.append(f"You reported {lim or 'fatigue'} from about {km:g} km.")
        full = [(sp, d) for sp, d in zip(splits or [], details or [{}] * len(splits or [])) if sp.complete and sp.pace_s_per_km]
        k = int(km)  # the kilometre the onset falls in (0-based lap index)
        here = next(((sp, d) for sp, d in full if sp.idx == k), None)
        before = [(d.get("gap_pace_s_per_km") or sp.pace_s_per_km) for sp, d in full if sp.idx < k]
        if here and before and all(950 <= (sp.distance_m or 0) <= 1050 for sp, _ in full):
            p = here[1].get("gap_pace_s_per_km") or here[0].pace_s_per_km
            ref = median(before)
            name = f"The {ORDINALS[k]} kilometre" if k < len(ORDINALS) else f"Kilometre {k + 1}"
            parts.append(f"{name} was {'slower' if p - ref > rn.FADE_S_PER_KM else 'quicker' if ref - p > rn.FADE_S_PER_KM else 'about as quick'}"
                         + (" (hill-adjusted)" if here[1].get("gap_pace_s_per_km") else "")
                         + ("" if p - ref > rn.FADE_S_PER_KM or ref - p > rn.FADE_S_PER_KM else " as the ones before it")
                         + ("; cadence stayed stable." if any(m["id"] == "cadence" and m["status"] == "stable"
                                                              for m in obs["mechanical"]["metrics"]) else "."))
    elif lim:
        parts.append(f"You reported {lim} as the main limiter.")
    if out["breathing"]:
        parts.append(f"Breathing: {out['breathing'].replace('_', ' ')} (your report).")
    if out["legs"]:
        parts.append(f"Leg fatigue: {out['legs']} (your report).")
    out["say"] = " ".join(parts) or None
    return out


def clamp_score(v: float) -> int:
    return int(max(1, min(100, round(v))))


def run_score(suit: str, structured: bool, walking: bool, aer: dict, mech: dict, late: dict, late_comparable: bool,
              b: dict) -> dict:
    """This run's durability score, 1–100, from absolute anchors (RUN_* above): aerobic drift, late-run fade, steady
    duration and form change, weighted over the parts the run has. None for walking or interval sessions; provisional
    when fewer than RUN_MIN_PARTS parts or the run wasn't a good durability assessment."""
    out = {"value": None, "provisional": False, "summary": None, "why": None, "parts": []}
    if walking or structured:
        out["why"] = "walking pace" if walking else "an interval-style session: durability is read from steady running"
        out["summary"] = f"No durability score: {out['why']}."
        return out
    parts = []
    if aer["available"] and aer["pace_hr_pct"] is not None:
        d = aer["pace_hr_pct"]
        parts.append(("aerobic", "Aerobic drift", 100 - RUN_AEROBIC_PER_PCT * max(0.0, d - RUN_AEROBIC_FREE_PCT),
                      f"{d:.1f}% pace:HR drift", f"heart rate drifted {d:.1f}% against pace"))
    if late["available"] and late_comparable and late["value"] is not None:
        f = late["value"]
        slow = late.get("slowdown_s_per_km")
        weak = (f"the final 10 minutes were {slow:.0f} s/km slower" if slow and slow > 0 else f"late-run pace {f:.1f}% slower")
        parts.append(("late_run", "Late-run pace", 100 - RUN_LATE_PER_PCT * max(0.0, f - RUN_LATE_FREE_PCT),
                      f"{f:.1f}% slower at the end (hill-adjusted)", weak))
    if b.get("longest_steady_s"):
        m = b["longest_steady_s"] / 60
        parts.append(("duration", "Steady duration", 100 * b["longest_steady_s"] / RUN_DURATION_FULL_S,
                      f"{m:.0f} min steady", f"only {m:.0f} min of steady running"))
    if mech["available"] and mech["value"] is not None:
        v = mech["value"]
        parts.append(("mechanical", "Form", 100 - RUN_MECH_PER_PCT * max(0.0, v - RUN_MECH_FREE_PCT),
                      f"{v:.1f}% form change", f"cadence and stride changed {v:.1f}% late"))
    if not parts:
        out["why"] = "no steady running long enough to score"
        out["summary"] = "No durability score: not enough steady running."
        return out
    scored = [(k, title, clamp_score(v), detail, weak) for k, title, v, detail, weak in parts]
    total = sum(RUN_WEIGHTS[k] for k, *_ in scored)
    out["value"] = clamp_score(sum(sc * RUN_WEIGHTS[k] for k, _, sc, _, _ in scored) / total)
    out["parts"] = [{"id": k, "title": t, "score": sc, "weight": round(RUN_WEIGHTS[k] / total, 2), "detail": d}
                    for k, t, sc, d, _ in scored]
    out["provisional"] = len(scored) < RUN_MIN_PARTS or suit != "good"
    if out["provisional"]:
        missing = [t for k, t in (("aerobic", "aerobic drift"), ("late_run", "late-run pace"),
                                                   ("duration", "steady duration"), ("mechanical", "form"))
                   if k not in {x[0] for x in scored}]
        out["why"] = "from " + ", ".join(x[1].lower() for x in scored) + (f" only (no {', '.join(missing)})" if missing else "") + \
                     ("" if suit == "good" else f"; assessment {suit}")
    have = {x[0] for x in scored}
    steady = f"{b['longest_steady_s'] / 60:.0f} min of steady running" if b.get("longest_steady_s") else None
    if not have & {"aerobic", "late_run"}:
        # Duration (or form) only: too short to see drift or a fade, so no fade wording either way
        out["summary"] = "Too short to judge drift or a late fade" + (f": {steady}." if steady else ".")
        return out
    label = next(w for lo, w in RUN_BANDS if out["value"] >= lo)
    weak = [x for x in scored if x[2] < RUN_PART_GOOD and x[0] != "duration"]
    if weak:
        out["summary"] = f"{label}: {min(weak, key=lambda x: x[2])[4]}."
    elif "duration" in have and dict((x[0], x[2]) for x in scored)["duration"] < RUN_PART_GOOD:
        out["summary"] = f"{label} over {steady}; a longer steady run would score higher."  # short, not faded
    else:
        out["summary"] = f"{label}: drift, pace and form all held."
    return out


def session(conn, source: str, a: dict, intent: dict | None = None, heat: dict | None = None, hrq: dict | None = None,
            splits: list | None = None, details: list | None = None) -> dict:
    """The contract's `session_durability` for one run's report."""
    obs = observe(conn, a, hrq)
    b = obs["basics"]
    aer, mech, late = obs["aerobic"], obs["mechanical"], obs["late_run"]
    kind = (intent or {}).get("kind") if (intent or {}).get("source") != "inferred" else None
    structured = obs["structured"] or kind == "intervals"
    eligible = b.get("eligible_s")
    if b["walking"]:
        suit, why = "unsuitable", "walking pace: only the duration is recorded"
    elif eligible is None:
        suit, why = "insufficient", "no per-second data: only the duration is assessed"
    elif eligible < AEROBIC_MIN_ELIGIBLE_S:
        suit, why = "insufficient", (f"{eligible / 60:.0f} minutes after the {WARMUP_S / 60:.0f}-minute warm-up (under "
                                     f"{AEROBIC_MIN_ELIGIBLE_S / 60:.0f}): only the duration is assessed")
    elif structured:
        suit, why = "unsuitable", "an interval-style session: durability is read from steady running"
    elif not aer["available"] or aer["suitability"] != "good":
        suit, why = "limited", aer["suitability_why"] or aer["why"] or "aerobic durability isn't measurable on this run"
    elif not late["available"] or not mech["available"]:
        suit, why = "limited", late["why"] or mech["why"]
    else:
        suit, why = "good", None
    hist = [m for m in milestone_events(conn, source, until=a) if m["source_id"] == a["source_id"]]
    late_comparable = late["available"] and not structured and kind not in ("progression", "race")
    fam = family(a)
    out = {
        "version": SESSION_VERSION, "suitability": suit, "suitability_why": why,
        "moving_s": b["moving_s"], "elapsed_s": b["elapsed_s"], "stops_s": b["stops_s"], "continuous": b["continuous"],
        "longest_stop_s": b["longest_stop_s"], "eligible_s": eligible, "extended": (eligible or 0) >= EXTENDED_MIN_ELIGIBLE_S,
        "device": family_label(fam),
        "aerobic": {k: v for k, v in aer.items()},
        "mechanical": {k: v for k, v in mech.items() if k != "bins"},
        "late_run": {**late, "comparable": late_comparable},
        "duration": {"moving_s": b["moving_s"], "continuous_s": b["continuous_s"], "longest_steady_s": b["longest_steady_s"],
                     "milestones": [{k: m[k] for k in ("id", "title", "value")} for m in hist]},
        "athlete": athlete_block(intent, obs, splits, details),
    }
    out["score"] = run_score(suit, structured, b["walking"], aer, mech, late, late_comparable, b)
    say = [f"Assessment suitability: {suit}" + (f": {why}" if why else "") + "."]
    if aer["available"]:
        say.append(f"Pace:HR drift {aer['pace_hr_pct']:.1f}%" + (f", power:HR {aer['power_hr_pct']:.1f}%" if aer["power_hr_pct"] is not None else "")
                   + f" over {clock(aer['eligible_s'])} after the warm-up ({aer['suitability']} measurement).")
    else:
        say.append(f"Aerobic durability not assessed: {aer['why']}.")
    if mech["available"]:
        c = next((m for m in mech["metrics"] if m["id"] == "cadence"), None)
        say.append((f"Cadence {c['early']:.0f} → {c['late']:.0f} spm. " if c else "") + mech["summary"])
    if late["available"]:
        say.append(late["say"])
    if b["continuous"] and b["continuous_s"]:
        say.append(f"{clock(b['continuous_s'])} of continuous running.")
    elif b["moving_s"]:
        say.append(f"{clock(b['moving_s'])} moving" + (f"; longest stretch without a stop over a minute {clock(b['continuous_s'])}."
                                                     if b["continuous_s"] else "."))
    if hist:
        say.append("Milestone: " + "; ".join(f"{m['title']} ({m['value']})" for m in hist) + ".")
    if out["athlete"]["say"]:
        say.append(out["athlete"]["say"])
    out["say"] = say
    dq = obs["hr_quality"]
    common = {"workout_id": a["source_id"], "device": family_label(fam), "data_quality": dq, "version": SESSION_VERSION}
    ob = [{"metric": "moving_duration", "value": b["moving_s"], "unit": "s", "window": "whole run", "eligible_s": eligible,
           "suitability": None, "comparable": not b["walking"]},
          {"metric": "continuous_duration", "value": b["continuous_s"], "unit": "s", "window": "longest stretch without a stop over 60 s",
           "eligible_s": eligible, "suitability": None, "comparable": not b["walking"]},
          {"metric": "longest_steady_segment", "value": b["longest_steady_s"], "unit": "s", "window": "after the warm-up",
           "eligible_s": eligible, "suitability": None, "comparable": not b["walking"] and not structured}]
    if aer["available"]:
        ob.append({"metric": "aerobic_decoupling", "value": aer["pace_hr_pct"], "unit": "%", "window": "minute 10 to the end",
                   "eligible_s": aer["eligible_s"], "suitability": aer["suitability"], "comparable": aer["comparable"]})
        ob += [{"metric": "aerobic_decoupling", "value": x["pace_hr_pct"], "unit": "%", "window": f"minutes 10–{x['to_min']}",
                "eligible_s": (x["to_min"] - 10) * 60, "suitability": x["suitability"], "comparable": aer["comparable"]}
               for x in aer["windows"]]
        if aer["power_hr_pct"] is not None:
            ob.append({"metric": "power_decoupling", "value": aer["power_hr_pct"], "unit": "%", "window": "minute 10 to the end",
                       "eligible_s": aer["eligible_s"], "suitability": aer["suitability"], "comparable": aer["comparable"]})
    if mech["available"]:
        ob.append({"metric": "mechanical_change", "value": mech["value"], "unit": "%", "window": "second half against first, after the warm-up",
                   "eligible_s": eligible, "suitability": "speed-normalised" if mech["value"] is not None else "not speed-normalised",
                   "comparable": mech["value"] is not None})
    if late["available"]:
        ob.append({"metric": "late_run_fade", "value": late["value"], "unit": "%", "window": "first eligible 10 min against the final 10 min",
                   "eligible_s": eligible, "suitability": late["verdict"], "comparable": late_comparable})
    out["observations"] = [{**common, **o} for o in ob]
    ctx = dict(b["context"])
    if heat:
        ctx.update(temperature_c=heat.get("temperature_c"), dew_point_c=heat.get("dew_point_c"), hot=heat.get("hot"))
    out["detail"] = {"basics": b, "context": ctx, "structured": structured, "hr_quality": dq, "classification": obs["classification"],
                     "mechanical_value": mech["value"], "mechanical_bins": mech["bins"], "intent_kind": kind}
    out["key"] = run_tag(a)
    return out


# ---------------------------------------------------------------- longitudinal: observations from the reports

def report_bodies(conn, since: str, only: set[str] | None = None) -> dict[str, dict]:
    """The newest revision of each run's post-run report since a date, by run (the runs the runner deleted left out)."""
    deleted_store = getattr(conn, "deleted_run", None)
    deleted = {r["source_id"] for r in deleted_store.find({}, {"source_id": 1})} if deleted_store is not None else set()
    out: dict[str, dict] = {}
    for r in conn.report.find({"type": "post_run", "body.local_date": {"$gte": since}},
                              {"subject_key": 1, "revision": 1, "body.local_date": 1, "body.session_durability": 1,
                               "body.heat": 1, "body.decoupling": 1}).sort("revision", -1):
        k = r["subject_key"]
        if k in out or k in deleted or (only is not None and k not in only):
            continue
        out[k] = r["body"]
    return out


def periods(points: list[dict], today: date) -> tuple[list[dict], list[dict], bool]:
    """Recent (last 28 days) and reference (28–56 days back; reaching back to 120 days when that has too few)."""
    t = today.isoformat()
    r0 = (today - timedelta(days=RECENT_DAYS)).isoformat()
    b0 = (today - timedelta(days=REFERENCE_DAYS)).isoformat()
    l0 = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    recent = [p for p in points if r0 < p["date"] <= t]
    ref = [p for p in points if b0 < p["date"] <= r0]
    extended = False
    if len(ref) < MIN_REFERENCE:
        more = [p for p in points if l0 < p["date"] <= r0]
        extended = len(more) > len(ref)
        ref = more
    return recent, ref, extended


def lower(level: str, steps: int = 1) -> str:
    i = LEVELS.index(level)
    return LEVELS[max(1, i - steps)] if i > 0 else level


def trend(cid: str, points: list[dict], today: date, lower_is_better: bool, device: str | None = None) -> dict:
    """A component's trend from its observations (each {date, value, family}): medians of the two periods, the change
    standardised by the reference spread (MAD, floored at the component's minimum scale), a direction only beyond 1 unit.
    Confidence comes from the observation counts, baseline coverage and device consistency, never from the direction."""
    recent, ref, extended = periods(points, today)
    out = {"id": cid, "title": TITLES[cid], "trend": "insufficient", "confidence": "insufficient", "evidence": None,
           "n_recent": len(recent), "n_baseline": len(ref), "device": device, "recent_median": None, "baseline_median": None,
           "normalized_change": None, "direction_of_improvement": "lower" if lower_is_better else "higher",
           "baseline_extended": extended}
    if len(recent) < MIN_RECENT or len(ref) < MIN_REFERENCE:
        return out
    rm, bm = median(p["value"] for p in recent), median(p["value"] for p in ref)
    scale = max(MAD_K * mad([p["value"] for p in ref]), MIN_SCALE[cid])
    z = (-1 if lower_is_better else 1) * (rm - bm) / scale
    n = min(len(recent), len(ref))
    conf = "high" if n >= CONF_HIGH_N else "medium" if n >= CONF_MEDIUM_N else "low"
    if extended:
        conf = lower(conf)
    if len({p.get("family") for p in recent + ref}) > 1:
        conf = lower(conf)  # observations from different watches: compared, but less certainly
    out.update(trend="improving" if z >= TREND_Z else "declining" if z <= -TREND_Z else "stable", confidence=conf,
               recent_median=round(rm, 2), baseline_median=round(bm, 2), normalized_change=round(z, 2))
    return out


def insufficient_say(c: dict) -> str:
    return (f"Needs {MIN_RECENT} comparable runs in the last {RECENT_DAYS} days ({c['n_recent']} so far) and {MIN_REFERENCE} "
            f"before them ({c['n_baseline']} so far)")


def aerobic_component(conn, source: str, today: date, only: set[str] | None = None) -> dict:
    """Aerobic durability: pace:HR decoupling on comparable steady runs (good measurement suitability, steady and not
    too hilly, heart-rate recording not poor), runs clearly hotter than usual left out. Compared over the longest fixed
    window (from minute 10) every run in the period covers, so equal stretches are compared. The same definition is the
    Fitness-progress "Aerobic durability" signal (progress.drift_signal)."""
    from .weather import unusually_hot
    too_hot = unusually_hot(conn)
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    bodies = report_bodies(conn, since, only)
    pts, seen = [], []
    for sid, body in sorted(bodies.items(), key=lambda kv: ((kv[1].get("session_durability") or {}).get("detail") or {})
                            .get("context", {}).get("start_utc") or ""):
        sd = body.get("session_durability")
        if not sd or sd.get("version") != SESSION_VERSION or sid in too_hot or not sd["aerobic"].get("comparable"):
            continue
        ctx = sd["detail"]["context"]
        if any(duplicate_of(ctx, x) for x in seen):
            continue
        seen.append(ctx)
        pts.append({"date": body["local_date"], "sid": sid, "family": ctx.get("family"), "full": sd["aerobic"]["pace_hr_pct"],
                    "windows": {x["to_min"]: x["pace_hr_pct"] for x in sd["aerobic"]["windows"]}})
    recent, ref, _ = periods([{**p, "value": p["full"]} for p in pts], today)
    use = recent + ref
    common = None
    for wmin in AEROBIC_WINDOWS_MIN:
        if use and all((10 + wmin) in p["windows"] for p in use):
            common = 10 + wmin
    for p in pts:
        p["value"] = p["windows"].get(common, p["full"]) if common else p["full"]
    c = trend("aerobic", pts, today, lower_is_better=True)
    where = f"minutes 10–{common}" if common else "minute 10 to the end"
    c["window"] = where
    c["evidence"] = (insufficient_say(c) if c["trend"] == "insufficient" else
                     f"Aerobic decoupling {c['baseline_median']:.1f}% → {c['recent_median']:.1f}% over {where} on comparable steady "
                     f"runs ({c['n_baseline']} and {c['n_recent']} runs)")
    if c["trend"] == "insufficient" and recent and len(ref) < MIN_REFERENCE and len(recent) >= MIN_RECENT:
        c["evidence"] = (f"Aerobic decoupling {median(p['value'] for p in recent):.1f}% over {where} on recent comparable steady "
                         f"runs; nothing to compare yet ({len(ref)} earlier)")
    c["points"] = pts
    return c


def model_value(bins: dict, model: dict) -> float | None:
    """A run's second-half change against its first, each half's bands compared with the personal expected value for
    that speed and gradient band (same watch family): the mean absolute change across form metrics."""
    vals = []
    for mid in MECH_DURABILITY_METRICS:
        halves = bins.get(mid)
        exp = model.get(mid) or {}
        if not halves or not exp:
            continue
        res = []
        for h in halves:
            pairs = [(secs, (v - exp[b]) / exp[b]) for b, (v, secs) in h.items() if b in exp and exp[b]]
            tot = sum(secs for _, secs in h.values())
            cov = sum(x for x, _ in pairs)
            res.append(sum(x * r for x, r in pairs) / cov if cov and tot and cov / tot >= MECH_MATCHED_MIN_SHARE else None)
        if res[0] is not None and res[1] is not None:
            vals.append(abs(100 * (res[1] - res[0])))
    return round(sum(vals) / len(vals), 2) if vals else None


def mechanical_model(rows: list[dict]) -> dict:
    """Personal expected values per watch family: for each metric and speed/gradient band, the median of runs' band
    medians (3+ runs)."""
    per: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        for mid, halves in (r["bins"] or {}).items():
            seen: dict[str, float] = {}
            for h in halves:
                for b, (v, _) in h.items():
                    seen.setdefault(b, v)
            for b, v in seen.items():
                per.setdefault(mid, {}).setdefault(b, []).append(v)
    return {mid: {b: median(v) for b, v in d.items() if len(v) >= MECH_MODEL_MIN_RUNS} for mid, d in per.items()}


def build(conn, source: str, today: date, synthetic: bool = False) -> dict:
    """GET /v1/endurance: Endurance Progression as of today."""
    runs = dedup(rp.activities(conn, source, "0000-01-01", today.isoformat()))
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    window = [a for a in runs if a["local_date"] >= since]
    # Reports still on an older session version are rebuilt first (the same backfill as `rebuild-reports`)
    bodies = report_bodies(conn, since, {a["source_id"] for a in window})
    for a in window:
        sd = (bodies.get(a["source_id"]) or {}).get("session_durability") or {}
        if sd.get("version") != SESSION_VERSION:
            body = rp.build_post_run(conn, source, a["source_id"], synthetic)
            if body:
                bodies[a["source_id"]] = body
    only = {a["source_id"] for a in window}
    from .weather import unusually_hot
    too_hot = unusually_hot(conn)
    rows = []
    for a in window:
        body = bodies.get(a["source_id"]) or {}
        sd = body.get("session_durability")
        if not sd:
            continue
        rows.append({"a": a, "sd": sd, "date": a["local_date"], "sid": a["source_id"], "family": family(a),
                     "ctx": sd["detail"]["context"], "basics": sd["detail"]["basics"], "hot": a["source_id"] in too_hot,
                     "heat": body.get("heat"), "bins": sd["detail"].get("mechanical_bins") or {},
                     "mech": sd["detail"].get("mechanical_value"), "structured": sd["detail"]["structured"],
                     "walking": sd["detail"]["basics"]["walking"]})
    comps = {"aerobic": aerobic_component(conn, source, today, only)}
    # Mechanical: the current watch family only (device-specific baseline); speed-normalised within the run, else against
    # the personal expected-value model for that family
    fams = [r["family"] for r in rows if r["sd"]["mechanical"]["available"]]
    cur = fams[-1] if fams else None
    mrows = [r for r in rows if r["family"] == cur and not r["walking"] and not r["structured"]]
    model = mechanical_model(mrows)
    mpts = []
    for r in mrows:
        v = r["mech"] if r["mech"] is not None else model_value(r["bins"], model)
        if v is not None:
            mpts.append({"date": r["date"], "value": v, "family": cur})
    m = trend("mechanical", mpts, today, lower_is_better=True, device=family_label(cur))
    partial = any(not r["sd"]["mechanical"].get("comprehensive") for r in mrows if r["sd"]["mechanical"]["available"])
    if partial and m["trend"] != "insufficient":
        m["confidence"] = lower(m["confidence"])  # cadence, step length and power only: not a comprehensive assessment
    m["comprehensive"] = not partial
    names = sorted({x["label"].lower() for r in mrows for x in r["sd"]["mechanical"]["metrics"] if x["id"] in MECH_DURABILITY_METRICS},
                   key=lambda w: [lab.lower() for _, lab, _ in MECH_METRICS].index(w))
    m["evidence"] = (insufficient_say(m) if m["trend"] == "insufficient" else
                     f"Second-half change in {', '.join(names) or 'form metrics'} {m['baseline_median']:.1f}% → {m['recent_median']:.1f}% "
                     f"at matching speed and gradient ({family_label(cur)}; {m['n_baseline']} and {m['n_recent']} runs)")
    comps["mechanical"] = m
    # Sustainable duration: the longest steady segment, within one effort band (heart rate against your zones)
    zones = rp.hr_zones(conn)
    floors = zones["floors"] if zones else None

    def band(hr):
        if not floors or hr is None:
            return "all"
        return "easy" if hr < floors[2] else "moderate" if hr < floors[3] else "hard"
    comps["duration"] = duration_component(
        [{"date": r["date"], "value": r["basics"]["longest_steady_s"], "family": r["family"], "band": band(r["ctx"].get("avg_hr")),
          "hr": r["ctx"].get("avg_hr"), "gap": r["ctx"].get("gap_pace_s_per_km")}
         for r in rows if not r["walking"] and not r["structured"] and not r["hot"] and r["basics"].get("longest_steady_s")], today)
    # Late-run performance: hill-adjusted fade (a quicker finish counts as no fade), comparable runs not clearly hotter
    lpts = []
    for r in rows:
        ob = next((o for o in r["sd"].get("observations") or [] if o["metric"] == "late_run_fade"), None)
        if ob and ob["comparable"] and ob["value"] is not None and not r["hot"]:
            lpts.append({"date": r["date"], "value": ob["value"], "family": r["family"], "sid": r["sid"]})
    lr = trend("late_run", lpts, today, lower_is_better=True)
    lr["points"] = lpts
    lr["evidence"] = (insufficient_say(lr) if lr["trend"] == "insufficient" else
                      f"Hill-adjusted late-run slowing {lr['baseline_median']:.1f}% → {lr['recent_median']:.1f}% "
                      f"({lr['n_baseline']} and {lr['n_recent']} runs)")
    comps["late_run"] = lr
    order = ("aerobic", "mechanical", "duration", "late_run")
    components = [{k: v for k, v in comps[c].items() if k != "points"} for c in order]

    overall, conf = overall_trend(components)
    index = personal_index(comps, components, overall, conf)
    if overall == "insufficient":
        c = max(components, key=lambda c: min(c["n_recent"], MIN_RECENT) + min(c["n_baseline"], MIN_REFERENCE))
        status = (f"Building your endurance baseline: {min(c['n_recent'], MIN_RECENT)} of {MIN_RECENT} comparable runs in the "
                  f"last {RECENT_DAYS} days, {min(c['n_baseline'], MIN_REFERENCE)} of {MIN_REFERENCE} before.")
    else:
        known = [c for c in components if c["trend"] != "insufficient"]
        parts = [f"{', '.join(c['title'].lower() for c in known if c['trend'] == t)} {t}" for t in ("improving", "stable", "declining")
                 if any(c["trend"] == t for c in known)]
        status = f"{overall.capitalize()}, {conf} confidence: " + "; ".join(parts) + "."
    milestones = list(reversed(milestone_events(conn, source)))[:MILESTONES_MAX]
    out = {"version": ENDURANCE_VERSION, "as_of": today.isoformat(), "trend": overall, "confidence": conf, "status_say": status,
           "index": index, "components": components, "milestones": milestones, "curve": curve(rows),
           "comparison": comparison(rows), "mechanical_model": [{"device": family_label(cur), "runs": len(mrows),
                                                                 "metrics": sorted(model), "bands": sum(len(v) for v in model.values())}]
           if cur else [], "limitations": limitations(rows, cur)}
    return out


def duration_component(dpts: list[dict], today: date) -> dict:
    """Sustainable duration: the longest steady segment per run, compared within the effort band holding most recent runs
    (easy / moderate / hard by average heart rate against the zones). Longer at a clearly higher heart rate (5+ bpm) or a
    clearly slower hill-adjusted pace (5%+) isn't read as an improvement (no intensity gaming either way)."""
    recent_d, _, _ = periods(dpts, today)
    bands = [p["band"] for p in recent_d] or [p["band"] for p in dpts]
    use_band = max(set(bands), key=lambda b: (bands.count(b), b == bands[-1])) if bands else "all"
    dsel = [p for p in dpts if p["band"] == use_band]
    d = trend("duration", dsel, today, lower_is_better=False)
    d["effort_band"] = use_band
    if d["trend"] == "insufficient":
        d["evidence"] = insufficient_say(d)
        return d
    rr, bb, _ = periods(dsel, today)
    hr_d = median(p["hr"] for p in rr) - median(p["hr"] for p in bb) if all(p.get("hr") for p in rr + bb) else 0
    pace_d = 100 * (median(p["gap"] for p in rr) / median(p["gap"] for p in bb) - 1) if all(p.get("gap") for p in rr + bb) else 0
    guard = None
    if d["trend"] == "improving" and hr_d > COMP_HR_BPM:
        guard = f"at a {hr_d:.0f} bpm higher heart rate, so not read as an improvement"
    elif d["trend"] == "improving" and pace_d > COMP_PACE_PCT:
        guard = f"at a {pace_d:.0f}% slower hill-adjusted pace, so not read as an improvement"
    if guard:
        d["trend"] = "stable"
    d["evidence"] = (f"Longest steady segment {d['baseline_median'] / 60:.0f} → {d['recent_median'] / 60:.0f} min on "
                     f"{'' if use_band == 'all' else use_band + ' '}runs ({d['n_baseline']} and {d['n_recent']} runs)"
                     + (f", {guard}" if guard else ""))
    return d


def overall_trend(components: list[dict]) -> tuple[str, str]:
    """Overall direction (2+ components with a trend; more improving than declining, or the reverse, else stable) and
    confidence from how many components agree, capped by the best confidence among them; never from the direction."""
    known = [c for c in components if c["trend"] != "insufficient"]
    if len(known) < 2:
        return "insufficient", "insufficient"
    up = sum(c["trend"] == "improving" for c in known)
    down = sum(c["trend"] == "declining" for c in known)
    overall = "improving" if up > down else "declining" if down > up else "stable"
    agree = [c for c in known if c["trend"] == overall]
    if not agree:
        return overall, "low"
    by_agree = "high" if len(agree) >= 3 else "medium" if len(agree) == 2 else "low"
    best = max(LEVELS.index(c["confidence"]) for c in agree)
    return overall, LEVELS[min(LEVELS.index(by_agree), best)]


def personal_index(comps: dict, components: list[dict], overall: str, conf: str) -> dict:
    """The Personal Endurance Index: 50 = your own baseline; each included component scores 50 + 10 × its standardised
    change (clipped to ±2.5), weighted. Only with 3+ components and 70%+ of the nominal weight; otherwise why."""
    included = [c["id"] for c in components if c["trend"] != "insufficient"]
    missing = [c["id"] for c in components if c["trend"] == "insufficient"]
    weights = {k: INDEX_WEIGHTS[k] for k in included}
    # Aerobic durability and late-run performance can read the same phenomenon: when their per-run observations move
    # together strongly, the late-run weight is halved
    corr = None
    if "aerobic" in weights and "late_run" in weights:
        a = {p["sid"]: p["value"] for p in comps["aerobic"].get("points") or []}
        pairs = [(a[p["sid"]], p["value"]) for p in comps["late_run"].get("points") or [] if p.get("sid") in a]
        if len(pairs) >= INDEX_CORR_MIN_PAIRS:
            xs, ys = zip(*pairs)
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
            sy = math.sqrt(sum((y - my) ** 2 for y in ys))
            corr = sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy) if sx and sy else None
            if corr is not None and abs(corr) >= INDEX_CORR_LIMIT:
                weights["late_run"] *= INDEX_CORR_WEIGHT_FACTOR
    coverage = sum(INDEX_WEIGHTS[k] for k in included)
    scores = {c["id"]: round(50 + INDEX_POINTS_PER_Z * max(-INDEX_Z_CLIP, min(INDEX_Z_CLIP, c["normalized_change"])), 1)
              for c in components if c["id"] in included}
    out = {"value": None, "why": None, "included": included, "missing": missing, "coverage_pct": round(100 * coverage),
           "confidence": conf if included else "insufficient", "version": INDEX_VERSION,
           "weights": {k: round(v, 3) for k, v in weights.items()}, "component_scores": scores,
           "aerobic_late_correlation": round(corr, 2) if corr is not None else None}
    out["provisional"] = False
    if not included:
        out["why"] = "Building your endurance baseline: no component has enough comparable runs yet."
        out["confidence"] = "insufficient"
        out["summary"] = "Building your baseline: no score yet."
        return out
    out["value"] = clamp_score(sum(scores[k] * weights[k] for k in included) / sum(weights[k] for k in included))
    if len(included) < INDEX_MIN_COMPONENTS or coverage < INDEX_MIN_COVERAGE - 1e-9:
        out["provisional"] = True
        out["confidence"] = "low"
        out["why"] = (f"Provisional: from {', '.join(TITLES[k].lower() for k in included)} only ({coverage:.0%} of the weight); "
                      f"a full score needs {INDEX_MIN_COMPONENTS} components and {INDEX_MIN_COVERAGE:.0%}.")
    band = next(w for lo, w in INDEX_BANDS if out["value"] >= lo)
    moving = [f"{TITLES[c['id']].lower()} {c['trend']}" for c in components if c["trend"] in ("improving", "declining")]
    out["summary"] = f"{band}: " + ("; ".join(moving) if moving else
                                    "every measured component stable" if len(included) > 1 else f"{TITLES[included[0]].lower()} stable") + "."
    return out


def curve(rows: list[dict]) -> list[dict]:
    """Per duration bucket the runs covered: the median of their best sustained hill-adjusted pace for that long, heart
    rate, power (current watch only), how many runs and the latest. Buckets no run reached are left out (no
    extrapolation)."""
    usable = [r for r in rows if not r["walking"]]
    if not usable:
        return []
    cur = usable[-1]["family"]
    out = []
    for bmin in CURVE_BUCKETS_MIN:
        pts = [(r, r["basics"]["curve"][str(bmin)]) for r in usable if str(bmin) in (r["basics"].get("curve") or {})]
        if not pts:
            continue
        hrs = [c["hr"] for _, c in pts if c["hr"]]
        pw = [c["power_w"] for r, c in pts if c["power_w"] and r["family"] == cur]
        gains = [r["ctx"]["gain_per_km"] for r, _ in pts if r["ctx"].get("gain_per_km") is not None]
        n = len(pts)
        out.append({"bucket_min": bmin, "pace_s_per_km": round(median(c["pace_s_per_km"] for _, c in pts), 1),
                    "hr": round(median(hrs)) if hrs else None, "power_w": round(median(pw)) if pw else None,
                    "device": family_label(cur) if pw else None, "n": n, "latest": max(r["date"] for r, _ in pts),
                    "confidence": "high" if n >= CONF_HIGH_N else "medium" if n >= MIN_RECENT else "low",
                    "gain_per_km": round(median(gains)) if gains else None, "hot_runs": sum(bool(r["hot"]) for r, _ in pts)})
    return out


def match(cur: dict, prev: dict) -> tuple[str, list[str]]:
    """Match quality between two runs for a duration comparison (similar duration not required) and the reasons, the
    unfavourable ones always included."""
    c, p = cur["ctx"], prev["ctx"]
    if cur["structured"] or prev["structured"]:
        return "not_comparable", ["One of the runs was an interval-style session"]
    score, good, bad = 3, [], []
    if cur["family"] == prev["family"]:
        good.append("Same watch")
    else:
        score -= 1
        bad.append(f"Different watch ({family_label(prev['family'])} then {family_label(cur['family'])}): power and running "
                   "dynamics not compared")
    gc, gpv = c.get("gap_pace_s_per_km"), p.get("gap_pace_s_per_km")
    if gc and gpv:
        dp = 100 * (gc - gpv) / gpv
        if abs(dp) > COMP_PACE_MAX_PCT:
            return "not_comparable", [f"Hill-adjusted pace {abs(dp):.0f}% {'slower' if dp > 0 else 'faster'}: not comparable"]
        if abs(dp) <= COMP_PACE_PCT:
            good.append("similar pace")
        else:
            score -= 1
            bad.append(f"Hill-adjusted pace {abs(dp):.0f}% {'slower' if dp > 0 else 'faster'}")
    hc, hp = c.get("avg_hr"), p.get("avg_hr")
    if hc and hp:
        dh = rnd(hc, 0) - rnd(hp, 0)  # the whole-bpm figures shown beside it (rounded as side() does), so reasons and sentence agree
        if abs(dh) > COMP_HR_BPM_FAR:
            score -= 2
        elif abs(dh) > COMP_HR_BPM:
            score -= 1
        if abs(dh) >= 2:
            (bad if abs(dh) > COMP_HR_BPM or dh > 0 else good).append(f"Average heart rate {abs(dh):.0f} bpm {'higher' if dh > 0 else 'lower'}")
        else:
            good.append("similar heart rate")
    gk, gk0 = c.get("gain_per_km"), p.get("gain_per_km")
    if gk is not None and gk0 is not None and abs(gk - gk0) > COMP_GAIN_PER_KM:
        score -= 1
        bad.append(f"{'Hillier' if gk > gk0 else 'Flatter'}: {gk:.0f} against {gk0:.0f} m/km of climbing")
    tc, tp, dc, dp_ = c.get("temperature_c"), p.get("temperature_c"), c.get("dew_point_c"), p.get("dew_point_c")
    if tc is None or tp is None:
        bad.append("No weather estimate for one of the runs")
    elif abs(tc - tp) > COMP_TEMP_C or (dc is not None and dp_ is not None and abs(dc - dp_) > COMP_DEW_C):
        score -= 1
        warmer = tc > tp
        bad.append(f"{'Warmer' if warmer else 'Cooler'}" + (f" and {'more' if dc > dp_ else 'less'} humid" if dc is not None and dp_ is not None else "")
                   + f": {tc:.0f}°C" + (f", dew point {dc:.0f}°C" if dc is not None else "")
                   + f" against {tp:.0f}°C" + (f", {dp_:.0f}°C" if dp_ is not None else "") + " (not corrected for)")
    elif tc is not None:
        good.append("similar weather")
    level = "high" if score >= 3 else "moderate" if score == 2 else "low"
    reasons = ([(lambda x: x[0].upper() + x[1:])(", ".join(good))] if good else []) + bad
    return level, reasons


def comparison(rows: list[dict]) -> dict | None:
    """The latest run against its best-matching earlier run (within the lookback): the longest of the best-matched."""
    usable = [r for r in rows if not r["walking"]]
    if len(usable) < 2:
        return None
    cur = usable[-1]
    rank = {"high": 3, "moderate": 2, "low": 1}
    cands = []
    for r in usable[:-1]:
        lvl, why = match(cur, r)
        if lvl != "not_comparable":
            cands.append((rank[lvl], r["basics"].get("moving_s") or 0, r["date"], r, lvl, why))
    if not cands:
        return None
    _, _, _, prev, lvl, why = max(cands, key=lambda x: x[:3])

    def side(r):
        b, c = r["basics"], r["ctx"]
        return {"date": r["date"], "source_id": r["sid"], "moving_s": b.get("moving_s"), "continuous_s": b.get("continuous_s"),
                "continuous": b.get("continuous"), "pace_s_per_km": rnd(c.get("pace_s_per_km"), 0),
                "gap_pace_s_per_km": rnd(c.get("gap_pace_s_per_km"), 0), "hr": rnd(c.get("avg_hr"), 0),
                "power_w": c.get("power_w"), "device": family_label(r["family"])}
    p, c = side(prev), side(cur)
    same = prev["family"] == cur["family"]
    if not same:
        p["power_w"] = None  # another watch's power: a different algorithm, never compared in watts
    dur_c = c["continuous_s"] if c["continuous"] else c["moving_s"]
    say = []
    if c["moving_s"] and p["moving_s"]:
        pct = 100 * (c["moving_s"] / p["moving_s"] - 1)
        rel = (f"about {abs(round(pct / 5) * 5):.0f}% {'longer' if pct > 0 else 'shorter'} than" if abs(pct) >= 5 else "about as long as")
        what = "of continuous running" if c["continuous"] else "of running (moving time)"
        line = f"{clock(dur_c)} {what}, {rel} the {clock(p['moving_s'])} comparison run"
        gc, gp = c["gap_pace_s_per_km"], p["gap_pace_s_per_km"]
        if gc and gp:
            dp = 100 * (gc - gp) / gp
            same_power = same and c["power_w"] and p["power_w"] and abs(100 * (c["power_w"] / p["power_w"] - 1)) <= 3
            if abs(dp) <= 2:
                line += " at nearly the same pace" + (" and power" if same_power else "")
            elif abs(dp) <= COMP_PACE_PCT:
                line += " at a similar pace" + (" and power" if same_power else "")
            else:
                line += f" at a {abs(dp):.0f}% {'slower' if dp > 0 else 'faster'} hill-adjusted pace"
            if same and c["power_w"] and p["power_w"] and not same_power:
                dw = 100 * (c["power_w"] / p["power_w"] - 1)
                line += f", with {abs(dw):.0f}% {'higher' if dw > 0 else 'lower'} power"
        say.append(line + ".")
    if c["hr"] and p["hr"]:
        dh = c["hr"] - p["hr"]  # already whole bpm (side()), as the reasons count it
        say.append(f"Average heart rate was {abs(dh):.0f} bpm {'higher' if dh > 0 else 'lower'}." if abs(dh) >= 2 else
                   "Average heart rate was similar.")
    if not same:
        say.append("Different watches: power isn't compared.")
    return {"previous": p, "current": c, "match": lvl, "reasons": why, "say": " ".join(say)}


def limitations(rows: list[dict], cur_family: str | None) -> list[str]:
    out = ["A single duration milestone doesn't establish a physiological improvement; repeated comparable runs do.",
           "The Personal Endurance Index is an app heuristic relative to your own baseline (50), not a validated "
           "physiological score and not a ranking against other runners.",
           "Running dynamics are indirect indicators of form; they don't measure muscular fatigue.",
           "Running power is each watch's own estimate: it is compared only within the same watch.",
           "Weather isn't corrected for: runs clearly hotter and more humid than your usual are left out of trends."]
    fams = [r["family"] for r in rows]
    if len(set(fams)) > 1:
        out.append("Your runs in this period come from more than one watch: distance, duration and pace carry across, while "
                   "power and running dynamics start a new baseline on each watch.")
    if cur_family == "apple":
        out.append("Apple Watch records no per-second ground contact or vertical oscillation: mechanical durability is from "
                   "cadence, step length (speed ÷ cadence) and power only, not a comprehensive assessment.")
    return out


def fatigue_onset(conn, a: dict, km: float | None, secs: int | None) -> tuple[float | None, int | None, str | None]:
    """The runner's fatigue onset as (km, moving seconds, which one was derived): when only one was given, the other is
    read from the run's own distance and moving time where the samples cover it; never otherwise invented."""
    if (km is None) == (secs is None):
        return km, secs, None
    s = rp.samples_for(conn, a["id"])
    if s is None or len(s.t) < 10:
        return km, secs, None
    p = prep(s)
    if km is not None:
        i = next((i for i, d in enumerate(s.dist) if d is not None and d >= km * 1000), None)
        return (km, round(p["mt"][i]), "s") if i is not None else (km, None, None)
    i = next((i for i, m in enumerate(p["mt"]) if m >= secs), None)
    d = next((s.dist[j] for j in range(i, -1, -1) if s.dist[j] is not None), None) if i is not None else None
    return (round(d / 1000, 1), secs, "km") if d is not None else (None, secs, None)
