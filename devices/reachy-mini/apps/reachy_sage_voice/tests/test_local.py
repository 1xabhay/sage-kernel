"""The body with no robot: WAV files as the microphone, a WAV file as the speaker."""

import asyncio
import os
import signal
import subprocess
import sys
import wave

import numpy as np
import pytest

from reachy_sage_voice import local
from reachy_sage_voice.local import FileMedia
from reachy_sage_voice.pipeline import RobotLinkLostError
from reachy_sage_voice.transport import to_float32

TICK_S = 1 / 16  # exact in binary: 1000 samples at 16 kHz


def write_wav(path, pcm, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def test_a_fed_wav_comes_back_in_real_time_in_chunks_of_20_ms_then_silence(tmp_path):
    pcm = np.arange(1, 4001, dtype=np.int16)  # a quarter of a second
    now = [100.0]
    media = FileMedia([write_wav(tmp_path / "in.wav", pcm)], tmp_path / "out.wav",
                      clock=lambda: now[0])
    media.start_recording()
    assert media.get_audio_sample() is None  # nothing is due yet
    heard = []
    for tick in range(1, 17):  # one second
        now[0] = 100.0 + tick * TICK_S
        while (chunk := media.get_audio_sample()) is not None:
            assert chunk.dtype == np.float32 and len(chunk) == 320
            heard.append(chunk)
        assert len(heard) == tick * 1000 // 320  # as much as a microphone would have by now
    heard = np.concatenate(heard)
    assert np.array_equal(heard[:4000], to_float32(pcm.tobytes()))
    assert not heard[4000:].any()  # silence after the file, never a mic gone quiet


def test_a_reader_that_never_rests_gets_50_chunks_a_second_not_thousands_of_scraps(tmp_path):
    # Scraps queued ahead of the VAD faster than it takes them, and an interruption waits behind
    # them: on a slow machine the speaker stopped 2 s late (CI, 2026-12-20).
    now = [100.0]
    media = FileMedia([], tmp_path / "out.wav", clock=lambda: now[0])
    media.start_recording()
    chunks = []
    for tick in range(4097):  # one second, asked about every quarter of a millisecond
        now[0] = 100.0 + tick / 4096
        if (chunk := media.get_audio_sample()) is not None:
            chunks.append(len(chunk))
    assert chunks == [320] * 50


def test_what_is_played_is_written_as_a_24_khz_wav_when_playing_stops(tmp_path):
    out = tmp_path / "reply.wav"
    media = FileMedia([], out)
    assert media.get_output_audio_samplerate() == 24000
    media.start_playing()
    media.push_audio_sample(np.full(12000, 0.5, dtype=np.float32))
    media.push_audio_sample(np.full(6000, -0.5, dtype=np.float32))
    assert not out.exists()
    media.stop_playing()
    with wave.open(str(out)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (24000, 1, 2)
        played = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    assert len(played) == 18000 and played[0] > 16000 and played[-1] < -16000


def test_a_wav_that_is_not_16_khz_is_refused_by_name(tmp_path):
    clip = write_wav(tmp_path / "cd.wav", np.zeros(441, dtype=np.int16), rate=44100)
    with pytest.raises(ValueError, match=r"cd\.wav.*16 kHz.*44100"):
        FileMedia([clip], tmp_path / "out.wav")


# --- the body ---------------------------------------------------------------------


def declared(monkeypatch, env):
    """Return the manifest ``talk`` hands the run, and check the run is given no moves."""
    seen = {}

    async def run(media, play_emote, moves, env, session, **kwargs):
        seen.update(session.manifest, moves=moves)

    monkeypatch.setattr(local, "run", run)
    asyncio.run(local.talk(object(), env))
    assert seen.pop("moves") == {}
    return seen


def test_the_body_declares_speech_and_nothing_that_moves(monkeypatch):
    assert declared(monkeypatch, {}) == local.MANIFEST
    assert {key: value for key, value in local.MANIFEST.items() if key != "parts"} == {
        "senses": ["speech"], "tools": [], "output": {"medium": "speech"},
        "called": ["laptop", "mac", "computer"],
        "body": "A Mac computer: its microphone and speaker, or the person's earbuds. "
                "No camera, no screen of your own, nothing that moves."}


def test_a_setting_describes_another_body_with_the_same_parts(monkeypatch):
    glasses = "Glasses with a microphone and a speaker."
    seen = declared(monkeypatch, {"SAGE_VOICE_LOCAL_BODY": glasses})
    assert "parts" not in seen  # what this Mac says of its parts is not true of the glasses
    assert "called" not in seen  # nor is "laptop" what they are called
    assert {**seen, "parts": local.MANIFEST["parts"], "called": local.MANIFEST["called"]} == {
        **local.MANIFEST, "body": glasses}


def test_the_command_hears_its_files_then_waits_for_the_reply_and_stops(tmp_path, monkeypatch):
    heard = []

    async def talk(media):
        heard.append(media.seconds)
        await asyncio.sleep(3600)

    monkeypatch.setattr(local, "talk", talk)
    monkeypatch.setattr(local, "GAP_S", 0.0)
    clip = write_wav(tmp_path / "in.wav", np.zeros(1600, dtype=np.int16))
    local.main(["--in", str(clip), str(clip), "--out", str(tmp_path / "out.wav"), "--wait", "0.1"])
    assert heard == [0.2]


# --- the Mac's own microphone and speaker (make talk) ------------------------------
# No audio device is opened here: FakeAudio stands in for the SDK's GStreamerAudio.


class FakeAudio:
    """What the adapter needs of the Reachy SDK's GStreamerAudio, with no device behind it."""

    def __init__(self):
        self.calls, self.pushed = [], []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: self.calls.append((name, *args))

    def get_output_channels(self):
        return 2

    def get_output_audio_samplerate(self):
        return 16000

    def push_audio_sample(self, data):
        self.pushed.append(data)


def test_the_device_adapter_has_every_name_the_transport_asks_of_a_media():
    from reachy_sage_voice.transport import ReachyMedia

    audio = FakeAudio()
    media = local.DeviceMedia(audio)
    names = [name for name in vars(ReachyMedia) if not name.startswith("_")]
    assert len(names) == 8
    for name in names:
        assert callable(getattr(media, name)), name
    media.start_recording()
    media.play_sound("a.wav")
    assert audio.calls == [("start_recording",), ("play_sound", "a.wav")]
    assert media.get_output_audio_samplerate() == 16000


def test_a_mono_push_reaches_the_sdk_audio_as_two_channels():
    # The SDK's MediaManager does this for the robot; its raw audio class takes (n, 2) as is.
    audio = FakeAudio()
    spoken = np.linspace(-1, 1, 320, dtype=np.float32)
    local.DeviceMedia(audio).push_audio_sample(spoken)
    (pushed,) = audio.pushed
    assert pushed.shape == (320, 2) and pushed.dtype == np.float32
    assert np.array_equal(pushed[:, 0], spoken) and np.array_equal(pushed[:, 1], spoken)


def test_the_command_with_no_files_talks_on_the_macs_devices_after_checking_the_settings(
        monkeypatch):
    order, audio = [], FakeAudio()

    async def talk(media):
        order.append(media)

    monkeypatch.setattr(local, "check", lambda env, required, reach: order.append(required))
    monkeypatch.setattr(local, "sdk_audio", lambda: order.append("opened") or audio)
    monkeypatch.setattr(local, "talk", talk)
    local.main([])
    required, opened, media = order  # the settings are checked before any device is opened
    assert {"SAGE_VOICE_KERNEL_URL", "SAGE_VOICE_KERNEL_TOKEN"} <= set(required)
    assert opened == "opened" and isinstance(media, local.DeviceMedia)
    media.push_audio_sample(np.zeros(4, dtype=np.float32))
    assert audio.pushed[0].shape == (4, 2)


def test_the_command_with_no_files_and_no_kernel_settings_refuses_and_opens_no_device(
        monkeypatch):
    for name in ("SAGE_VOICE_KERNEL_URL", "SAGE_VOICE_KERNEL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(local, "sdk_audio", lambda: pytest.fail("opened a device"))
    monkeypatch.setattr(local, "talk", lambda media: pytest.fail("talked"))
    with pytest.raises(SystemExit, match="set SAGE_VOICE_KERNEL_URL, SAGE_VOICE_KERNEL_TOKEN"):
        local.main([])


def test_the_command_with_files_hears_the_files_and_opens_no_device(tmp_path, monkeypatch):
    heard = []

    async def talk(media):
        heard.append(media)

    monkeypatch.setattr(local, "sdk_audio", lambda: pytest.fail("opened a device"))
    monkeypatch.setattr(local, "talk", talk)
    clip = write_wav(tmp_path / "in.wav", np.zeros(160, dtype=np.int16))
    local.main(["--in", str(clip), "--out", str(tmp_path / "out.wav"), "--wait", "0.1"])
    assert [type(media) for media in heard] == [FileMedia]


def test_files_in_need_a_file_out(tmp_path, capsys):
    with pytest.raises(SystemExit):
        local.main(["--in", str(tmp_path / "in.wav")])
    assert "--in and --out go together" in capsys.readouterr().err


def test_importing_the_body_loads_no_gstreamer():
    # File mode and these tests need no GStreamer: the SDK's audio class is imported on use.
    code = ("import sys, reachy_sage_voice.local; "
            "sys.exit('reachy_mini.media.audio_gstreamer' in sys.modules)")
    assert subprocess.run([sys.executable, "-c", code], timeout=120).returncode == 0


def test_this_body_uses_its_own_token_when_one_is_set(monkeypatch):
    # The app's settings hold the robot's token; one device token is one body (PROTOCOL §1).
    tokens = []

    async def run(*args, **kwargs):
        pass

    monkeypatch.setattr(local, "KernelClient", lambda url, token: tokens.append(token))
    monkeypatch.setattr(local, "Session", lambda client, manifest: None)
    monkeypatch.setattr(local, "run", run)
    asyncio.run(local.talk(None, {"SAGE_VOICE_KERNEL_TOKEN": "robots"}))
    asyncio.run(local.talk(None, {"SAGE_VOICE_KERNEL_TOKEN": "robots",
                                  "SAGE_VOICE_LOCAL_TOKEN": "its-own"}))
    assert tokens == ["robots", "its-own"]


def test_whoever_this_body_hears_is_in_front_of_it(monkeypatch):
    # No camera to see them by, and no head to tilt when unsure: a first line must be answered. The
    # settings are the robot's too, so its own number does not count here.
    given = []

    async def run(media, play_emote, moves, env, **kwargs):
        given.append(env["SAGE_VOICE_FACE_S"])

    monkeypatch.setattr(local, "Session", lambda client, manifest: None)
    monkeypatch.setattr(local, "run", run)
    asyncio.run(local.talk(None, {"SAGE_VOICE_KERNEL_TOKEN": "t", "SAGE_VOICE_FACE_S": "3"}))
    assert [float(value) for value in given] == [float("inf")]


def test_a_mac_with_no_robot_talks_on_its_own_token_alone(monkeypatch):
    # make install with no ROBOT writes SAGE_VOICE_LOCAL_TOKEN and no robot's token: there is none.
    from reachy_sage_voice.__main__ import check

    unset = []

    async def talk(media):  # what the pipeline would refuse to start without
        unset.append([name for name in local.REQUIRED if not os.environ.get(name)])

    for name in local.REQUIRED:
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.setenv("SAGE_VOICE_KERNEL_TOKEN", "")
    monkeypatch.setenv("SAGE_VOICE_LOCAL_TOKEN", "its-own")
    monkeypatch.setattr(local, "check",
                        lambda env, required, reach: check(env, required, lambda env: []))
    monkeypatch.setattr(local, "sdk_audio", FakeAudio)
    monkeypatch.setattr(local, "talk", talk)
    local.main([])
    assert unset == [[]]


# --- a microphone that gives nothing ------------------------------------------------


def on_this_mac(monkeypatch, talk, audio=None):
    """Run ``make talk`` with the settings taken as right and no real device opened."""
    monkeypatch.setattr(local, "check", lambda env, required, reach: None)
    monkeypatch.setattr(local, "sdk_audio", lambda: audio or FakeAudio())
    monkeypatch.setattr(local, "talk", talk)
    local.main([])


def test_a_microphone_that_gives_no_audio_ends_in_one_line_naming_the_macs_setting(monkeypatch):
    async def talk(media):
        raise RobotLinkLostError("no audio from the robot's mic for 5 s")

    with pytest.raises(SystemExit) as stopped:
        on_this_mac(monkeypatch, talk)
    line = stopped.value.code
    assert line == local.NO_SOUND_LINE and "\n" not in line
    assert "Sage or Terminal" in line  # the app's window shows it as well
    assert "System Settings, Privacy & Security, Microphone" in line and "robot" not in line


class Microphone(FakeAudio):
    """Delivers the given stereo chunks, as the SDK does, then nothing."""

    def __init__(self, chunks):
        super().__init__()
        self._chunks = iter(chunks)

    def get_audio_sample(self):
        return next(self._chunks, None)


def printed(chunks, capsys):
    media = local.DeviceMedia(Microphone(chunks))
    heard = []
    while (chunk := media.get_audio_sample()) is not None:
        heard.append(chunk)
    assert len(heard) == len(chunks)  # every sample still goes to the pipeline
    return [line for line in capsys.readouterr().out.splitlines() if line != local.READY]


ZEROS = np.zeros((320, 2), dtype=np.float32)  # 20 ms
SECOND = 50


def test_ten_seconds_of_exact_zeros_print_the_line_once_and_go_on(capsys):
    assert printed([ZEROS] * 9 * SECOND, capsys) == []
    assert printed([ZEROS] * 60 * SECOND, capsys) == [local.NO_SOUND_LINE]


def test_a_silent_microphone_shows_the_same_fix_in_the_window_until_sound_comes(capsys):
    media = local.DeviceMedia(Microphone([ZEROS] * 10 * SECOND + [ZEROS + 0.1]))
    window = local.Window(lambda: media.level, note=lambda: media.note)
    try:
        for _ in range(10 * SECOND):
            media.get_audio_sample()
        assert window.status() == local.NO_SOUND_LINE
        assert "System Settings, Privacy & Security, Microphone" in window.status()
        media.get_audio_sample()  # the person turned it on
        assert window.status() == local.READY
    finally:
        window.close()


def test_a_quiet_but_live_microphone_is_never_called_silent(capsys):
    # The least a 16-bit microphone can say: one sample one step from zero, every 5 s.
    faint = ZEROS.copy()
    faint[7, 1] = -1 / 32768
    room = ([ZEROS] * (5 * SECOND - 1) + [faint]) * 12  # a minute
    assert printed(room, capsys) == []
    noise = np.random.default_rng(0).integers(-1, 2, (60 * SECOND, 320, 2)) / 32768
    assert printed(list(noise.astype(np.float32)), capsys) == []



def test_the_first_sound_read_says_ready_once_in_terminal_and_to_the_window(capsys):
    media = local.DeviceMedia(Microphone([ZEROS, ZEROS]))
    assert media.note == ""  # nothing read yet: the window says it is starting
    media.get_audio_sample()
    media.get_audio_sample()
    assert capsys.readouterr().out.splitlines() == [local.READY] and media.note == local.READY


def test_the_microphone_adapter_knows_how_loud_it_is_now():
    audio = Microphone([np.full(320, 0.5, dtype=np.float32), np.zeros(320, dtype=np.float32)])
    media = local.DeviceMedia(audio)
    assert media.level == 0.0
    media.get_audio_sample()
    assert media.level == pytest.approx(0.5)
    media.get_audio_sample()
    assert media.level == 0.0


@pytest.mark.parametrize("on_devices", [True, False])
def test_talking_on_this_mac_opens_the_window_and_wav_files_open_none(
        monkeypatch, tmp_path, capsys, on_devices):
    opened, sessions, kills = [], [], []
    monkeypatch.setattr(local.os, "kill", lambda pid, sig: kills.append((pid, sig)))

    async def run(media, *args, session=None, **kwargs):
        sessions.append(session)

    monkeypatch.setattr(local, "run", run)
    monkeypatch.setattr(local.webbrowser, "open", opened.append)
    media = local.DeviceMedia(FakeAudio()) if on_devices else FileMedia([], tmp_path / "out.wav")
    asyncio.run(local.talk(media, {"SAGE_VOICE_KERNEL_URL": "http://127.0.0.1:1",
                                   "SAGE_VOICE_LOCAL_TOKEN": "t"}))
    assert len(opened) == on_devices and isinstance(sessions[0], local.Shown) == on_devices
    if on_devices:
        media.note = local.READY
        assert sessions[0]._window.status() == local.READY
        assert local.STOP_LINE in capsys.readouterr().out
        sessions[0]._window.stop()  # Stop in the window is Control-C: the same clean end
        assert kills == [(os.getpid(), signal.SIGINT)]


def test_the_slow_first_open_of_the_microphone_says_so_before_it_starts(monkeypatch, capsys):
    """The first open scans GStreamer's plugins for a minute in silence: it looks hung."""
    import types

    seen = []
    fake = types.ModuleType("reachy_mini.media.audio_gstreamer")
    fake.GStreamerAudio = lambda: seen.append(capsys.readouterr().out) or "audio"
    monkeypatch.setitem(sys.modules, "reachy_mini.media.audio_gstreamer", fake)
    assert local.sdk_audio() == "audio"
    assert seen == [local.STARTING_LINE + "\n"]
