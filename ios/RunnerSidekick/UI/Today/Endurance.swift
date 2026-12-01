import SwiftUI

// Endurance: every number shown is the server's. Anything it couldn't assess says so (its "why"); nothing is filled in.

/// A trend as a chip: verdict colour and its word. "insufficient" (or none) reads as not enough evidence.
func trendChip(_ t: String?) -> (verdict: String?, label: String) {
    switch t {
    case "improving": ("good", "Improving")
    case "stable": ("ok", "Stable")
    case "declining": ("low", "Declining")
    default: (nil, "Not enough data")
    }
}

/// How suitable a run (or part of it) is for judging durability.
func suitabilityChip(_ s: String?) -> (verdict: String?, label: String) {
    switch s {
    case "good": ("good", "Suitable")
    case "limited": ("ok", "Limited")
    case "unsuitable": ("low", "Unsuitable")
    default: (nil, "Too little data")
    }
}

func confidenceWord(_ c: String?) -> String? {
    switch c {
    case "low", "medium", "high": "\(Fmt.capitalized(c!)) confidence"
    case "insufficient": "Not enough evidence yet"
    default: nil
    }
}

private func lateRunChip(_ v: String?) -> (verdict: String?, label: String)? {
    switch v {
    case "no_clear_fade": ("good", "No clear fade")
    case "faster_finish": ("good", "Faster finish")
    case "mild_slowing": ("ok", "Mild slowing")
    case "meaningful_fade": ("low", "Meaningful fade")
    default: nil
    }
}

private func matchWord(_ m: String?) -> String? {
    switch m {
    case "high": "Close match"
    case "moderate": "Moderate match"
    case "low": "Loose match"
    case "not_comparable": "Not comparable"
    default: nil
    }
}

/// A sensor value as the watch would show it: whole numbers from 100, one decimal from 10, two below.
private func num(_ v: Double?) -> String {
    guard let v else { return "—" }
    var s = String(format: abs(v) >= 100 ? "%.0f" : abs(v) >= 10 ? "%.1f" : "%.2f", v)
    if s.contains(".") { while s.hasSuffix("0") { s.removeLast() }; if s.hasSuffix(".") { s.removeLast() } }
    return s
}

private func pct(_ v: Double?) -> String { v.map { String(format: "%.1f%%", $0) } ?? "—" }

private func joined(_ parts: [String?], _ sep: String = " · ") -> String? {
    let p = parts.compactMap { $0 }.filter { !$0.isEmpty }
    return p.isEmpty ? nil : p.joined(separator: sep)
}

/// A 1–100 score as a headline: the number out of 100, "Provisional" when partial, and its one-line summary.
struct ScoreHeadline: View {
    var title: String
    var value: Double?
    var provisional: Bool
    var summary: String?
    var body: some View {
        Text(title).font(Typo.titleSmall)
        if let v = value {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                BigValue(value: Fmt.f0(v), font: Typo.displaySmall)
                Text("/100").font(Typo.titleMedium).foregroundStyle(Palette.onSurfaceVariant)
                if provisional { VerdictChip(verdict: "info", label: "Provisional").padding(.leading, 8) }
            }
        }
        if let s = summary { Text(s).font(Typo.bodyLarge) }
    }
}

/// The run's durability as a 1–100 score with its one-line summary; tap for the whole assessment.
struct SessionDurabilityCard: View {
    var sd: SessionDurability
    var decouplingShown: Bool
    @State private var open = false

    var body: some View {
        Tile(tint: .blue, spacing: 6, onTap: { open = true }) {
            ScoreHeadline(title: "Session durability", value: sd.score?.value, provisional: sd.score?.provisional ?? false,
                          summary: sd.score?.summary ?? sd.say.first)
            Text("Tap for the full assessment").font(Typo.labelMedium).foregroundStyle(Palette.onSurfaceVariant)
        }
        .foregroundStyle(Palette.onSurface)
        .sheet(isPresented: $open) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let sc = sd.score, !sc.parts.isEmpty || sc.why != nil {
                        CardGroup(title: "How the score is made", tint: .blue) {
                            ForEach(sc.parts, id: \.self) { p in
                                GroupRow(headline: p.title, supporting: joined([p.detail, p.weight.map { "weight \(Fmt.f0($0 * 100))%" }])) {
                                    Text(p.score.map { Fmt.f0($0) } ?? "—").font(Typo.titleMedium)
                                }
                            }
                            if let w = sc.why { GroupRow("Provisional", supporting: Fmt.capitalized(w) + ".") }
                        }
                    }
                    SessionDurabilityDetail(sd: sd, decouplingShown: decouplingShown)
                }
                .padding(16)
            }
            .presentationDragIndicator(.visible)
        }
    }
}

