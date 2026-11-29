import Foundation
import Observation

enum AppConfig {
    /// GitHub-published JSON (default). Swap for your Render/Fly URL + "/status" if you host api.py.
    /// Contains no secrets — the Synoptic/Telegram tokens live only in GitHub Actions secrets.
    static let statusURL = URL(string: "https://raw.githubusercontent.com/OWNER/REPO/status/status.json")!
    static let staleAfter: TimeInterval = 45 * 60
}

@MainActor
@Observable
final class StatusStore {
    private(set) var status: WindStatus?
    private(set) var error: String?
    private(set) var isLoading = false

    private let cacheURL = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("last_status.json")

    init(preview: WindStatus? = nil) {
        status = preview ?? (try? Data(contentsOf: cacheURL)).flatMap { try? WindStatus.decoder.decode(WindStatus.self, from: $0) }
    }

    var isStale: Bool {
        guard let s = status else { return true }
        return Date().timeIntervalSince(s.generatedAt) > AppConfig.staleAfter
    }

    func refresh() async {
        isLoading = true
        defer { isLoading = false }
        do {
            var req = URLRequest(url: AppConfig.statusURL, cachePolicy: .reloadIgnoringLocalCacheData)
            req.timeoutInterval = 15
            let (data, resp) = try await URLSession.shared.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
            status = try WindStatus.decoder.decode(WindStatus.self, from: data)
            try? data.write(to: cacheURL)          // last good reading for offline/at-the-beach use
            error = nil
        } catch {
            self.error = "Couldn't update — showing last reading"
        }
    }

    /// Poll while the app is on screen.
    func autoRefresh(every seconds: UInt64 = 300) async {
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(nanoseconds: seconds * 1_000_000_000)
        }
    }
}
