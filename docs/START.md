# Your first day with Sage

For anyone. You do not need to know how to code, and you do not need a robot.

## Before you start

- **English only.** Sage does not yet understand or speak any other language.
- A Mac with an Apple chip: M1 or newer. To check, open the Apple menu, then **About This Mac**.
- 16 GB of memory is recommended. With less, it may be slow or not start.
- About 6 GB of disk space, most of it downloads, so use good Wi-Fi. The first install can take a while, and most of it is waiting.
- [Homebrew](https://brew.sh), a free tool that installs other tools. Its page has one line to paste.

**What is Terminal?** An app already on your Mac where you paste a line and press Return. Press Command and
Space, type `Terminal`, and press Return.

## Install

Paste the install line from the [README](../README.md) into Terminal and press Return. A lot of text goes by.
That is normal. It is done when it says `sage: installed`.

If it stops, read its last lines: they say what is missing. Fix that and paste the same line again. It carries on
from where it was.

## Talk to it

Put on headphones for the first try. Then paste this in Terminal:

```sh
make -C ~/sage-kernel/devices/reachy-mini/apps/reachy_sage_voice talk
```

Your Mac asks once if Terminal may use the microphone. Say yes.

A window opens in your browser. It shows what Sage heard and what it said, and the bars move when it hears you. You
can ignore the text in Terminal. The window keeps its lines only while Sage runs, and only your Mac can open it.

There is no button and no "Hey Sage". Just talk, then stop and give it a second or two. Try:

1. "Hi, my name is ..."
2. "I have a dentist appointment on Friday and I'm nervous about it."
3. Tomorrow: "What was I nervous about?"
4. "What do you remember about me?" It reads back your own words.
5. "Forget about the dentist."

You can talk over it and it stops. It answers anything clear that it hears, the TV included.

**To stop:** click the Terminal window and hold Control and press C. Sage hears nothing until you start it again.

## After you restart your Mac

Sage comes back by itself when you log in. Wait a minute, then use the talk line above.

To give your Mac its memory back when you are not using Sage, turn it off. What Sage remembers is kept.

```sh
make -C ~/sage-kernel sage-down
```

To turn it on again, use the same line with `sage-up` at the end.

(Did you install Sage before 2026-12-20? Then it runs in Docker and stays there: after a restart, run `colima start`.)

## If something is wrong

| What happens | What to try |
| --- | --- |
| It never answers | System Settings, Privacy & Security, Microphone: turn Terminal on. Then stop Sage and start it again. |
| It says its model is not answering | `brew services start ollama`, wait a minute, and talk to it again. |
| It hears the wrong microphone | System Settings, Sound, Input: choose the one you want. Then stop Sage and start it again. |
| It answers itself | Use headphones. |
| It says a service does not answer | `make -C ~/sage-kernel sage-up`, then start it again. |
| It is very slow | Close big apps. The first answer is the slowest. |
| It uses something you corrected | Say "Forget about ..." and tell it again: it keeps the old line beside the new one. |
| Anything else | [Tell us here](https://github.com/1xabhay/sage-kernel/issues/104), with the last lines you see. Remove anything private first. |

## Is it private?

What you say is turned into text, answered and spoken on your Mac. There is no account, and nothing is sent to us.
Web search is off unless you turn it on. Sage keeps what it remembers in a file on your Mac, so anyone who can use
your Mac could read it. It keeps what you tell it in your own words. To see it: `make -C ~/sage-kernel memory`. It is always listening while it runs, so tell the people around you.

Sage is a computer program. It can mishear you, and it can be wrong. Do not use it for medical or other
urgent help.

## Remove it

```sh
make -C ~/sage-kernel uninstall
```

This stops Sage and keeps its memory. At the end it prints how to delete the memory too.
