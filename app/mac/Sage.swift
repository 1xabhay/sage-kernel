// Sage.app: a window on the voice's own page, a menu-bar icon, and the voice as this app's child process,
// so macOS asks for the microphone in Sage's name. Quitting the app stops the voice. Build: sh build.sh
import AVFoundation
import SwiftUI
import WebKit

/// How the voice is started: a fixed folder in the real home, make by its absolute path, and an environment
/// built from an allowlist. Nothing in the app's own environment chooses what runs: the app holds the microphone.
struct Launch: Equatable {
    var executable: String, arguments: [String], environment: [String: String], folder: String

    private let home: String

    init(home: String, environment env: [String: String]) {
        self.home = home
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

    /// The program that does what a button says, word by word; nil when the button runs none.
    func command(for action: Action) -> [String]? {
        switch action {
        case .restart, .microphone: return nil
        case .startParts: return ["/usr/bin/make", "-C", home + "/sage-kernel", "sage-up"]
        case .startOllama: return ["/bin/sh", "-c", "open -a Ollama 2>/dev/null || brew services start ollama"]
        case .pull(let model): return ["/usr/bin/env", "ollama", "pull", model]
        }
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
/// The address line itself is never passed on: the address is the page's secret. The page's line is a bare address;
/// one at the end of another line (an error's) is not the page.
func sortLines(_ lines: [Substring]) -> (page: URL?, passed: [Substring]) {
    var page: URL?
    var passed: [Substring] = []
    for line in lines {
        let word = line.split(separator: " ").last.map(String.init) ?? ""
        if word.hasPrefix("http://127.0.0.1:"), let url = URL(string: word) {
            if word == line { page = page ?? url }
        } else { passed.append(line) }
    }
    return (page, passed)
}

/// What a button does about a trouble.
enum Action: Equatable {
    case restart, startParts, startOllama, pull(String), microphone

    var title: String {
        switch self {
        case .restart, .startParts: return "Start Sage"
        case .startOllama: return "Start Ollama"
        case .pull: return "Download it"
        case .microphone: return "Open settings"
        }
    }

    /// Shown while its program runs.
    var doing: String {
        switch self {
        case .pull: return "Downloading the language model. This can take a while."
        default: return "Starting Sage. This can take a few minutes."
        }
    }
}

/// What is wrong, what helps, and the button that does it. Who opened an app has no command line: a trouble never
/// sends them to one. `log`: the log may say more.
struct Trouble: Equatable { var cause: String, fix: String, action: Action?, log = false }

let logPath = "~/Library/Logs/reachy-sage/app.log"
let micRefused = Trouble(cause: "Sage is not allowed to use the microphone.",
    fix: "Turn on Sage in the microphone settings, then quit Sage and open it again.", action: .microphone)
let repairFailed = Trouble(cause: "That did not work.", fix: "Check your internet connection, then try again.", action: .restart)

/// Sage's parts did not start. Colima is Sage's to start; another Docker is the person's own app.
func partsFailed(docker: String) -> Trouble {
    Trouble(cause: "Sage could not start all its parts.",
            fix: docker.contains("colima") ? "Try again. If it fails again, restart your Mac and open Sage."
                                           : "Open Docker, wait one minute, then try again.", action: .startParts)
}

/// What app.log may keep of one line from the voice, or nil: where a warning or an error came from, never its message
/// (Pipecat's hold the text it could not speak), or the names of the services that do not answer. Any other line may
/// be speech: a reply's second line, a traceback.
func logLine(_ line: String) -> String? {
    if line.hasPrefix(unreachableMark) {
        let names = ["KERNEL", "STT", "TTS"].map { "SAGE_VOICE_\($0)_URL" }.filter { line.contains($0) }
        return names.isEmpty ? nil : "cannot reach " + names.joined(separator: ", ")
    }
    let level = "(WARNING|ERROR|CRITICAL)", from = "(pipecat|reachy_sage_voice|reachy_mini|sage_device)(\\.\\w+)*"
    let record = "^(\\d{4}-\\d\\d-\\d\\d \\d\\d:\\d\\d:\\d\\d\\.\\d{3} \\| \(level) *\\| \(from):[\\w<>.]+:\\d+(?= - )|\(level):\(from)(?=:))"
    return line.range(of: record, options: .regularExpression).map { String(line[$0]) }
}
private let unreachableMark = "cannot reach SAGE_VOICE_"

/// Why the voice ended, from its exit status and its own last lines ("cannot reach SAGE_VOICE_..."). Only what was
/// seen is said: with none of it, the cause is unknown.
func whyStopped(status: Int32, lines: [String], micDenied: Bool) -> Trouble {
    if status == 0 { return Trouble(cause: "Sage has stopped.", fix: "It is not listening now.", action: .restart) }
    if lines.contains(where: { $0.hasPrefix(unreachableMark) }) {
        return Trouble(cause: "A part of Sage is not running.", fix: "Sage can start it for you. It can take a few minutes.",
                       action: .startParts)
    }
    if micDenied { return micRefused }
    return Trouble(cause: "Sage has stopped, and the cause is unknown.", fix: "Start it again. If it stops again, look in the log.",
                   action: .restart, log: true)
}

/// Why a voice that runs gets no answer, or nil. `refused`: nothing listens at Ollama's port. `models`: what Ollama
/// has, nil when it did not say.
func whyNoAnswer(micDenied: Bool, refused: Bool, models: [String]?, model: String) -> Trouble? {
    if micDenied { return micRefused }
    if refused {
        return Trouble(cause: "Ollama is not running, so Sage cannot answer.", fix: "Sage can start it for you.", action: .startOllama)
    }
    let full = (model.contains(":") ? model : model + ":latest").lowercased()
    guard let models, !models.contains(where: { $0.lowercased() == full }) else { return nil }
    return Trouble(cause: "The language model \(model) is missing, so Sage cannot answer.",
                   fix: "It is a download of a few gigabytes.", action: .pull(model))
}

/// NAME=value from a settings file's text; nil when it is not there or empty.
func setting(_ name: String, in text: String) -> String? {
    for line in text.split(whereSeparator: \.isNewline) {
        let parts = line.split(separator: "=", maxSplits: 1)
        guard parts.count == 2, parts[0].trimmingCharacters(in: .whitespaces) == name else { continue }
        let value = parts[1].trimmingCharacters(in: CharacterSet(charactersIn: " \t\"'"))
        return value.isEmpty ? nil : value
    }
    return nil
}

/// Whether SAGE_MODEL_URL (or its default) is the Ollama on this Mac: another one is not the app's to judge.
func localOllama(_ url: String?) -> Bool {
    guard let url else { return true }
    guard let parts = URLComponents(string: url) else { return false }
    return ["host.docker.internal", "127.0.0.1", "localhost"].contains(parts.host) && parts.port == 11434
}

func micDenied() -> Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .denied }

/// The voice, the address of the page it serves, and what is wrong with it.
final class Voice: ObservableObject {
    @Published var page: URL?
    @Published var stopped = false
    @Published var trouble: Trouble?
    @Published var busy: String?  // what a button's program is doing
    let log: String
    private var child = Process()
    private var launch: Launch?
    private var partial = Data()
    private var last: [String] = []  // the voice's newest lines that logLine knows
    private var quitting = false
    private var timer: Timer?
    private let web = URLSession(configuration: .ephemeral)

    init(log: String = realHome() + logPath.dropFirst()) { self.log = log }

    func start(_ launch: Launch = Launch(home: realHome(), environment: ProcessInfo.processInfo.environment)) {
        self.launch = launch
        let child = Process()  // a Process runs once
        self.child = child
        (page, stopped, trouble, last, partial) = (nil, false, nil, [], Data())
        guard ownFolder(launch.folder) else {
            FileHandle.standardError.write("sage: no voice folder of yours at \(launch.folder)\n".data(using: .utf8)!)
            return end(Trouble(cause: "Sage's folder, sage-kernel, is missing from your home folder or is not yours.",
                               fix: "Install Sage again, then quit Sage and open it again.", action: nil))
        }
        child.executableURL = URL(fileURLWithPath: launch.executable)
        child.arguments = launch.arguments
        child.environment = launch.environment
        let out = Pipe(), read = DispatchSemaphore(value: 0)
        child.standardOutput = out
        child.standardError = out  // why it stopped is said there
        out.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; read.signal() }
            guard let self, !data.isEmpty else { return }
            // Only whole lines are sorted, so an address split across two reads never leaks in part.
            self.partial.append(data)
            guard let cut = self.partial.lastIndex(of: UInt8(ascii: "\n")) else { return }
            let text = String(decoding: self.partial[...cut], as: UTF8.self)
            self.partial = Data(self.partial[(cut + 1)...])
            let (page, passed) = sortLines(text.split(whereSeparator: \.isNewline))
            for line in passed { FileHandle.standardOutput.write((line + "\n").data(using: .utf8)!) }
            self.last = (self.last + passed.map(String.init).filter { logLine($0) != nil }).suffix(200)
            if let page { DispatchQueue.main.async { if self.page == nil { self.page = page } } }
        }
        child.terminationHandler = { [weak self] child in
            _ = read.wait(timeout: .now() + 2)  // its last lines say why
            guard let self, !self.quitting else { return }
            let status = child.terminationStatus, lines = self.last
            let why = whyStopped(status: status, lines: lines, micDenied: micDenied())
            if status != 0 { self.keep([why.cause, "exit code \(status)"] + lines.compactMap(logLine)) }
            DispatchQueue.main.async { self.end(why) }
        }
        do { try child.run() } catch {
            FileHandle.standardError.write("sage: could not start the voice: \(error)\n".data(using: .utf8)!)
            keep(["could not start the voice: \(error)"])
            return end(whyStopped(status: 1, lines: [], micDenied: false))
        }
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.look() }
        look()
    }

    /// What the button on show does.
    func act(_ action: Action) {
        if action == .microphone {
            NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone")!)
        } else if let launch, let command = launch.command(for: action) {
            repair(command, for: action)
        } else if let launch, stopped {
            start(launch)
        }
    }

    /// Run a button's program; then start the voice if it had stopped, or say that the program failed.
    func repair(_ command: [String], for action: Action) {
        guard busy == nil, let launch else { return }
        busy = action.doing
        let work = Process()
        work.executableURL = URL(fileURLWithPath: command[0])
        work.arguments = Array(command.dropFirst())
        work.environment = launch.environment
        work.standardOutput = FileHandle.nullDevice
        work.standardError = FileHandle.nullDevice
        func finish(_ worked: Bool) {
            busy = nil
            if !worked {
                trouble = action == .startParts ? partsFailed(docker: settings("SAGE_DOCKER") ?? "colima") : repairFailed
                trouble?.action = action
            } else if stopped { start(launch) } else { trouble = nil }
        }
        work.terminationHandler = { work in DispatchQueue.main.async { finish(work.terminationStatus == 0) } }
        do { try work.run() } catch { finish(false) }
    }

    func openLog() { NSWorkspace.shared.open(URL(fileURLWithPath: log)) }

    private func end(_ why: Trouble) {
        timer?.invalidate()
        trouble = why
        stopped = true
    }

    /// The checkout's .env, else the example's default.
    private func settings(_ name: String) -> String? {
        [".env", ".env.example"].lazy.compactMap {
            (try? String(contentsOfFile: realHome() + "/sage-kernel/" + $0, encoding: .utf8)).flatMap { setting(name, in: $0) }
        }.first
    }

    /// While the voice runs: can it hear, and is there a model to answer?
    private func look() {
        let model = settings("SAGE_MODEL")
        func show(refused: Bool, models: [String]?) {
            let why = whyNoAnswer(micDenied: micDenied(), refused: refused, models: models, model: model ?? "")
            DispatchQueue.main.async { if !self.stopped && self.busy == nil { self.trouble = why } }
        }
        guard model != nil, localOllama(settings("SAGE_MODEL_URL")) else { return show(refused: false, models: nil) }
        struct Tags: Decodable { struct Model: Decodable { var name: String }; var models: [Model] }
        web.dataTask(with: URL(string: "http://127.0.0.1:11434/api/tags")!) { data, _, error in
            show(refused: (error as? URLError)?.code == .cannotConnectToHost,
                 models: data.flatMap { try? JSONDecoder().decode(Tags.self, from: $0) }?.models.map(\.name))
        }.resume()
    }

    /// The log of this stop only, readable by its owner alone. What the voice printed goes through logLine first.
    private func keep(_ lines: [String]) {
        let files = FileManager.default
        try? files.createDirectory(atPath: (log as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        try? files.removeItem(atPath: log)
        if !files.createFile(atPath: log, contents: Data((lines.joined(separator: "\n") + "\n").utf8),
                             attributes: [.posixPermissions: 0o600]) {
            FileHandle.standardError.write("sage: could not write \(log)\n".data(using: .utf8)!)
        }
    }

    // ponytail: SIGTERM to make, which passes it to uv and uv to Python; a process group if one is left behind.
    func stop() { quitting = true; if child.isRunning { child.terminate(); child.waitUntilExit() } }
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
        VStack(spacing: 0) {
            if let busy = voice.busy {
                VStack(spacing: 12) { ProgressView(); Text(busy) }.multilineTextAlignment(.center).padding()
            } else if let trouble = voice.trouble {
                VStack(spacing: 12) {
                    Text(trouble.cause).bold()
                    Text(trouble.fix)
                    if let action = trouble.action { Button(action.title) { voice.act(action) }.keyboardShortcut(.defaultAction) }
                    if trouble.log { Button("Show the log") { voice.openLog() }.buttonStyle(.link) }
                }.multilineTextAlignment(.center).textSelection(.enabled).padding()
            }
            if voice.stopped {
                // The page is served by the voice, so it is gone too.
            } else if let url = voice.page {
                Web(url: url)
            } else {
                Text("Starting Sage…").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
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
