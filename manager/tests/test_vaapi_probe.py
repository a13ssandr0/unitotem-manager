"""VA-API decoder probe: pure parsing, fake libva object, fake /sys and /dev trees (nothing real is touched)."""
import asyncio
import os
import threading

from api.ws.endpoints import WS  # noqa: F401  (the registry loads first, as in the app)
from api.ws.responses import WSBroadcast
from unitotem_node.api import display as display_module
from unitotem_node.api.display import Display
from utils.system import vaapi

# VAProfile numbers from va.h
H264_MAIN, HEVC_MAIN, VP9_0, AV1_0, MPEG2_MAIN, VP8, JPEG, VC1_MAIN, H264_ENC_ONLY = 6, 17, 19, 32, 1, 14, 12, 9, 7


def test_codecs_from_profiles_maps_and_orders():
    got = vaapi.codecs_from_profiles([VC1_MAIN, JPEG, VP8, MPEG2_MAIN, AV1_0, VP9_0, HEVC_MAIN, 18, H264_MAIN, 13])
    assert got == ["H.264", "HEVC", "VP9", "AV1", "MPEG-2", "VP8", "MJPEG", "VC-1"]


def test_codecs_ignore_unknown_and_protected_profiles():
    assert vaapi.codecs_from_profiles([-1, 35, 999]) == []


class FakeLib:
    """libva stand-in: entrypoints per profile; 6 = EncSlice only for the encode-only case."""

    def __init__(self, vendor=b"Intel iHD driver", profiles=None, init=0, hang=None):
        self.profiles = profiles if profiles is not None else {H264_MAIN: [1, 6], HEVC_MAIN: [6], VP9_0: [1]}
        self.init, self.hang, self.terminated = init, hang, 0
        self.vendor = vendor

    def vaGetDisplayDRM(self, fd):
        return 1234

    def vaInitialize(self, dpy, major, minor):
        if self.hang:
            self.hang.wait(10)
        return self.init

    def vaTerminate(self, dpy):
        self.terminated += 1

    def vaQueryVendorString(self, dpy):
        return self.vendor

    def vaMaxNumProfiles(self, dpy):
        return 64

    def vaMaxNumEntrypoints(self, dpy):
        return 16

    def vaQueryConfigProfiles(self, dpy, arr, n):
        for i, p in enumerate(self.profiles):
            arr[i] = p
        n._obj.value = len(self.profiles)
        return 0

    def vaQueryConfigEntrypoints(self, dpy, profile, arr, n):
        eps = self.profiles[profile]
        for i, e in enumerate(eps):
            arr[i] = e
        n._obj.value = len(eps)
        return 0


def make_tree(tmp_path, nodes=(("renderD128", "card0", "radeon", False), ("renderD129", "card1", "i915", True))):
    """/dev/dri with render nodes and a /sys/class/drm whose cards share a PCI device with their render node."""
    dev, sysd, pci = tmp_path / "dev", tmp_path / "sys", tmp_path / "pci"
    dev.mkdir()
    sysd.mkdir()
    for i, (render, card, driver, connected) in enumerate(nodes):
        (dev / render).write_text("")
        pdev = pci / f"0000:0{i}:00.0"
        pdev.mkdir(parents=True)
        (pdev / "vendor").write_text("0x8086\n" if driver == "i915" else "0x1002\n")
        (pdev / "device").write_text("0x0116\n")
        drv = pci / "drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        os.symlink(drv, pdev / "driver")
        for name in (render, card):
            (sysd / name).mkdir()
            os.symlink(pdev, sysd / name / "device")
        conn = sysd / f"{card}-LVDS-1"
        conn.mkdir()
        (conn / "status").write_text("connected\n" if connected else "disconnected\n")
    return dev, sysd


def probe(tmp_path, lib, **kw):
    dev, sysd = make_tree(tmp_path)
    return vaapi.probe_nodes(loader=lambda: lib, dev_dir=str(dev), sys_drm=str(sysd), use_cache=False, **kw)


