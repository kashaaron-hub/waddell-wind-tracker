import SwiftUI

@main
struct WaddellWindApp: App {
    @State private var store = StatusStore()

    var body: some Scene {
        WindowGroup {
            ContentView(store: store)
        }
    }
}
