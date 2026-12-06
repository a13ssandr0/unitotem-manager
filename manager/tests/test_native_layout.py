"""Native stage geometry: area and tree sanitising, pane rectangles, pixel snapping, ticker placement, colours, zoom, the screensaver
shield. Pure Python (no Qt), except the parity check of `qml/Geometry.js`, which runs in a bare QJSEngine."""
import itertools
import math
import random
from pathlib import Path

import pytest

from unitotem_viewer.native import layout
from utils.models import layout as model

QML_DIR = Path(layout.__file__).parent / 'qml'


def leaf(i):
    return {'kind': 'leaf', 'id': i}


def split(direction, a, b, ratio=0.5):
    return {'kind': 'split', 'dir': direction, 'ratio': ratio, 'a': a, 'b': b}


# ── area ──

@pytest.mark.parametrize('given, expected', [
    (dict(left=-10, top=-5, width=50, height=50), (0, 0, 50, 50)),
    (dict(left=90, top=90, width=50, height=50), (50, 50, 50, 50)),
    (dict(width=0, height=-3), (0, 0, 5, 5)),
    (dict(width=500, height=500), (0, 0, 100, 100)),
    (dict(left='abc', top=None, width='nan', height=float('inf')), (0, 0, 100, 100)),
    (dict(left=True, top='', width=[], height={}), (0, 0, 100, 100)),
    (dict(left='10', top='20', width='30', height='40'), (10, 20, 30, 40)),
])
def test_area_is_clamped_never_refused(given, expected):
    area = layout.sanitize_area(given)
    assert (area['left'], area['top'], area['width'], area['height']) == expected


@pytest.mark.parametrize('value', [None, 3, [], 'x'])
def test_area_of_something_else_is_the_whole_window(value):
    assert layout.sanitize_area(value) == {'left': 0, 'top': 0, 'width': 100, 'height': 100, 'margin_color': 'rgb(0,0,0)'}


@pytest.mark.parametrize('colour, kept', [
    ('#fff', True), ('#0a0b0c', True), ('#0a0b0c80', True), (' rgb(1, 2, 3) ', True), ('rgba(1,2,3,0.5)', True),
    ('red', False), ('url(x)', False), ('rgb(1,2,3);x', False), ('#12', False), ('', False), (5, False), ('#' + '0' * 9, False),
])
def test_margin_colour_is_plain_or_black(colour, kept):
    got = layout.sanitize_area({'margin_color': colour})['margin_color']
    assert (got == (colour.strip() if kept else 'rgb(0,0,0)'))


def test_area_matches_the_model():
    rng = random.Random(7)
    for _ in range(300):
        given = {k: rng.choice([rng.uniform(-50, 150), 0, 100, 5, 4.99, 'x', None]) for k in ('left', 'top', 'width', 'height')}
        ours = layout.sanitize_area(given)
        theirs = model.Area(**given)
        assert ours['width'] == pytest.approx(theirs.width, abs=0.006) and ours['height'] == pytest.approx(theirs.height, abs=0.006)
        assert ours['left'] == pytest.approx(theirs.left, abs=0.006) and ours['top'] == pytest.approx(theirs.top, abs=0.006)


# ── tree ──

def test_valid_tree_passes_and_ratio_is_clamped():
    tree = split('h', leaf(1), split('v', leaf(2), leaf(3), 5), 0.0)
    clean = layout.sanitize_tree(tree)
    assert clean['ratio'] == 0.1 and clean['b']['ratio'] == 0.9
    assert layout.sanitize_tree(split('h', leaf(1), leaf(2), 'x'))['ratio'] == 0.5


def test_tree_with_integral_float_ids_is_accepted():
    assert layout.sanitize_tree(split('h', leaf(1.0), leaf(2.0)))['a']['id'] == 1


@pytest.mark.parametrize('tree', [
    None, 3, [], {}, {'kind': 'leaf'}, {'kind': 'leaf', 'id': 0}, {'kind': 'leaf', 'id': -1}, {'kind': 'leaf', 'id': 1.5},
    {'kind': 'leaf', 'id': True}, {'kind': 'leaf', 'id': '1'}, {'kind': 'split', 'dir': 'x', 'a': leaf(1), 'b': leaf(2)},
    {'kind': 'split', 'dir': 'h', 'a': leaf(1)}, split('h', leaf(1), leaf(1)), {'kind': 'node'},
])
def test_invalid_trees_are_none(tree):
    assert layout.sanitize_tree(tree) is None


