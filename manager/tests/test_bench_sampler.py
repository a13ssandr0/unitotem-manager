"""Benchmark sampler: CPU times, temperature, throttling, decoder path and hardware summary, from fake /proc and /sys trees."""
import os
from pathlib import Path
from types import SimpleNamespace

from utils.bench import sampler


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# /proc/stat

def test_cpu_times_busy_excludes_idle_and_iowait(tmp_path):
    stat = write(tmp_path / 'stat', 'cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8\n')
    busy, total = sampler.read_cpu_times(stat)
    assert total == 1000
    assert busy == 150


def test_cpu_times_missing_or_short_gives_none(tmp_path):
    assert sampler.read_cpu_times(tmp_path / 'absent') is None
    assert sampler.read_cpu_times(write(tmp_path / 'short', 'cpu 1 2 3\n')) is None
    assert sampler.read_cpu_times(write(tmp_path / 'bad', 'cpu 1 x 3 4 5 6 7 8\n')) is None


def test_cores_used_is_busy_share_times_cpu_count(tmp_path):
    a = (100, 1000)
    b = (100 + 400, 1000 + 800)     # 400 busy of 800 total jiffies = half of the machine
    assert sampler.cpu_cores_used(a, b, 4) == 2.0


def test_cores_used_none_when_not_computable():
    assert sampler.cpu_cores_used(None, (1, 2), 4) is None
    assert sampler.cpu_cores_used((5, 10), (5, 10), 4) is None      # no time elapsed
    assert sampler.cpu_cores_used((10, 100), (5, 200), 4) is None   # counter went backwards


def test_cores_used_clamped_to_cpu_count():
    assert sampler.cpu_cores_used((0, 100), (100, 110), 2) == 2.0


# temperature

def test_temperature_is_hottest_cpu_sensor(tmp_path):
    hwmon, thermal = tmp_path / 'hwmon', tmp_path / 'thermal'
    write(hwmon / 'hwmon0' / 'name', 'coretemp\n')
    write(hwmon / 'hwmon0' / 'temp1_input', '52000\n')
    write(hwmon / 'hwmon0' / 'temp2_input', '61500\n')
    write(hwmon / 'hwmon1' / 'name', 'nvme\n')
    write(hwmon / 'hwmon1' / 'temp1_input', '90000\n')          # not a CPU chip: ignored
    assert sampler.read_temperature(hwmon, thermal) == 61.5


def test_temperature_from_pi_thermal_zone(tmp_path):
    thermal = tmp_path / 'thermal'
    write(thermal / 'thermal_zone0' / 'type', 'cpu-thermal\n')
    write(thermal / 'thermal_zone0' / 'temp', '48300\n')
    write(thermal / 'thermal_zone1' / 'type', 'gpu-thermal\n')
    write(thermal / 'thermal_zone1' / 'temp', '70000\n')
    assert sampler.read_temperature(tmp_path / 'none', thermal) == 48.3


def test_temperature_none_without_sensors(tmp_path):
    assert sampler.read_temperature(tmp_path / 'none', tmp_path / 'none2') is None


# throttling

def test_throttle_now_bits(tmp_path):
    fw = write(tmp_path / 'get_throttled', '0x5\n')          # bit 0 and bit 2 now
    assert sampler.read_throttle(fw, tmp_path / 'none') == {'throttled': True, 'undervoltage': True}
    fw = write(tmp_path / 'ok', '0x0\n')
    assert sampler.read_throttle(fw, tmp_path / 'none') == {'throttled': False, 'undervoltage': False}


def test_throttle_since_boot_bits(tmp_path):
    fw = write(tmp_path / 'get_throttled', '0x50000\n')      # bit 16 and bit 18: happened since boot, not now
    assert sampler.read_throttle(fw, tmp_path / 'none', since_boot=True) == {'throttled': True, 'undervoltage': True}
    assert sampler.read_throttle(fw, tmp_path / 'none') == {'throttled': False, 'undervoltage': False}


def test_throttle_falls_back_to_rpi_volt_alarm(tmp_path):
    hwmon = tmp_path / 'hwmon'
    write(hwmon / 'hwmon0' / 'name', 'rpi_volt\n')
    write(hwmon / 'hwmon0' / 'in0_lcrit_alarm', '1\n')
    result = sampler.read_throttle(tmp_path / 'absent', hwmon)
    assert result == {'throttled': None, 'undervoltage': True}
    assert sampler.read_throttle(tmp_path / 'absent', hwmon, since_boot=True) == {'throttled': None, 'undervoltage': None}


def test_throttle_unknown_when_nothing_or_garbage(tmp_path):
    unknown = {'throttled': None, 'undervoltage': None}
    assert sampler.read_throttle(tmp_path / 'absent', tmp_path / 'none') == unknown
    fw = write(tmp_path / 'junk', 'not a mask\n')
    assert sampler.read_throttle(fw, tmp_path / 'none') == unknown


# decoder path

def test_v4l2_decoder_name_wins():
    lines = ['found decoder h264_v4l2m2m for id 27']
    assert sampler.classify_decoder_path(lines, []) == 'v4l2'


def test_vaapi_decoder_name():
    assert sampler.classify_decoder_path(['found decoder h264_vaapi for id 27'], []) == 'vaapi'