/// The run as a durability assessment: what it could and couldn't assess.
/// `decouplingShown`: pace:HR and power:HR are already on the decoupling card, so they aren't repeated.
struct SessionDurabilityDetail: View {
    var sd: SessionDurability
    var decouplingShown: Bool
    @State private var windows = false

    var body: some View {
        CardGroup(title: "Session durability", tint: .blue) {
            let suit = suitabilityChip(sd.suitability)
            GroupRow(headline: "Assessment suitability", supporting: joined([sd.suitabilityWhy, sd.continuous.map {
                $0 ? "Continuous running" : "With stops" + (sd.stopsS.flatMap { $0 > 0 ? " (\(Fmt.duration($0)))" : nil } ?? "")
            }])) { VerdictChip(verdict: suit.verdict, label: suit.label) }
            if !sd.say.isEmpty {
                GroupCustom { ForEach(sd.say, id: \.self) { Text($0).font(Typo.bodyMedium) } }
            }
            if let a = sd.aerobic {
                if !a.available {
                    GroupRow("Aerobic drift", supporting: "Not assessed: " + (a.why ?? "not enough data"))
                } else {
                    let s = suitabilityChip(a.suitability)
                    GroupRow(headline: "Aerobic drift", supporting: joined([
                        // Already on the decoupling card when it showed them
                        decouplingShown ? nil : joined([a.paceHrPct.map { "Pace:HR \(pct($0))" }, a.powerHrPct.map { "Power:HR \(pct($0))" }]),
                        sd.eligibleS.map { "Eligible duration \(Fmt.duration($0))" },
                        a.perHourPct.map { "About \(pct($0)) per hour (descriptive)" },
                        a.suitabilityWhy], "\n")) { VerdictChip(verdict: s.verdict, label: s.label) }
                    if !a.windows.isEmpty {
                        GroupCustom {
                            Button(windows ? "Hide fixed windows" : "Fixed windows from minute 10 (\(a.windows.count))") { windows.toggle() }
                                .font(Typo.labelLarge)
                            if windows {
                                ForEach(a.windows, id: \.self) { w in
                                    Text("Minutes \(w.fromMin.map { Fmt.f0($0) } ?? "—")–\(w.toMin.map { Fmt.f0($0) } ?? "—"): "
                                         + (joined(["pace:HR \(pct(w.paceHrPct))", w.powerHrPct.map { "power:HR \(pct($0))" }]) ?? ""))
                                        .font(Typo.bodyMedium).foregroundStyle(Palette.onSurfaceVariant)
                                }
                            }
                        }
                    }
                }
            }
            if let m = sd.mechanical {
                if !m.available {
                    GroupRow("Mechanical stability", supporting: "Not assessed: " + (m.why ?? "not enough data"))
                } else {
                    GroupRow(headline: "Mechanical stability", supporting: joined([
                        m.summary,
                        // Said plainly: a stable cadence isn't a full mechanical assessment
                        !m.comprehensive && m.summary?.localizedCaseInsensitiveContains("comprehensive") != true
                            ? "Not a comprehensive mechanical durability assessment." : nil,
                        joined(m.metrics.map { x in
                            "\(x.label ?? x.id): \(num(x.early)) → \(num(x.late))\(x.unit.map { " \($0)" } ?? "")"
                                + (x.changePct.map { String(format: " (%+.1f%%)", $0) } ?? "") + (x.note.map { " · \($0)" } ?? "")
                        }, "\n"),
                        m.metrics.contains { !$0.speedNormalised } ? "Early and late values as recorded, not adjusted for speed." : nil], "\n")) {
                        VerdictChip(verdict: "info", label: m.comprehensive ? "Full" : "Partial")
                    }
                }
            }
            if let l = sd.lateRun {
                if !l.available {
                    GroupRow("Late-run performance", supporting: "Not assessed: " + (l.why ?? "not enough data"))
                } else {
                    let text = joined([
                        l.say ?? l.slowdownSPerKm.map { "Hill-adjusted, the final 10 minutes were \(Fmt.f0(abs($0))) s/km \($0 >= 0 ? "slower" : "faster") than \(l.reference ?? "the start")." },
                        l.finishingKick.flatMap { $0.detected ? "Finishing kick detected" + ($0.fadeExcludingKickPct.map { " (fade before it \(pct($0)))" } ?? "") + "." : nil }], "\n")
                    if let c = lateRunChip(l.verdict) {
                        GroupRow(headline: "Late-run performance", supporting: text) { VerdictChip(verdict: c.verdict, label: c.label) }
                    } else {
                        GroupRow("Late-run performance", supporting: text)
                    }
                }
            }
            if let d = sd.duration {
                let parts = joined([d.continuousS.map { "\(Fmt.duration($0)) continuous" }, d.movingS.map { "\(Fmt.duration($0)) moving" },
                                    d.longestSteadyS.map { "longest steady stretch \(Fmt.duration($0))" }])
                if parts != nil || !d.milestones.isEmpty {
                    GroupRow("Demonstrated duration", supporting: parts.map { Fmt.capitalized($0) })
                }
                ForEach(d.milestones, id: \.self) { ms in GroupRow(ms.title, supporting: ms.value, overline: "Milestone") }
            }
            if let say = sd.athlete?.say { GroupRow("You reported", supporting: say) }
        }
    }
}