def chain(depth):
    node = leaf(depth + 1)
    for i in range(depth, 0, -1):
        node = split('h', leaf(i), node)
    return node


def test_depth_limit():
    assert layout.sanitize_tree(chain(layout.MAX_DEPTH)) is not None
    assert layout.sanitize_tree(chain(layout.MAX_DEPTH + 1)) is None


def balanced(ids, depth=0):
    if len(ids) == 1:
        return leaf(ids[0])
    half = len(ids) // 2
    return split('hv'[depth % 2], balanced(ids[:half], depth + 1), balanced(ids[half:], depth + 1))


def test_leaf_limit():
    assert layout.sanitize_tree(balanced(list(range(1, 9)))) is not None
    assert layout.sanitize_tree(balanced(list(range(1, 10)))) is None


def test_every_tree_the_model_builds_is_accepted_and_has_the_same_rects():
    rng = random.Random(3)
    for _ in range(200):
        lay = model.WindowLayout()
        for _ in range(rng.randint(0, 12)):
            try:
                lay, _ = model.split_leaf(lay, rng.choice(lay.leaf_ids), rng.choice('hv'))
            except model.LayoutError:
                pass
        for _ in range(rng.randint(0, 6)):
            try:
                lay = model.set_ratio(lay, ''.join(rng.choice('ab') for _ in range(rng.randint(0, 3))), rng.uniform(0, 1))
            except model.LayoutError:
                pass
        raw = lay.page_payload()['tree']
        clean = layout.sanitize_tree(raw)
        assert clean is not None
        ours = layout.layout_rects(clean)
        theirs = model.rects(lay.tree)
        assert list(ours) == lay.leaf_ids == list(theirs)
        for pane in ours:
            assert ours[pane] == pytest.approx(theirs[pane])


# ── rectangles ──

def test_single_pane_fills_the_box():
    assert layout.layout_rects(leaf(1)) == {1: (0, 0, 100, 100)}


def test_split_geometry():
    rects = layout.layout_rects(split('h', leaf(1), split('v', leaf(2), leaf(3), 0.25), 0.4))
    assert rects[1] == (0, 0, 40, 100)
    assert rects[2] == pytest.approx((40, 0, 60, 25))
    assert rects[3] == pytest.approx((40, 25, 60, 75))


def test_panes_tile_the_box_exactly():
    rng = random.Random(11)
    for _ in range(100):
        tree = balanced(list(range(1, rng.randint(2, 8) + 1)))

        def randomise(node):
            if node['kind'] == 'split':
                node['ratio'] = rng.uniform(0.1, 0.9)
                randomise(node['a']), randomise(node['b'])
        randomise(tree)
        rects = layout.layout_rects(layout.sanitize_tree(tree))
        assert sum(w * h for _, _, w, h in rects.values()) == pytest.approx(10000)
        for x, y, w, h in rects.values():
            assert x >= -1e-9 and y >= -1e-9 and x + w <= 100 + 1e-9 and y + h <= 100 + 1e-9


# ── pixels ──

@pytest.mark.parametrize('width, height', [(1920, 1080), (1280, 800), (1080, 1920), (1366, 768), (3840, 2160), (801, 479)])
def test_pixel_panes_tile_without_gap_or_overlap(width, height):
    rng = random.Random(width)
    for _ in range(40):
        tree = balanced(list(range(1, rng.randint(1, 8) + 1)))
        stack = [tree]
        while stack:
            node = stack.pop()
            if node['kind'] == 'split':
                node['ratio'] = rng.choice([0.5, 1 / 3, 0.37, 0.9, 0.1, rng.uniform(0.1, 0.9)])
                stack += [node['a'], node['b']]
        area = layout.sanitize_area({'left': rng.uniform(0, 30), 'top': rng.uniform(0, 30), 'width': rng.uniform(30, 70), 'height': rng.uniform(30, 70)})
        mode, position, bar = rng.choice([('off', 'top', 0), ('reserve', 'top', 41.3), ('reserve', 'bottom', 30), ('overlay', 'bottom', 52)])
        whole = layout.pane_pixels((0, 0, 100, 100), area, mode, position, bar, width, height)
        pixels = [layout.pane_pixels(rect, area, mode, position, bar, width, height)
                  for rect in layout.layout_rects(layout.sanitize_tree(tree)).values()]
        for x, y, w, h in pixels:
            assert w >= 0 and h >= 0
            assert x >= whole[0] and y >= whole[1] and x + w <= whole[0] + whole[2] and y + h <= whole[1] + whole[3]
        for one, other in itertools.combinations(pixels, 2):      # no overlap
            assert one[0] + one[2] <= other[0] or other[0] + other[2] <= one[0] or one[1] + one[3] <= other[1] or other[1] + other[3] <= one[1]
        assert sum(w * h for _, _, w, h in pixels) == whole[2] * whole[3]       # and no gap