def test_video_device_open_is_v4l2():
    assert sampler.classify_decoder_path([], ['/dev/video10']) == 'v4l2'


def test_qt_vaapi_and_drm_lines():
    vaapi = ['qt.multimedia.ffmpeg.hwaccelvaapi: >>>> Creating VAAPI HW accelerator']
    assert sampler.classify_decoder_path(vaapi, []) == 'vaapi'
    drm = ['qt.multimedia.ffmpeg.hwaccel.drm: >>>> Creating DRM PRIME zero-copy converter']
    assert sampler.classify_decoder_path(drm, []) == 'drm'
    assert sampler.classify_decoder_path(['qt.multimedia.ffmpeg.hwaccel: Selected format 1 for zero-copy display'], []) == 'drm'


def test_software_needs_no_hw_evidence_and_a_software_decoder():
    lines = ['qt.multimedia.playbackengine.codec: found decoder h264 for id 27',
             'qt.multimedia.playbackengine.codec: No HW decoder found']
    assert sampler.classify_decoder_path(lines, []) == 'software'


def test_hw_device_ok_without_named_path_is_unknown():
    lines = ['found decoder h264 for id 27', 'qt.multimedia.ffmpeg.hwaccel: HW device is OK',
             'qt.multimedia.playbackengine.codec: Failed to open FFmpeg codec context: Invalid argument']
    assert sampler.classify_decoder_path(lines, []) == 'unknown'


def test_quoted_decoder_names_of_the_real_log_are_read():
    lines = ['qt.multimedia.playbackengine.codec: found decoder "h264_v4l2m2m" for id h264']
    assert sampler.classify_decoder_path(lines, []) == 'v4l2'


def test_software_decoder_after_a_failed_hardware_decoder_is_software():
    lines = ['qt.multimedia.ffmpeg.hwaccel: Found potential codec "vp9_v4l2m2m" for hw accel drm ; Checking the hw device...',
             'qt.multimedia.ffmpeg.hwaccel: HW device is OK',
             'qt.multimedia.playbackengine.codec: found decoder "vp9_v4l2m2m" for id vp9',
             'qt.multimedia.playbackengine.codec: "Failed to open FFmpeg codec context: Invalid argument"',
             'qt.multimedia.playbackengine.codec: found decoder "vp9" for id vp9']
    assert sampler.classify_decoder_path(lines, []) == 'software'


def test_no_evidence_is_unknown():
    assert sampler.classify_decoder_path([], []) == 'unknown'
    assert sampler.classify_decoder_path(None, None) == 'unknown'
    assert sampler.classify_decoder_path(['found decoder h264 for id 27'], []) == 'unknown'


def test_other_hardware_decoder_is_unknown():
    assert sampler.classify_decoder_path(['found decoder h264_cuvid for id 27'], []) == 'unknown'


def test_open_devices_lists_decoder_nodes_only(tmp_path):
    fd = tmp_path / '4242' / 'fd'
    fd.mkdir(parents=True)
    os.symlink('/dev/video10', fd / '3')
    os.symlink('/dev/dri/renderD128', fd / '4')
    os.symlink('/dev/video10', fd / '5')
    os.symlink('/dev/null', fd / '6')
    os.symlink('socket:[123]', fd / '7')
    assert sampler.open_decoder_devices(4242, tmp_path) == ['/dev/dri/renderD128', '/dev/video10']


def test_open_devices_bad_or_missing_pid_is_empty(tmp_path):
    assert sampler.open_decoder_devices(999, tmp_path) == []
    assert sampler.open_decoder_devices('../etc', tmp_path) == []


# hardware summary

def test_hardware_from_fake_trees(tmp_path):
    model = write(tmp_path / 'model', 'Raspberry Pi 4 Model B Rev 1.4\x00')
    meminfo = write(tmp_path / 'meminfo', 'MemTotal:        7980544 kB\nMemFree: 1 kB\n')
    cpuinfo = write(tmp_path / 'cpuinfo', 'processor : 0\nmodel name : ARMv8 Cortex-A72\n')
    gpu = SimpleNamespace(name='vaapi')
    hw = sampler.hardware(device_tree=model, dmi=tmp_path / 'nodmi', cpuinfo=cpuinfo, meminfo=meminfo,
                          machine_arch='aarch64', cpu_count=4, gpu_profile=lambda: gpu)
    assert hw == {'board': 'pi4', 'arch': 'arm64', 'cpu_cores': 4, 'cpu_name': 'ARMv8 Cortex-A72',
                  'ram_mb': 7793, 'gpu_driver': 'vaapi', 'machine': 'Raspberry Pi 4 Model B Rev 1.4'}


def test_hardware_unknown_sources_are_none(tmp_path):
    gpu = SimpleNamespace(name='unknown')
    hw = sampler.hardware(device_tree=tmp_path / 'a', dmi=tmp_path / 'b', cpuinfo=tmp_path / 'c',
                          meminfo=tmp_path / 'd', machine_arch='riscv64', cpu_count=2, gpu_profile=lambda: gpu)
    assert hw['arch'] == 'other'
    assert hw['ram_mb'] is None and hw['cpu_name'] is None and hw['machine'] is None
    assert hw['cpu_cores'] == 2
