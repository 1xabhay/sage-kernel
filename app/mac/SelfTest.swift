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
        print("ok")
    }
}
