package com.bennybar.runnersidekick.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Mirrors the backend contract (backend/sidekick/api.py, reports.py). Canonical units: m, s, m/s, bpm, ms.

@Serializable
data class Status(
    val mode: String,
    val synthetic: Boolean,
    val today: String,
    val timezone: String,
    @SerialName("week_start_day") val weekStartDay: String = "monday",
    val connection: Connection,
    @SerialName("latest_observation_date") val latestObservationDate: String? = null,
    @SerialName("latest_activity_start") val latestActivityStart: String? = null,
    @SerialName("sync_running") val syncRunning: Boolean = false,
    @SerialName("sync_progress") val syncProgress: SyncProgress? = null,
    @SerialName("last_job") val lastJob: SyncJob? = null,
    /** When a manual Garmin sync is next allowed (the server's cooldown), or null when it is now */
    @SerialName("sync_next_allowed_at") val syncNextAllowedAt: String? = null,
    val backfill: Backfill? = null,
    @SerialName("garmin_official") val garminOfficial: GarminOfficial? = null,
    /** Garmin is connected for this account (always true on demo data; true when an older server doesn't say) */
    @SerialName("garmin_linked") val garminLinked: Boolean = true,
)

/** The latest sync on the server and how it ended. */
@Serializable
data class SyncJob(val outcome: String? = null, val detail: String? = null, @SerialName("finished_at") val finishedAt: String? = null)

/** How far the server's Garmin sync has got, while it runs. */
@Serializable
data class SyncProgress(val percent: Int = 0, val phase: String? = null)

@Serializable
data class GarminOfficial(val available: Boolean = false, val connected: Boolean = false, @SerialName("data_import") val dataImport: String? = null)

@Serializable
data class Connection(
    val state: String,
    val detail: String? = null,
    @SerialName("last_attempt_at") val lastAttemptAt: String? = null,
    @SerialName("last_success_at") val lastSuccessAt: String? = null,
    @SerialName("retry_not_before") val retryNotBefore: String? = null,
)

@Serializable
data class Backfill(
    @SerialName("backfill_target") val target: String? = null,
    @SerialName("oldest_done") val oldestDone: String? = null,
)

@Serializable
data class Observed(
    val value: Double? = null,
    val unit: String? = null,
    val date: String? = null,
    val method: String? = null,
    val label: String? = null,
    val runs: Int? = null,
    @SerialName("distance_m") val distanceM: Double? = null,
)

@Serializable
data class Comparison(
    val kind: String,
    val median: Double? = null,
    val q1: Double? = null,
    val q3: Double? = null,
    val n: Int? = null,
    val value: Double? = null,
    val window: List<String>? = null,
    @SerialName("concern_direction") val concernDirection: String? = null,
)

@Serializable
data class Delta(val abs: Double? = null, val pct: Double? = null)

@Serializable
data class Evidence(
    @SerialName("record_ids") val recordIds: List<String> = emptyList(),
    @SerialName("date_range") val dateRange: List<String> = emptyList(),
)

@Serializable
data class Point(val date: String, val value: Double)

@Serializable
data class Finding(
    /** For a reading not in yet today: the most recent measured value (last 3 days). */
    val last: Point? = null,
    val id: String,
    val category: String,
    val metric: String,
    val title: String,
    val status: String,           // within | outside | sustained | learning | missing | info
    val statement: String,
    val interpretation: String? = null,
    val observed: Observed? = null,
    val comparison: Comparison? = null,
    val delta: Delta? = null,
    val evidence: Evidence = Evidence(),
    @SerialName("sample_size") val sampleSize: Int? = null,
    val limitations: List<String> = emptyList(),
    @SerialName("algorithm_version") val algorithmVersion: String,
    val derived: Boolean = true,
    val sparkline: List<Point>? = null,
)

@Serializable
data class Recommendation(
    val state: String,            // usual_plan | consider_easier | check_in_needed | insufficient_data
    @SerialName("rule_id") val ruleId: String,
    val reason: String,
    val suggestion: String,
    @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList(),
    @SerialName("suppress_intensity") val suppressIntensity: Boolean,
    val uncertainty: String? = null,
    @SerialName("rules_version") val rulesVersion: String,
    val plan: DayPlan? = null,
)

@Serializable
data class DayPlan(val kind: String, val minutes: Int? = null)

@Serializable
data class DayPlanIn(val kind: String, val minutes: Int?, @SerialName("client_updated_at") val clientUpdatedAt: String)

/** What a run was meant to be (stated, from the plan or inferred) and, when stated, the runner's own report on it. */
@Serializable
data class RunIntent(
    val kind: String, val note: String? = null, val source: String = "user", val target: String? = null, val effort: String? = null,
    val feel: String? = null, val limiter: String? = null, val limiter2: String? = null, val health: String? = null,
    /** Where fatigue set in, as the runner said it (km, or moving time); the server derives the other when it can */
    @SerialName("fatigue_onset_km") val fatigueOnsetKm: Double? = null,
    @SerialName("fatigue_onset_s") val fatigueOnsetS: Double? = null,
    /** comfortable, normal_for_effort, more_demanding, limiting; null: not reported */
    val breathing: String? = null,
    /** none, mild, moderate, significant; null: not reported */
    val legs: String? = null,
)

@Serializable
data class RunIntentIn(
    val kind: String, val note: String?, val target: String?, val effort: String?, val feel: String?, val limiter: String?,
    val limiter2: String?, val health: String?, @SerialName("client_updated_at") val clientUpdatedAt: String,
    @SerialName("fatigue_onset_km") val fatigueOnsetKm: Double? = null,
    @SerialName("fatigue_onset_s") val fatigueOnsetS: Int? = null,
    val breathing: String? = null,
    val legs: String? = null,
)

@Serializable
data class FocusRun(val date: String, @SerialName("source_id") val sourceId: String? = null, val value: Double? = null, val met: Boolean = false)

@Serializable
data class FocusEval(
    val kind: String, val title: String, @SerialName("week_start") val weekStart: String, val complete: Boolean = false,
    val target: String? = null, val summary: String? = null, val status: String? = null, val felt: String? = null,
    val runs: List<FocusRun> = emptyList(),
    val auto: Boolean = false,
)

@Serializable
data class FocusOption(val kind: String, val title: String, val reason: String)

@Serializable
data class FocusState(
    @SerialName("week_start") val weekStart: String,
    val current: FocusEval? = null,
    @SerialName("last_week") val lastWeek: FocusEval? = null,
    val options: List<FocusOption> = emptyList(),
)

@Serializable
data class GarminContext(val metric: String, val value: Double, val unit: String, val label: String? = null, val origin: String)

