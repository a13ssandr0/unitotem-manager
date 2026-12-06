"""Native viewer glue: uploads and PDF shows of the stage, the keyboard and Wi-Fi of the stage, the first-frame gate of a window,
the DevTools binding that makes a focused page the window's page, and the app-level handlers they call. Offscreen Qt, tmp_path
folders for every path, no board and no real system file. The app handlers run on a bare object (no Qt application is built)."""
import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

QtGui = pytest.importorskip('PySide6.QtGui')
from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtTest import QSignalSpy  # noqa: E402

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
_APP = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])

from unitotem_viewer.native import app as app_mod, panes, pdf, stage as stage_mod  # noqa: E402
from unitotem_viewer.native.windows import NativeWindow, WindowState  # noqa: E402


def localise(controller, payload):
    return controller._localise(panes.normalize_show(payload), payload)


@pytest.fixture
def uploads(tmp_path):
    folder = tmp_path / 'uploaded'
    folder.mkdir()
    return folder


@pytest.fixture
def controller(uploads, tmp_path):
    return stage_mod.StageController(debug_port=0, uploads_dir=str(uploads), pdf_cache_dir=str(tmp_path / 'pdf-cache'))


# ── local_upload ──

def test_local_upload_accepts_the_manager_address(uploads):
    target = uploads / 'clip one.png'
    target.write_bytes(b'x')
    expected = os.path.join(str(uploads), 'clip one.png')
    for src in ('https://localhost/uploaded/clip%20one.png',
                'https://127.0.0.1/uploaded/clip%20one.png',
                'https://127.0.0.1:8443/uploaded/clip%20one.png',
                'https://localhost:443/uploaded/clip%20one.png'):
        assert stage_mod.local_upload(src, str(uploads)) == expected, src


def test_local_upload_plain_and_percent_decoded_names(uploads):
    (uploads / 'plain.mp4').write_bytes(b'x')
    (uploads / 'a+b.png').write_bytes(b'x')
    assert stage_mod.local_upload('https://localhost/uploaded/plain.mp4', str(uploads)) == os.path.join(str(uploads), 'plain.mp4')
    assert stage_mod.local_upload('https://localhost/uploaded/a%2Bb.png', str(uploads)) == os.path.join(str(uploads), 'a+b.png')


@pytest.mark.parametrize('src', [
    'https://localhost/uploaded/..',                 # dot segment
    'https://localhost/uploaded/%2e%2e',             # the same, percent-encoded
    'https://localhost/uploaded/..%2foutside.png',   # traversal: the target exists, it must still be refused
    'https://localhost/uploaded/%2Fabsolute.png',
    'https://localhost/uploaded/sub%2Fclip.png',
    'https://localhost/uploaded/a%5Cb.png',          # backslash
    'https://localhost/uploaded/a%00.png',           # NUL
    'https://localhost/uploaded/missing.png',        # not on disk
    'https://localhost/uploaded/subdir',             # a folder, not a file
    'https://example.com/uploaded/clip.png',         # other host
    'https://localhost.example/uploaded/clip.png',
    'http://localhost/uploaded/clip.png',            # not https
    'https://localhost/other/clip.png',              # other path
    'https://localhost/uploaded/clip.png/extra',
    'https://localhost/uploaded/clip.png?x=1',
    'https://localhost/uploaded/',
    'file:///etc/passwd',
    '',
])
def test_local_upload_refuses(uploads, tmp_path, src):
    (uploads / 'clip.png').write_bytes(b'x')
    (uploads / 'subdir').mkdir()
    (tmp_path / 'outside.png').write_bytes(b'x')
    (tmp_path / 'Absolute.png').write_bytes(b'x')
    assert stage_mod.local_upload(src, str(uploads)) is None


# ── StageController._localise ──

def test_localise_image_address_becomes_a_file(controller, uploads):
    (uploads / 'pic.png').write_bytes(b'x')
    shown = localise(controller, {'src': 'https://localhost/uploaded/pic.png', 'container': 2})
    assert shown['src'] == 'file://' + os.path.join(str(uploads), 'pic.png')
    assert shown['container'] == 'image'


def test_localise_other_address_is_left_alone(controller):
    shown = localise(controller, {'src': 'https://example.com/a.png', 'container': 2})
    assert shown['src'] == 'https://example.com/a.png' and shown['container'] == 'image'


