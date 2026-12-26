// Sage.app: a window on the voice's own page, a menu-bar icon, and the voice as this app's child process,
// so macOS asks for the microphone in Sage's name. Quitting the app stops the voice. Build: sh build.sh
import SwiftUI
import WebKit

/// How the voice is started: a fixed folder in the real home, make by its absolute path, and an environment
/// built from an allowlist. Nothing in the app's own environment chooses what runs: the app holds the microphone.
struct Launch: Equatable {
    var executable: String, arguments: [String], environment: [String: String], folder: String

    init(home: String, environment env: [String: String]) {
        folder = home + "/sage-kernel/devices/reachy-mini/apps/reachy_sage_voice"
        executable = "/usr/bin/make"
        arguments = ["-C", folder, "talk"]
        environment = [
            "PATH": home + "/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": home,
            "LANG": env["LANG"] ?? "en_US.UTF-8",
            // Python's webbrowser honours BROWSER: echo prints the page address to the pipe, no browser opens.
            "BROWSER": "/bin/echo",
            "PYTHONUNBUFFERED": "1",
        ]
    }
}

/// The home folder from the user database, not from $HOME.
func realHome() -> String { String(cString: getpwuid(getuid())!.pointee.pw_dir) }

/// A folder that exists and belongs to this user.
func ownFolder(_ path: String) -> Bool {
    var isDir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue,
          let owner = try? FileManager.default.attributesOfItem(atPath: path)[.ownerAccountID] as? NSNumber
    else { return false }
    return owner.uint32Value == getuid()
}

/// Complete lines from the voice: the page address, if a line holds it, and the other lines, to pass on.
/// The address line itself is never passed on: the address is the page's secret.
func sortLines(_ lines: [Substring]) -> (page: URL?, passed: [Substring]) {
    var page: URL?
    var passed: [Substring] = []
    for line in lines {
        let word = line.split(separator: " ").last.map(String.init) ?? ""
        if word.hasPrefix("http://127.0.0.1:"), let url = URL(string: word) { page = page ?? url } else { passed.append(line) }
    }
    return (page, passed)
}

/// The voice and the address of the page it serves.
final class Voice: ObservableObject {
    @Published var page: URL?
    @Published var stopped = false
    private let child = Process()
    private var partial = Data()

    func start() {
        let launch = Launch(home: realHome(), environment: ProcessInfo.processInfo.environment)
        guard ownFolder(launch.folder) else {
            FileHandle.standardError.write("sage: no voice folder of yours at \(launch.folder)\n".data(using: .utf8)!)
            stopped = true
            return
        }
        child.executableURL = URL(fileURLWithPath: launch.executable)
        child.arguments = launch.arguments
        child.environment = launch.environment
        let out = Pipe()
        child.standardOutput = out
        out.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard let self, !data.isEmpty else { return }
            // Only whole lines are sorted, so an address split across two reads never leaks in part.
            self.partial.append(data)
            guard let cut = self.partial.lastIndex(of: UInt8(ascii: "\n")) else { return }
            let text = String(decoding: self.partial[...cut], as: UTF8.self)
            self.partial = Data(self.partial[(cut + 1)...])
            let (page, passed) = sortLines(text.split(whereSeparator: \.isNewline))
            for line in passed { FileHandle.standardOutput.write((line + "\n").data(using: .utf8)!) }
            if let page { DispatchQueue.main.async { if self.page == nil { self.page = page } } }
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

#if !SELFTEST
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
#endif