@Serializable
data class RecentRun(
    @SerialName("source_id") val sourceId: String,
    @SerialName("local_date") val localDate: String,
    val name: String? = null,
    @SerialName("distance_m") val distanceM: Double? = null,
    @SerialName("moving_s") val movingS: Double? = null,
    @SerialName("avg_hr") val avgHr: Double? = null,
)

@Serializable
data class NarrativeSentence(val text: String, @SerialName("finding_ids") val findingIds: List<String> = emptyList())

/** Optional AI summary. Numbers inside [sentences] were filled in by the backend from deterministic findings. */
@Serializable
data class Narrative(
    val status: String,           // ok | pending | disabled | not_configured | rejected | failed | budget_exceeded
    val provider: String? = null,
    val model: String? = null,
    val sentences: List<NarrativeSentence> = emptyList(),
    val focus: NarrativeSentence? = null,
    val detail: String? = null,
)

@Serializable
data class MorningReport(
    val id: Long,
    val type: String,
    @SerialName("local_date") val localDate: String,
    val revision: Int,
    @SerialName("generated_at") val generatedAt: String,
    @SerialName("data_cutoff") val dataCutoff: String? = null,
    val synthetic: Boolean,
    val provisional: Boolean,
    val headline: String,
    val recommendation: Recommendation,
    @SerialName("top_finding_ids") val topFindingIds: List<String>,
    val findings: List<Finding>,
    @SerialName("garmin_context") val garminContext: List<GarminContext> = emptyList(),
    val completeness: Map<String, kotlinx.serialization.json.JsonElement> = emptyMap(),
    val checkin: CheckinDto? = null,
    @SerialName("recent_run") val recentRun: RecentRun? = null,
    @SerialName("algorithm_version") val algorithmVersion: Map<String, String> = emptyMap(),
    val narrative: Narrative? = null,
    @SerialName("checkin_prompt") val checkinPrompt: CheckinPrompt? = null,
    val highlights: List<Highlight> = emptyList(),
    val changes: List<String> = emptyList(),
    val race: RaceStatus? = null,
    val scores: Scores? = null,
    val readiness: Score? = null,
    @SerialName("next_run") val nextRun: NextRun? = null,
    val decision: Decision? = null,
    @SerialName("reading_notes") val readingNotes: Map<String, ReadingNote> = emptyMap(),
    val health: HealthCard? = null,
    @SerialName("hrv_detail") val hrvDetail: HrvDetail? = null,
)

/** Last night's health on Today, written by the server: a headline, then one row per measure. status is good, usual,
 *  watch, learning or missing; metric names the finding behind a row (its evidence), null for the watch's own scores. */
@Serializable
data class HealthCard(val headline: String, val rows: List<HealthRow> = emptyList())

@Serializable
data class HealthRow(val id: String, val title: String, val value: String? = null, val detail: String? = null,
                     val status: String = "missing", val metric: String? = null, val spark: List<Double?> = emptyList(),
                     /** HRV with Garmin's 5-minute readings: the row opens the HRV page */
                     @SerialName("has_detail") val hasDetail: Boolean = false)

/** Garmin's 5-minute overnight HRV (server's hrv_detail): the night's curve, the 7-day stability, the day before. */
@Serializable
data class HrvDetail(val night: HrvNight? = null, val stability: HrvStability? = null,
                     @SerialName("day_before") val dayBefore: HrvDayBefore? = null, val note: String? = null)

@Serializable
data class HrvNight(val status: String, val say: String, val early: Double? = null, val late: Double? = null,
                    @SerialName("usual_early") val usualEarly: Double? = null, @SerialName("usual_late") val usualLate: Double? = null,
                    val curve: List<HrvPoint> = emptyList(), val stages: HrvStages? = null)

@Serializable
data class HrvPoint(val min: Double, val value: Double)

@Serializable
data class HrvStages(val deep: Double? = null, val light: Double? = null, val rem: Double? = null, val say: String? = null)

@Serializable
data class HrvStability(@SerialName("mean_ms") val meanMs: Double, @SerialName("cv_pct") val cvPct: Double,
                        @SerialName("usual_cv_pct") val usualCvPct: Double? = null, @SerialName("band_ms") val bandMs: List<Double>? = null,
                        val status: String = "learning", val say: String? = null, val trend: List<MaybePoint> = emptyList())

@Serializable
data class MaybePoint(val date: String, val value: Double? = null)

@Serializable
data class HrvDayBefore(val status: String = "learning", val say: String? = null)

/** How good a reading is and what it means, in one plain sentence each. */
@Serializable
data class ReadingNote(val verdict: String, val meaning: String)

@Serializable
data class StatItem(val id: String, val label: String, val value: String, val change: Int? = null,
                    @SerialName("higher_is") val higherIs: String = "neutral")

@Serializable
data class Stats(@SerialName("window_days") val windowDays: Int = 28, val items: List<StatItem> = emptyList(), val basis: String? = null)

@Serializable
data class ScoreComponent(val id: String, val title: String, val value: String? = null, val points: Int? = null,
                          @SerialName("weight_pct") val weightPct: Int = 0, val note: String? = null,
                          val say: String? = null, val verdict: String? = null,
                          /** Shown in the breakdown but not counted in the score */
                          val context: Boolean = false)

@Serializable
data class Score(val status: String, val score: Int? = null, val label: String? = null, val used: Int? = null, val of: Int? = null,
                 val components: List<ScoreComponent> = emptyList(), val detail: String? = null, val basis: String? = null,
                 @SerialName("capped_by") val cappedBy: String? = null, val headline: String? = null,
                 @SerialName("held_back_by") val heldBackBy: String? = null, val missing: List<String> = emptyList(),
                 val trend: ScoreTrend? = null, val improve: List<ScoreStep> = emptyList(), val stale: Boolean = false,
                 val progress: FitnessProgress? = null, val garmin: GarminReadiness? = null,
                 /** Readiness only: the hardest session today allows (rest, easy, steady, hard) and why it's held to easy */
                 val allows: String? = null, @SerialName("hold_reason") val holdReason: String? = null)

/** Garmin's own training readiness and what's left on its recovery timer: shown beside ours, and a cross-check. */
@Serializable
data class GarminReadiness(val score: Int, val level: String? = null, @SerialName("recovery_hours") val recoveryHours: Int? = null)

/** Is fitness improving? Three separate signals (aerobic estimate, efficiency, durability), not averaged into the score. */
@Serializable
data class FitnessProgress(val verdict: String, val confidence: String? = null, val summary: String? = null,
                           val signals: List<ProgressSignal> = emptyList(), val basis: String? = null,
                           /** "2 of 3 signals": how many of the signals with a direction agree */
                           val agreement: String? = null)

@Serializable
data class ProgressSignal(val id: String, val title: String, val direction: String? = null, val say: String, val note: String? = null)

