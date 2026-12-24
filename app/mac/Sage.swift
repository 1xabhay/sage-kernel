// Sage.app: a window on the voice's own page, a menu-bar icon, and the voice as this app's child process,
// so macOS asks for the microphone in Sage's name. Quitting the app stops the voice. Build: sh build.sh
import SwiftUI
import WebKit

/// The voice (`make talk` in SAGE_DIR, default ~/sage-kernel) and the address of the page it serves.
final class Voice: ObservableObject {
    @Published var page: URL?
    @Published var stopped = false
    private let child = Process()

    func start() {
        let env = ProcessInfo.processInfo.environment
        let home = NSHomeDirectory()
        let dir = env["SAGE_DIR"] ?? home + "/sage-kernel"
        var childEnv = env
        // An app opened from Finder has a bare PATH: add where uv and Homebrew live.
        childEnv["PATH"] = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        // The voice opens its page with Python's webbrowser, which honours BROWSER: echo prints the address
        // to the pipe instead of opening a browser. A line "window: <url>" is read the same way.
        childEnv["BROWSER"] = "/bin/echo"
        childEnv["PYTHONUNBUFFERED"] = "1"
        child.executableURL = URL(fileURLWithPath: "/usr/bin/make")
        child.arguments = ["-C", dir + "/devices/reachy-mini/apps/reachy_sage_voice", "talk"]
        child.environment = childEnv
        let out = Pipe()
        child.standardOutput = out
        out.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            FileHandle.standardOutput.write(data)  // the voice's own lines, for Console and a terminal
            for line in text.split(whereSeparator: \.isNewline) {
                let word = line.split(separator: " ").last.map(String.init) ?? ""
                if word.hasPrefix("http://127.0.0.1:"), let url = URL(string: word) {
                    DispatchQueue.main.async { if self?.page == nil { self?.page = url } }
                }
            }
        }
        child.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.stopped = true } }
        do { try child.run() } catch {
            FileHandle.standardError.write("sage: could not start the voice: \(error)\n".data(using: .utf8)!)
            stopped = true
        }
    }

    // ponytail: SIGTERM to make, which passes it to uv and uv to Python; a process group if one is left behind.
    func stop() { if child.isRunning { child.terminate(); child.waitUntilExit() } }
}

struct Web: NSViewRepresentable {
    let url: URL
    func makeNSView(context: Context) -> WKWebView { let view = WKWebView(); view.load(URLRequest(url: url)); return view }
    func updateNSView(_ view: WKWebView, context: Context) {}
}

final class Delegate: NSObject, NSApplicationDelegate {
    let voice = Voice()
    func applicationDidFinishLaunching(_ note: Notification) { voice.start() }
    func applicationWillTerminate(_ note: Notification) { voice.stop() }
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { false }
}

struct Page: View {
    @ObservedObject var voice: Voice
    var body: some View {
        if let url = voice.page {
            Web(url: url)
        } else {
            Text(voice.stopped ? "Sage's voice has stopped. Quit and open Sage again." : "Starting Sage…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

struct OpenButton: View {
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Button("Open Sage") { openWindow(id: "sage"); NSApp.activate(ignoringOtherApps: true) }
    }
}

@main struct SageApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    var body: some Scene {
        Window("Sage", id: "sage") { Page(voice: delegate.voice).frame(minWidth: 420, minHeight: 360) }
        MenuBarExtra("Sage", systemImage: "waveform") {
            OpenButton()
            Button("Quit Sage") { NSApp.terminate(nil) }.keyboardShortcut("q")
        }
    }
}