def test_full_hd_halves_are_exact():
    rects = layout.layout_rects(split('h', leaf(1), leaf(2)))
    area = layout.sanitize_area({})
    assert layout.pane_pixels(rects[1], area, 'off', 'bottom', 0, 1920, 1080) == (0, 0, 960, 1080)
    assert layout.pane_pixels(rects[2], area, 'off', 'bottom', 0, 1920, 1080) == (960, 0, 960, 1080)


def test_snap_rounds_half_up_and_keeps_edges_shared():
    assert layout.snap(0.5, 1) == (1, 1)
    assert layout.snap(10.49, 10) == (10, 10)
    left = layout.snap(0, 1920 / 3)
    right = layout.snap(1920 / 3, 1920 * 2 / 3)
    assert left[0] + left[1] == right[0]


# ── ticker ──

def test_ticker_geometry():
    assert layout.ticker_geometry('off', 'top', 50, 800, 600) == ((0, 0, 800, 600), (0, 0, 0, 0))
    assert layout.ticker_geometry('reserve', 'bottom', 0, 800, 600) == ((0, 0, 800, 600), (0, 0, 0, 0))
    assert layout.ticker_geometry('reserve', 'top', 50, 800, 600) == ((0, 50, 800, 550), (0, 0, 800, 50))
    assert layout.ticker_geometry('reserve', 'bottom', 50, 800, 600) == ((0, 0, 800, 550), (0, 550, 800, 50))
    assert layout.ticker_geometry('overlay', 'bottom', 50, 800, 600) == ((0, 0, 800, 600), (0, 550, 800, 50))
    assert layout.ticker_geometry('overlay', 'top', 9999, 800, 600)[1] == (0, 0, 800, 600)       # never taller than the area
    assert layout.ticker_geometry('reserve', 'top', 'x', 800, 600)[1] == (0, 0, 0, 0)


def test_ticker_pixels_inside_the_area():
    area = layout.sanitize_area({'left': 10, 'top': 20, 'width': 50, 'height': 50})
    assert layout.ticker_pixels(area, 'reserve', 'bottom', 40, 1000, 1000) == (100, 660, 500, 40)
    assert layout.ticker_pixels(area, 'off', 'bottom', 40, 1000, 1000)[2:] == (0, 0)
    pane = layout.pane_pixels((0, 0, 100, 100), area, 'reserve', 'bottom', 40, 1000, 1000)
    assert pane == (100, 200, 500, 460)


# ── zoom, colours ──

@pytest.mark.parametrize('given, expected', [(1, 1), (0.1, 0.25), (9, 5), ('2', 2), (None, 1), ('x', 1), (float('nan'), 1), (True, 1), (0.25, 0.25)])
def test_zoom_clamp(given, expected):
    assert layout.clamp_zoom(given) == expected


@pytest.mark.parametrize('css, qt', [
    ('rgb(0,0,0)', '#000000'), ('rgb(255, 128, 0)', '#ff8000'), ('rgba(255,0,0,0.5)', '#80ff0000'), ('rgba(0,0,0,0)', '#00000000'),
    ('rgb(100%,0%,50%)', '#ff0080'), ('#fff', '#ffffff'), ('#abc', '#aabbcc'), ('#abcd', '#ddaabbcc'), ('#112233', '#112233'),
    ('#11223344', '#44112233'), ('rgb(300,-5,0)', '#ff0000'), ('nonsense', '#000000'), ('', '#000000'), ('rgb(1,2)', '#000000'),
    ('rgba(1,2,3,50%)', '#80010203'),
])
def test_css_to_qt_colour(css, qt):
    assert layout.css_to_qt_color(css) == qt


# ── shield ──