def test_localise_pdf_show_becomes_the_pdf_container(controller, uploads):
    payload = {'src': 'https://localhost/pdf-view?file=deck.pdf&page=3&fit=cover&bg=rgb(1,2,3)', 'container': 1}
    shown = localise(controller, payload)
    expected_file = os.path.join(str(uploads), 'deck.pdf')
    assert shown['container'] == 'pdf'
    assert shown['pdfFile'] == expected_file
    assert shown['pdfPage'] == 3
    assert shown['fit'] == 1                         # cover
    assert shown['bg'] == '#010203'
    assert shown['src'] == 'file://' + expected_file


@pytest.mark.parametrize('name', ['sub%2Fdeck.pdf', '..%2Fdeck.pdf', 'deck%00.pdf'])
def test_localise_pdf_name_with_a_slash_is_no_pdf(controller, name):
    payload = {'src': f'https://localhost/pdf-view?file={name}&page=2', 'container': 1}
    shown = localise(controller, payload)
    assert shown['container'] != 'pdf'
    assert 'pdfFile' not in shown
    assert shown['src'] == payload['src']


# ── typed text, special keys, keyboard focus ──

def test_type_text_is_bounded_to_64_characters(controller):
    spy = QSignalSpy(controller.keyInput)
    controller.typeText('a' * 64)
    controller.typeText('a' * 65)
    controller.typeText('')
    assert spy.count() == 1
    assert spy.at(0) == ['text', 'a' * 64]


@pytest.mark.parametrize('key', ['Backspace', 'Tab', 'Enter', 'Escape', 'Delete', 'Home', 'End',
                                 'ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown'])
def test_press_key_passes_each_whitelisted_key(controller, key):
    spy = QSignalSpy(controller.keyInput)
    controller.pressKey(key)
    assert spy.at(0) == ['key', key]


@pytest.mark.parametrize('key', ['', 'a', 'enter', 'ENTER', 'Shift', 'Enter ', 'ArrowLeft;rm', 'F5'])
def test_press_key_refuses_anything_else(controller, key):
    spy = QSignalSpy(controller.keyInput)
    controller.pressKey(key)
    assert spy.count() == 0


def test_keyboard_seq_counts_every_focus_report(controller):
    spy = QSignalSpy(controller.keyboardChanged)
    assert controller.keyboardSeq == 0
    controller.keyboardFocus(True, 'email')
    controller.keyboardFocus(True, 'email')          # the same field touched again: counts
    assert controller.keyboardSeq == 2
    controller.keyboardFocus(False, '')
    assert controller.keyboardSeq == 3
    assert spy.count() == 3
    assert controller.keyboardFocused is False and controller.keyboardKind == ''


# ── field rectangle of a pane ──

def test_field_reported_pane_zero_is_the_main_pane(controller):
    spy = QSignalSpy(controller.fieldRect)
    controller.fieldReported(0, [1, 2, 3, 4, 100, 50])
    assert spy.count() == 1
    assert spy.at(0)[0] == controller.book.main == 1
    assert list(spy.at(0)[1]) == [1, 2, 3, 4, 100, 50]


def test_field_reported_named_pane(controller):
    spy = QSignalSpy(controller.fieldRect)
    controller.fieldReported(2, [0, 0, 10, 10, 20, 20])
    assert spy.at(0)[0] == 2


@pytest.mark.parametrize('rect', [[], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6, 7]])
def test_field_reported_ignores_a_rectangle_not_six_long(controller, rect):
    spy = QSignalSpy(controller.fieldRect)
    controller.fieldReported(0, rect)
    assert spy.count() == 0


# ── Wi-Fi of the Welcome page ──

def test_set_wifi_with_and_without_ssid(controller):
    spy = QSignalSpy(controller.wifiChanged)
    controller.setWifi({'ssid': 'Totem-Setup', 'password': 'secret-1', 'qrcode': '<svg/>'})
    assert dict(controller.wifi) == {'ssid': 'Totem-Setup', 'password': 'secret-1', 'qrcode': '<svg/>'}
    controller.setWifi({'password': 'no-ssid'})
    assert dict(controller.wifi) == {}
    controller.setWifi('not a dict')
    assert dict(controller.wifi) == {}
    assert spy.count() == 3


# ── first content ──