/** One calculated step that would lift a score, and roughly how many points it would add. */
@Serializable
data class ScoreStep(val part: String, val text: String, val gain: Int, val horizon: String? = null)

/** How a score moved: the same calculation [days] ago. */
@Serializable
data class ScoreTrend(val delta: Int, val days: Int = 28, val detail: String? = null, val note: String? = null)

/** The next run, calculated from readiness, recent runs and Garmin's zones. */
@Serializable
data class NextRunHr(val min: Int? = null, val max: Int? = null, val text: String)

@Serializable
data class NextRun(val date: String, @SerialName("day_label") val dayLabel: String, val kind: String, val title: String,
                   @SerialName("distance_km") val distanceKm: Double? = null, val minutes: Int? = null, val hr: NextRunHr? = null,
                   val pace: String? = null, @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
                   /** "or_slower" (easy and long runs) or "around" (race pace) */
                   @SerialName("pace_way") val paceWay: String? = null, val why: List<String> = emptyList(), val basis: String? = null,
                   /** An optional session (the week's target already met) */
                   val optional: Boolean = false,
                   /** Race day while today allows only easy or rest: what to keep in mind */
                   val caution: String? = null)

@Serializable
data class Scores(val status: String, val age: Int? = null, val fitness: Score? = null, val health: Score? = null, val basis: String? = null,
                  /** What each score covers, in a few words */
                  val scope: Map<String, String> = emptyMap(),
                  /** The time each score looks at ("Last 2–4 weeks", "Latest VO₂ estimate") */
                  val horizon: Map<String, String> = emptyMap(),
                  val missing: List<String> = emptyList())

@Serializable
data class RaceSession(
    val date: String, val kind: String, val text: String, val minutes: Int? = null, val optional: Boolean = false,
    val status: String, @SerialName("ran_minutes") val ranMinutes: Int? = null, @SerialName("source_id") val sourceId: String? = null,
    @SerialName("moved_to") val movedTo: String? = null,
)

@Serializable
data class RaceWeek(
    @SerialName("week_start") val weekStart: String, val phase: String,
    @SerialName("target_minutes") val targetMinutes: Int? = null, @SerialName("done_minutes") val doneMinutes: Int = 0,
    val sessions: List<RaceSession> = emptyList(), val guardrail: String? = null, val basis: String? = null,
)

@Serializable
data class RaceStatus(
    val headline: String, val phase: String, @SerialName("phase_note") val phaseNote: String,
    @SerialName("days_to_go") val daysToGo: Int, @SerialName("prediction_text") val predictionText: String? = null,
    val week: RaceWeek? = null,
    /** The race's name, or "Your half marathon" */
    val title: String? = null,
)

@Serializable
data class ActivitySummary(
    @SerialName("source_id") val sourceId: String,
    val sport: String,
    val name: String? = null,
    @SerialName("start_utc") val startUtc: String,
    @SerialName("utc_offset_s") val utcOffsetS: Int? = null,
    @SerialName("local_date") val localDate: String,
    @SerialName("distance_m") val distanceM: Double? = null,
    @SerialName("elapsed_s") val elapsedS: Double? = null,
    @SerialName("moving_s") val movingS: Double? = null,
    @SerialName("avg_hr") val avgHr: Double? = null,
    @SerialName("elevation_gain_m") val elevationGainM: Double? = null,
    @SerialName("pace_moving_s_per_km") val paceMovingSPerKm: Double? = null,
    val synthetic: Boolean = false,
    /** Records this run set (it beat an earlier best): a trophy on the run, and its notification */
    val records: List<RunRecord> = emptyList(),
    /** The runner has said what the run was meant to be or how it went (else the app asks about its newest run) */
    val answered: Boolean = false,
)

@Serializable
data class LabelValue(val label: String, val value: String)

@Serializable
data class RunRecord(val id: String, val title: String, val value: String)

@Serializable
data class RunActivity(
    @SerialName("source_id") val sourceId: String,
    val name: String? = null,
    val sport: String,
    @SerialName("start_utc") val startUtc: String,
    @SerialName("utc_offset_s") val utcOffsetS: Int? = null,
    @SerialName("local_date") val localDate: String,
    @SerialName("distance_m") val distanceM: Double? = null,
    @SerialName("elapsed_s") val elapsedS: Double? = null,
    @SerialName("moving_s") val movingS: Double? = null,
    @SerialName("timer_s") val timerS: Double? = null,
    @SerialName("avg_hr") val avgHr: Double? = null,
    @SerialName("max_hr") val maxHr: Double? = null,
    @SerialName("elevation_gain_m") val elevationGainM: Double? = null,
    @SerialName("avg_cadence_spm") val avgCadenceSpm: Double? = null,
)

@Serializable
data class Split(
    val idx: Int,
    @SerialName("distance_m") val distanceM: Double? = null,
    @SerialName("moving_s") val movingS: Double? = null,
    @SerialName("avg_hr") val avgHr: Double? = null,
    @SerialName("elevation_gain_m") val elevationGainM: Double? = null,
    @SerialName("elevation_loss_m") val elevationLossM: Double? = null,
    @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
    val complete: Boolean,
    @SerialName("gap_pace_s_per_km") val gapPaceSPerKm: Double? = null,
    @SerialName("cadence_spm") val cadenceSpm: Double? = null,
    val zone: Int? = null,
)

@Serializable
data class BestEffort(
    val label: String,
    @SerialName("elapsed_s") val elapsedS: Double,
    @SerialName("pace_s_per_km") val paceSPerKm: Double,
    @SerialName("previous_best_s") val previousBestS: Double? = null,
    @SerialName("is_best") val isBest: Boolean = false,
)

@Serializable
data class Classification(val kind: String, val reason: String)

@Serializable
data class Half(@SerialName("mean_speed_mps") val meanSpeedMps: Double, @SerialName("mean_hr") val meanHr: Double)

@Serializable
data class Decoupling(
    val eligible: Boolean,
    /** Set when heart rate looked unreliable in parts of the run */
    @SerialName("hr_caveat") val hrCaveat: String? = null,
    val reasons: List<String> = emptyList(),
    @SerialName("decoupling_pct") val decouplingPct: Double? = null,
    /** Power:HR decoupling on the same halves, when the watch records running power */
    @SerialName("power_decoupling_pct") val powerDecouplingPct: Double? = null,
    @SerialName("grade_adjusted") val gradeAdjusted: Boolean = false,
    @SerialName("first_half") val firstHalf: Half? = null,
    @SerialName("second_half") val secondHalf: Half? = null,
    @SerialName("segment_moving_s") val segmentMovingS: Double? = null,
    @SerialName("hr_coverage") val hrCoverage: Double? = null,
    val method: String? = null,
)

