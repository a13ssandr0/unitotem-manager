"""Native stage panes: the book (layout, pending shows, readiness), the Qt model (surviving panes keep their rows), the `Show`
payload, the controller (signals the QML side reads), the web engine switches. No window, no web engine: QtCore only."""
import os
import threading

import pytest

from unitotem_viewer.native import layout, panes, stage, webengine

QtCore = pytest.importorskip('PySide6.QtCore')


@pytest.fixture(scope='module')
def app():
    return QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])


def leaf(i):
    return {'kind': 'leaf', 'id': i}


def split(direction, a, b, ratio=0.5):
    return {'kind': 'split', 'dir': direction, 'ratio': ratio, 'a': a, 'b': b}


TWO = split('h', leaf(1), leaf(2))


# ── the book ──

def test_book_starts_with_one_pane_and_main_is_the_first():
    book = panes.PaneBook()
    assert book.ids == [1] and book.main == 1 and not book.layout_seen
    book.set_layout(split('h', leaf(5), leaf(3)))
    assert book.ids == [5, 3] and book.main == 5


def test_invalid_layout_keeps_the_old_one():
    book = panes.PaneBook()
    book.set_layout(TWO)
    assert book.set_layout(split('h', leaf(1), leaf(1))) is None
    assert book.ids == [1, 2]


def test_show_waits_until_the_pane_is_up_and_only_the_latest_is_kept():
    book = panes.PaneBook()
    assert book.show(None, {'n': 1}) == []                  # item of the main pane not up yet
    assert book.ready(1) == [(1, {'n': 1})]
    assert book.show(None, {'n': 2}) == [(1, {'n': 2})]
    assert book.current(1) == {'n': 2}


def test_show_for_a_pane_the_layout_has_not_created_is_held_latest_only():
    book = panes.PaneBook()
    book.ready(1)
    assert book.show(2, {'n': 1}) == []                     # before any layout
    assert book.show(2, {'n': 2}) == []
    assert book.show(7, {'n': 9}) == []
    deliver = book.set_layout(TWO)[2]
    assert deliver == []                                    # pane 2 exists in the layout but its item is not up
    assert book._pending == {2: {'n': 2}}                    # 7 was not created by the layout: dropped, as the page clears it
    assert book.ready(2) == [(2, {'n': 2})]


def test_held_show_of_a_pane_the_layout_did_not_create_is_dropped():
    book = panes.PaneBook()
    book.show(7, {'n': 9})
    book.set_layout(TWO)
    assert book.ready(1) == []
    book.set_layout(split('h', leaf(1), leaf(7)))
    assert book.ready(7) == []


def test_set_layout_delivers_held_shows_of_panes_that_are_up():
    book = panes.PaneBook()
    book.ready(1)
    book.show(1, {'n': 1})                                  # delivered at once (pane 1 up, but layout not seen: explicit pane waits)
    assert book.current(1) is None
    deliver = book.set_layout(leaf(1))[2]
    assert deliver == [(1, {'n': 1})]


def test_closed_pane_loses_state_and_survivor_keeps_it():
    book = panes.PaneBook()
    book.set_layout(TWO)
    book.ready(1), book.ready(2)
    book.show(1, {'a': 1}), book.show(2, {'b': 1})
    ids, removed, _ = book.set_layout(leaf(1))
    assert (ids, removed) == ([1], [2])
    assert book.current(1) == {'a': 1} and book.current(2) is None
    assert book.show(None, {'a': 2}) == [(1, {'a': 2})]


def test_show_without_pane_goes_to_the_main_pane_even_when_it_changes():
    book = panes.PaneBook()
    book.set_layout(split('h', leaf(4), leaf(5)))
    book.ready(4), book.ready(5)
    assert book.show(None, {'x': 1}) == [(4, {'x': 1})]
    assert book.show(0, {'x': 2}) == [(4, {'x': 2})]
    assert book.show(-3, {'x': 3}) == [(4, {'x': 3})]
    assert book.show(5, {'x': 4}) == [(5, {'x': 4})]
    assert book.show(True, {'x': 5}) == [(4, {'x': 5})]


def test_gone_pane_waits_again():
    book = panes.PaneBook()
    book.ready(1)
    book.gone(1)
    assert book.show(None, {'x': 1}) == []
    assert book.ready(1) == [(1, {'x': 1})]