def test_first_content_is_emitted_once(controller):
    first = QSignalSpy(controller.firstContent)
    loaded = QSignalSpy(controller.paneLoaded)
    controller.reportLoaded(1, 'https://example.com/a')
    controller.reportLoaded(1, 'https://example.com/b')
    controller.reportLoaded(2, 'https://example.com/c')
    assert first.count() == 1
    assert loaded.count() == 3


def test_first_content_not_emitted_by_a_failure(controller):
    first = QSignalSpy(controller.firstContent)
    controller.reportFailed(1, 'https://example.com/a', 'render')
    assert first.count() == 0


# ── prune_cache ──

def test_prune_cache_keeps_only_contents_still_in_use(tmp_path):
    cache = tmp_path / 'cache'
    kept_pdf, gone_pdf = tmp_path / 'kept.pdf', tmp_path / 'gone.pdf'
    kept_pdf.write_bytes(b'%PDF-1.4 kept content')
    gone_pdf.write_bytes(b'%PDF-1.4 gone content')
    kept, gone = pdf.content_hash(str(kept_pdf)), pdf.content_hash(str(gone_pdf))
    (cache / kept / 'set1').mkdir(parents=True)
    (cache / gone / 'set1').mkdir(parents=True)
    (cache / '.hidden').mkdir()
    (cache / 'loose.txt').write_bytes(b'1')
    (cache / kept / 'set1' / '000001.webp').write_bytes(b'page')

    pdf.prune_cache(str(cache), [str(kept_pdf), str(tmp_path / 'missing.pdf')])

    assert sorted(os.listdir(cache)) == sorted([kept, '.hidden', 'loose.txt'])
    assert os.listdir(cache / kept / 'set1') == ['000001.webp']


def test_prune_cache_drops_the_cache_of_a_changed_file(tmp_path):
    cache = tmp_path / 'cache'
    path = tmp_path / 'deck.pdf'
    path.write_bytes(b'%PDF-1.4 first version')
    old = pdf.content_hash(str(path))
    (cache / old / 'set1').mkdir(parents=True)
    path.write_bytes(b'%PDF-1.4 second version, longer')
    new = pdf.content_hash(str(path))
    assert new != old
    pdf.prune_cache(str(cache), [str(path)])
    assert not (cache / old).exists()
    assert os.listdir(cache) == []
    (cache / new).mkdir(parents=True)
    pdf.prune_cache(str(cache), [str(path)])
    assert os.listdir(cache) == [new]


def test_prune_cache_with_empty_list_and_missing_folder(tmp_path):
    cache = tmp_path / 'cache'
    (cache / 'abc').mkdir(parents=True)
    pdf.prune_cache(str(cache), [])
    assert os.listdir(cache) == []
    pdf.prune_cache(str(tmp_path / 'no-such-folder'), [])          # no error


# ── NativeCdp._binding: the focused page becomes the window's page ──

def make_cdp(on_field=None):
    focus = []
    cdp = app_mod.NativeCdp(0, lambda *args: focus.append(args), None, '', resolve=lambda url: 1, on_field=on_field)
    return cdp, focus


def page_session(cdp, session='S1', window=1, kind='page', url='https://example.org/form'):
    cdp._sessions[session] = {'type': kind, 'window': window, 'page': session if kind == 'page' else 'S1', 'target': 'T-' + session}
    cdp._urls[session] = url


def test_focus_in_a_page_makes_it_the_window_page_and_reports_the_field():
    fields = []
    cdp, focus = make_cdp(on_field=lambda url, rect: fields.append((url, rect)))
    page_session(cdp)
    cdp._pages[1] = 'OTHER'
    payload = json.dumps({'on': True, 'rect': [1, 2, 3, 4, 100, 50], 'type': 'text'})
    asyncio.run(cdp._binding('S1', 'utFocus', payload))
    assert cdp._pages[1] == 'S1'
    assert fields == [('https://example.org/form', [1, 2, 3, 4, 100, 50])]
    assert focus == [(1, 'S1/', True, 'text', False)]


def test_focus_lost_changes_nothing_but_is_reported():
    fields = []
    cdp, focus = make_cdp(on_field=lambda url, rect: fields.append((url, rect)))
    page_session(cdp)
    cdp._pages[1] = 'OTHER'
    asyncio.run(cdp._binding('S1', 'utFocus', json.dumps({'on': False, 'rect': [1, 2, 3, 4, 100, 50]})))
    assert cdp._pages[1] == 'OTHER'
    assert fields == []
    assert focus == [(1, 'S1/', False, None, False)]