@Serializable
data class ComparableRun(
    @SerialName("source_id") val sourceId: String,
    @SerialName("local_date") val localDate: String,
    @SerialName("distance_m") val distanceM: Double? = null,
    @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
    @SerialName("avg_hr") val avgHr: Double? = null,
)

@Serializable
data class Comparable(val n: Int = 0, val runs: List<ComparableRun> = emptyList())

@Serializable
data class Effort(val rpe: Int, @SerialName("session_rpe_load") val sessionRpeLoad: Int, val note: String)

@Serializable
data class PostRunReport(
    val id: Long,
    val revision: Int,
    @SerialName("generated_at") val generatedAt: String,
    val synthetic: Boolean,
    val activity: RunActivity,
    @SerialName("pace_moving_s_per_km") val paceMovingSPerKm: Double? = null,
    @SerialName("garmin_metrics") val garminMetrics: Map<String, kotlinx.serialization.json.JsonElement> = emptyMap(),
    /** Garmin's own reads of the run (performance condition, stamina left, HR vs its threshold), as label/value rows */
    @SerialName("garmin_extra") val garminExtra: List<LabelValue> = emptyList(),
    @SerialName("garmin_vo2max_day") val garminVo2maxDay: Point? = null,
    /** The app's own training load for the run (Edwards, from heart-rate zones) */
    val load: Int? = null,
    /** Heart-rate data quality ("good", "questionable", "poor"); a heuristic */
    @SerialName("hr_quality") val hrQuality: HrQuality? = null,
    /** How the run went against what it was meant to be (a verdict, not a score); a race's age grade */
    val verdict: RunVerdict? = null,
    /** The watch that recorded the run ("Garmin") */
    val watch: String = "Garmin",
    /** The app on the watch that recorded it, when it wasn't the watch's own */
    @SerialName("recorded_with") val recordedWith: String? = null,
    /** An external heart-rate sensor (strap or armband), with its name when known */
    @SerialName("hr_sensor") val hrSensor: HrSensor? = null,
    /** Runner Sidekick's VO2 max from this run, or why it doesn't give one */
    @SerialName("vo2_ours") val vo2Ours: RunVo2? = null,
    /** The VO2 max chosen in Settings: "sidekick" shows ours beside the watch's on the run */
    @SerialName("vo2_source") val vo2Source: String = "watch",
    @SerialName("garmin_readiness_day") val garminReadinessDay: Point? = null,
    val splits: List<Split> = emptyList(),
    val classification: Classification,
    val decoupling: Decoupling,
    val comparable: Comparable = Comparable(),
    val findings: List<Finding> = emptyList(),
    val effort: Effort? = null,
    @SerialName("next_focus") val nextFocus: String,
    val narrative: Narrative? = null,
    val story: List<String> = emptyList(),
    val checks: List<RunCheck> = emptyList(),
    @SerialName("best_efforts") val bestEfforts: Map<String, BestEffort> = emptyMap(),
    val intent: RunIntent? = null,
    /** The run as a durability assessment (aerobic, mechanical, late-run, duration, what the runner reported) */
    @SerialName("session_durability") val sessionDurability: SessionDurability? = null,
)

// Endurance: every number is the server's; anything it couldn't assess is null with a "why". Never filled in here.

@Serializable
data class SessionDurability(
    val version: String? = null,
    /** good, limited, unsuitable, insufficient */
    val suitability: String? = null,
    @SerialName("suitability_why") val suitabilityWhy: String? = null,
    @SerialName("moving_s") val movingS: Double? = null,
    @SerialName("elapsed_s") val elapsedS: Double? = null,
    @SerialName("stops_s") val stopsS: Double? = null,
    val continuous: Boolean? = null,
    /** Running time after the 10-minute warm-up */
    @SerialName("eligible_s") val eligibleS: Double? = null,
    val aerobic: DurabilityAerobic? = null,
    val mechanical: DurabilityMechanical? = null,
    @SerialName("late_run") val lateRun: DurabilityLateRun? = null,
    val duration: DurabilityDuration? = null,
    val athlete: DurabilityAthlete? = null,
    val say: List<String> = emptyList(),
    /** This run's durability score, 1–100, with a one-line summary */
    val score: DurabilityScore? = null,
)

/** A 1–100 score from the server: null value with [why]/[summary] when it can't be scored; provisional when partial. */
@Serializable
data class DurabilityScore(
    val value: Double? = null, val provisional: Boolean = false, val summary: String? = null, val why: String? = null,
    val parts: List<ScorePart> = emptyList(),
)

@Serializable
data class ScorePart(val id: String, val title: String, val score: Double? = null, val weight: Double? = null, val detail: String? = null)

@Serializable
data class DurabilityAerobic(
    val available: Boolean = false, val why: String? = null,
    @SerialName("pace_hr_pct") val paceHrPct: Double? = null,
    @SerialName("power_hr_pct") val powerHrPct: Double? = null,
    val suitability: String? = null, @SerialName("suitability_why") val suitabilityWhy: String? = null,
    @SerialName("per_hour_pct") val perHourPct: Double? = null,
    val windows: List<DriftWindow> = emptyList(),
)

@Serializable
data class DriftWindow(
    @SerialName("from_min") val fromMin: Double? = null, @SerialName("to_min") val toMin: Double? = null,
    @SerialName("pace_hr_pct") val paceHrPct: Double? = null, @SerialName("power_hr_pct") val powerHrPct: Double? = null,
)

@Serializable
data class DurabilityMechanical(
    val available: Boolean = false, val why: String? = null, val comprehensive: Boolean = false, val summary: String? = null,
    val metrics: List<MechanicalMetric> = emptyList(),
)

@Serializable
data class MechanicalMetric(
    val id: String, val label: String? = null, val unit: String? = null, val early: Double? = null, val late: Double? = null,
    @SerialName("change_pct") val changePct: Double? = null, @SerialName("speed_normalised") val speedNormalised: Boolean = false,
    val note: String? = null,
)

@Serializable
data class DurabilityLateRun(
    val available: Boolean = false, val why: String? = null, val reference: String? = null,
    @SerialName("reference_pace_s_per_km") val referencePaceSPerKm: Double? = null,
    @SerialName("final_10min_pace_s_per_km") val final10minPaceSPerKm: Double? = null,
    @SerialName("fade_pct") val fadePct: Double? = null,
    @SerialName("slowdown_s_per_km") val slowdownSPerKm: Double? = null,
    @SerialName("final_20pct_fade_pct") val final20pctFadePct: Double? = null,
    @SerialName("finishing_kick") val finishingKick: FinishingKick? = null,
    /** no_clear_fade, mild_slowing, meaningful_fade, faster_finish */
    val verdict: String? = null,
    val say: String? = null,
)

