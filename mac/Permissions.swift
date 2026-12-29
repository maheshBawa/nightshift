// What macOS has to allow, shown as switches in the page's settings, so it's settled before the night and not during it.
// An app can't grant itself anything: a switch brings up macOS's own question, or System Settings once that's been answered.
import ServiceManagement
import UserNotifications
import WebKit

@MainActor
final class Permissions: NSObject, WKScriptMessageHandlerWithReply, UNUserNotificationCenterDelegate {
    private let center = UNUserNotificationCenter.current()
    private let schedule = URL(fileURLWithPath: NSHomeDirectory() + "/Library/LaunchAgents/com.revocare.nightshift.plist")

    /// The page sends ["check", repo paths…] or ["allow", id, repo paths…]. The answer is [[id, "on" | "off" | "ask"]…].
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) async -> (Any?, String?) {
        let from = message.frameInfo
        guard let body = message.body as? [String], let action = body.first, from.isMainFrame,
              from.securityOrigin.host == page.host, from.securityOrigin.port == page.port else { return (nil, "Not allowed.") }
        var paths = Array(body.dropFirst())
        if action == "allow", !paths.isEmpty {
            let id = paths.removeFirst()
            await allow(id, folders: guarded(paths))
        }
        return (await states(guarded(paths)), nil)
    }

    /// The folders macOS guards that these paths are in.
    func guarded(_ paths: [String]) -> [String] {
        let known = ["Desktop", "Documents", "Downloads"].map { NSHomeDirectory() + "/" + $0 }
        let volumes = paths.filter { $0.hasPrefix("/Volumes/") }.map { $0.split(separator: "/").prefix(2).reduce("") { $0 + "/" + $1 } }
        return known.filter { folder in paths.contains { $0.hasPrefix(folder + "/") } } + Set(volumes).sorted()
    }

    func states(_ folders: [String]) async -> [[String]] {
        var all: [[String]] = []
        for folder in folders {
            // Looking inside is the only way to find out, and the first look brings up the question. So that waits for the switch.
            all.append([folder, !asked(folder) ? "ask" : await readable(folder) ? "on" : "off"])
        }
        switch await center.notificationSettings().authorizationStatus {
        case .notDetermined: all.append(["notifications", "ask"])
        case .denied: all.append(["notifications", "off"])
        default: all.append(["notifications", "on"])
        }
        switch SMAppService.statusForLegacyPlist(at: schedule) {
        case .enabled: all.append(["background", "on"])
        case .requiresApproval: all.append(["background", "off"])
        default: break  // the schedule isn't on yet
        }
        return all
    }

    private func allow(_ id: String, folders: [String]) async {
        if id == "background" {
            SMAppService.openSystemSettingsLoginItems()
        } else if id == "notifications" {
            if await center.notificationSettings().authorizationStatus != .notDetermined {
                settings("com.apple.Notifications-Settings.extension?id=\(Bundle.main.bundleIdentifier ?? "")")
            } else if (try? await center.requestAuthorization(options: [.alert, .sound])) == true {
                // Sent the way the morning summary is, so you see that it works.
                _ = try? Process.run(Bundle.main.executableURL!, arguments: ["notify", "This is where you'll hear how the night went."])
            }
        } else if folders.contains(id) {
            if asked(id) { return settings("com.apple.preference.security?Privacy_FilesAndFolders") }
            _ = await readable(id)
            UserDefaults.standard.set(true, forKey: "asked " + id)
        }
    }

    private func asked(_ folder: String) -> Bool { UserDefaults.standard.bool(forKey: "asked " + folder) }

    /// Off the main thread, because it waits for your answer the first time.
    private func readable(_ folder: String) async -> Bool {
        await Task.detached { (try? FileManager.default.contentsOfDirectory(atPath: folder)) != nil }.value
    }

    private func settings(_ pane: String) { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:" + pane)!) }

    /// Show notifications while the app is in front, too.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions { [.banner, .list] }

    /// `NightShift notify <text>`, which the runner uses for the morning summary.
    nonisolated static func notify(_ text: String) -> Bool {
        let content = UNMutableNotificationContent(), done = DispatchSemaphore(value: 0)
        content.title = "Night Shift"
        content.body = text
        var sent = false
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) {
            sent = $0 == nil
            done.signal()
        }
        return done.wait(timeout: .now() + 10) == .success && sent
    }
}
