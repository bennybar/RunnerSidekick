package com.bennybar.runnersidekick.ui.today

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.bennybar.runnersidekick.data.local.Units
import com.bennybar.runnersidekick.data.remote.Endurance
import com.bennybar.runnersidekick.data.remote.SessionDurability
import com.bennybar.runnersidekick.ui.Format
import com.bennybar.runnersidekick.ui.components.BigValue
import com.bennybar.runnersidekick.ui.components.DetailPage
import com.bennybar.runnersidekick.ui.components.Group
import com.bennybar.runnersidekick.ui.components.Tile
import com.bennybar.runnersidekick.ui.components.VerdictChip
import com.bennybar.runnersidekick.ui.theme.Tint
import kotlin.math.abs
import kotlin.math.roundToInt

// Endurance: every number shown is the server's. Anything it couldn't assess says so (its "why"); nothing is filled in.

/** A trend as a chip: verdict colour and its word. "insufficient" (or none) reads as not enough evidence. */
internal fun trendChip(trend: String?): Pair<String?, String> = when (trend) {
    "improving" -> "good" to "Improving"
    "stable" -> "ok" to "Stable"
    "declining" -> "low" to "Declining"
    else -> null to "Not enough data"
}

/** How suitable a run (or part of it) is for judging durability. */
internal fun suitabilityChip(s: String?): Pair<String?, String> = when (s) {
    "good" -> "good" to "Suitable"
    "limited" -> "ok" to "Limited"
    "unsuitable" -> "low" to "Unsuitable"
    else -> null to "Too little data"
}

internal fun confidenceWord(c: String?): String? = when (c) {
    "low", "medium", "high" -> "${c.replaceFirstChar(Char::uppercase)} confidence"
    "insufficient" -> "Not enough evidence yet"
    else -> null
}

private fun lateRunChip(v: String?): Pair<String?, String>? = when (v) {
    "no_clear_fade" -> "good" to "No clear fade"
    "faster_finish" -> "good" to "Faster finish"
    "mild_slowing" -> "ok" to "Mild slowing"
    "meaningful_fade" -> "low" to "Meaningful fade"
    else -> null
}

private fun matchWord(m: String?): String? = when (m) {
    "high" -> "Close match"
    "moderate" -> "Moderate match"
    "low" -> "Loose match"
    "not_comparable" -> "Not comparable"
    else -> null
}

/** A sensor value as the watch would show it: whole numbers from 100, one decimal from 10, two below. */
private fun num(v: Double?): String {
    if (v == null) return "—"
    val s = when {
        abs(v) >= 100 -> "%.0f".format(v)
        abs(v) >= 10 -> "%.1f".format(v)
        else -> "%.2f".format(v)
    }
    return if (s.contains('.')) s.trimEnd('0').trimEnd('.') else s
}

private fun pct(v: Double?) = v?.let { "%.1f%%".format(it) } ?: "—"

/** A 1–100 score as a headline: the number out of 100, "Provisional" when partial, and its one-line summary. */
@Composable
internal fun ScoreHeadline(title: String, value: Double?, provisional: Boolean, summary: String?) {
    Text(title, style = MaterialTheme.typography.titleSmall)
    if (value != null) Row(verticalAlignment = Alignment.Bottom) {
        BigValue(value.roundToInt().toString(), style = MaterialTheme.typography.displaySmall.copy(fontWeight = FontWeight.Bold))
        Text("/100", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(start = 4.dp, bottom = 6.dp))
        if (provisional) { Spacer(Modifier.width(12.dp)); Column(Modifier.padding(bottom = 6.dp)) { VerdictChip("info", label = "Provisional") } }
    }
    summary?.let { Text(it, style = MaterialTheme.typography.bodyLarge) }
}

