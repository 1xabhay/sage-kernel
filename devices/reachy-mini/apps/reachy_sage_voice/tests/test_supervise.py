"""Supervision (LAYERS.md §1a row 8): reconnect pacing and the mic beam after a reboot."""

import logging
import subprocess
import urllib.error

from test_chip import BEFORE, ROBOT, fake

from reachy_sage_voice import supervise


def test_reconnects_back_off_doubling_to_a_cap():
    assert [supervise.backoff(n) for n in range(6)] == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0]


def test_a_beam_a_reboot_reset_is_routed_again(tmp_path):
    # The chip saves nothing: a robot reboot puts the ASR beam back off R (R2, owner O5).
    state, written, get, write = fake()
    supervise.beam(ROBOT, get, write, tmp_path / "before.json")
    assert state["AUDIO_MGR_OP_R"] == [7, 3] and written


def test_a_routed_beam_is_left_alone(tmp_path):
    _, written, get, write = fake({**BEFORE, "AUDIO_MGR_OP_R": [7, 3]})
    supervise.beam(ROBOT, get, write, tmp_path / "before.json")
    assert written == []


def test_a_chip_that_cannot_be_read_is_logged_not_raised(tmp_path, caplog):
    def get(url, timeout):
        raise urllib.error.URLError("no route to host")

    def write(robot, name, values):
        raise AssertionError("nothing is written blind")

    with caplog.at_level(logging.WARNING):
        supervise.beam(ROBOT, get, write, tmp_path / "before.json")
    assert "no route to host" in caplog.text


def test_a_robot_without_the_ssh_key_keeps_its_routing_and_the_voice_is_told_how(tmp_path, caplog):
    # A stranger's robot has no key of this Mac's: every write fails, the put-back too. That
    # raised out of beam() and stopped the voice at its first connect.
    state, _, get, _ = fake()

    def write(robot, name, values):
        raise subprocess.CalledProcessError(255, ["ssh", robot])

    with caplog.at_level(logging.WARNING):
        supervise.beam(ROBOT, get, write, tmp_path / "before.json")
    assert state == BEFORE
    assert f"ssh-copy-id {ROBOT}" in caplog.text
    assert not supervise.health.TABLE["voice.beam"].ok


def test_the_wait_stays_at_the_cap_however_long_the_robot_is_gone():
    # After 1024 failed connections (about three hours with the robot off) the doubling no longer
    # fit a float: the voice died with OverflowError and launchd restarted it, 44 times in the log.
    assert supervise.backoff(1024) == supervise.MAX_BACKOFF_S
    assert supervise.backoff(10**6) == supervise.MAX_BACKOFF_S
