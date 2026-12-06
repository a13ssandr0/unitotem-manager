"""Native viewer PDF pages: Show mapping, cache keys, cache files, engine ordering and interruption safety.

The engine runs with a fake document (no Poppler) in a temporary cache folder; one test renders a real PDF when Poppler's
GObject bindings are installed."""
import os
import threading

import pytest

pytest.importorskip('PySide6')
from PIL import Image  # noqa: E402

from unitotem_viewer.native import pdf  # noqa: E402

W, H = 32, 18


class FakeDoc:
    """A document of `pages` pages; every render is counted and returns a flat BGRX picture."""
    renders: list = []

    def __init__(self, path, pages=5, gate=None):
        self.page_count = pages
        self.gate = gate

    def render(self, index, width, height, fit, background):
        if self.gate:
            self.gate.wait(5)
        FakeDoc.renders.append((index, width, height, fit, background))
        return bytes([index * 10 % 256, 20, 30, 0]) * (width * height)


@pytest.fixture(autouse=True)
def _reset():
    FakeDoc.renders = []


@pytest.fixture
def pdf_file(tmp_path):
    path = tmp_path / 'a.pdf'
    path.write_bytes(b'%PDF-1.4 fake content ' * 100)
    return str(path)


def make_engine(tmp_path, opener=FakeDoc, ahead=2):
    events = []
    engine = pdf.PdfEngine(str(tmp_path / 'cache'), lambda *a: events.append(a), opener=opener, ahead=ahead)
    return engine, events


def flush(engine):
    engine._pool.submit(lambda: None).result(10)


def files_in(tmp_path):
    out = []
    for root, _dirs, names in os.walk(tmp_path / 'cache'):
        out += [os.path.relpath(os.path.join(root, n), tmp_path / 'cache') for n in names]
    return sorted(out)


# ---- Show mapping ------------------------------------------------------------------------------------------------

def show(**query):
    q = {'file': 'a b.pdf', 'page': '3', 'fit': 'cover', 'bg': 'rgb(1,2,3)'}
    q.update(query)
    from urllib.parse import urlencode
    return {'src': 'https://localhost/pdf-view?' + urlencode({k: v for k, v in q.items() if v is not None}), 'container': 1}


def test_show_mapping():
    assert pdf.pdf_show_to_view(show()) == {'file': 'a b.pdf', 'page': 3, 'fit': 1, 'bgColor': '#010203'}
    assert pdf.pdf_show_to_view(show(fit='fill'))['fit'] == 2
    assert pdf.pdf_show_to_view(show(fit='contain'))['fit'] == 0


def test_show_mapping_uploads_dir_and_defaults():
    view = pdf.pdf_show_to_view(show(page=None, fit=None, bg=None), '/data/uploads')
    assert view == {'file': '/data/uploads/a b.pdf', 'page': 1, 'fit': 0, 'bgColor': '#000000'}


@pytest.mark.parametrize('page,expected', [('0', 1), ('-4', 1), ('x', 1), ('99999999999', pdf.MAX_PAGE), ('7', 7)])
def test_show_page_clamped(page, expected):
    assert pdf.pdf_show_to_view(show(page=page))['page'] == expected


@pytest.mark.parametrize('name', ['../x.pdf', '/etc/passwd', 'a/b.pdf', '..', '', 'a\\b.pdf'])
def test_show_rejects_paths(name):
    assert pdf.pdf_show_to_view(show(file=name), '/data/uploads')['file'] == ''


def test_show_other_assets_are_not_pdf():
    assert pdf.pdf_show_to_view({'src': 'https://localhost/uploaded/a.png'}) is None
    assert pdf.pdf_show_to_view({'src': 'https://example.org/pdf-view?file=a.pdf'}) is None
    assert pdf.pdf_show_to_view({}) is None


def test_show_background_from_payload_when_url_has_none():
    payload = show(bg=None)
    payload['bg_color'] = 'rgb(255,0,0)'
    assert pdf.pdf_show_to_view(payload)['bgColor'] == '#ff0000'


