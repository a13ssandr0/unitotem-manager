"""VA-API render node choice on hybrid-GPU PCs: the display GPU's kernel driver goes to Qt Multimedia through the
environment. Fake /sys trees in tmp_path; no Qt, no real file is read."""
import os

import pytest
from loguru import logger

from unitotem_viewer.native import platform as plat
from utils.system import vaapi


def tree(tmp_path, gpus, extra_cards=()):
    """gpus: (render node or None, card, kernel driver, connector status or None, boot_vga) per PCI device."""
    sysd, pci = tmp_path / "sys", tmp_path / "pci"
    sysd.mkdir()
    for i, (render, card, driver, status, boot_vga) in enumerate(gpus):
        pdev = pci / f"0000:0{i}:00.0"
        pdev.mkdir(parents=True)
        (pdev / "boot_vga").write_text("1\n" if boot_vga else "0\n")
        drv = pci / "drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        os.symlink(drv, pdev / "driver")
        for name in (n for n in (render, card) if n):
            (sysd / name).mkdir()
            os.symlink(pdev, sysd / name / "device")
        if status:
            conn = sysd / f"{card}-HDMI-A-1"
            conn.mkdir()
            (conn / "status").write_text(status + "\n")
    return str(sysd)


def pick(tmp_path, gpus, env=None, pi=False):
    sysd = tree(tmp_path, gpus)
    compat = tmp_path / "compatible"
    compat.write_bytes(b"raspberrypi,5-model-b\0brcm,bcm2712\0" if pi else b"")
    env = {} if env is None else env
    return plat.select_vaapi_device(env, sysd, str(compat)), env


def test_hybrid_intel_display_radeon_render_first(tmp_path):
    got, env = pick(tmp_path, [("renderD128", "card0", "radeon", "disconnected", False),
                               ("renderD129", "card1", "i915", "connected", True)])
    assert got == "i915" and env == {"UNITOTEM_VAAPI_KERNEL_DRIVER": "i915"}


def test_display_on_amdgpu_with_intel_second_gpu(tmp_path):
    got, env = pick(tmp_path, [("renderD128", "card0", "i915", "disconnected", False),
                               ("renderD129", "card1", "amdgpu", "connected", True)])
    assert got == "amdgpu" and env["UNITOTEM_VAAPI_KERNEL_DRIVER"] == "amdgpu"


def test_several_connected_prefers_boot_vga(tmp_path):
    got, _ = pick(tmp_path, [("renderD128", "card0", "amdgpu", "connected", False),
                             ("renderD129", "card1", "i915", "connected", True)])
    assert got == "i915"


def test_single_node_sets_nothing(tmp_path):
    got, env = pick(tmp_path, [("renderD128", "card0", "i915", "connected", True)])
    assert got is None and env == {}


def test_same_kernel_driver_sets_nothing_and_logs(tmp_path):
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="INFO")
    try:
        got, env = pick(tmp_path, [("renderD128", "card0", "amdgpu", "disconnected", False),
                                   ("renderD129", "card1", "amdgpu", "connected", True)])
    finally:
        logger.remove(sink)
    assert got is None and env == {}
    assert any("several render nodes use amdgpu" in line for line in lines)


def test_explicit_environment_is_kept(tmp_path):
    gpus = [("renderD128", "card0", "radeon", "disconnected", False), ("renderD129", "card1", "i915", "connected", True)]
    got, env = pick(tmp_path, gpus, {"UNITOTEM_VAAPI_KERNEL_DRIVER": "amdgpu"})
    assert got is None and env == {"UNITOTEM_VAAPI_KERNEL_DRIVER": "amdgpu"}
    (tmp_path / "b").mkdir()
    got, env = pick(tmp_path / "b", gpus, {"UNITOTEM_VAAPI_VENDOR_ID": "0x8086"})
    assert got is None and env == {"UNITOTEM_VAAPI_VENDOR_ID": "0x8086"}


def test_raspberry_pi_sets_nothing(tmp_path):
    got, env = pick(tmp_path, [("renderD128", "card0", "vc4", "connected", False),
                               ("renderD129", "card1", "v3d", None, False)], pi=True)
    assert got is None and env == {}


def test_display_gpu_without_render_node_sets_nothing(tmp_path):
    got, _ = pick(tmp_path, [("renderD128", "card0", "i915", "disconnected", True),
                             ("renderD129", "card1", "amdgpu", "disconnected", False),
                             (None, "card2", "udl", "connected", False)])
    assert got is None


@pytest.mark.parametrize("driver", ["nvidia", "virtio-pci", "vc4"])
def test_driver_name_not_matching_ffmpeg_sets_nothing(tmp_path, driver):
    got, _ = pick(tmp_path, [("renderD128", "card0", "i915", "disconnected", False),
                             ("renderD129", "card1", driver, "connected", True)])
    assert got is None


def test_missing_sysfs_sets_nothing(tmp_path):
    assert vaapi.display_kernel_driver(str(tmp_path / "nothing"))[0] is None