/** The run's durability as a 1–100 score with its one-line summary; tap for the whole assessment. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SessionDurabilityCard(sd: SessionDurability, decouplingShown: Boolean, units: Units) {
    var open by remember { mutableStateOf(false) }
    Tile(tint = Tint.BLUE, onClick = { open = true }, spacing = 6.dp) {
        ScoreHeadline("Session durability", sd.score?.value, sd.score?.provisional == true, sd.score?.summary ?: sd.say.firstOrNull())
        Text("Tap for the full assessment", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    if (open) ModalBottomSheet(onDismissRequest = { open = false }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.padding(horizontal = 16.dp).padding(bottom = 32.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            sd.score?.takeIf { it.parts.isNotEmpty() || it.why != null }?.let { sc ->
                Group(title = "How the score is made", tint = Tint.BLUE) {
                    sc.parts.forEach { p ->
                        row(p.title, supporting = listOfNotNull(p.detail, p.weight?.let { "weight ${(it * 100).roundToInt()}%" }).joinToString(" · ").ifEmpty { null },
                            trailing = { Text(p.score?.roundToInt()?.toString() ?: "—", style = MaterialTheme.typography.titleMedium) })
                    }
                    sc.why?.let { row("Provisional", supporting = it.replaceFirstChar(Char::uppercase) + ".") }
                }
            }
            SessionDurabilityDetail(sd, decouplingShown, units)
        }
    }
}

/** The run as a durability assessment: what it could and couldn't assess.
 *  [decouplingShown]: pace:HR and power:HR are already on the decoupling card, so they aren't repeated. */
@Composable
fun SessionDurabilityDetail(sd: SessionDurability, decouplingShown: Boolean, units: Units) {
    val cs = MaterialTheme.colorScheme
    var windows by remember { mutableStateOf(false) }
    Group(title = "Session durability", tint = Tint.BLUE) {
        val (sv, sl) = suitabilityChip(sd.suitability)
        row("Assessment suitability", supporting = listOfNotNull(sd.suitabilityWhy,
            sd.continuous?.let { if (it) "Continuous running" else "With stops" + (sd.stopsS?.takeIf { s -> s > 0 }?.let { s -> " (${Format.duration(s)})" } ?: "") })
            .joinToString(" · ").ifEmpty { null }, trailing = { VerdictChip(sv, label = sl) })
        if (sd.say.isNotEmpty()) custom {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) { sd.say.forEach { Text(it, style = MaterialTheme.typography.bodyMedium) } }
        }
        sd.aerobic?.let { a ->
            if (!a.available) row("Aerobic drift", supporting = "Not assessed: " + (a.why ?: "not enough data"))
            else {
                val (av, al) = suitabilityChip(a.suitability)
                row("Aerobic drift", supporting = listOfNotNull(
                    // Already on the decoupling card when it showed them
                    if (decouplingShown) null else listOfNotNull(a.paceHrPct?.let { "Pace:HR ${pct(it)}" }, a.powerHrPct?.let { "Power:HR ${pct(it)}" })
                        .joinToString(" · ").ifEmpty { null },
                    sd.eligibleS?.let { "Eligible duration ${Format.duration(it)}" },
                    a.perHourPct?.let { "About ${pct(it)} per hour (descriptive)" },
                    a.suitabilityWhy).joinToString("\n").ifEmpty { null }, trailing = { VerdictChip(av, label = al) })
                if (a.windows.isNotEmpty()) custom {
                    TextButton(onClick = { windows = !windows }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
                        Text(if (windows) "Hide fixed windows" else "Fixed windows from minute 10 (${a.windows.size})")
                    }
                    if (windows) a.windows.forEach { w ->
                        Text("Minutes ${w.fromMin?.roundToInt() ?: "—"}–${w.toMin?.roundToInt() ?: "—"}: " +
                            listOfNotNull("pace:HR ${pct(w.paceHrPct)}", w.powerHrPct?.let { "power:HR ${pct(it)}" }).joinToString(" · "),
                            style = MaterialTheme.typography.bodyMedium, color = cs.onSurfaceVariant)
                    }
                }
            }
        }
        sd.mechanical?.let { m ->
            if (!m.available) row("Mechanical stability", supporting = "Not assessed: " + (m.why ?: "not enough data"))
            else row("Mechanical stability", supporting = listOfNotNull(
                m.summary,
                // Said plainly: a stable cadence isn't a full mechanical assessment
                if (!m.comprehensive && m.summary?.contains("comprehensive", ignoreCase = true) != true)
                    "Not a comprehensive mechanical durability assessment." else null,
                m.metrics.joinToString("\n") { x ->
                    "${x.label ?: x.id}: ${num(x.early)} → ${num(x.late)}${x.unit?.let { " $it" } ?: ""}" +
                        (x.changePct?.let { " (%+.1f%%)".format(it) } ?: "") + (x.note?.let { " · $it" } ?: "")
                }.ifEmpty { null },
                if (m.metrics.any { !it.speedNormalised }) "Early and late values as recorded, not adjusted for speed." else null,
            ).joinToString("\n"), trailing = { VerdictChip("info", label = if (m.comprehensive) "Full" else "Partial") })
        }
        sd.lateRun?.let { l ->
            val chip = lateRunChip(l.verdict)
            if (!l.available) row("Late-run performance", supporting = "Not assessed: " + (l.why ?: "not enough data"))
            else row("Late-run performance", supporting = listOfNotNull(
                l.say ?: l.slowdownSPerKm?.let { "Hill-adjusted, the final 10 minutes were ${abs(it).roundToInt()} s/km ${if (it >= 0) "slower" else "faster"} than ${l.reference ?: "the start"}." },
                l.finishingKick?.takeIf { it.detected }?.let { k -> "Finishing kick detected" + (k.fadeExcludingKickPct?.let { " (fade before it ${pct(it)})" } ?: "") + "." },
            ).joinToString("\n").ifEmpty { null }, trailing = if (chip != null) ({ VerdictChip(chip.first, label = chip.second) }) else null)
        }
        sd.duration?.let { d ->
            val parts = listOfNotNull(d.continuousS?.let { "${Format.duration(it)} continuous" }, d.movingS?.let { "${Format.duration(it)} moving" },
                d.longestSteadyS?.let { "longest steady stretch ${Format.duration(it)}" })
            if (parts.isNotEmpty() || d.milestones.isNotEmpty())
                row("Demonstrated duration", supporting = parts.joinToString(" · ").replaceFirstChar(Char::uppercase).ifEmpty { null })
            d.milestones.forEach { ms -> row(ms.title, supporting = ms.value, overline = "Milestone") }
        }
        sd.athlete?.say?.let { row("You reported", supporting = it) }
    }
}