def test_describe_node_driver_and_screen(tmp_path):
    dev, sysd = make_tree(tmp_path)
    a, b = (vaapi.describe_node(n, str(sysd)) for n in ("renderD128", "renderD129"))
    assert (a["kernel_driver"], a["drives_screen"], a["name"]) == ("radeon", False, "AMD 0x0116")
    assert (b["kernel_driver"], b["drives_screen"], b["name"]) == ("i915", True, "Intel 0x0116")


def test_probe_reports_decode_entrypoints_only(monkeypatch, tmp_path):
    # the fake codec query is driven by faked ctypes arrays: replace the thin ctypes layer
    monkeypatch.setattr(vaapi, "_query_node", lambda lib, path: {"vendor": "Intel iHD driver", "decode_profiles": [6, 19]})
    nodes = probe(tmp_path, object())
    assert [n["node"] for n in nodes] == ["renderD128", "renderD129"]
    assert nodes[1]["codecs"] == ["H.264", "VP9"] and nodes[1]["va_driver"] == "Intel iHD driver"
    assert nodes[1]["drives_screen"] is True and "error" not in nodes[1]


def test_query_node_with_fake_libva(tmp_path):
    f = tmp_path / "node"
    f.write_text("")
    lib = FakeLib()
    out = vaapi._query_node(lib, str(f))
    assert out == {"vendor": "Intel iHD driver", "decode_profiles": [H264_MAIN, VP9_0]}
    assert lib.terminated == 1


def test_query_node_init_failure_does_not_terminate(tmp_path):
    f = tmp_path / "node"
    f.write_text("")
    lib = FakeLib(init=2)
    try:
        vaapi._query_node(lib, str(f))
        raise AssertionError("no error")
    except RuntimeError as exc:
        assert "init" in str(exc)
    assert lib.terminated == 0


def test_node_error_is_isolated(monkeypatch, tmp_path):
    def fake(lib, path):
        if path.endswith("renderD128"):
            raise OSError("Permission denied")
        return {"vendor": "v", "decode_profiles": [6]}
    monkeypatch.setattr(vaapi, "_query_node", fake)
    nodes = probe(tmp_path, object())
    assert nodes[0]["error"] == "Permission denied" and nodes[0]["codecs"] == []
    assert nodes[1]["codecs"] == ["H.264"]


def test_node_unexpected_exception_gives_class_name(monkeypatch, tmp_path):
    monkeypatch.setattr(vaapi, "_query_node", lambda lib, path: 1 / 0)
    assert probe(tmp_path, object())[0]["error"] == "ZeroDivisionError"


def test_hung_node_times_out_and_others_still_run(monkeypatch, tmp_path):
    release = threading.Event()

    def fake(lib, path):
        if path.endswith("renderD128"):
            release.wait(10)
        return {"vendor": "v", "decode_profiles": [6]}
    monkeypatch.setattr(vaapi, "_query_node", fake)
    try:
        nodes = probe(tmp_path, object(), timeout=0.2)
    finally:
        release.set()
    assert nodes[0]["error"] == "timeout" and nodes[1]["codecs"] == ["H.264"]


def test_libva_missing(tmp_path):
    dev, sysd = make_tree(tmp_path)
    nodes = vaapi.probe_nodes(loader=lambda: None, dev_dir=str(dev), sys_drm=str(sysd), use_cache=False)
    assert [n["error"] for n in nodes] == ["libva missing"] * 2


def test_no_render_nodes(tmp_path):
    assert vaapi.probe_nodes(loader=lambda: None, dev_dir=str(tmp_path), sys_drm=str(tmp_path), use_cache=False) == []