@pytest.mark.parametrize('text,rgb', [
    ('rgb(0,0,0)', (0, 0, 0)), ('rgb(255, 128, 1)', (255, 128, 1)), ('rgba(10,20,30,0.5)', (10, 20, 30)),
    ('#fff', (255, 255, 255)), ('#102030', (16, 32, 48)), ('white', (255, 255, 255)),
    ('rgb(999,0,0)', (255, 0, 0)), ('javascript:alert(1)', (0, 0, 0)), ('', (0, 0, 0)), (None, (0, 0, 0)),
    ('x' * 60, (0, 0, 0))])
def test_parse_colour(text, rgb):
    assert pdf.parse_colour(text) == rgb


@pytest.mark.parametrize('page,count,expected', [(0, 5, 1), (-3, 5, 1), (9, 5, 5), (3, 5, 3), ('2', 5, 2), ('x', 5, 1), (4, 0, 1)])
def test_clamp_page(page, count, expected):
    assert pdf.clamp_page(page, count) == expected


# ---- keys and geometry -------------------------------------------------------------------------------------------

def test_set_key_depends_on_every_part():
    base = (1920, 1080, 0, 0, '#000000')
    keys = {pdf.set_key(*base)}
    for variant in [(1280, 1080, 0, 0, '#000000'), (1920, 800, 0, 0, '#000000'), (1920, 1080, 90, 0, '#000000'),
                    (1920, 1080, 0, 1, '#000000'), (1920, 1080, 0, 0, '#ffffff')]:
        keys.add(pdf.set_key(*variant))
    assert len(keys) == 6
    assert pdf.set_key(*base) == pdf.set_key(1920, 1080, 360, 0, '#000000')


def test_page_key_is_hash_based_and_safe():
    key = pdf.page_key('abc', 7, 1920, 1080, 0, 0, '#000000')
    assert key.startswith('abc/') and key.endswith('/000007.webp')
    assert '..' not in key and key.count('/') == 2


def test_content_hash_follows_content(tmp_path):
    a, b = tmp_path / 'a', tmp_path / 'b'
    a.write_bytes(b'one')
    b.write_bytes(b'one')
    assert pdf.content_hash(str(a)) == pdf.content_hash(str(b))
    a.write_bytes(b'two!')
    assert pdf.content_hash(str(a)) != pdf.content_hash(str(b))


@pytest.mark.parametrize('page,fit,expected', [
    ((600, 800), 0, (555, 0, 810, 1080)),                    # contain: whole page, centred
    ((1000, 500), 0, (0, 60, 1920, 960)),
    ((600, 800), 1, (0, -740, 1920, 2560)),                 # cover: fills, overflows (centred)
    ((600, 800), 2, (0, 0, 1920, 1080))])                    # fill: stretched
def test_fit_rect(page, fit, expected):
    x, y, w, h = pdf.fit_rect(*page, 1920, 1080, fit)
    assert (x, y, w, h) == tuple(float(v) for v in expected)


@pytest.mark.parametrize('page, pane, expected', [
    ((595.276, 841.89), (1920, 1080), (0.0, -817.5, 1920.0, 2715.0)),   # A4: canvas 1920 x floor(2715.4), centre at -817.5 (not -818)
    ((595.0, 842.0), (1920, 1080), (0.0, -818.5, 1920.0, 2717.0)),
    ((841.89, 595.276), (1920, 1080), (0.0, -138.5, 1920.0, 1357.0)),
    ((595.276, 841.89), (1280, 800), (0.0, -505.0, 1280.0, 1810.0))])
def test_fit_rect_cover_centres_at_the_fractional_offset(page, pane, expected):
    """object-fit: cover places the canvas at (box - image) / 2 with no rounding; the canvas is floor(page * larger scale) pixels."""
    x, y, w, h = pdf.fit_rect(*page, *pane, 1)
    assert (x, y, w, h) == expected
    assert 2 * y + h == pane[1] and 2 * x + w == pane[0]      # exactly centred