/** Endurance Progression on the Fitness page: the trend and its confidence, the index only when it exists, the four
 *  components and the latest milestone. Tap for the evidence. */
@Composable
fun EnduranceCard(e: Endurance, onOpen: () -> Unit) {
    Tile(tint = Tint.BLUE, onClick = onOpen, spacing = 6.dp) {
        ScoreHeadline("Endurance", e.index?.value, e.index?.provisional == true, e.index?.summary ?: e.statusSay)
        Text("Tap for the full explanation", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** The full Endurance Progression: trend and confidence, the index (or why there's none), each component with its
 *  evidence, milestones, the comparison run, the duration curve as a table, and what remains unknown. */
@Composable
fun EndurancePage(e: Endurance?, units: Units, onBack: () -> Unit) {
    val cs = MaterialTheme.colorScheme
    LaunchedEffect(Unit) { com.bennybar.runnersidekick.Analytics.track("endurance_opened") }
    DetailPage("Endurance progression", onBack) {
        if (e == null) {
            Text("Not loaded yet. Pull to refresh on Today, or this server doesn't calculate endurance yet.",
                style = MaterialTheme.typography.bodyMedium, color = cs.onSurfaceVariant, modifier = Modifier.padding(12.dp))
            return@DetailPage
        }
        Column(Modifier.padding(start = 12.dp, end = 12.dp, top = 12.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(if (e.trend != null && e.trend != "insufficient") trendChip(e.trend).second else "Not enough evidence yet",
                style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
            Text(listOfNotNull(confidenceWord(e.confidence), e.asOf?.let { "as of ${Format.shortDate(it)}" }).joinToString(" · "),
                style = MaterialTheme.typography.titleMedium)
            e.statusSay?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = cs.onSurfaceVariant) }
        }
        e.index?.let { ix ->
            Tile(tint = Tint.BLUE, spacing = 6.dp) {
                ScoreHeadline("Endurance score", ix.value, ix.provisional, ix.summary)
                if (ix.value != null) {
                    Text(listOfNotNull(confidenceWord(ix.confidence), ix.coveragePct?.let { "${it.roundToInt()}% of the components" }).joinToString(" · "),
                        style = MaterialTheme.typography.bodyMedium)
                    if (ix.provisional) ix.why?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                    Text("1–100; 50 is your own baseline, not other runners.", style = MaterialTheme.typography.bodySmall, color = cs.onSurfaceVariant)
                } else Text("Not calculated: " + (ix.why ?: "not enough evidence yet") + ".".takeIf { ix.why?.endsWith(".") != true }.orEmpty(),
                    style = MaterialTheme.typography.bodyMedium)
                if (ix.missing.isNotEmpty()) Text("Missing: " + ix.missing.joinToString(", ") { componentName(e, it) },
                    style = MaterialTheme.typography.bodySmall, color = cs.onSurfaceVariant)
            }
        }
        if (e.components.isNotEmpty()) Group(title = "Components", tint = Tint.BLUE) {
            e.components.forEach { c ->
                val (v, l) = trendChip(c.trend)
                row(c.title, supporting = listOfNotNull(c.evidence,
                    listOfNotNull(confidenceWord(c.confidence),
                        if (c.nRecent != null || c.nBaseline != null) "${c.nRecent ?: 0} recent, ${c.nBaseline ?: 0} baseline runs" else null,
                        c.device).joinToString(" · ").ifEmpty { null }).joinToString("\n").ifEmpty { null },
                    trailing = { VerdictChip(v, label = l) })
            }
        }
        if (e.milestones.isNotEmpty()) Group(title = "Milestones · achievements, not trends") {
            e.milestones.sortedByDescending { it.date ?: "" }.forEach { m ->
                row(m.title, supporting = listOfNotNull(m.value, m.date?.let { Format.shortDate(it) }).joinToString(" · ").ifEmpty { null })
            }
        }
        e.comparison?.let { c ->
            Group(title = "Comparison run") {
                custom {
                    c.say?.let { Text(it, style = MaterialTheme.typography.bodyLarge) }
                    matchWord(c.match)?.let { Text(it, style = MaterialTheme.typography.labelLarge, color = cs.onSurfaceVariant, modifier = Modifier.padding(top = 6.dp)) }
                    c.reasons.forEach { r ->
                        Row(Modifier.padding(top = 2.dp)) {
                            Text("•", color = cs.onSurfaceVariant); Spacer(Modifier.width(8.dp)); Text(r, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
                listOfNotNull(c.previous?.let { "Earlier" to it }, c.current?.let { "Latest" to it }).forEach { (label, p) ->
                    row(label + (p.date?.let { " · ${Format.shortDate(it)}" } ?: ""), supporting = listOfNotNull(
                        p.movingS?.let { Format.duration(it) }, p.paceSPerKm?.let { Format.pace(it, units) },
                        p.hr?.let { "${it.roundToInt()} bpm" }, p.powerW?.let { "${it.roundToInt()} W" }).joinToString(" · ").ifEmpty { "—" })
                }
            }
        }
        Group(title = "Duration curve · best steady efforts, as recorded") {
            if (e.curve.isEmpty()) row("No steady efforts recorded yet", supporting = "Nothing is extended beyond the runs you've done.")
            e.curve.forEach { p ->
                row(p.bucketMin?.let { "${it.roundToInt()} min" } ?: "—", supporting = listOfNotNull(
                    listOfNotNull(p.paceSPerKm?.let { Format.pace(it, units) }, p.hr?.let { "${it.roundToInt()} bpm" }, p.powerW?.let { "${it.roundToInt()} W" })
                        .joinToString(" · ").ifEmpty { "—" },
                    listOfNotNull(p.n?.let { "$it ${if (it == 1) "run" else "runs"}" }, p.device?.let { "power from $it" }, p.latest?.let { "latest ${Format.shortDate(it)}" },
                        confidenceWord(p.confidence)?.lowercase()).joinToString(" · ").ifEmpty { null }).joinToString("\n"))
            }
        }
        if (e.limitations.isNotEmpty()) Group(title = "What remains unknown") {
            custom {
                e.limitations.forEach { l ->
                    Row(Modifier.padding(vertical = 2.dp)) {
                        Text("•", color = cs.onSurfaceVariant); Spacer(Modifier.width(8.dp)); Text(l, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
    }
}

/** A component id ("mechanical") as its title on this report, else as the id reads. */
private fun componentName(e: Endurance, id: String) =
    e.components.firstOrNull { it.id == id }?.title ?: id.replace('_', ' ').replaceFirstChar(Char::uppercase)