@Serializable
data class FinishingKick(val detected: Boolean = false, @SerialName("fade_excluding_kick_pct") val fadeExcludingKickPct: Double? = null)

@Serializable
data class DurabilityDuration(
    @SerialName("moving_s") val movingS: Double? = null, @SerialName("continuous_s") val continuousS: Double? = null,
    @SerialName("longest_steady_s") val longestSteadyS: Double? = null, val milestones: List<EnduranceMilestone> = emptyList(),
)

/** A duration milestone ("First recorded 10K"): an achievement, kept apart from the physiological trends. */
@Serializable
data class EnduranceMilestone(val id: String? = null, val title: String, val value: String? = null, val date: String? = null,
                              @SerialName("source_id") val sourceId: String? = null)

@Serializable
data class DurabilityAthlete(
    val limiter: String? = null, @SerialName("fatigue_onset_km") val fatigueOnsetKm: Double? = null,
    @SerialName("fatigue_onset_s") val fatigueOnsetS: Double? = null, val breathing: String? = null, val legs: String? = null,
    val say: String? = null,
)

/** GET /v1/endurance: Endurance Progression over weeks, from comparable runs. */
@Serializable
data class Endurance(
    val version: String? = null, @SerialName("as_of") val asOf: String? = null,
    /** improving, stable, declining, insufficient */
    val trend: String? = null,
    /** insufficient, low, medium, high */
    val confidence: String? = null,
    @SerialName("status_say") val statusSay: String? = null,
    val index: EnduranceIndex? = null,
    val components: List<EnduranceComponent> = emptyList(),
    val milestones: List<EnduranceMilestone> = emptyList(),
    val curve: List<DurationCurvePoint> = emptyList(),
    val comparison: EnduranceComparison? = null,
    val limitations: List<String> = emptyList(),
)

@Serializable
data class EnduranceIndex(
    /** Only when enough components have evidence; otherwise null with [why] */
    val value: Double? = null, val why: String? = null, val included: List<String> = emptyList(), val missing: List<String> = emptyList(),
    @SerialName("coverage_pct") val coveragePct: Double? = null, val confidence: String? = null, val version: String? = null,
    /** From fewer components than a full score needs ([why] says which) */
    val provisional: Boolean = false, val summary: String? = null,
)

@Serializable
data class EnduranceComponent(
    val id: String, val title: String, val trend: String? = null, val confidence: String? = null, val evidence: String? = null,
    @SerialName("n_recent") val nRecent: Int? = null, @SerialName("n_baseline") val nBaseline: Int? = null, val device: String? = null,
)

@Serializable
data class DurationCurvePoint(
    @SerialName("bucket_min") val bucketMin: Double? = null, @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
    val hr: Double? = null, @SerialName("power_w") val powerW: Double? = null, val device: String? = null, val n: Int? = null,
    val latest: String? = null, val confidence: String? = null,
)

@Serializable
data class EnduranceComparison(
    val previous: ComparisonRunPoint? = null, val current: ComparisonRunPoint? = null,
    /** high, moderate, low, not_comparable */
    val match: String? = null, val reasons: List<String> = emptyList(), val say: String? = null,
)

@Serializable
data class ComparisonRunPoint(
    val date: String? = null, @SerialName("moving_s") val movingS: Double? = null, @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
    val hr: Double? = null, @SerialName("power_w") val powerW: Double? = null,
)

@Serializable
data class Chart(
    val t: List<Double>,
    val hr: List<Double?>,
    val speed: List<Double?>,
    val elev: List<Double?>,
)

@Serializable
data class ActivityDetail(val report: PostRunReport? = null, val chart: Chart? = null, val route: RunRoute? = null)

/** The repeat route this run belongs to (recognised from its shape), when it has one. */
@Serializable
data class RunRoute(val id: String, val name: String, @SerialName("distance_km") val distanceKm: Double = 0.0,
                    val loop: Boolean = false, val runs: Int = 0, val progress: String? = null)

@Serializable
data class RoutesReport(val routes: List<RouteSummary> = emptyList(), val basis: String = "")

@Serializable
data class RouteSummary(val id: String, val name: String, @SerialName("distance_km") val distanceKm: Double = 0.0,
                        val loop: Boolean = false, val runs: Int = 0, val first: String? = null, val last: String? = null,
                        val progress: String? = null, val rows: List<RouteRun> = emptyList(),
                        /** The route's shape in a unit box (no coordinates), for drawing */
                        val outline: List<List<Double>> = emptyList())

@Serializable
data class RouteRun(@SerialName("source_id") val sourceId: String, val date: String,
                    @SerialName("distance_m") val distanceM: Double? = null, @SerialName("pace_s_per_km") val paceSPerKm: Double? = null,
                    @SerialName("avg_hr") val avgHr: Double? = null, val kind: String? = null,  // null: not known
                    @SerialName("temperature_c") val temperatureC: Double? = null, val hot: Boolean? = null)

@Serializable
data class ReportListItem(
    val id: Long,
    val type: String,
    @SerialName("subject_key") val subjectKey: String,
    @SerialName("local_date") val localDate: String,
    val revision: Int,
    @SerialName("generated_at") val generatedAt: String,
    val synthetic: Boolean = false,
    val title: String? = null,
    val state: String? = null,
)

@Serializable
data class CheckinDto(
    val id: String? = null,
    @SerialName("local_date") val localDate: String,
    val energy: Int? = null,
    val soreness: Int? = null,
    val recovery: Int? = null,
    val pain: Boolean = false,
    val illness: Boolean = false,
    val notes: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("client_updated_at") val clientUpdatedAt: String,
    val deleted: Boolean = false,
)

/** Training numbers: lactate threshold, form, race predictions over time, heart-rate recovery, climbing speed. */
@Serializable
data class TrainingNumbers(val items: List<NumberItem> = emptyList())

@Serializable
data class NumberItem(
    val id: String, val title: String, val status: String = "ok", val value: String? = null, val headline: String? = null,
    val detail: String? = null, val basis: String = "", val series: List<NumberPoint> = emptyList(),
    @SerialName("lower_is_better") val lowerIsBetter: Boolean = false, @SerialName("source_id") val sourceId: String? = null,
)

@Serializable
data class NumberPoint(val date: String, val v: Double, val label: String? = null, @SerialName("source_id") val sourceId: String? = null)

