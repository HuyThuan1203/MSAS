import SwiftUI
import MSASCore

@main
struct MSASApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .preferredColorScheme(.dark)     // dark chrome only; the chart palette is fixed
                .task { model.bootstrap() }
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    // APNs: BLOCKED without Apple credentials. registerForRemoteNotifications() is intentionally
    // NOT called and the Push capability is not enabled. TODO(owner): enable the capability, call
    // register, and forward the token through PushRegistrar once a server endpoint exists.
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { try? await NoopPushRegistrar().register(deviceToken: deviceToken) }
    }
}

struct RootView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        TabView(selection: $model.tab) {
            ChartScreen().tabItem { Label(model.t("chart"), systemImage: "chart.bar.xaxis") }.tag(AppModel.Tab.chart)
            WatchlistView().tabItem { Label(model.t("watchlist"), systemImage: "list.bullet") }.tag(AppModel.Tab.watchlist)
            AlertsView().tabItem { Label(model.t("alerts"), systemImage: "bell") }.tag(AppModel.Tab.alerts)
            SettingsView().tabItem { Label(model.t("settings"), systemImage: "gearshape") }.tag(AppModel.Tab.settings)
        }
    }
}