# ── the model ──

class Recorder:
    def __init__(self, model):
        self.events = []
        model.rowsInserted.connect(lambda p, a, b: self.events.append(('insert', a, b)))
        model.rowsRemoved.connect(lambda p, a, b: self.events.append(('remove', a, b)))
        model.rowsMoved.connect(lambda *args: self.events.append(('move',)))
        model.modelReset.connect(lambda: self.events.append(('reset',)))


def rows(model):
    return [(model.data(model.index(r), panes.IdRole), model.data(model.index(r), panes.MainRole)) for r in range(model.rowCount())]


def rects_of(tree):
    return layout.layout_rects(layout.sanitize_tree(tree))


def test_model_starts_with_the_first_pane():
    assert rows(panes.PaneModel()) == [(1, True)]


def test_split_inserts_and_keeps_the_survivor(app):
    model = panes.PaneModel()
    record = Recorder(model)
    model.apply(rects_of(TWO))
    assert record.events == [('insert', 1, 1)]
    assert rows(model) == [(1, True), (2, False)]


def test_split_in_the_middle_inserts_at_its_place(app):
    model = panes.PaneModel()
    model.apply(rects_of(split('h', leaf(1), leaf(2))))
    record = Recorder(model)
    model.apply(rects_of(split('h', split('v', leaf(1), leaf(3)), leaf(2))))
    assert record.events == [('insert', 1, 1)]
    assert [r[0] for r in rows(model)] == [1, 3, 2]


def test_splitter_drag_moves_nothing_but_data(app):
    model = panes.PaneModel()
    model.apply(rects_of(TWO))
    record = Recorder(model)
    changed = []
    model.dataChanged.connect(lambda a, b, roles: changed.append(roles))
    model.apply(rects_of(split('h', leaf(1), leaf(2), 0.3)))
    assert record.events == []
    assert model.data(model.index(0), panes.WRole) == pytest.approx(30)
    assert changed


def test_close_removes_only_that_row_and_promotes_main(app):
    model = panes.PaneModel()
    model.apply(rects_of(split('h', leaf(1), split('v', leaf(2), leaf(3)))))
    record = Recorder(model)
    model.apply(rects_of(split('v', leaf(2), leaf(3))))
    assert record.events == [('remove', 0, 0)]
    assert rows(model) == [(2, True), (3, False)]


def test_reordering_moves_rows_and_never_resets(app):
    model = panes.PaneModel()
    model.apply(rects_of(split('h', leaf(1), leaf(2))))
    record = Recorder(model)
    model.apply(rects_of(split('h', leaf(2), leaf(1))))
    assert [r[0] for r in rows(model)] == [2, 1]
    assert ('reset',) not in record.events and all(e[0] in ('move', 'insert', 'remove') for e in record.events)
    assert not any(e[0] in ('insert', 'remove') for e in record.events)


def test_model_follows_random_layouts_exactly(app):
    import random
    rng = random.Random(1)
    model = panes.PaneModel()
    ids = [1]
    for _ in range(200):
        pool = rng.sample(range(1, 20), rng.randint(1, 8))
        tree = pool_tree(pool, rng)
        while layout.sanitize_tree(tree) is None:
            tree = pool_tree(pool, rng)
        want = rects_of(tree)
        model.apply(want)
        assert [r[0] for r in rows(model)] == list(want)
        for r, (pane, rect) in enumerate(want.items()):
            got = tuple(model.data(model.index(r), role) for role in (panes.XRole, panes.YRole, panes.WRole, panes.HRole))
            assert got == pytest.approx(rect)


def pool_tree(ids, rng):
    if len(ids) == 1:
        return leaf(ids[0])
    cut = rng.randint(1, len(ids) - 1)
    return split(rng.choice('hv'), pool_tree(ids[:cut], rng), pool_tree(ids[cut:], rng), rng.uniform(0.1, 0.9))


# ── the Show payload ──

def test_normalize_wire_payload():
    shown = panes.normalize_show({'src': 'https://x/a.png', 'container': 2, 'fit': 1, 'bg_color': 'rgb(255,0,0)', 'volume': 7, 'muted': 1,
                                  'zoom': 9, 'allow_pinch_zoom': True, 'idle': False})
    assert shown == {'src': 'https://x/a.png', 'container': 'image', 'fit': 1, 'bg': '#ff0000', 'volume': 1.0, 'muted': True,
                     'zoom': 5.0, 'pinch': True, 'idle': False}