/** Cardio fitness (experimental): the evidence about aerobic capacity side by side, with their median for comparison only. */
@Serializable
data class Cardio(
    val runs: CardioPart, val questionnaire: CardioPart, val performance: CardioPart, val garmin: CardioPart,
    val hunt: CardioPart? = null, val combined: CardioCombined? = null,
    @SerialName("hunt_questions") val huntQuestions: List<HuntQuestion> = emptyList(),
    @SerialName("hr_max") val hrMax: CardioHrMax = CardioHrMax(),
    val notes: List<String> = emptyList(), val basis: String = "",
    @SerialName("par_scale") val parScale: List<ParOption> = emptyList(),
    val inputs: CardioInputs = CardioInputs(),
)

/** The weight and height the questionnaire estimate used, and where each came from ("from Garmin", or the day you set it) */
@Serializable
data class CardioInputs(@SerialName("weight_kg") val weightKg: Double? = null, @SerialName("weight_from") val weightFrom: String? = null,
                        @SerialName("height_cm") val heightCm: Double? = null, @SerialName("height_from") val heightFrom: String? = null)

@Serializable
data class CardioPart(
    /** For the watch's own estimate: whose it is ("Garmin") */
    val id: String, val title: String, val maker: String? = null, val status: String = "ok", val value: Double? = null,
    val headline: String? = null, val detail: String? = null, val caveat: String? = null, val source: String? = null,
    val comparison: CardioComparison? = null, val spread: List<Int>? = null, val sensitivity: String? = null,
    @SerialName("runs_used") val runsUsed: Int? = null, @SerialName("left_out") val leftOut: Map<String, Int>? = null,
    val points: List<CardioPoint> = emptyList(), val date: String? = null,
    @SerialName("source_id") val sourceId: String? = null,
)

@Serializable
data class CardioComparison(val headline: String, val detail: String? = null, val percentile: Int? = null, val source: String? = null)

@Serializable
data class CardioPoint(val date: String, val value: Double, @SerialName("source_id") val sourceId: String)

@Serializable
data class CardioHrMax(val value: Double? = null, val source: String? = null)

@Serializable
data class ParOption(val value: Int, val text: String)

/** The median of the VO2 max estimates available, with each one that went in (a comparison: scores don't use it) */
@Serializable
data class CardioCombined(val value: Double, val inputs: List<CombinedInput> = emptyList(), val spread: List<Double> = emptyList())

@Serializable
data class CombinedInput(val id: String, val title: String, val value: Double)

/** One of HUNT's three activity questions, with its published answer wording */
@Serializable
data class HuntQuestion(val key: String, val title: String, val options: List<HuntOption> = emptyList())

@Serializable
data class HuntOption(val value: String, val text: String)

/** Your records: Garmin's all-time personal records next to the app's bests, with age comparisons where they exist. */
@Serializable
data class Trophies(val groups: List<TrophyGroup> = emptyList(), @SerialName("history_since") val historySince: String? = null,
                    val basis: String = "")

@Serializable
data class TrophyGroup(val id: String, val title: String, val items: List<Trophy> = emptyList())

@Serializable
data class Trophy(val id: String, val title: String, val value: String, val date: String? = null,
                  @SerialName("source_id") val sourceId: String? = null, val source: String = "",
                  val comparison: TrophyComparison? = null, val history: List<TrophyPoint> = emptyList(),
                  @SerialName("lower_is_better") val lowerIsBetter: Boolean = false)

/** One improvement of a record ([garmin]: Garmin's all-time record from before the synced history, where it starts). */
@Serializable
data class TrophyPoint(val date: String, val value: String, val v: Double, @SerialName("source_id") val sourceId: String? = null,
                       val garmin: Boolean = false)

@Serializable
data class TrophyComparison(val headline: String? = null, val detail: String? = null)

/** Today's decision, as far as the app needs it. [unwellApplied]: the server already acted on reported pain or illness. */
@Serializable
data class Decision(@SerialName("unwell_applied") val unwellApplied: Boolean = false)

@Serializable
data class HrZonesEffective(val floors: List<Int> = emptyList(), val label: String = "")

@Serializable
data class SettingsDto(
    val timezone: String,
    @SerialName("running_days") val runningDays: List<Int>,
    val goal: String? = null,
    @SerialName("available_minutes") val availableMinutes: Int? = null,
    /** "shared" | "per_watch" | "custom" | "none" (an older server says "garmin" for "shared") */
    @SerialName("hr_zone_source") val hrZoneSource: String = "shared",
    /** Your own zone starts (bpm where zones 1–5 start), or null */
    @SerialName("hr_zones_custom") val hrZonesCustom: List<Int>? = null,
    /** What the current watch's runs use, and where it comes from in plain words (null: no zones) */
    @SerialName("hr_zones_effective") val hrZonesEffective: HrZonesEffective? = null,
    @SerialName("goal_type") val goalType: String? = null,
    @SerialName("ai_enabled") val aiEnabled: Boolean = false,
    @SerialName("weather_enabled") val weatherEnabled: Boolean = true,
    @SerialName("ai_model") val aiModel: String = "gpt-6.1-sol",
    @SerialName("ai_available") val aiAvailable: Boolean = false,
    @SerialName("morning_window_start") val morningWindowStart: String = "06:00",
    @SerialName("morning_window_end") val morningWindowEnd: String = "10:00",
    @SerialName("profile_sex") val profileSex: String? = null,
    @SerialName("profile_birth_date") val profileBirthDate: String? = null,
    @SerialName("profile_detected") val profileDetected: CompareProfile? = null,
    @SerialName("race_date") val raceDate: String? = null,
    @SerialName("race_distance") val raceDistance: String? = null,
    @SerialName("race_target_s") val raceTargetS: Int? = null,
    @SerialName("race_name") val raceName: String? = null,
    @SerialName("week_start_day") val weekStartDay: String? = null,
    @SerialName("week_start_effective") val weekStartEffective: String = "monday",
    /** Answers for the cardio fitness estimates, each with the day it was given (the server dates them) */
    @SerialName("activity_par") val activityPar: Int? = null,
    @SerialName("activity_par_at") val activityParAt: String? = null,
    @SerialName("profile_weight_kg") val profileWeightKg: Double? = null,
    @SerialName("profile_weight_kg_at") val profileWeightKgAt: String? = null,
    @SerialName("profile_height_cm") val profileHeightCm: Double? = null,
    @SerialName("profile_height_cm_at") val profileHeightCmAt: String? = null,
    @SerialName("hr_max") val hrMax: Int? = null,
    @SerialName("hr_max_at") val hrMaxAt: String? = null,
    /** For the HUNT estimate: waist at the navel, and the three activity answers */
    @SerialName("profile_waist_cm") val profileWaistCm: Double? = null,
    @SerialName("profile_waist_cm_at") val profileWaistCmAt: String? = null,
    @SerialName("hunt_frequency") val huntFrequency: String? = null,
    @SerialName("hunt_frequency_at") val huntFrequencyAt: String? = null,
    @SerialName("hunt_intensity") val huntIntensity: String? = null,
    @SerialName("hunt_intensity_at") val huntIntensityAt: String? = null,
    @SerialName("hunt_duration") val huntDuration: String? = null,
    @SerialName("hunt_duration_at") val huntDurationAt: String? = null,
    /** Seated, after 5 minutes' rest, as the HUNT study measured it */
    @SerialName("resting_pulse_seated") val restingPulseSeated: Int? = null,
    @SerialName("resting_pulse_seated_at") val restingPulseSeatedAt: String? = null,
    /** Whose fitness age to show: "garmin", or "sidekick" (Runner Sidekick's, from the watch's VO2 max) */
    @SerialName("fitness_age_source") val fitnessAgeSource: String = "garmin",
    /** The VO2 max the fitness score, fitness age and Compare use: "watch" (default) or "sidekick" (Runner Sidekick's, experimental) */
    @SerialName("vo2_source") val vo2Source: String = "watch",
    /** The app's own preferences, kept on the server for reinstalls and new phones (null: not saved there yet) */
    val units: String? = null,
    val theme: String? = null,
    val appearance: String? = null,
    val notifications: Boolean? = null,
    @SerialName("background_refresh") val backgroundRefresh: Boolean? = null,
)

