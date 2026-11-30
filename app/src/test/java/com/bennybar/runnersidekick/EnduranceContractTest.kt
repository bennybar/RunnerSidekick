package com.bennybar.runnersidekick

import com.bennybar.runnersidekick.data.remote.ActivityDetail
import com.bennybar.runnersidekick.data.remote.Endurance
import com.bennybar.runnersidekick.data.remote.RunIntentIn
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The endurance contract's JSON samples decode into the app's models (keys and types), and missing parts stay missing. */
class EnduranceContractTest {
    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }  // as ApiClient

    private val run = """
    {"report": {"id": 1, "revision": 1, "generated_at": "2026-11-30T08:00:00Z", "synthetic": false,
      "activity": {"source_id": "a1", "sport": "running", "start_utc": "2026-11-30T07:00:00Z", "local_date": "2026-11-30"},
      "classification": {"kind": "steady", "reason": "r"}, "decoupling": {"eligible": true, "decoupling_pct": 4.53},
      "next_focus": "x",
      "intent": {"kind": "long", "source": "user", "limiter": "muscular_fatigue", "fatigue_onset_km": 8.5, "fatigue_onset_s": 2950,
                 "breathing": "comfortable", "legs": null},
      "session_durability": {
        "version": "session-durability-1.0", "suitability": "good", "suitability_why": null,
        "moving_s": 3521, "elapsed_s": 3522, "stops_s": 1, "continuous": true, "eligible_s": 2917,
        "aerobic": {"available": true, "why": null, "pace_hr_pct": 4.53, "power_hr_pct": 5.12, "suitability": "good",
                    "suitability_why": null, "per_hour_pct": 5.6,
                    "windows": [{"from_min": 10, "to_min": 30, "pace_hr_pct": 2.1, "power_hr_pct": 2.4}]},
        "mechanical": {"available": true, "why": null, "comprehensive": false,
                       "summary": "Cadence stability observed; insufficient data for a comprehensive mechanical durability assessment.",
                       "metrics": [{"id": "cadence", "label": "Cadence", "unit": "spm", "early": 170, "late": 170, "change_pct": 0.0,
                                    "speed_normalised": false, "note": null}]},
        "late_run": {"available": true, "why": null, "reference": "first eligible 10 minutes", "reference_pace_s_per_km": 349.0,
                     "final_10min_pace_s_per_km": 355.0, "fade_pct": 1.7, "slowdown_s_per_km": 6, "final_20pct_fade_pct": 1.5,
                     "finishing_kick": {"detected": false, "fade_excluding_kick_pct": null}, "verdict": "no_clear_fade",
                     "say": "Hill-adjusted, the final 10 minutes were 6 s/km slower than the first eligible 10: no clear significant fade."},
        "duration": {"moving_s": 3521, "continuous_s": 3522, "longest_steady_s": 2917,
                     "milestones": [{"id": "first_10k", "title": "First recorded 10K", "value": "58:18"},
                                    {"id": "longest_continuous", "title": "Longest continuous run", "value": "58:42"}]},
        "athlete": {"limiter": "muscular_fatigue", "fatigue_onset_km": 8.5, "fatigue_onset_s": 2950, "breathing": "comfortable",
                    "legs": null, "say": "You reported muscular fatigue from about 8.5 km."},
        "say": ["short plain lines, the card's summary"]
      }}}
    """

    private val endurance = """
    {"version": "endurance-1.0", "as_of": "2026-11-30", "trend": "insufficient", "confidence": "low",
     "status_say": "Building your endurance baseline: 3 of 4 comparable runs in the last 28 days, 0 of 4 before.",
     "index": {"value": null, "why": "Too few comparable runs", "included": ["aerobic"], "missing": ["mechanical"],
               "coverage_pct": 75, "confidence": "low", "version": "endurance-index-1.0"},
     "components": [{"id": "aerobic", "title": "Aerobic durability", "trend": "improving", "confidence": "medium",
                     "evidence": "Aerobic decoupling 4.1% → 3.2% on comparable steady runs (5 and 6 runs)",
                     "n_recent": 6, "n_baseline": 5, "device": "Apple Watch"},
                    {"id": "mechanical", "title": "Mechanical durability", "trend": "insufficient", "confidence": "insufficient",
                     "evidence": null, "n_recent": 0, "n_baseline": 0, "device": null}],
     "milestones": [{"date": "2026-11-30", "id": "first_10k", "title": "First recorded 10K", "value": "58:18", "source_id": "a1"}],
     "curve": [{"bucket_min": 45, "pace_s_per_km": 349.0, "hr": 158, "power_w": 231, "device": "Apple Watch", "n": 3,
                "latest": "2026-11-30", "confidence": "low"}],
     "comparison": {"previous": {"date": "2026-11-15", "moving_s": 2717, "pace_s_per_km": 349, "hr": 155, "power_w": 232},
                    "current": {"date": "2026-11-30", "moving_s": 3521, "pace_s_per_km": 351, "hr": 161, "power_w": 230},
                    "match": "high", "reasons": ["Same watch, similar pace", "Average heart rate 6 bpm higher"],
                    "say": "58:42 of continuous running."},
     "limitations": ["A single duration milestone doesn't establish a physiological improvement."]}
    """

    @Test fun sessionDurabilityDecodes() {
        val r = json.decodeFromString<ActivityDetail>(run).report!!
        val sd = r.sessionDurability!!
        assertEquals("good", sd.suitability)
        assertEquals(2917.0, sd.eligibleS!!, 0.0)
        assertEquals(5.12, sd.aerobic!!.powerHrPct!!, 0.0)
        assertEquals(30.0, sd.aerobic!!.windows.single().toMin!!, 0.0)
        assertFalse(sd.mechanical!!.comprehensive)
        assertEquals("cadence", sd.mechanical!!.metrics.single().id)
        assertEquals(355.0, sd.lateRun!!.final10minPaceSPerKm!!, 0.0)
        assertEquals(1.5, sd.lateRun!!.final20pctFadePct!!, 0.0)
        assertEquals(6.0, sd.lateRun!!.slowdownSPerKm!!, 0.0)
        assertFalse(sd.lateRun!!.finishingKick!!.detected)
        assertEquals("first_10k", sd.duration!!.milestones.first().id)
        assertNull(sd.athlete!!.legs)
        assertEquals(8.5, r.intent!!.fatigueOnsetKm!!, 0.0)
        assertEquals(2950.0, r.intent!!.fatigueOnsetS!!, 0.0)
        assertEquals("comfortable", r.intent!!.breathing)
    }

    @Test fun olderReportHasNoDurability() {
        val old = run.substringBefore("\"session_durability\"").trimEnd().removeSuffix(",") + "}}"
        assertNull(json.decodeFromString<ActivityDetail>(old).report!!.sessionDurability)
    }

    @Test fun enduranceDecodes() {
        val e = json.decodeFromString<Endurance>(endurance)
        assertEquals("insufficient", e.trend)
        assertNull(e.index!!.value)  // no index: its why is shown instead
        assertEquals("Too few comparable runs", e.index!!.why)
        assertEquals(6, e.components.first().nRecent)
        assertNull(e.components[1].evidence)
        assertEquals(45.0, e.curve.single().bucketMin!!, 0.0)
        assertEquals(158.0, e.curve.single().hr!!, 0.0)
        assertEquals("high", e.comparison!!.match)
        assertEquals(2717.0, e.comparison!!.previous!!.movingS!!, 0.0)
        assertEquals("a1", e.milestones.single().sourceId)
        assertTrue(e.limitations.isNotEmpty())
    }

    @Test fun enduranceWithNothingYet() {
        val e = json.decodeFromString<Endurance>("""{"trend": "insufficient", "confidence": "insufficient", "index": null, "comparison": null}""")
        assertNull(e.index)
        assertNull(e.comparison)
        assertTrue(e.components.isEmpty() && e.curve.isEmpty())
    }

    @Test fun intentSendsNewFieldsAndLeavesBlanksOut() {
        val body = json.encodeToString(RunIntentIn("long", null, null, null, null, "muscular_fatigue", null, null, "t",
            fatigueOnsetKm = 8.5, fatigueOnsetS = null, breathing = "comfortable", legs = null))
        assertTrue(body.contains(""""fatigue_onset_km":8.5"""))
        assertTrue(body.contains(""""breathing":"comfortable""""))
        assertFalse(body.contains("fatigue_onset_s"))
        assertFalse(body.contains("legs"))
    }
}
