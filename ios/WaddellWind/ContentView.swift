import SwiftUI

struct ContentView: View {
    let store: StatusStore

    var body: some View {
        NavigationStack {
            ScrollView {
                if let s = store.status {
                    VStack(spacing: 14) {
                        StatusBanner(status: s, stale: store.isStale, error: store.error)
                        GradientCard(g: s.gradient)
                        BuoyCard(b: s.buoy)
                        InversionCard(i: s.inversion)
                        EddyCard(e: s.eddy)
                        if !s.missingSources.isEmpty {
                            Label("No data: \(s.missingSources.joined(separator: ", "))",
                                  systemImage: "exclamationmark.triangle")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    .padding()
                } else if store.isLoading {
                    ProgressView().padding(.top, 120)
                } else {
                    ContentUnavailableView("No data yet", systemImage: "wind",
                                           description: Text(store.error ?? "Pull to refresh"))
                }
            }
            .refreshable { await store.refresh() }
            .navigationTitle("Waddell")
            .background(Color(.systemGroupedBackground))
        }
        .task { await store.autoRefresh() }
    }
}

// MARK: - Banner

struct StatusBanner: View {
    let status: WindStatus
    let stale: Bool
    let error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Circle().fill(status.status.color).frame(width: 18, height: 18)
                Text(status.headline).font(.title.bold())
                Spacer()
            }
            ForEach(status.reasons, id: \.self) { Text("• \($0)").font(.subheadline) }
            HStack(spacing: 4) {
                Text("Updated \(status.generatedAt, style: .relative) ago")
                if stale { Text("· stale").bold().foregroundStyle(.orange) }
            }
            .font(.caption).foregroundStyle(.secondary)
            if let error { Text(error).font(.caption).foregroundStyle(.red) }
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(status.status.color.opacity(0.18), in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(status.status.color, lineWidth: 2))
    }
}

// MARK: - Metric cards

struct Card<Content: View>: View {
    let title: String
    let icon: String
    let ok: Bool?
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(title, systemImage: icon).font(.headline)
                Spacer()
                if let ok {
                    Image(systemName: ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .foregroundStyle(ok ? Color.green : Color.secondary)
                }
            }
            content
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.background, in: RoundedRectangle(cornerRadius: 16))
    }
}

struct BigNumber: View {
    let value: String
    let unit: String
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            Text(value).font(.system(size: 44, weight: .semibold, design: .rounded)).monospacedDigit()
            Text(unit).font(.title3).foregroundStyle(.secondary)
        }
    }
}

struct GradientCard: View {
    let g: WindStatus.Gradient
    var body: some View {
        Card(title: "SFO − SAC gradient", icon: "gauge.with.dots.needle.50percent", ok: g.met) {
            BigNumber(value: fmt(g.deltaMb, 2), unit: "mb")
            ProgressView(value: min(max(g.deltaMb ?? 0, 0), g.thresholdMb * 1.5), total: g.thresholdMb * 1.5)
                .tint(g.met ? .green : .orange)
            Text("Trigger ≥ \(fmt(g.thresholdMb)) mb · SFO \(fmt(g.sfoMb)) · SAC \(fmt(g.sacMb))")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct BuoyCard: View {
    let b: WindStatus.Buoy
    var body: some View {
        Card(title: "Buoy 46012 · Pigeon Pt", icon: "wind", ok: b.met) {
            HStack(spacing: 20) {
                VStack(alignment: .leading) {
                    BigNumber(value: fmt(b.speedKt), unit: "kt")
                    Text("Gust \(fmt(b.gustKt)) kt").font(.subheadline)
                    if let t = b.trendKt {
                        Label("\(t >= 0 ? "+" : "")\(fmt(t)) kt / hr",
                              systemImage: t >= 0 ? "arrow.up.right" : "arrow.down.right")
                            .font(.subheadline).foregroundStyle(t >= 0 ? .green : .orange)
                    }
                }
                Spacer()
                CompassView(direction: b.directionDeg, range: b.dirRange)
                    .frame(width: 110, height: 110)
            }
            Text("Target ≥ \(fmt(b.thresholdKt)) kt from \(b.dirRange.first ?? 0)–\(b.dirRange.last ?? 0)°")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct InversionCard: View {
    let i: WindStatus.Inversion
    var body: some View {
        Card(title: "Inversion / marine layer", icon: "cloud.fog", ok: i.present) {
            BigNumber(value: i.deltaF.map { ($0 > 0 ? "+" : "") + fmt($0) } ?? "—", unit: "°F")
            Text("\(i.mountainStation) \(fmt(i.mountainTempF))°  vs  \(i.coastStation ?? "coast") \(fmt(i.coastTempF))°")
                .font(.subheadline)
            Text(i.present ? "Warm air aloft — marine layer capped" : "No meaningful inversion")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct EddyCard: View {
    let e: WindStatus.Eddy
    var body: some View {
        // ok = "no eddy" is the good state
        Card(title: "Santa Cruz eddy", icon: "tornado", ok: !e.detected) {
            ForEach(e.stations) { s in
                HStack {
                    Text(s.id).font(.subheadline.monospaced())
                    Spacer()
                    Text("\(fmt(s.speedKt)) kt \(compassPoint(s.directionDeg))").monospacedDigit()
                    Image(systemName: s.southerly ? "exclamationmark.triangle.fill" : "checkmark")
                        .foregroundStyle(s.southerly ? Color.red : Color.secondary)
                }
            }
        }
    }
}

// MARK: - Compass

struct CompassView: View {
    let direction: Int?
    let range: [Int]

    var body: some View {
        GeometryReader { geo in
            let r = min(geo.size.width, geo.size.height) / 2
            ZStack {
                Circle().stroke(.quaternary, lineWidth: 2)
                // Good-wind sector (compass degrees: 0 = N, clockwise; SwiftUI 0° = east)
                if range.count == 2 {
                    Path { p in
                        p.move(to: CGPoint(x: r, y: r))
                        p.addArc(center: CGPoint(x: r, y: r), radius: r,
                                 startAngle: .degrees(Double(range[0]) - 90),
                                 endAngle: .degrees(Double(range[1]) - 90), clockwise: false)
                    }
                    .fill(.green.opacity(0.25))
                }
                ForEach(0..<4, id: \.self) { i in
                    let a = Double(i) * .pi / 2
                    Text(["N", "E", "S", "W"][i]).font(.caption2).foregroundStyle(.secondary)
                        .position(x: r + sin(a) * (r - 9), y: r - cos(a) * (r - 9))
                }
                if let direction {
                    // Arrow points where the wind is blowing TO (from = direction)
                    Image(systemName: "arrow.down")
                        .font(.system(size: r * 0.9, weight: .bold))
                        .rotationEffect(.degrees(Double(direction)))
                    Text(compassPoint(direction)).font(.caption.bold())
                        .padding(3).background(.background, in: Capsule())
                }
            }
            .frame(width: 2 * r, height: 2 * r)
        }
    }
}

#Preview {
    ContentView(store: StatusStore(preview: .sample))
}