def test_shield_does_nothing_without_a_home_page():
    shield = layout.Shield()
    shield.configure(True, '')
    assert not shield.on and shield.stage_visible() and not shield.show(True) and not shield.active(0)


def test_shield_cycle():
    shield = layout.Shield()
    shield.configure(True, 'https://home.example/')
    assert shield.on and not shield.up and not shield.stage_visible()
    assert not shield.show(False) and not shield.up                      # nothing to play: stays down
    assert shield.show(True) and shield.up and shield.stage_visible() and shield.active(0)
    assert not shield.show(True)                                          # already up
    assert shield.event(False, 1.0) is False and shield.up               # a move does not end it
    assert shield.event(True, 2.0) is True and not shield.up
    assert shield.active(2.1) and shield.active(2.39) and not shield.active(2.4 + 1e-9)


def test_shield_grace_extends_with_events_up_to_the_limit():
    shield = layout.Shield()
    shield.configure(True, 'https://home.example/')
    shield.show(True)
    shield.event(True, 10.0)
    for t in (10.3, 10.6, 10.9, 11.2, 11.45):
        assert shield.active(t)
        shield.event(False, t)
    assert shield.next_deadline() == pytest.approx(11.5)                 # 10.0 + 1.5, not 11.45 + 0.4
    assert shield.active(11.49) and not shield.active(11.5)
    assert shield.next_deadline() is None


def test_shield_second_press_during_grace_is_not_a_dismissal():
    shield = layout.Shield()
    shield.configure(True, 'https://home.example/')
    shield.show(True)
    assert shield.event(True, 0.0) is True
    assert shield.event(True, 0.1) is False


def test_shield_configure_off_clears_everything():
    shield = layout.Shield()
    shield.configure(True, 'https://home.example/')
    shield.show(True)
    shield.event(True, 0)
    shield.configure(False, '')
    assert not shield.on and not shield.up and not shield.active(0.1) and shield.stage_visible()


# ── parity of qml/Geometry.js ──

def test_geometry_js_equals_python():
    QtQml = pytest.importorskip('PySide6.QtQml')
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    engine = QtQml.QJSEngine()
    source = (QML_DIR / 'Geometry.js').read_text().replace('.pragma library', '')
    engine.evaluate(source)
    paneRect, tickerRect = engine.globalObject().property('paneRect'), engine.globalObject().property('tickerRect')
    rng = random.Random(5)
    for _ in range(400):
        area = layout.sanitize_area({'left': rng.uniform(0, 40), 'top': rng.uniform(0, 40), 'width': rng.uniform(20, 100), 'height': rng.uniform(20, 100)})
        mode, position = rng.choice(['off', 'overlay', 'reserve']), rng.choice(['top', 'bottom'])
        bar = rng.choice([0, 17.25, 40, 88.8])
        width, height = rng.choice([(1920, 1080), (1080, 1920), (1280, 800), (1366, 768)])
        rect = (rng.uniform(0, 60), rng.uniform(0, 60), rng.uniform(5, 40), rng.uniform(5, 40))
        js = paneRect.call([engine.toScriptValue(v) for v in (*rect, area, mode, position, bar, width, height)]).toVariant()
        assert tuple(int(v) for v in js) == layout.pane_pixels(rect, area, mode, position, bar, width, height)
        js = tickerRect.call([engine.toScriptValue(v) for v in (area, mode, position, bar, width, height)]).toVariant()
        assert tuple(int(v) for v in js) == layout.ticker_pixels(area, mode, position, bar, width, height)


# ── keyboard button: floating, or a slot of the ticker bar ──

POSITIONS = ['top-left', 'top', 'top-right', 'left', 'right', 'bottom-left', 'bottom', 'bottom-right']
NO_BAR = (0, 0, 0, 0)


def slot_of(position, ticker, width=1920, height=1080):
    kb = pytest.importorskip('unitotem_viewer.native.keyboard')
    return kb.button_slot(position, ticker, width, height)


def bar(area, mode, position, height, width=1920, window=1080):
    return layout.ticker_pixels(area, mode, position, height, width, window)


FULL = layout.sanitize_area({})


@pytest.mark.parametrize('position', POSITIONS)
def test_button_floats_without_a_bar(position):
    x, y, w, h, side = slot_of(position, NO_BAR)
    assert (w, h, side) == (56, 56, '')
    assert (x == 12) == ('left' in position) and (y == 12) == position.startswith('top')