def test_cache_probes_once_until_refresh(monkeypatch, tmp_path):
    dev, sysd = make_tree(tmp_path)
    calls = []
    monkeypatch.setattr(vaapi, "_cache", None)
    monkeypatch.setattr(vaapi, "_query_node", lambda lib, path: calls.append(path) or {"vendor": "", "decode_profiles": []})
    kw = dict(loader=lambda: object(), dev_dir=str(dev), sys_drm=str(sysd))
    vaapi.probe_nodes(**kw)
    vaapi.probe_nodes(**kw)
    assert len(calls) == 2  # two nodes, one run
    vaapi.probe_nodes(True, **kw)
    assert len(calls) == 4


def test_ctypes_query_buffers_are_bounded(tmp_path):
    f = tmp_path / "node"
    f.write_text("")

    class Greedy(FakeLib):
        def vaMaxNumProfiles(self, dpy):
            return 10 ** 9

    assert vaapi._query_node(Greedy(), str(f))["vendor"] == "Intel iHD driver"


def test_api_video_decoders_shape(monkeypatch):
    sample = [{"node": "renderD128", "kernel_driver": "i915", "name": "Intel", "va_driver": "iHD", "drives_screen": True,
               "codecs": ["H.264"], "pci_vendor": "", "pci_device": ""}]
    seen = []
    monkeypatch.setattr(vaapi, "probe_nodes", lambda refresh=False: seen.append(refresh) or sample)
    monkeypatch.setattr(display_module.Display.video_decoders, "api_path", "Settings/Display/video_decoders", raising=False)
    api = Display(None, None)
    r1 = asyncio.run(api.video_decoders())
    r2 = asyncio.run(api.video_decoders(refresh=True))
    assert isinstance(r1, WSBroadcast) and r1.kwargs == {"nodes": sample}
    assert seen == [False, True] and r2.kwargs == {"nodes": sample}



def set_runtime(sysd, node, status):
    power = sysd / node / "device" / "power"
    power.mkdir(exist_ok=True)
    (power / "runtime_status").write_text(status + "\n")


class OpenLog:
    def __init__(self):
        self.paths = []

    def __call__(self, lib, path):
        self.paths.append(os.path.basename(path))
        return {"vendor": "v", "decode_profiles": [H264_MAIN]}


def test_every_node_is_probed_and_reports_whether_it_was_active(monkeypatch, tmp_path):
    dev, sysd = make_tree(tmp_path)
    set_runtime(sysd, "renderD128", "suspended")
    set_runtime(sysd, "renderD129", "active")
    log = OpenLog()
    monkeypatch.setattr(vaapi, "_query_node", log)
    for refresh in (False, True):
        nodes = vaapi.probe_nodes(refresh, loader=lambda: object(), dev_dir=str(dev), sys_drm=str(sysd), use_cache=False)
        assert [n["active"] for n in nodes] == [False, True]
        assert [n["codecs"] for n in nodes] == [["H.264"], ["H.264"]] and "error" not in nodes[0]
    assert log.paths == ["renderD128", "renderD129", "renderD128", "renderD129"]


def test_node_without_runtime_pm_counts_as_active(monkeypatch, tmp_path):
    dev, sysd = make_tree(tmp_path)
    monkeypatch.setattr(vaapi, "_query_node", OpenLog())
    nodes = vaapi.probe_nodes(loader=lambda: object(), dev_dir=str(dev), sys_drm=str(sysd), use_cache=False)
    assert all(n["active"] for n in nodes)


def test_libva_missing_still_reports_the_power_state(tmp_path):
    dev, sysd = make_tree(tmp_path)
    set_runtime(sysd, "renderD128", "suspended")
    def no_libva():
        raise OSError("no libva")
    nodes = vaapi.probe_nodes(loader=no_libva, dev_dir=str(dev), sys_drm=str(sysd), use_cache=False)
    assert nodes[0]["active"] is False and nodes[0]["error"] == "libva missing"


def test_is_suspended_reads_runtime_status(tmp_path):
    dev, sysd = make_tree(tmp_path)
    set_runtime(sysd, "renderD128", "suspended")
    assert vaapi.is_suspended("renderD128", str(sysd)) and not vaapi.is_suspended("renderD129", str(sysd))