def test_fit_rect_cover_covers_the_pane():
    x, y, w, h = pdf.fit_rect(595.9, 842.9, 1280, 800, 1)
    assert x <= 0 and y <= 0 and x + w >= 1280 and y + h >= 800


# ---- encoding choice ---------------------------------------------------------------------------------------------

def test_lossless_kept_when_small():
    calls = []

    def encoder(image, lossless, fast):
        calls.append((lossless, fast))
        return b'x' * 30

    assert pdf.choose_encoding(None, 10, encoder) == b'x' * 30       # 30 <= 3 * 10
    assert calls == [(True, True)]


def test_full_effort_runs_only_near_the_limit():
    calls = []

    def encoder(image, lossless, fast):
        calls.append((lossless, fast))
        return b'f' * 38 if fast else b'F' * 28 if lossless else b'l' * 99

    assert pdf.choose_encoding(None, 10, encoder) == b'F' * 28       # fast 38 within 40, full 28 <= 30
    assert calls == [(True, True), (True, False)]
    calls.clear()

    def far(image, lossless, fast):
        calls.append((lossless, fast))
        return b'f' * 60 if lossless else b'l' * 50

    assert pdf.choose_encoding(None, 10, far) == b'l' * 50           # fast 60 is far above 30: no full pass
    assert calls == [(True, True), (False, False)]


def test_lossy_kept_when_lossless_is_large_and_lossy_smaller():
    def encoder(image, lossless, fast):
        return b'L' * 100 if lossless else b'l' * 40

    assert pdf.choose_encoding(None, 10, encoder) == b'l' * 40


def test_lossless_kept_when_lossy_is_not_smaller():
    def encoder(image, lossless, fast):
        return b'L' * 100 if lossless else b'l' * 150

    assert pdf.choose_encoding(None, 10, encoder) == b'L' * 100


def test_real_webp_encoder_round_trip():
    image = Image.new('RGB', (W, H), (10, 20, 30))
    data = pdf.choose_encoding(image, 1000)
    assert data[:4] == b'RIFF' and data[8:12] == b'WEBP'


# ---- cache files -------------------------------------------------------------------------------------------------

def webp_bytes(w=W, h=H):
    return pdf.encode_webp(Image.new('RGB', (w, h), (1, 2, 3)), True)


def test_write_atomic_leaves_no_temporary(tmp_path):
    target = str(tmp_path / 'd' / 'f.webp')
    pdf.write_atomic(target, b'abc')
    assert open(target, 'rb').read() == b'abc'
    assert os.listdir(tmp_path / 'd') == ['f.webp']


def test_write_atomic_failure_keeps_old_file(tmp_path, monkeypatch):
    target = str(tmp_path / 'f.webp')
    pdf.write_atomic(target, b'old')

    def boom(src, dst):
        raise OSError('disk')
    monkeypatch.setattr(pdf.os, 'replace', boom)
    with pytest.raises(OSError):
        pdf.write_atomic(target, b'new')
    assert open(target, 'rb').read() == b'old'
    assert os.listdir(tmp_path) == ['f.webp']


def test_lookup_rejects_broken_entries(tmp_path):
    cache = pdf.PageCache(str(tmp_path))
    good = webp_bytes()
    cache.store('h', 's', 1, good)
    assert cache.lookup('h', 's', 1, W, H)
    assert cache.lookup('h', 's', 1, W + 1, H) is None              # another size
    cache.store('h', 's', 2, good[:-5])                             # truncated
    assert cache.lookup('h', 's', 2, W, H) is None
    cache.store('h', 's', 3, b'garbage' * 10)
    assert cache.lookup('h', 's', 3, W, H) is None
    cache.store('h', 's', 4, b'')
    assert cache.lookup('h', 's', 4, W, H) is None
    assert cache.lookup('h', 's', 5, W, H) is None                  # absent


