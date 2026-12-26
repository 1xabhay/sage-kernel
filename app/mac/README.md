# Sage.app

A small Mac app around Sage's voice: a window, a menu-bar icon, no browser.

- It starts the voice (`make -C devices/reachy-mini/apps/reachy_sage_voice talk` in `~/sage-kernel`) as its own child
  process, so macOS asks for the microphone in Sage's name.
- The app holds the microphone, so nothing in its environment chooses what it runs: the folder is fixed (and must be
  yours), make is `/usr/bin/make`, and the voice gets only PATH, HOME and LANG (plus two fixed settings).
- The line with the page's secret address is read by the window and not passed on to the log.
- The window shows the voice's own page: what Sage heard and what it said.
- When Sage stops, or cannot hear or answer, the window says why, with a button that puts it right: it never asks for a
  command line. After Stop, **Start Sage** talks again. A cause it cannot tell is called unknown. `~/Library/Logs/reachy-sage/app.log` holds the last failed stop: the cause, the exit code, and where each
  warning or error came from. It never holds their messages, which can repeat what was said.
- The menu-bar icon has **Open Sage** and **Quit Sage**. Quitting the app stops the voice.
- It is a regular app with a Dock icon (not menu-bar only), Apple silicon, macOS 13 or later.

## Build

Needs only the Xcode command line tools (`xcode-select --install`), which Sage already needs.

```sh
sh app/mac/build.sh            # makes app/mac/build/Sage.app
open app/mac/build/Sage.app    # starts the voice: the microphone opens
```

`sh app/mac/build.sh <folder>` builds into another folder. The tests: `python3 -m unittest tests.test_mac_app`
(`SelfTest.swift` checks the app's pure parts without starting it).

## Unsigned: what that means

The app is ad-hoc signed only (with the hardened runtime and the microphone entitlement), not signed with an Apple Developer ID and not notarised (that costs $99 a year).

- Built on your Mac, or fetched with `curl`, it opens with no warning.
- Downloaded in a browser, macOS says it "could not verify" Sage. To open it anyway: System Settings → Privacy &
  Security → **Open Anyway**, once.
- Each new build has a new identity, so macOS may ask for the microphone again after an update.
