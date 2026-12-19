"""The body with no robot: WAV files as the microphone, a WAV file as the speaker."""

import asyncio
import wave

import numpy as np
import pytest

from reachy_sage_voice import local
from reachy_sage_voice.local import FileMedia
from reachy_sage_voice.transport import to_float32

TICK_S = 1 / 16  # exact in binary: 1000 samples at 16 kHz


def write_wav(path, pcm, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def test_a_fed_wav_comes_back_in_real_time_in_chunks_of_at_most_20_ms_then_silence(tmp_path):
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
            assert chunk.dtype == np.float32 and 0 < len(chunk) <= 320
            heard.append(chunk)
        assert sum(map(len, heard)) == tick * 1000  # as much as a microphone would have by now
    heard = np.concatenate(heard)
    assert np.array_equal(heard[:4000], to_float32(pcm.tobytes()))
    assert not heard[4000:].any()  # silence after the file, never a mic gone quiet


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

    async def run(media, play_emote, moves, env, session):
        seen.update(session.manifest, moves=moves)

    monkeypatch.setattr(local, "run", run)
    asyncio.run(local.talk(object(), env))
    assert seen.pop("moves") == {}
    return seen


def test_the_body_declares_speech_and_nothing_that_moves(monkeypatch):
    assert declared(monkeypatch, {}) == local.MANIFEST == {
        "senses": ["speech"], "tools": [], "output": {"medium": "speech"},
        "body": "A Mac computer: its microphone and speaker, or the person's earbuds. "
                "No camera, no screen of your own, nothing that moves."}


def test_a_setting_describes_another_body_with_the_same_parts(monkeypatch):
    glasses = "Glasses with a microphone and a speaker."
    assert declared(monkeypatch, {"SAGE_VOICE_LOCAL_BODY": glasses}) == {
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