def test_focus_without_a_rectangle_sets_the_page_but_reports_no_field():
    fields = []
    cdp, _focus = make_cdp(on_field=lambda url, rect: fields.append((url, rect)))
    page_session(cdp)
    asyncio.run(cdp._binding('S1', 'utFocus', json.dumps({'on': True, 'rect': 'bad'})))
    assert cdp._pages[1] == 'S1'
    assert fields == []


def test_focus_in_a_frame_does_not_make_the_page():
    fields = []
    cdp, _focus = make_cdp(on_field=lambda url, rect: fields.append((url, rect)))
    page_session(cdp, session='F1', kind='iframe')
    cdp._sessions['F1']['page'] = 'S1'
    cdp._pages[1] = 'OTHER'
    asyncio.run(cdp._binding('F1', 'utFocus', json.dumps({'on': True, 'rect': [1, 2, 3, 4, 5, 6]})))
    assert cdp._pages[1] == 'OTHER'
    assert fields == []


def test_focus_from_an_unknown_session_is_ignored():
    fields = []
    cdp, focus = make_cdp(on_field=lambda url, rect: fields.append((url, rect)))
    asyncio.run(cdp._binding('nobody', 'utFocus', json.dumps({'on': True, 'rect': [1, 2, 3, 4, 5, 6]})))
    assert cdp._pages == {} and fields == [] and focus == []


def test_focus_payload_that_is_not_json_changes_nothing():
    # The binding reader of cdp.py logs what the handler raises; the state must stay as it was.
    cdp, _focus = make_cdp()
    page_session(cdp)
    cdp._pages[1] = 'OTHER'
    with pytest.raises(ValueError):
        asyncio.run(cdp._binding('S1', 'utFocus', '{not json'))
    assert cdp._pages[1] == 'OTHER'


# ── app-level handlers on a bare object ──

def bare_app(**attrs):
    app = object.__new__(app_mod.NativeViewerApp)
    app.windows = {}
    app._cdp = None
    app._extra = {}
    for name, value in attrs.items():
        setattr(app, name, value)
    return app


class FakeCdp:
    def __init__(self):
        self.calls = []

    async def insert_text(self, window, text):
        self.calls.append(('text', window, text))

    async def press(self, window, key):
        self.calls.append(('key', window, key))


def test_key_input_without_devtools_does_nothing():
    app = bare_app()
    asyncio.run(app._key_input(1, 'text', 'a'))          # no error


def test_key_input_goes_to_the_window_page():
    cdp = FakeCdp()
    app = bare_app(_cdp=cdp)
    asyncio.run(app._key_input(2, 'text', 'hello'))
    asyncio.run(app._key_input(2, 'key', 'Enter'))
    asyncio.run(app._key_input(2, 'paste', 'x'))
    assert cdp.calls == [('text', 2, 'hello'), ('key', 2, 'Enter')]


class FakeStage:
    def __init__(self):
        self.reports = []

    def fieldReported(self, pane, rect):
        self.reports.append((pane, rect))


def window_of(urls, stage=None):
    return SimpleNamespace(state=SimpleNamespace(web_urls=dict(urls)), stage=stage or FakeStage())


def test_field_reported_goes_to_the_pane_showing_the_page():
    first, second = window_of({1: 'https://a.example/'}), window_of({3: 'https://b.example/form'})
    app = bare_app(windows={1: first, 2: second})
    app._field_reported('https://b.example/form', [1, 2, 3, 4, 100, 50])
    assert second.stage.reports == [(3, [1.0, 2.0, 3.0, 4.0, 100.0, 50.0])]
    assert first.stage.reports == []


def test_field_reported_drops_non_numbers_and_unknown_pages_with_two_windows():
    first, second = window_of({1: 'https://a.example/'}), window_of({})
    app = bare_app(windows={1: first, 2: second})
    app._field_reported('https://nowhere.example/', [1, 2, 3, 4, 5, 6])
    assert first.stage.reports == [] and second.stage.reports == []
    app._field_reported('https://a.example/', [1, 'x', 3, 4, 5, 6])
    assert first.stage.reports == [(1, [1.0, 3.0, 4.0, 5.0, 6.0])]           # 5 numbers: the stage ignores such a rectangle