def test_sweep_removes_leftovers_only(tmp_path):
    cache = pdf.PageCache(str(tmp_path))
    cache.store('h', 's', 1, webp_bytes())
    (tmp_path / 'h' / 's' / '.tmp-1-2-000002.webp').write_bytes(b'half')
    (tmp_path / 'h' / '.del-old').mkdir()
    (tmp_path / 'h' / '.del-old' / '000001.webp').write_bytes(b'x')
    cache.sweep()
    assert sorted(os.listdir(tmp_path / 'h')) == ['s']
    assert os.listdir(tmp_path / 'h' / 's') == ['000001.webp']


def test_delete_set_and_prune(tmp_path):
    cache = pdf.PageCache(str(tmp_path))
    for h, s in (('h1', 'a'), ('h1', 'b'), ('h2', 'a')):
        cache.store(h, s, 1, webp_bytes())
    cache.delete_other_sets('h1', 'a')
    assert cache.sets('h1') == ['a']
    cache.prune({'h1'})
    assert os.listdir(tmp_path) == ['h1']


def test_trim_drops_the_farthest_pages_first(tmp_path):
    cache = pdf.PageCache(str(tmp_path))
    for p in range(1, 9):
        cache.store('h', 's', p, b'x' * 100)
    cache.trim('h', 's', {5, 6, 7}, 450, 8, 5)
    left = sorted(int(n[:-5]) for n in os.listdir(tmp_path / 'h' / 's'))
    assert len(left) == 4 and {5, 6, 7} <= set(left)
    assert 1 not in left and 2 not in left or 8 not in left                # the far ones went, cyclic distance


def test_trim_never_drops_protected_pages(tmp_path):
    cache = pdf.PageCache(str(tmp_path))
    for p in (1, 2):
        cache.store('h', 's', p, b'x' * 100)
    cache.trim('h', 's', {1, 2}, 10, 2, 1)
    assert len(os.listdir(tmp_path / 'h' / 's')) == 2


# ---- engine ------------------------------------------------------------------------------------------------------

def kinds(events):
    return [e[0] for e in events]