/// Endurance Progression on the Fitness page: the trend and its confidence, the index only when it exists, the four
/// components and the latest milestone. Tap for the evidence.
struct EnduranceCard: View {
    var e: Endurance
    var onOpen: () -> Void
    var body: some View {
        Tile(tint: .blue, spacing: 6, onTap: onOpen) {
            ScoreHeadline(title: "Endurance", value: e.index?.value, provisional: e.index?.provisional ?? false,
                          summary: e.index?.summary ?? e.statusSay)
            Text("Tap for the full explanation").font(Typo.labelMedium).foregroundStyle(Palette.onSurfaceVariant)
        }
        .foregroundStyle(Palette.onSurface)
    }
}

/// The full Endurance Progression: trend and confidence, the index (or why there's none), each component with its
/// evidence, milestones, the comparison run, the duration curve as a table, and what remains unknown.
struct EndurancePage: View {
    @Environment(Store.self) private var store

    var body: some View {
        let units = store.units
        DetailPage(title: "Endurance progression") {
            if let e = store.endurance?.value {
                VStack(alignment: .leading, spacing: 4) {
                    Text(e.trend != nil && e.trend != "insufficient" ? trendChip(e.trend).label : "Not enough evidence yet").font(Typo.headlineMedium)
                    if let l = joined([confidenceWord(e.confidence), e.asOf.map { "as of \(Fmt.shortDate($0))" }]) { Text(l).font(Typo.titleMedium) }
                    if let s = e.statusSay { Text(s).font(Typo.bodyMedium).foregroundStyle(Palette.onSurfaceVariant) }
                }
                .padding(.horizontal, 12).padding(.top, 12).padding(.bottom, 4)
                if let ix = e.index {
                    Tile(tint: .blue, spacing: 6) {
                        ScoreHeadline(title: "Endurance score", value: ix.value, provisional: ix.provisional, summary: ix.summary)
                        if ix.value != nil {
                            if let l = joined([confidenceWord(ix.confidence), ix.coveragePct.map { "\(Fmt.f0($0))% of the components" }]) {
                                Text(l).font(Typo.bodyMedium)
                            }
                            if ix.provisional, let w = ix.why { Text(w).font(Typo.bodyMedium) }
                            Text("1–100; 50 is your own baseline, not other runners.").font(Typo.bodySmall).foregroundStyle(Palette.onSurfaceVariant)
                        } else {
                            let why = ix.why ?? "not enough evidence yet"
                            Text("Not calculated: " + why + (why.hasSuffix(".") ? "" : ".")).font(Typo.bodyMedium)
                        }
                        if !ix.missing.isEmpty {
                            Text("Missing: " + ix.missing.map { id in e.components.first { $0.id == id }?.title ?? Fmt.capitalized(id.replacingOccurrences(of: "_", with: " ")) }
                                .joined(separator: ", ")).font(Typo.bodySmall).foregroundStyle(Palette.onSurfaceVariant)
                        }
                    }
                }
                if !e.components.isEmpty {
                    CardGroup(title: "Components", tint: .blue) {
                        ForEach(e.components) { c in
                            let t = trendChip(c.trend)
                            GroupRow(headline: c.title, supporting: joined([c.evidence, joined([confidenceWord(c.confidence),
                                c.nRecent != nil || c.nBaseline != nil ? "\(c.nRecent ?? 0) recent, \(c.nBaseline ?? 0) baseline runs" : nil, c.device])], "\n")) {
                                VerdictChip(verdict: t.verdict, label: t.label)
                            }
                        }
                    }
                }
                if !e.milestones.isEmpty {
                    CardGroup(title: "Milestones · achievements, not trends") {
                        ForEach(e.milestones.sorted { ($0.date ?? "") > ($1.date ?? "") }, id: \.self) { m in
                            GroupRow(m.title, supporting: joined([m.value, m.date.map { Fmt.shortDate($0) }]))
                        }
                    }
                }
                if let c = e.comparison {
                    CardGroup(title: "Comparison run") {
                        GroupCustom {
                            if let s = c.say { Text(s).font(Typo.bodyLarge) }
                            if let m = matchWord(c.match) { Text(m).font(Typo.labelLarge).foregroundStyle(Palette.onSurfaceVariant) }
                            ForEach(c.reasons, id: \.self) { Bullet(text: $0) }
                        }
                        ForEach(Array([("Earlier", c.previous), ("Latest", c.current)].enumerated()), id: \.offset) { _, pair in
                            if let p = pair.1 {
                                GroupRow(pair.0 + (p.date.map { " · \(Fmt.shortDate($0))" } ?? ""), supporting: joined([
                                    p.movingS.map { Fmt.duration($0) }, p.paceSPerKm.map { Fmt.pace($0, units) },
                                    p.hr.map { "\(Fmt.f0($0)) bpm" }, p.powerW.map { "\(Fmt.f0($0)) W" }]) ?? "—")
                            }
                        }
                    }
                }
                CardGroup(title: "Duration curve · best steady efforts, as recorded") {
                    if e.curve.isEmpty {
                        GroupRow("No steady efforts recorded yet", supporting: "Nothing is extended beyond the runs you've done.")
                    }
                    ForEach(e.curve, id: \.self) { p in
                        GroupRow(p.bucketMin.map { "\(Fmt.f0($0)) min" } ?? "—", supporting: joined([
                            joined([p.paceSPerKm.map { Fmt.pace($0, units) }, p.hr.map { "\(Fmt.f0($0)) bpm" }, p.powerW.map { "\(Fmt.f0($0)) W" }]) ?? "—",
                            joined([p.n.map { "\($0) \($0 == 1 ? "run" : "runs")" }, p.device.map { "power from \($0)" }, p.latest.map { "latest \(Fmt.shortDate($0))" },
                                    confidenceWord(p.confidence)?.lowercased()])], "\n"))
                    }
                }
                if !e.limitations.isEmpty {
                    CardGroup(title: "What remains unknown") {
                        GroupCustom { ForEach(e.limitations, id: \.self) { Bullet(text: $0) } }
                    }
                }
            } else {
                Text("Not loaded yet. Pull to refresh on Today, or this server doesn't calculate endurance yet.")
                    .font(Typo.bodyMedium).foregroundStyle(Palette.onSurfaceVariant).padding(12)
            }
        }
        .onAppear { Analytics.track("endurance_opened") }
    }
}
