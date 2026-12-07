"""LogCapture of the benchmark: the multimedia log lines of a video step are read from stderr through an unnamed file; no Python
message handler is installed (a Qt thread calling it while the main thread holds the interpreter lock deadlocks the process)."""
import os

import pytest

pytest.importorskip('PySide6.QtCore')

from unitotem_viewer.native import bench  # noqa: E402


def test_collects_multimedia_lines_and_passes_the_others_on(tmp_path, capfd):
    log = bench.LogCapture()
    log.start(str(tmp_path))
    os.write(2, b'qt.multimedia.ffmpeg.hwaccel: Using above hw context.\n')
    os.write(2, b'Input #0, mov,mp4,m4a,3gp,3g2,mj2, from clip.mp4:\n')
    os.write(2, b'unrelated manager line\n')
    log.stop()
    assert list(log.lines) == ['qt.multimedia.ffmpeg.hwaccel: Using above hw context.',
                               'Input #0, mov,mp4,m4a,3gp,3g2,mj2, from clip.mp4:']
    assert 'unrelated manager line' in capfd.readouterr().err
    assert os.listdir(tmp_path) == []                       # the file has no name


def test_stderr_is_restored_and_stop_is_idempotent(tmp_path, capfd):
    log = bench.LogCapture()
    log.start(str(tmp_path))
    log.start(str(tmp_path))
    log.stop()
    log.stop()
    os.write(2, b'after\n')
    assert 'after' in capfd.readouterr().err
    assert list(log.lines) == []


def test_the_decoder_path_is_found_in_the_captured_lines(tmp_path):
    from utils.bench.sampler import classify_decoder_path
    log = bench.LogCapture()
    log.start(str(tmp_path))
    os.write(2, b'qt.multimedia.playbackengine.codec: found decoder "h264" for id h264\n')
    os.write(2, b'qt.multimedia.ffmpeg.hwaccelvaapi: >>>> Creating VAAPI HW accelerator\n')
    log.stop()
    assert classify_decoder_path(list(log.lines), []) == 'vaapi'
