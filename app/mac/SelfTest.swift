// The app's pure parts, checked without starting it (tests/test_mac_app.py builds this with -D SELFTEST).
import Foundation

func check(_ ok: Bool, _ what: String) { if !ok { print("FAIL: \(what)"); exit(1) } }

@main struct SelfTest {
    static func main() {
        let hostile = ["SAGE_DIR": "/tmp/evil", "MAKEFLAGS": "-f /tmp/evil.mk", "MAKEFILES": "/tmp/evil.mk",
                       "PYTHONPATH": "/tmp/evil", "UV_PYTHON": "/tmp/evil", "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
                       "HOME": "/tmp/evil", "PATH": "/tmp/evil:/usr/bin", "LANG": "en_GB.UTF-8"]
        let launch = Launch(home: "/h/someone", environment: hostile)
        check(launch == Launch(home: "/h/someone", environment: ["LANG": "en_GB.UTF-8"]), "the environment chose nothing")
        check(launch.executable == "/usr/bin/make", "make by its absolute path")
        check(launch.arguments == ["-C", "/h/someone/sage-kernel/devices/reachy-mini/apps/reachy_sage_voice", "talk"],
              "the fixed folder")
        check(Set(launch.environment.keys) == ["PATH", "HOME", "LANG", "BROWSER", "PYTHONUNBUFFERED"], "the allowlist")
        check(!launch.environment.values.contains { $0.contains("/tmp/evil") }, "nothing hostile reaches the child")
        check(realHome() == String(cString: getpwuid(getuid())!.pointee.pw_dir), "the home from the user database")
        check(!ownFolder("/tmp/no-such-folder-for-sage") && !ownFolder("/usr/bin"), "a missing or foreign folder is refused")

        let url = "http://127.0.0.1:5123/s3cr3t/"
        let (page, passed) = sortLines(["voice: ready", Substring(url), "window: \(url)", "heard: hello"])
        check(page == URL(string: url), "the page address is read")
        check(passed == ["voice: ready", "heard: hello"], "the address line is not passed on")
        let line = "cannot reach SAGE_VOICE_KERNEL_URL (\(url)): start it or fix the URL"
        check(sortLines([Substring("see \(url)")]).page == nil, "only a bare address is the page's")
        check(sortLines([Substring(line)]).passed == [Substring(line)], "the line that says why is kept")

        whyItStopped(line)
        whyItCannotAnswer()
        aRealChild()
        print("ok")
    }

    static func whyItStopped(_ kernel: String) {
        func why(_ status: Int32 = 2, _ lines: [String] = [], micDenied: Bool = false) -> Trouble {
            whyStopped(status: status, lines: lines, micDenied: micDenied)
        }
        check(why(0) == Trouble(cause: "Sage has stopped.", fix: "It is not listening now.", action: .restart), "a clean stop")
        check(why(2, [kernel]) == Trouble(cause: "A part of Sage is not running.",
              fix: "Sage can start it for you. It can take a few minutes.", action: .startParts), "the kernel")
        check(why(2, ["cannot reach SAGE_VOICE_TTS_URL (http://127.0.0.1:8782): start it"], micDenied: true).action == .startParts,
              "the speech services")
        check(why(2, micDenied: true).action == .microphone, "the microphone")
        for unknown in [why(), why(15, ["make: *** [talk] Error 1"])] {
            check(unknown.cause == "Sage has stopped, and the cause is unknown." && unknown.action == .restart && unknown.log,
                  "an unknown cause says so")
        }
        // Someone who only knows the app has no command line: nothing on show may send them there.
        let all = [why(0), why(2, [kernel]), why(), micRefused, partsFailed(docker: "docker --context colima"),
                   partsFailed(docker: "docker"), repairFailed, whyNoAnswer(micDenied: false, refused: true, models: nil, model: "m")!,
                   whyNoAnswer(micDenied: false, refused: false, models: [], model: "m")!]
        for trouble in all {
            let words = (trouble.cause + " " + trouble.fix).lowercased()
            check(!["terminal", "type ", "make ", "~/"].contains { words.contains($0) }, "no command line: \(words)")
            check(trouble.action != nil, "a button for: \(words)")
        }
        check(partsFailed(docker: "docker").fix.contains("Open Docker"), "a Docker that is not Sage's to start")
        let launch = Launch(home: "/h/someone", environment: [:])
        check(launch.command(for: .startParts)! == ["/usr/bin/make", "-C", "/h/someone/sage-kernel", "sage-up"], "the parts")
        check(launch.command(for: .pull("q; rm x"))! == ["/usr/bin/env", "ollama", "pull", "q; rm x"], "a model's name is one word")
        check(launch.command(for: .restart) == nil && launch.command(for: .microphone) == nil, "nothing to run")
    }