@Serializable
data class EffortIn(val rpe: Int, @SerialName("client_updated_at") val clientUpdatedAt: String)

@Serializable
data class TrendRun(@SerialName("source_id") val sourceId: String, @SerialName("local_date") val localDate: String,
                    @SerialName("distance_m") val distanceM: Double? = null, @SerialName("moving_s") val movingS: Double? = null)

/** One plain check of how a run went, with a verdict: good, ok, low or info. */
@Serializable
data class RunCheck(val id: String, val title: String, val say: String, val verdict: String)

@Serializable
data class Insight(
    val id: String,
    val question: String,
    val category: String,
    val verdict: String,          // pattern | no_clear_pattern | not_enough_data
    val headline: String,
    val detail: String,
    @SerialName("sample_size") val sampleSize: Int? = null,
    val method: String,
    val confounders: List<String> = emptyList(),
    val practical: String? = null,
    val confidence: String? = null, // emerging | consistent
    val chart: kotlinx.serialization.json.JsonObject? = null,
    val evidence: Evidence = Evidence(),
    @SerialName("algorithm_version") val algorithmVersion: String,
    val novelty: String? = null,              // new | changed | continuing
    @SerialName("user_state") val userState: String? = null, // dismissed | working_on
)

@Serializable
data class InsightsReport(
    val id: Long,
    @SerialName("local_date") val localDate: String,
    val revision: Int,
    @SerialName("generated_at") val generatedAt: String,
    val synthetic: Boolean,
    val insights: List<Insight>,
    val stats: Stats? = null,
)

@Serializable
data class TrendPoint(val date: String, val value: Double? = null)

@Serializable
data class BandPoint(val date: String, val q1: Double? = null, val median: Double? = null, val q3: Double? = null)

@Serializable
data class TrendSummary(
    val n: Int,
    @SerialName("previous_n") val previousN: Int,
    val median: Double? = null,
    @SerialName("previous_median") val previousMedian: Double? = null,
    val change: Double? = null,
    val meaningful: Boolean = false,
    val enough: Boolean = false,
)

@Serializable
data class TrendMetric(
    val metric: String,
    val title: String,
    val unit: String,
    val points: List<TrendPoint>,
    val band: List<BandPoint>,
    val summary: TrendSummary,
    @SerialName("measured_days") val measuredDays: Int,
)

@Serializable
data class WeekVolume(
    @SerialName("week_start") val weekStart: String,
    val runs: Int,
    @SerialName("distance_m") val distanceM: Double,
    @SerialName("moving_s") val movingS: Double,
    val partial: Boolean,
    @SerialName("activity_ids") val activityIds: List<String> = emptyList(),
    @SerialName("run_list") val runList: List<TrendRun> = emptyList(),
)

@Serializable
data class PacePoint(val date: String, @SerialName("pace_s_per_km") val paceSPerKm: Double, @SerialName("source_id") val sourceId: String? = null)

@Serializable
data class PaceSeries(val device: String, val points: List<PacePoint>)

@Serializable
data class PaceAtHr(@SerialName("band_bpm") val bandBpm: List<Int>? = null, val verdict: String, val headline: String, val series: List<PaceSeries> = emptyList())

@Serializable
data class Trends(
    val days: Int,
    val start: String,
    val end: String,
    val synthetic: Boolean,
    @SerialName("device_changes") val deviceChanges: List<String> = emptyList(),
    val metrics: List<TrendMetric>,
    @SerialName("weekly_running") val weeklyRunning: List<WeekVolume>,
    @SerialName("pace_at_hr") val paceAtHr: PaceAtHr,
    @SerialName("ai_summary") val aiSummary: ScreenSummary? = null,
)

@Serializable
data class FocusRule(val rule: String, val text: String)

@Serializable
data class WeeklyReport(
    val id: Long,
    val revision: Int,
    @SerialName("generated_at") val generatedAt: String,
    val synthetic: Boolean,
    @SerialName("week_start") val weekStart: String,
    @SerialName("week_end") val weekEnd: String,
    val headline: String,
    val findings: List<Finding>,
    @SerialName("next_week_focus") val nextWeekFocus: FocusRule,
)

@Serializable
data class RevisionInfo(val id: Long, val revision: Int, @SerialName("generated_at") val generatedAt: String, @SerialName("data_cutoff") val dataCutoff: String? = null)

@Serializable
data class RacePredictions(val date: String? = null, @SerialName("5k") val k5: Double? = null, @SerialName("10k") val k10: Double? = null,
                           val half: Double? = null, val marathon: Double? = null)

@Serializable
data class Vo2(val value: Double, val date: String? = null)

@Serializable
data class TrainingStatus(
    val phrase: String? = null, val date: String? = null, val since: String? = null, val paused: Boolean? = null,
    @SerialName("acute_load") val acuteLoad: Double? = null, @SerialName("chronic_min") val chronicMin: Double? = null,
    @SerialName("chronic_max") val chronicMax: Double? = null,
)

@Serializable
data class LoadBalance(@SerialName("trainingBalanceFeedbackPhrase") val phrase: String? = null)

@Serializable
data class GarminFitness(
    @SerialName("race_predictions") val racePredictions: RacePredictions? = null,
    val vo2max: Vo2? = null,
    @SerialName("training_status") val trainingStatus: TrainingStatus? = null,
    @SerialName("load_balance") val loadBalance: LoadBalance? = null,
    @SerialName("heat_acclimation_pct") val heatAcclimationPct: Double? = null,
    @SerialName("fetched_at") val fetchedAt: String? = null,
)

