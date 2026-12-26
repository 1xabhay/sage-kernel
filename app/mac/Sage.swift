// Sage.app: a window on the voice's own page, a menu-bar icon, and the voice as this app's child process,
// so macOS asks for the microphone in Sage's name. Quitting the app stops the voice. Build: sh build.sh
import AVFoundation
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

/// What is wrong, and what to do about it: one short sentence each.
struct Trouble: Equatable { var cause: String, fix: String }

let logPath = "~/Library/Logs/reachy-sage/app.log"
private let again = "then quit Sage and open it again."
private let micRefused = Trouble(cause: "Sage is not allowed to use the microphone.",
    fix: "Turn on Sage in System Settings, Privacy & Security, Microphone, \(again)")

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
/// seen is said: with none of it, the cause is unknown. `dockerUp` is nil when Docker's state is not known.
func whyStopped(status: Int32, lines: [String], docker: String, dockerUp: Bool?, native: Bool, micDenied: Bool) -> Trouble {
    if status == 0 { return Trouble(cause: "Sage has stopped.", fix: "To talk again, quit Sage and open it again.") }
    let readLog = "Read the log at \(logPath), \(again)"
    let unreachable = lines.last { $0.hasPrefix(unreachableMark) } ?? ""
    if unreachable.contains("SAGE_VOICE_KERNEL_URL") {
        if !native && dockerUp == false {
            let start = docker.contains("colima") ? "Type \"colima start\" in Terminal" : "Start Docker"
            return Trouble(cause: "Docker is not running, and Sage needs it.", fix: "\(start), wait one minute, \(again)")
        }
        let start = native ? "make -C ~/sage-kernel sage-up" : "\(docker) start sage-kernel-kernel-1"
        return Trouble(cause: "Sage's main part, the kernel, does not answer.", fix: "Type \"\(start)\" in Terminal, \(again)")
    }
    if !unreachable.isEmpty { return Trouble(cause: "The part of Sage that hears or speaks does not answer.", fix: readLog) }
    if micDenied { return micRefused }
    return Trouble(cause: "Sage has stopped, and the cause is unknown.", fix: readLog)
}

/// Why a voice that runs gets no answer, or nil. `refused`: nothing listens at Ollama's port. `models`: what Ollama
/// has, nil when it did not say.
func whyNoAnswer(micDenied: Bool, refused: Bool, models: [String]?, model: String) -> Trouble? {
    if micDenied { return micRefused }
    if refused {
        return Trouble(cause: "Ollama is not running, so Sage cannot answer.",
                       fix: "Open the Ollama app, or type \"ollama serve\" in Terminal.")
    }
    let full = (model.contains(":") ? model : model + ":latest").lowercased()
    guard let models, !models.contains(where: { $0.lowercased() == full }) else { return nil }
    return Trouble(cause: "The language model \(model) is missing, so Sage cannot answer.",
                   fix: "Type \"ollama pull \(model)\" in Terminal.")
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

/// Whether Docker answers; nil when that cannot be told: no docker command, or no answer in 10 seconds.
func dockerAnswers(_ docker: String, environment: [String: String]) -> Bool? {
    let words = docker.split(separator: " ").map(String.init)
    guard words.first == "docker" else { return nil }  // a settings file chooses no other program
    let ask = Process(), done = DispatchSemaphore(value: 0)
    ask.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    ask.arguments = words + ["info"]
    ask.environment = environment
    (ask.standardOutput, ask.standardError) = (FileHandle.nullDevice, FileHandle.nullDevice)
    ask.terminationHandler = { _ in done.signal() }
    guard (try? ask.run()) != nil else { return nil }
    if done.wait(timeout: .now() + 10) == .timedOut { ask.terminate(); return nil }
    return ask.terminationStatus == 127 ? nil : ask.terminationStatus == 0
}

/// The voice, the address of the page it serves, and what is wrong with it.
final class Voice: ObservableObject {
    @Published var page: URL?
    @Published var stopped = false
    @Published var trouble: Trouble?
    let log: String
    private let child = Process()
    private var partial = Data()
    private var last: [String] = []  // the voice's newest lines that logLine knows
    private var quitting = false
    private var timer: Timer?
    private let web = URLSession(configuration: .ephemeral)

    init(log: String = realHome() + logPath.dropFirst()) { self.log = log }

    func start(_ launch: Launch = Launch(home: realHome(), environment: ProcessInfo.processInfo.environment)) {
        guard ownFolder(launch.folder) else {
            FileHandle.standardError.write("sage: no voice folder of yours at \(launch.folder)\n".data(using: .utf8)!)
            return end(Trouble(cause: "Sage's folder, sage-kernel, is missing from your home folder or is not yours.",
                               fix: "Install Sage again, \(again)"))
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
            let status = child.terminationStatus, home = realHome(), lines = self.last
            let docker = self.settings("SAGE_DOCKER") ?? "docker --context colima"
            let native = ownFolder(home + "/Library/Application Support/sage-kernel")  // make/updown.py: STATE
            let asked = !native && lines.contains { $0.hasPrefix(unreachableMark) && $0.contains("SAGE_VOICE_KERNEL_URL") }
            let why = whyStopped(status: status, lines: lines, docker: docker,
                                 dockerUp: asked ? dockerAnswers(docker, environment: launch.environment) : nil,
                                 native: native, micDenied: micDenied())
            if status != 0 { self.keep([why.cause, "exit code \(status)"] + lines.compactMap(logLine)) }
            DispatchQueue.main.async { self.end(why) }
        }
        do { try child.run() } catch {
            FileHandle.standardError.write("sage: could not start the voice: \(error)\n".data(using: .utf8)!)
            keep(["could not start the voice: \(error)"])
            return end(whyStopped(status: 1, lines: [], docker: "", dockerUp: nil, native: false, micDenied: false))
        }
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.look() }
        look()
    }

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
            DispatchQueue.main.async { if !self.stopped { self.trouble = why } }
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
            if let trouble = voice.trouble {
                VStack(spacing: 8) { Text(trouble.cause).bold(); Text(trouble.fix) }
                    .multilineTextAlignment(.center).textSelection(.enabled).padding()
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