def test_normalize_short_keys_and_names():
    shown = panes.normalize_show({'src': 's', 'container': 'video', 'fit': 'cover', 'bg': '#abc', 'pinch': True})
    assert (shown['container'], shown['fit'], shown['bg'], shown['pinch']) == ('video', 1, '#aabbcc', True)


@pytest.mark.parametrize('value, kind', [(0, 'boot'), (1, 'web'), (2, 'image'), (3, 'video'), (4, 'audio'), (-1, None), (5, None), (None, None),
                                         ('web', 'web'), ('3', 'video'), (True, None), ('x', None)])
def test_container_kinds(value, kind):
    assert panes.normalize_show({'container': value})['container'] == kind


@pytest.mark.parametrize('payload', [None, 3, 'x', [], {'fit': 'x', 'volume': 'x', 'zoom': None, 'bg_color': 7, 'src': None}])
def test_normalize_never_raises(payload):
    shown = panes.normalize_show(payload)
    assert shown['fit'] == 0 and 0 <= shown['volume'] <= 1 and shown['zoom'] == 1 and shown['bg'] == ''


@pytest.mark.parametrize('mime, kind', [('image/png', 'image'), ('video/mp4', 'video'), ('audio/mpeg', 'audio'), ('text/html', 'web'), ('', 'web'),
                                        ('Image/JPEG', 'image')])
def test_kind_of_mime(mime, kind):
    assert panes.kind_of_mime(mime) == kind


def test_detect_container_local_and_unknown_schemes():
    assert panes.detect_container('/tmp/x.mp4') == 'video'
    assert panes.detect_container('file:///tmp/x.png') == 'image'
    assert panes.detect_container('about:blank') == 'web'
    assert panes.detect_container('https://127.0.0.1:9/x', timeout=0.5) == 'web'      # nothing listens: a page


# ── the controller ──

def collect(controller):
    shows = []
    controller.paneShow.connect(lambda pane, payload: shows.append((pane, dict(payload))))
    return shows


def test_controller_delivers_after_the_item_is_up(app):
    controller = stage.StageController(debug_port=0)
    shows = collect(controller)
    controller.showAsset(0, {'src': 'a', 'container': 2})
    assert shows == []
    controller.paneReady(1)
    assert [(p, s['src']) for p, s in shows] == [(1, 'a')]
    controller.showAsset(0, {'src': 'b', 'container': 2})
    assert [s['src'] for _, s in shows] == ['a', 'b']


def test_controller_layout_and_pending_pane(app):
    controller = stage.StageController(debug_port=0)
    shows = collect(controller)
    controller.paneReady(1)
    controller.setLayout({'area': {}, 'tree': leaf(1)})
    controller.showAsset(2, {'src': 'x', 'container': 2})
    assert shows == []
    controller.setLayout({'area': {'left': 10, 'top': 10, 'width': 50, 'height': 50, 'margin_color': 'rgb(1,2,3)'}, 'tree': TWO})
    assert controller.area == {'left': 10, 'top': 10, 'width': 50, 'height': 50}
    assert controller.marginColor == '#010203'
    assert [r for r in range(controller.paneModel.rowCount())] == [0, 1]
    assert shows == []
    controller.paneReady(2)
    assert [(p, s['src']) for p, s in shows] == [(2, 'x')]


def test_controller_invalid_tree_keeps_panes_but_applies_area(app):
    controller = stage.StageController(debug_port=0)
    controller.setLayout({'area': {'width': 50}, 'tree': TWO})
    controller.setLayout({'area': {'width': 25}, 'tree': split('h', leaf(1), leaf(1))})
    assert controller.area['width'] == 25
    assert controller.paneModel.rowCount() == 2


def test_controller_probes_unknown_types_and_drops_stale_answers(app, monkeypatch):
    gate = threading.Event()
    answers = {'slow': 'image', 'fast': 'video'}

    def fake(src, timeout=5.0):
        if src == 'slow':
            gate.wait(5)
        return answers[src]
    monkeypatch.setattr(stage, 'detect_container', fake)
    controller = stage.StageController(debug_port=0)
    controller.paneReady(1)
    shows = collect(controller)
    controller.showAsset(0, {'src': 'slow', 'container': -1})
    controller.showAsset(0, {'src': 'fast', 'container': -1})
    deadline = QtCore.QDeadlineTimer(3000)
    while not shows and not deadline.hasExpired():
        QtCore.QCoreApplication.processEvents()
    gate.set()
    for _ in range(50):
        QtCore.QCoreApplication.processEvents()
        QtCore.QThread.msleep(5)
    assert [(p, s['container']) for p, s in shows] == [(1, 'video')]