def test_first_show_reports_count_and_page_then_renders_ahead(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    assert events[0] == ('count', 5)
    ready = [e for e in events if e[0] == 'ready']
    assert len(ready) == 1 and ready[0][1] == 1 and os.path.exists(ready[0][2])
    assert [r[0] for r in FakeDoc.renders] == [0, 1, 2]                    # page 1 and two ahead
    assert len(files_in(tmp_path)) == 3
    engine.shutdown()


def test_next_page_comes_from_the_cache_and_renders_ahead_again(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    FakeDoc.renders.clear()
    engine.configure(pdf_file, 2, W, H, 0, '#000000')
    flush(engine)
    assert [r[0] for r in FakeDoc.renders] == [3]                          # 2 and 3 were cached, 4 is new
    assert [e[1] for e in events if e[0] == 'ready'] == [1, 2]
    engine.shutdown()


def test_ahead_wraps_to_the_first_page(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path, ahead=1)
    engine.configure(pdf_file, 5, W, H, 0, '#000000')
    flush(engine)
    assert sorted(r[0] for r in FakeDoc.renders) == [0, 4]
    engine.shutdown()


def test_page_is_clamped_to_the_count(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 99, W, H, 0, '#000000')
    flush(engine)
    assert [e[1] for e in events if e[0] == 'ready'] == [5]
    engine.configure(pdf_file, 0, W, H, 0, '#000000')
    flush(engine)
    assert [e[1] for e in events if e[0] == 'ready'] == [5, 1]
    engine.shutdown()


def test_single_page_has_no_ahead(tmp_path, pdf_file):
    engine, _events = make_engine(tmp_path, opener=lambda p: FakeDoc(p, pages=1))
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    assert len(FakeDoc.renders) == 1
    engine.shutdown()


def test_new_resolution_builds_the_new_set_before_deleting_the_old(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    old = {os.path.dirname(f) for f in files_in(tmp_path)}
    seen = []
    engine._emit = lambda *a: (events.append(a), a[0] == 'ready' and seen.append(
        ({os.path.dirname(f) for f in files_in(tmp_path)})))
    engine.configure(pdf_file, 1, W * 2, H * 2, 0, '#000000')
    flush(engine)
    after = {os.path.dirname(f) for f in files_in(tmp_path)}
    assert len(seen[0]) == 2 and old < seen[0]                             # at the ready event both sets exist
    assert len(after) == 1 and not (after & old)                           # afterwards only the new one
    engine.shutdown()


@pytest.mark.parametrize('change', [dict(fit=1), dict(background='#ffffff'), dict(rotation=90)])
def test_fit_background_rotation_are_new_sets(tmp_path, pdf_file, change):
    engine, _events = make_engine(tmp_path)
    args = dict(file=pdf_file, page=1, width=W, height=H, fit=0, background='#000000', rotation=0)
    engine.configure(**args)
    flush(engine)
    first = set(files_in(tmp_path))
    FakeDoc.renders.clear()
    engine.configure(**{**args, **change})
    flush(engine)
    assert FakeDoc.renders and not (set(files_in(tmp_path)) & first)
    engine.shutdown()


def test_cache_survives_a_restart_and_is_reused(tmp_path, pdf_file):
    engine, _e = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    engine.shutdown()
    FakeDoc.renders.clear()
    engine2, events = make_engine(tmp_path)
    engine2.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine2)
    assert FakeDoc.renders == [] and any(e[0] == 'ready' for e in events)
    engine2.shutdown()


def test_interrupted_run_leaves_no_harm(tmp_path, pdf_file):
    engine, _e = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    engine.shutdown()
    chash = pdf.content_hash(pdf_file)
    skey = pdf.set_key(W, H, 0, 0, '#000000')
    folder = tmp_path / 'cache' / chash / skey
    (folder / '000002.webp').unlink()                                      # killed before this page was stored
    (folder / '.tmp-9-9-000002.webp').write_bytes(b'half written')
    (tmp_path / 'cache' / chash / '.del-zzz').mkdir()
    engine2, events = make_engine(tmp_path)
    engine2.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine2)
    assert sorted(os.listdir(folder)) == ['000001.webp', '000002.webp', '000003.webp']
    assert not (tmp_path / 'cache' / chash / '.del-zzz').exists()
    engine2.shutdown()


def test_corrupt_entry_is_rendered_again(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    path = [e for e in events if e[0] == 'ready'][0][2]
    open(path, 'wb').write(b'RIFFbroken')
    FakeDoc.renders.clear()
    engine.configure(pdf_file, 2, W, H, 0, '#000000')
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    assert [r[0] for r in FakeDoc.renders] == [0]
    assert pdf._webp_ok(path, W, H)
    engine.shutdown()


def test_rerender_replaces_the_current_page(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    FakeDoc.renders.clear()
    engine.rerender()
    flush(engine)
    assert [r[0] for r in FakeDoc.renders] == [0]
    assert [e[1] for e in events if e[0] == 'ready'] == [1, 1]
    engine.shutdown()


def test_same_configuration_is_ignored(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    assert kinds(events).count('ready') == 1
    engine.shutdown()


@pytest.mark.parametrize('code', ['encrypted', 'damaged', 'unreadable'])
def test_unreadable_pdf_fails_with_one_page(tmp_path, pdf_file, code):
    def opener(path):
        raise pdf.PdfError(code)
    engine, events = make_engine(tmp_path, opener=opener)
    engine.configure(pdf_file, 3, W, H, 0, '#000000')
    flush(engine)
    assert events == [('count', 1), ('failed', code)]
    assert files_in(tmp_path) == []
    engine.shutdown()


def test_missing_file_fails(tmp_path):
    engine, events = make_engine(tmp_path)
    engine.configure(str(tmp_path / 'none.pdf'), 1, W, H, 0, '#000000')
    flush(engine)
    assert events == [('failed', 'unreadable')]
    engine.shutdown()


def test_render_error_reports_failed_render(tmp_path, pdf_file):
    class Bad(FakeDoc):
        def render(self, *a):
            raise RuntimeError('boom')
    engine, events = make_engine(tmp_path, opener=Bad)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    assert ('failed', 'render') in events and files_in(tmp_path) == []
    engine.shutdown()


def test_changed_file_is_opened_again(tmp_path, pdf_file):
    engine, events = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    with open(pdf_file, 'ab') as f:
        f.write(b'more')
    engine.configure(pdf_file, 2, W, H, 0, '#000000')
    flush(engine)
    assert kinds(events).count('count') == 2
    assert len({os.path.dirname(os.path.dirname(f)) for f in files_in(tmp_path)}) == 2   # two contents cached
    engine.shutdown()


def test_superseded_job_does_not_report(tmp_path, pdf_file):
    gate = threading.Event()
    engine, events = make_engine(tmp_path, opener=lambda p: FakeDoc(p, gate=gate))
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    engine.configure(pdf_file, 4, W, H, 0, '#000000')
    gate.set()
    flush(engine)
    assert [e[1] for e in events if e[0] == 'ready'] == [4]
    engine.shutdown()


def test_size_is_clamped(tmp_path, pdf_file):
    engine, _e = make_engine(tmp_path)
    engine.configure(pdf_file, 1, 10 ** 6, 0, 0, '#000000')
    assert engine._cfg[2:4] == (pdf.MAX_SIDE, 1)
    engine.shutdown()


def test_set_never_exceeds_its_budget(tmp_path, pdf_file, monkeypatch):
    monkeypatch.setattr(pdf, 'BUDGET_FLOOR', 0)
    monkeypatch.setattr(pdf, 'BUDGET_FACTOR', 0)
    engine, _e = make_engine(tmp_path)
    engine.configure(pdf_file, 3, W, H, 0, '#000000')
    flush(engine)
    left = sorted(os.path.basename(f) for f in files_in(tmp_path))
    assert left == ['000003.webp', '000004.webp', '000005.webp']           # the shown page and the ahead ones stay
    engine.shutdown()


def test_prune_drops_other_contents(tmp_path, pdf_file):
    engine, _e = make_engine(tmp_path)
    engine.configure(pdf_file, 1, W, H, 0, '#000000')
    flush(engine)
    other = tmp_path / 'cache' / 'deadbeef'
    other.mkdir()
    (other / 'x').write_bytes(b'1')
    engine.prune([pdf_file])
    flush(engine)
    assert os.listdir(tmp_path / 'cache') == [pdf.content_hash(pdf_file)]
    engine.shutdown()


# ---- real Poppler ------------------------------------------------------------------------------------------------

def _poppler_available():
    try:
        import cairo  # noqa: F401
        import gi
        gi.require_version('Poppler', '0.18')
        from gi.repository import Poppler  # noqa: F401
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _poppler_available(), reason='Poppler bindings not installed')
def test_poppler_renders_a_pane_and_reports_errors(tmp_path):
    pypdf = pytest.importorskip('pypdf')
    writer = pypdf.PdfWriter()
    writer.add_blank_page(300, 200)
    writer.add_blank_page(300, 200)
    good = tmp_path / 'good.pdf'
    writer.write(str(good))
    secret = tmp_path / 'secret.pdf'
    writer.encrypt('pw')
    writer.write(str(secret))
    damaged = tmp_path / 'damaged.pdf'
    damaged.write_bytes(good.read_bytes()[:80])

    doc = pdf.PopplerDocument(str(good))
    assert doc.page_count == 2
    raw = doc.render(0, 60, 60, 0, (10, 20, 30))
    image = Image.frombuffer('RGB', (60, 60), raw, 'raw', 'BGRX', 240, 1)
    assert image.getpixel((0, 0)) == (10, 20, 30)                          # background above the paper
    assert image.getpixel((30, 30)) == (255, 255, 255)                     # white paper
    with pytest.raises(pdf.PdfError) as error:
        pdf.PopplerDocument(str(secret))
    assert error.value.code == 'encrypted'
    with pytest.raises(pdf.PdfError) as error:
        pdf.PopplerDocument(str(damaged))
    assert error.value.code in ('damaged', 'unreadable')
