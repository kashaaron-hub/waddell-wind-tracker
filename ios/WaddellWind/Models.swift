import Foundation
import SwiftUI

/// Mirrors backend/waddell/engine.py → build_status(). Decoded with .convertFromSnakeCase.
struct WindStatus: Codable, Equatable {
    let generatedAt: Date
    let status: Flag
    let headline: String
    let reasons: [String]
    let gradient: Gradient
    let buoy: Buoy
    let inversion: Inversion
    let eddy: Eddy
    let missingSources: [String]

    enum Flag: String, Codable {
        case green, orange, red
        var color: Color {
            switch self {
            case .green: .green
            case .orange: .orange
            case .red: .red
            }
        }
    }

    struct Gradient: Codable, Equatable {
        let sfoMb: Double?
        let sacMb: Double?
        let deltaMb: Double?
        let thresholdMb: Double
        let met: Bool
        let observedAt: Date?
    }

    struct Buoy: Codable, Equatable {
        let speedKt: Double?
        let gustKt: Double?
        let directionDeg: Int?
        let trendKt: Double?
        let thresholdKt: Double
        let dirRange: [Int]
        let met: Bool
        let observedAt: Date?
    }

    struct Inversion: Codable, Equatable {
        let coastStation: String?
        let coastTempF: Double?
        let mountainStation: String
        let mountainTempF: Double?
        let deltaF: Double?
        let present: Bool
    }

    struct Eddy: Codable, Equatable {
        let detected: Bool
        let stations: [Station]
        struct Station: Codable, Equatable, Identifiable {
            let id: String
            let directionDeg: Int?
            let speedKt: Double?
            let southerly: Bool
        }
    }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        d.dateDecodingStrategy = .iso8601
        return d
    }()
}

extension WindStatus {
    /// Bundled sample for SwiftUI previews (add sample_status.json to the target).
    static var sample: WindStatus {
        let url = Bundle.main.url(forResource: "sample_status", withExtension: "json")!
        return try! decoder.decode(WindStatus.self, from: Data(contentsOf: url))
    }
}

/// 300° → "WNW"
func compassPoint(_ deg: Int?) -> String {
    guard let deg else { return "—" }
    let pts = ["N","NNE","NE","ENE","E","ESE","SE","SSE","S","SSW","SW","WSW","W","WNW","NW","NNW"]
    return pts[Int((Double(deg) / 22.5).rounded()) % 16]
}

func fmt(_ v: Double?, _ digits: Int = 1) -> String {
    guard let v else { return "—" }
    return v.formatted(.number.precision(.fractionLength(digits)))
}