@Serializable
data class RecordBest(@SerialName("elapsed_s") val elapsedS: Double, val date: String, @SerialName("source_id") val sourceId: String)

@Serializable
data class RecordEntry(val label: String, val best: RecordBest? = null, val progression: List<RecordBest> = emptyList())

@Serializable
data class Fitness(
    val garmin: GarminFitness? = null,
    @SerialName("vo2max_series") val vo2maxSeries: List<Point> = emptyList(),
    /** Whose VO2 max the series is ("Garmin") */
    @SerialName("vo2_maker") val vo2Maker: String = "Garmin",
    val records: Map<String, RecordEntry> = emptyMap(),
    @SerialName("easy_pace") val easyPace: Insight? = null,
    val synthetic: Boolean = false,
)

@Serializable
data class Me(val id: Long, val email: String? = null, val name: String? = null, val role: String)

@Serializable
data class AuthResult(val token: String, val user: Me)

@Serializable
data class GoogleSignInBody(@SerialName("id_token") val idToken: String, @SerialName("device_name") val deviceName: String)

@Serializable
data class CheckinPrompt(val ask: Boolean = false, val reason: String? = null)

@Serializable
data class CoachInsight(val title: String, val text: String, @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList(),
                        val confidence: String = "low")

@Serializable
data class CoachRec(val title: String, val text: String, val why: String, @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList(),
                    val category: String = "training")

@Serializable
data class CoachTarget(val type: String, val id: String? = null, val date: String? = null)

@Serializable
data class CoachView(
    val status: String,                       // ok | pending | disabled | not_configured | rejected | failed | budget_exceeded
    val model: String? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    @SerialName("key_source") val keySource: String? = null,
    val tldr: String? = null,
    val summary: String? = null,
    val insights: List<CoachInsight> = emptyList(),
    val recommendations: List<CoachRec> = emptyList(),
    val targets: Map<String, CoachTarget> = emptyMap(),
    val detail: String? = null,
    val previous: CoachView? = null,
)

@Serializable
data class CompareProfile(
    val sex: String? = null,
    @SerialName("birth_date") val birthDate: String? = null,
    val age: Int? = null,
    val source: String? = null,
)

@Serializable
data class AgeGradeRow(
    val distance: String,
    val label: String,
    val kind: String,                                  // best | prediction
    @SerialName("time_s") val timeS: Double,
    val date: String? = null,
    @SerialName("source_id") val sourceId: String? = null,
    @SerialName("age_grade_pct") val ageGradePct: Double,
    @SerialName("class") val gradeClass: String,
    @SerialName("age_graded_time_s") val ageGradedTimeS: Double,
)

@Serializable
data class CompareItem(
    val id: String,
    val title: String,
    val status: String,                                // ok | unavailable | no_reference
    val headline: String? = null,
    val detail: String? = null,
    val method: String? = null,
    val source: String? = null,
    val caveats: List<String> = emptyList(),
    val rows: List<AgeGradeRow> = emptyList(),
    val chart: kotlinx.serialization.json.JsonObject? = null,
)

@Serializable
data class CompareReport(
    val profile: CompareProfile = CompareProfile(),
    val missing: List<String> = emptyList(),
    val items: List<CompareItem> = emptyList(),
    @SerialName("ai_summary") val aiSummary: ScreenSummary? = null,
)

@Serializable
data class SummarySentence(val text: String, @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList())

/** A daily AI summary of one screen: ok | pending (with the previous one) | disabled | not_configured | rejected | failed | budget_exceeded. */
@Serializable
data class ScreenSummary(
    val status: String,
    val model: String? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    @SerialName("local_date") val localDate: String? = null,
    val sentences: List<SummarySentence> = emptyList(),
    val previous: ScreenSummary? = null,
)

@Serializable
data class HighlightTarget(val type: String, val id: String? = null)   // run | insights | compare | focus

/** Something that stands out today; tone is attention | positive | info. */
@Serializable
data class Highlight(
    val id: String,
    val tone: String,
    val kind: String,
    val title: String,
    val text: String = "",
    val target: HighlightTarget? = null,
    val source: String? = null,
)

@Serializable
data class RunAiPoint(val text: String, @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList())

@Serializable
data class RunAiNext(val text: String, val direction: String = "same", @SerialName("evidence_ids") val evidenceIds: List<String> = emptyList())

/** AI input on one run: none (not asked yet) | pending | ok | disabled | not_configured | rejected | failed | budget_exceeded. */
@Serializable
data class RunAi(
    val status: String,
    val model: String? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    @SerialName("key_source") val keySource: String? = null,
    /** "auto" when written right after a sync for a new run, "asked" when requested */
    val trigger: String? = null,
    /** The run's type was changed after the input was written */
    val stale: Boolean = false,
    val tldr: String? = null,
    val summary: String? = null,
    @SerialName("went_well") val wentWell: List<RunAiPoint> = emptyList(),
    @SerialName("to_work_on") val toWorkOn: List<RunAiPoint> = emptyList(),
    @SerialName("next_time") val nextTime: RunAiNext? = null,
    val detail: String? = null,
    val previous: RunAi? = null,
)

/** Heart-rate data quality for a run: stretches where the heart rate jumped or left its usual for a steady pace. */
@Serializable
data class HrQuality(val grade: String, @SerialName("flagged_s") val flaggedS: Double = 0.0, val stretches: List<HrStretch> = emptyList())

@Serializable
data class HrStretch(@SerialName("start_s") val startS: Double, @SerialName("end_s") val endS: Double, val reason: String)

@Serializable
data class RunVerdict(
    val verdict: String, val label: String, @SerialName("judged_as") val judgedAs: String? = null, val basis: String? = null,
    val say: String, @SerialName("hr_note") val hrNote: String? = null, @SerialName("age_grade") val ageGrade: AgeGrade? = null,
    val note: String? = null,
)

@Serializable
data class AgeGrade(@SerialName("age_grade_pct") val pct: Double, @SerialName("class") val gradeClass: String)

@Serializable
data class RunVo2(val value: Double? = null, val why: String? = null, @SerialName("hill_adjusted") val hillAdjusted: Boolean = false,
                  /** The runner left this run out of Runner Sidekick's VO2 max */
                  @SerialName("held_out") val heldOut: Boolean = false)

@Serializable
data class HrSensor(val name: String? = null, val kind: String = "external",
                    /** Its connection log, when the recording app keeps one: connects and dropouts */
                    val logged: Boolean = false, val events: List<SensorEvent> = emptyList())

@Serializable
data class SensorEvent(@SerialName("at_s") val atS: Double, val event: String, val device: String? = null)
