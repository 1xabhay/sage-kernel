# Claude Code: Sage says when a session is done or needs you

`say.py` speaks one short line in Sage's voice when a Claude Code session stops or asks for you,
such as "quila: done. The tests pass." or "sage-kernel: Claude needs your permission to use Bash".
It uses Sage's local text to speech (127.0.0.1:8782, running when Sage is up), so nothing leaves
the Mac. It never holds up or fails Claude Code. A research preview: it speaks; it does not
listen or answer for you yet.

To turn it on, add this to `~/.claude/settings.json` (merge with any `hooks` you have):

```json
{
  "hooks": {
    "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/sage-kernel/devices/claude-code/say.py"}]}],
    "Notification": [{"hooks": [{"type": "command", "command": "python3 ~/sage-kernel/devices/claude-code/say.py"}]}]
  }
}
```

On Windows it plays with the stdlib `winsound` in place of `afplay` (the rest of Sage does not run on Windows yet).

To turn it off, remove those two entries.