def test_controller_ticker_and_asset_audio(app):
    controller = stage.StageController(debug_port=0)
    assert controller.tickerMode == 'off'
    controller.setTicker({'enabled': True, 'mode': 'overlay', 'position': 'top', 'items': [{'title': 'a'}]})
    assert (controller.tickerMode, controller.tickerPosition, len(controller.tickerItems)) == ('overlay', 'top', 1)
    controller.setTicker({'enabled': True, 'mode': 'bogus'})
    assert controller.tickerMode == 'off' and controller.tickerPosition == 'bottom'
    controller.setTicker({'enabled': False, 'mode': 'reserve'})
    assert controller.tickerMode == 'off'
    audio = []
    controller.paneAssetAudio.connect(lambda *a: audio.append(a))
    controller.setAssetAudio(0, 2.0, True)
    assert audio == [(1, 1.0, True)]


def test_controller_screensaver_flow(app):
    controller = stage.StageController(debug_port=0)
    controller.paneReady(1)
    dismissed = []
    controller.saverDismissed.connect(lambda: dismissed.append(1))
    assert controller.contentVisible and not controller.saverOn
    controller.configureSaver(True, 'https://home.example/')
    assert controller.saverOn and not controller.contentVisible and controller.homeUrl == 'https://home.example/'
    assert controller.showSaver() is False                                   # nothing shown yet
    controller.showAsset(0, {'src': 'a', 'container': 2})
    assert controller.showSaver() is True and controller.saverUp and controller.shieldActive
    controller.shieldEvent(False)
    assert controller.saverUp and dismissed == []
    controller.shieldEvent(True)
    assert not controller.saverUp and dismissed == [1] and controller.shieldActive      # grace
    assert controller.refreshPages() is False                                # interactive windows are not reloaded
    controller.configureSaver(False, '')
    assert controller.contentVisible and not controller.shieldActive


def test_idle_pages_do_not_count_for_the_screensaver_and_refresh(app):
    controller = stage.StageController(debug_port=0)
    controller.paneReady(1)
    controller.showAsset(0, {'src': 'x', 'container': 1, 'idle': True})
    assert controller.refreshPages() is False
    controller.configureSaver(True, 'https://home.example/')
    assert controller.showSaver() is False
    controller.configureSaver(False, '')
    controller.showAsset(0, {'src': 'https://x/', 'container': 1})
    reloaded = []
    controller.reloaded.connect(lambda: reloaded.append(1))
    assert controller.refreshPages() is True and reloaded == [1]


def test_reload_page_signals_only_a_web_page_of_a_known_pane(app, tmp_path):
    controller = stage.StageController(debug_port=0, uploads_dir=str(tmp_path))
    controller.setLayout({'area': {}, 'tree': TWO})
    controller.paneReady(1)
    controller.paneReady(2)
    reloads = []
    controller.paneReload.connect(lambda pane: reloads.append(pane))
    controller.showAsset(2, {'src': 'https://example.com/a', 'container': 1})
    assert controller.reloadPane(2) is True and reloads == [2]
    controller.showAsset(0, {'src': 'https://example.com/main', 'container': 1})
    assert controller.reloadPane(0) is True and reloads == [2, 1]                # omitted: the main pane
    controller.showAsset(2, {'src': 'https://x/a.png', 'container': 2})
    controller.showAsset(0, {'src': 'https://x/v.mp4', 'container': 3})
    controller.showAsset(1, {'src': 'https://localhost/pdf-view?file=deck.pdf&page=1', 'container': 1})
    controller.showAsset(2, {'src': 'https://localhost/unitotem-no-assets', 'container': 1, 'idle': True})
    assert controller.reloadPane(2) is False and controller.reloadPane(0) is False and controller.reloadPane(1) is False
    assert controller.reloadPane(7) is False                                    # a pane the layout does not have
    assert reloads == [2, 1]