def test_field_reported_with_one_window_goes_to_the_main_pane():
    only = window_of({})
    app = bare_app(windows={1: only})
    app._field_reported('https://unknown.example/', [1, 2, 3, 4, 100, 50])
    assert only.stage.reports == [(0, [1.0, 2.0, 3.0, 4.0, 100.0, 50.0])]


class ReloadStage:
    def __init__(self):
        self.reloads = []

    def reloadPane(self, pane):
        self.reloads.append(pane)
        return True


def test_reload_page_command_reaches_the_state_of_its_window():
    stage = ReloadStage()
    app = bare_app(windows={2: SimpleNamespace(state=WindowState(2, stage))})
    app._handle_command({'target': 'ReloadPage', 'window_id': 2, 'pane': 3})
    app._handle_command({'target': 'ReloadPage', 'window_id': 2})
    assert stage.reloads == [3, 0]


def test_reload_page_of_an_unknown_window_does_nothing():
    stage = ReloadStage()
    app = bare_app(windows={2: SimpleNamespace(state=WindowState(2, stage))})
    app._handle_command({'target': 'ReloadPage', 'window_id': 9, 'pane': 3})
    app._handle_command({'target': 'ReloadPage', 'pane': 3})
    assert stage.reloads == []


def test_refresh_wifi_hands_the_hotspot_to_every_stage(monkeypatch):
    wifi = {'ssid': 'Totem-Setup', 'password': 'secret-2', 'qrcode': '<svg/>'}

    async def extra():
        return {'wifi': wifi}

    async def call_qt(function):
        return function()

    monkeypatch.setattr(app_mod, 'first_boot_extra', extra)
    received = []

    class WifiStage:
        def setWifi(self, value):
            received.append(value)

    app = bare_app(windows={1: SimpleNamespace(stage=WifiStage()), 2: SimpleNamespace(stage=object())})
    app._call_qt = call_qt
    asyncio.run(app._refresh_wifi())
    assert received == [wifi]
    assert app._extra == {'wifi': wifi}


def test_refresh_wifi_without_hotspot_sends_an_empty_one(monkeypatch):
    async def extra():
        return {}

    async def call_qt(function):
        return function()

    monkeypatch.setattr(app_mod, 'first_boot_extra', extra)
    received = []

    class WifiStage:
        def setWifi(self, value):
            received.append(value)

    app = bare_app(windows={1: SimpleNamespace(stage=WifiStage())})
    app._call_qt = call_qt
    asyncio.run(app._refresh_wifi())
    assert received == [{}]


def test_uploads_dir_and_stage_factory_follow_the_environment(monkeypatch, tmp_path):
    uploads, cache = tmp_path / 'up', tmp_path / 'pdfs'
    monkeypatch.setenv('UNITOTEM_UPLOADS', str(uploads))
    monkeypatch.setenv('UNITOTEM_PDF_CACHE', str(cache))
    assert app_mod._uploads_dir() == str(uploads)
    controller = app_mod._default_stage_factory()(3)
    assert isinstance(controller, stage_mod.StageController)
    assert controller._uploads_dir == str(uploads)
    assert controller._pdf_cache_dir == str(cache)
    assert not uploads.exists() and not cache.exists()     # nothing created by the factory


# ── the first frame of a window waits for the first content ──

class ContentStage(QObject):
    firstContent = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []

    def setLayout(self, layout):
        self.calls.append('setLayout')

    def setActive(self, active):
        self.calls.append('setActive')


def pump(seconds=0.3):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _APP.processEvents()
        time.sleep(0.005)


def test_first_frame_is_reported_only_after_the_first_content(tmp_path):
    (tmp_path / 'Stage.qml').write_text('import QtQuick\nRectangle { color: "#102030" }\n')
    stage = ContentStage()
    frames = []
    window = NativeWindow(7, QtGui.QGuiApplication.primaryScreen(), lambda wid: stage, frames.append, lambda: None,
                          lambda wid: None, qml_dir=tmp_path)
    swaps = []
    window.view.frameSwapped.connect(lambda: swaps.append(1))
    window.show()
    pump()
    assert swaps, 'the view must draw frames for this test to mean anything'
    assert frames == []                                     # drawn, but no pane has content yet
    stage.firstContent.emit()
    pump()
    assert frames == [7]
    stage.firstContent.emit()
    pump()
    assert frames == [7]                                    # reported once
    window.close()
