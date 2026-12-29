// Night Shift.app: a window on the local page that ui.py serves. The work itself is all in nightshift.py.
import SwiftUI
import UserNotifications
import WebKit

let page = URL(string: "http://localhost:4774")!

/// Runs nightshift.py as a child, so macOS asks for folder access in Night Shift's name rather than python3's.
func start(_ command: [String]) -> pid_t {
    let script = Bundle.main.resourceURL!.appendingPathComponent("nightshift.py").path
    let args = (["/usr/bin/python3", script] + command).map { strdup($0) } + [nil]
    var pid: pid_t = 0
    let error = posix_spawn(&pid, args[0], nil, nil, args, environ)
    guard error == 0 else { fatalError("couldn't start python3: \(String(cString: strerror(error)))") }
    return pid
}

@main
enum Main {
    static func main() {
        // launchd runs this same binary as `NightShift tick` and `NightShift serve`.
        let command = Array(CommandLine.arguments.dropFirst())
        guard let first = command.first, !first.hasPrefix("-") else { return NightShiftApp.main() }
        if first == "notify" { exit(Permissions.notify(command.dropFirst().joined(separator: " ")) ? 0 : 1) }
        var status: Int32 = 0
        waitpid(start(command), &status, 0)
        exit(status == 0 ? 0 : 1)
    }
}

struct NightShiftApp: App {
    @NSApplicationDelegateAdaptor private var delegate: Delegate

    var body: some Scene {
        Window("Night Shift", id: "main") {
            WebPage(view: delegate.web).frame(minWidth: 380, minHeight: 480)
        }
        .defaultSize(width: 1120, height: 820)
        .commands {
            CommandGroup(before: .toolbar) {
                Button("Reload") { delegate.web.load(URLRequest(url: page)) }.keyboardShortcut("r")
            }
        }
    }
}

struct WebPage: NSViewRepresentable {
    let view: WKWebView
    func makeNSView(context: Context) -> WKWebView { view }
    func updateNSView(_ view: WKWebView, context: Context) {}
}

final class Delegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    let web = WKWebView()
    private let permissions = Permissions()

    func applicationDidFinishLaunching(_ notification: Notification) {
        // With the schedule on, launchd already serves the page; this copy then just waits its turn.
        // It stops by itself when the app is gone.
        _ = start(["serve"])
        UNUserNotificationCenter.current().delegate = permissions
        web.configuration.userContentController.addScriptMessageHandler(permissions, contentWorld: .page, name: "permissions")
        web.navigationDelegate = self
        web.uiDelegate = self
        web.underPageBackgroundColor = .windowBackgroundColor
        web.load(URLRequest(url: page))
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    // The server needs a moment to start, so keep trying until it answers.
    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard (error as? URLError)?.code != .cancelled else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { web.load(URLRequest(url: page)) }
    }

    // Links to GitHub open in the browser.
    func webView(_ web: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, url.scheme == "https" { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        action.targetFrame == nil || action.request.url?.host == page.host ? .allow : .cancel
    }
}