def test_button_unknown_position_is_bottom_right():
    assert slot_of('middle', NO_BAR) == slot_of('bottom-right', NO_BAR) == (1920 - 56 - 12, 1080 - 56 - 12, 56, 56, '')
    assert slot_of(None, NO_BAR)[4] == ''


@pytest.mark.parametrize('mode', ['overlay', 'reserve'])
@pytest.mark.parametrize('bar_pos', ['top', 'bottom'])
@pytest.mark.parametrize('position', POSITIONS)
def test_button_joins_the_bar_it_overlaps(mode, bar_pos, position):
    t = bar(FULL, mode, bar_pos, 62)
    x, y, w, h, side = slot_of(position, t)
    on_edge = position.startswith(bar_pos)
    if not on_edge:
        assert side == '' and (w, h) == (56, 56)           # middle and opposite edge: nothing overlaps
        return
    assert (y, w, h) == (t[1], 56, 62)
    assert side == ('start' if 'left' in position else 'end')
    assert x == (t[0] if side == 'start' else t[0] + t[2] - 56)


def test_centred_button_takes_the_end_of_the_bar():
    t = bar(FULL, 'overlay', 'bottom', 62)
    assert slot_of('bottom', t)[4] == 'end' and slot_of('top', bar(FULL, 'reserve', 'top', 62))[4] == 'end'


def test_bar_in_a_sub_area():
    area = layout.sanitize_area({'left': 20, 'top': 10, 'width': 60, 'height': 80})
    t = bar(area, 'reserve', 'bottom', 62)                      # x 384..1536, area bottom at y 972
    assert t == (384, 910, 1152, 62)
    assert slot_of('bottom-left', t)[4] == ''                   # the floating square (x 12..68) is outside the bar
    assert slot_of('bottom-right', t)[4] == ''                  # y 1012..1068 is below the area
    x, y, w, h, side = slot_of('bottom', t, 1920, 1000)         # on a 1000 px layer the centred square reaches the bar's row
    assert (x, y, w, h, side) == (384 + 1152 - 56, 910, 56, 62, 'end')
    t = bar(layout.sanitize_area({'left': 0, 'top': 0, 'width': 60, 'height': 100}), 'overlay', 'top', 62)
    assert slot_of('top-right', t)[4] == ''                     # right square at x 1852: beyond the 1152 px bar
    assert slot_of('top', t) == (1152 - 56, 0, 56, 62, 'end')       # centred square x 932..988 is inside the bar


def test_bar_narrower_than_the_button_gives_it_the_bar_width():
    assert slot_of('top-left', (0, 0, 40, 62)) == (0, 0, 40, 62, 'start')


def test_touching_edges_do_not_overlap():
    assert slot_of('bottom-left', (68, 1000, 100, 80))[4] == ''      # bar starts where the square ends
    assert slot_of('bottom-left', (67, 1000, 100, 80))[4] == 'start'


def test_button_slot_js_equals_python():
    QtQml = pytest.importorskip('PySide6.QtQml')
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication([])
    kb = pytest.importorskip('unitotem_viewer.native.keyboard')
    engine = QtQml.QJSEngine()
    engine.evaluate((QML_DIR / 'Geometry.js').read_text().replace('.pragma library', ''))
    fn = engine.globalObject().property('buttonSlot')
    rng = random.Random(9)
    for _ in range(600):
        area = layout.sanitize_area({'left': rng.uniform(0, 40), 'top': rng.uniform(0, 40), 'width': rng.uniform(20, 100), 'height': rng.uniform(20, 100)})
        mode, bar_pos = rng.choice(['off', 'overlay', 'reserve']), rng.choice(['top', 'bottom'])
        width, height = rng.choice([(1920, 1080), (1080, 1920), (1280, 800), (1366, 768), (801, 479)])
        t = layout.ticker_pixels(area, mode, bar_pos, rng.choice([0, 17.25, 62, 120]), width, height)
        position = rng.choice(POSITIONS + ['x', ''])
        js = fn.call([engine.toScriptValue(v) for v in (position, list(t), width, height)]).toVariant()
        want = kb.button_slot(position, t, width, height)
        assert tuple(js[:4]) == pytest.approx(want[:4]) and js[4] == want[4], (position, t, width, height)