    static func whyItCannotAnswer() {
        func why(refused: Bool = false, _ models: [String]? = nil, model: String = "qwen3:4b", micDenied: Bool = false) -> Trouble? {
            whyNoAnswer(micDenied: micDenied, refused: refused, models: models, model: model)
        }
        check(why(refused: true)?.action == .startOllama, "Ollama is off")
        check(why(["other:latest"])?.action == .pull("qwen3:4b"), "the model is missing")
        check(why(["Qwen3:4b"]) == nil && why(["phi4-mini:latest"], model: "phi4-mini") == nil, "the model is there")
        check(why() == nil, "an Ollama that is only slow is not blamed")
        check(why(["qwen3:4b"], micDenied: true)?.action == .microphone, "refused while it runs")

        let env = "#SAGE_DOCKER=no\nSAGE_MODEL_URL=\nSAGE_MODEL = 'a=b' \n"
        check(setting("SAGE_MODEL", in: env) == "a=b", "a setting is read")
        check(setting("SAGE_DOCKER", in: env) == nil && setting("SAGE_MODEL_URL", in: env) == nil, "a comment or an empty one is none")
        check(localOllama(nil) && localOllama("http://host.docker.internal:11434") && localOllama("http://127.0.0.1:11434/"), "this Mac's Ollama")
        check(!localOllama("http://192.0.2.1:11434") && !localOllama("http://127.0.0.1:9999"), "another Ollama is not judged")
    }

    /// A child that says why on its error output and ends at once: its last line is read, and the log is kept.
    static func aRealChild() {
        let folder = NSTemporaryDirectory() + "sage-selftest-\(getpid())"
        try! FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(atPath: folder) }
        func run(_ script: String, in place: String) -> Voice {
            var launch = Launch(home: "/h/someone", environment: [:])
            (launch.executable, launch.arguments, launch.folder) = ("/bin/sh", ["-c", script], place)
            let voice = Voice(log: folder + "/logs/app.log")
            voice.start(launch)
            let end = Date() + 20
            while !voice.stopped && Date() < end { RunLoop.main.run(until: Date() + 0.05) }
            return voice
        }
        let secret = "http://127.0.0.1:5123/s3cr3t/"
        let voice = run("echo \(secret); echo 'x | DEBUG    | said aloud' >&2; echo 'cannot reach SAGE_VOICE_STT_URL (u)' >&2; exit 2",
                        in: folder)
        check(voice.trouble?.cause == "A part of Sage is not running.", "the child's last line is read")
        let log = (try? String(contentsOfFile: voice.log, encoding: .utf8)) ?? ""
        check(log == """
            A part of Sage is not running.
            exit code 2
            cannot reach SAGE_VOICE_STT_URL

            """, "the log has why, not the address or what was said: \(log)")
        let mode = try? FileManager.default.attributesOfItem(atPath: voice.log)[.posixPermissions] as? Int
        check(mode == 0o600, "the log is the owner's alone")
        // Every line with a spoken word in it has "plum" there: a reply over several lines, one of them dressed as a
        // record, a transcript in an error, and a traceback that holds a reply.
        let speech = """
            2026-12-26 08:00:00.000 | DEBUG    | pipecat.services.tts_service:run:167 - TTS request: 1 - plum one
            plum two
            ERROR:plum:three
            cannot reach plum four
            2026-12-26 08:00:01.000 | ERROR    | pipecat.services.openai.stt:run_stt:88 - bad request: {'text': 'plum five'}
            WARNING:reachy_sage_voice.pipeline:could not say plum six
            INFO:reachy_sage_voice.pipeline:plum seven
            Traceback (most recent call last):
              File "x.py", line 1, in plum_eight
            ValueError: plum nine
            """
        try! speech.write(toFile: folder + "/speech", atomically: true, encoding: .utf8)
        let spoken = run("cat '\(folder)/speech' >&2; exit 3", in: folder)
        let kept = (try? String(contentsOfFile: spoken.log, encoding: .utf8)) ?? ""
        check(!kept.contains("plum"), "no spoken word is in the log: \(kept)")
        check(kept == """
            Sage has stopped, and the cause is unknown.
            exit code 3
            2026-12-26 08:00:01.000 | ERROR    | pipecat.services.openai.stt:run_stt:88
            WARNING:reachy_sage_voice.pipeline

            """, "the log has the cause, the exit code, and where each warning came from: \(kept)")
        check(run("exit 0", in: folder).trouble?.cause == "Sage has stopped.", "a clean stop is not an error")
        check(run("exit 0", in: "/usr/bin").trouble?.cause == "Sage's folder, sage-kernel, is missing from your home folder or is not yours.", "no folder")
        theButtons(folder)
    }

    /// Start after a Stop runs the voice again; a repair that works does too, and one that fails says so.
    static func theButtons(_ folder: String) {
        var launch = Launch(home: "/h/someone", environment: [:])
        (launch.executable, launch.arguments, launch.folder) = ("/bin/sh", ["-c", "echo run >> '\(folder)/runs'"], folder)
        let voice = Voice(log: folder + "/logs/app.log")
        func runs() -> Int { ((try? String(contentsOfFile: folder + "/runs", encoding: .utf8)) ?? "").split(separator: "\n").count }
        func settle(_ done: () -> Bool) { let end = Date() + 20; while !done() && Date() < end { RunLoop.main.run(until: Date() + 0.05) } }
        voice.start(launch)
        settle { voice.stopped }
        voice.act(.restart)
        settle { runs() == 2 && voice.stopped }
        check(runs() == 2 && voice.stopped, "Start runs the voice again")
        voice.repair(["/usr/bin/true"], for: .startParts)
        check(voice.busy != nil, "a repair on its way is on show")
        settle { runs() == 3 && voice.stopped }
        check(runs() == 3 && voice.busy == nil, "the voice starts once its parts are up")
        voice.repair(["/usr/bin/false"], for: .startParts)
        settle { voice.busy == nil }
        check(runs() == 3 && voice.trouble?.cause == partsFailed(docker: "colima").cause, "a repair that failed says so")
    }
}