def test_reload_page_of_a_pdf_pane_is_refused(app, tmp_path):
    controller = stage.StageController(debug_port=0, uploads_dir=str(tmp_path))
    controller.paneReady(1)
    reloads = []
    controller.paneReload.connect(lambda pane: reloads.append(pane))
    controller.showAsset(0, {'src': 'https://localhost/pdf-view?file=deck.pdf&page=1', 'container': 1})
    assert controller.book.current(1)['container'] == 'pdf'
    assert controller.reloadPane(0) is False and reloads == []


def test_identify_and_idle_properties(app):
    controller = stage.StageController(debug_port=0)
    controller.identify({'name': 'HDMI-A-1', 'caption': 'Screen 2', 'ms': 10})
    assert (controller.identifyVisible, controller.identifyName, controller.identifyCaption) == (True, 'HDMI-A-1', 'Screen 2')
    controller.identify({'name': 5, 'ms': 'x'})
    assert controller.identifyName == '5'
    controller.setIdle('first_boot', {'version': '1'}, '192.0.2.5', 2, 3)
    assert (controller.idleKind, controller.address, controller.screenIndex, controller.screenCount) == ('first_boot', '192.0.2.5', 2, 3)
    controller.setIdle('bogus', {}, '', 0, 0)
    assert controller.idleKind == 'no_assets' and controller.screenCount == 1


def test_activity_is_throttled(app):
    controller = stage.StageController(debug_port=0)
    seen = []
    controller.activity.connect(lambda: seen.append(1))
    for _ in range(20):
        controller.noteActivity()
    assert seen == [1]


def test_debug_port_comes_from_the_engine_setup(app):
    saved = dict(webengine._state)
    try:
        webengine.prepare_environment({}, debug_port=9444, profile='software')
        assert stage.StageController().debugPort == 9444
    finally:
        webengine._state.update(saved)


# ── web engine switches ──

def test_chromium_flags_for_profiles():
    pi = webengine.chromium_flags('pi', root=False)
    for flag in ('--autoplay-policy=no-user-gesture-required', '--ignore-gpu-blocklist', '--use-gl=angle', '--use-angle=gles',
                 '--webgl-antialiasing-mode=none', '--enable-pinch'):
        assert flag in pi.split()
    assert '--no-sandbox' not in pi.split()
    assert '--disable-gpu' in webengine.chromium_flags('pi3', root=False).split()
    assert '--use-gl=angle' not in webengine.chromium_flags('software', root=False).split()
    vaapi = webengine.chromium_flags('vaapi', root=False).split()
    assert '--ignore-gpu-blocklist' in vaapi and not any(f.startswith('--enable-features=Accel') for f in vaapi)
    assert '--no-sandbox' in webengine.chromium_flags('software', root=True).split()


def test_chromium_flags_certificate_options_are_validated():
    flags = webengine.chromium_flags('software', root=False, spki='abc+/=', insecure=True).split()
    assert '--ignore-certificate-errors-spki-list=abc+/=' in flags and '--ignore-certificate-errors' in flags
    assert not any('spki' in f for f in webengine.chromium_flags('software', root=False, spki='a b;rm').split())
    assert not any('evil' in f for f in webengine.chromium_flags('software', root=False, extra='evil --ok=1').split())
    assert '--ok=1' in webengine.chromium_flags('software', root=False, extra='evil --ok=1').split()


def test_prepare_environment_keeps_what_the_operator_set():
    env = {'QTWEBENGINE_CHROMIUM_FLAGS': '--my-flag', 'QTWEBENGINE_REMOTE_DEBUGGING': '127.0.0.1:1'}
    saved = dict(webengine._state)
    try:
        info = webengine.prepare_environment(env, debug_port=9223, profile='pi')
        assert env['QTWEBENGINE_CHROMIUM_FLAGS'].startswith('--my-flag ')
        assert env['QTWEBENGINE_REMOTE_DEBUGGING'] == '127.0.0.1:1'
        fresh = {}
        webengine.prepare_environment(fresh, debug_port=9223, profile='pi')
        assert fresh['QTWEBENGINE_REMOTE_DEBUGGING'] == '127.0.0.1:9223'
        assert info['port'] == 9223
        none = {}
        webengine.prepare_environment(none, debug_port=0, profile='pi')
        assert 'QTWEBENGINE_REMOTE_DEBUGGING' not in none
    finally:
        webengine._state.update(saved)
