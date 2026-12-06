"""VectorText, RingItem, TextMetrics and the idle scenes (IdleView, Identify) of the native viewer.

Pure helpers run in-process. Everything that needs Qt runs in a child process (an offscreen Qt Quick software scene), because a
test session may already hold a QCoreApplication that cannot become a QGuiApplication, and because a scene needs its own event loop.
The child prints one JSON document; the assertions are here."""
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

PySide6 = pytest.importorskip('PySide6')

from unitotem_viewer.native import textitem  # noqa: E402  (imports PySide6: after the skip)

NATIVE = Path(textitem.__file__).parent
QML = NATIVE / 'qml'

CHILD = r'''
import json, os, sys, importlib.util
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', QT_FONT_DPI='96')
native, tmp, mode = sys.argv[1:4]
spec = importlib.util.spec_from_file_location('textitem', native + '/textitem.py')
textitem = importlib.util.module_from_spec(spec); sys.modules['textitem'] = textitem; spec.loader.exec_module(textitem)
from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication
from PySide6.QtQuick import QQuickView
app = QGuiApplication(sys.argv)
out = {'dejavu': 'DejaVu Sans' in QFontDatabase.families()}

def show(path, w, h, props=None, wait=500):
    view = QQuickView()
    view.setColor(QColor('black'))
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(w, h)
    view.setSource(QUrl.fromLocalFile(path))
    root = view.rootObject()
    assert root is not None, [e.toString() for e in view.errors()]
    for key, value in (props or {}).items():
        root.setProperty(key, value)
    view.show()
    loop = []
    QTimer.singleShot(wait, lambda: (loop.append(1), app.quit()))
    app.exec()
    return view, root

def grab(view):
    image = view.grabWindow()
    return image

def ink_box(image, region=None, threshold=60):
    # ink = near-white pixels (every channel above the threshold): coloured backgrounds never count
    x0, y0, x1, y1 = region or (0, 0, image.width(), image.height())
    xs, ys = [], []
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = image.pixelColor(x, y)
            if min(c.red(), c.green(), c.blue()) > threshold:
                xs.append(x); ys.append(y)
    return [min(xs), min(ys), max(xs), max(ys)] if xs else None

def pixel(image, x, y):
    c = image.pixelColor(x, y)
    return [c.red(), c.green(), c.blue(), c.alpha()]

if mode == 'items':
    qml = tmp + '/items.qml'
    open(qml, 'w').write("""
import QtQuick
import UniTotem.Native 1.0
Item {
  VectorText { objectName: "a"; text: "Hello"; pixelSizeF: 20 }
  VectorText { objectName: "b"; text: "Hello"; pixelSizeF: 40 }
  VectorText { objectName: "c"; text: "Hello"; pixelSizeF: 19.2; lineTop: 945.6; lineHeight: 28.8 }
  VectorText { objectName: "d"; text: "Hello"; pixelSizeF: 67.2; lineTop: 495.68; lineHeight: 80.64; bold: true }
  VectorText { objectName: "e"; text: "Hello"; pixelSizeF: 30; textX: 10.75 }
  VectorText { objectName: "f"; text: "Hello"; pixelSizeF: 20; letterSpacing: 5 }
  VectorText { objectName: "g"; text: "Hello"; pixelSizeF: 20; baselineY: 100.4 }
  VectorText { objectName: "h"; visible: false; text: "Hello"; pixelSizeF: 1e9 }
  VectorText { objectName: "i"; text: "Hello"; pixelSizeF: 20; shadowBlur: 5 }
  VectorText { objectName: "j"; visible: false; text: "x".repeat(10000); pixelSizeF: 10 }
  VectorText { objectName: "k"; text: "Hello"; pixelSizeF: 30 }
  VectorText { objectName: "l"; text: "Hello"; pixelSizeF: 60 }
  VectorText { objectName: "n"; text: "Hello"; pixelSizeF: 12.8; textX: 12.8; lineTop: 700.4; lineHeight: 19.2 }
  TextMetrics { objectName: "m" }
}""")
    view, root = show(qml, 400, 300)
    def props(name):
        item = root.findChild(QObject, name)
        return {k: item.property(k) for k in ('advance', 'baselineOffset', 'x', 'y', 'width', 'height', 'ascent', 'descent', 'pixelSizeF', 'text')}
    out['items'] = {name: props(name) for name in 'abcdefghijkln'}
    out['items']['m_advance'] = root.findChild(QObject, 'm').advance('Hello', 'DejaVu Sans', False, 20.0)

elif mode == 'render':
    qml = tmp + '/render.qml'
    open(qml, 'w').write("""
import QtQuick
import UniTotem.Native 1.0
Item {
  VectorText { text: "HHHH"; pixelSizeF: 67.2; textX: 100.5; baselineY: 200.3 }
  VectorText { text: "HH"; pixelSizeF: 40; textX: 400; baselineY: 200; color: "#ff0000" }
  VectorText { text: "HH"; pixelSizeF: 40; textX: 500; baselineY: 200; shadowBlur: 6 }
  RingItem { x: 100; y: 250; width: 100; height: 100; ringWidth: 20 }
}""")
    view, root = show(qml, 700, 400)
    image = grab(view)
    out['ink_h'] = ink_box(image, (90, 100, 390, 230))
    out['red'] = pixel(image, 405, 190)
    out['halo_box'] = ink_box(image, (480, 100, 700, 260), 8)
    out['ring'] = {'top': pixel(image, 150, 255), 'bottom': pixel(image, 150, 345), 'hole': pixel(image, 150, 300), 'left': pixel(image, 105, 300)}

elif mode == 'small':
    qml = tmp + '/small.qml'
    open(qml, 'w').write("""
import QtQuick
import UniTotem.Native 1.0
Item {
  VectorText { text: "i"; pixelSizeF: 12.8; textX: 20.1; baselineY: 50 }
  VectorText { text: "i"; pixelSizeF: 12.8; textX: 60.9; baselineY: 50 }
}""")
    view, root = show(qml, 100, 80)
    image = grab(view)
    out['p1'] = [pixel(image, x, 46)[0] for x in range(15, 31)]
    out['p2'] = [pixel(image, x, 46)[0] for x in range(56, 72)]

elif mode == 'scenes':
    qml = str(sys.argv[4])
    sysinfo = {'version': '2026.12~dev2', 'osVersion': 'Debian GNU/Linux 13 (trixie)', 'ip': '192.0.2.10', 'hostname': 'unitotem-example', 'screenLabel': ''}
    wifi = {'ssid': 'example-net', 'password': 'example-pass', 'qrcode': '<svg version="1.1" viewBox="0 0 2 2" xmlns="http://www.w3.org/2000/svg"><rect fill="white" x="0" y="0" width="100%" height="100%"/><path d="M0,0H1V1H0z" fill="#000000"/></svg>'}
    scenes = {}
    for name, kind, t, extra in (('no_assets', 'no_assets', 0, {}), ('welcome_start', 'first_boot', 0, {}), ('welcome_end', 'first_boot', 8, {}),
                                 ('welcome_wifi', 'first_boot', 8, {'wifi': wifi}), ('boot0', 'boot', 0, {}), ('boot_ring', 'boot', 1.5, {}),
                                 ('welcome_small', 'first_boot', 8, {'wifi': wifi, 'w': 640, 'h': 360})):
        w, h = extra.pop('w', 1280), extra.pop('h', 720)
        props = {'kind': kind, 'time': float(t), 'playing': False, 'sysinfo': sysinfo, 'address': '192.0.2.99'}
        props.update(extra)
        view, root = show(qml, w, h, props, 700)
        image = grab(view)
        scenes[name] = {'ink': ink_box(image, threshold=200), 'corner': pixel(image, 2, 2), 'center': pixel(image, w // 2, h // 2),
                        'title_ink': ink_box(image, (0, int(h * 0.3), w, int(h * 0.6)), 200), 'size': [image.width(), image.height()],
                        'sys_ink': ink_box(image, (0, int(h * 0.85), int(w * 0.4), h), 200)}
        view.close()
    out['scenes'] = scenes

elif mode == 'identify':
    qml = sys.argv[4]
    view, root = show(qml, 1280, 720, {'name': 'HDMI-A-1', 'caption': 'Screen 1', 'shown': True})
    image = grab(view)
    out['shown'] = {'ink': ink_box(image, threshold=100), 'bg': pixel(image, 3, 3)}
    root.setProperty('shown', False)
    app.processEvents()
    out['visible'] = root.property('visible')
    root.setProperty('shown', True); root.setProperty('caption', '')
    app.processEvents()
    out['empty_caption_height'] = root.property('blockHeight')

print('RESULT' + json.dumps(out))
'''


def run_child(tmp_path, mode, *args):
    process = subprocess.run([sys.executable, '-c', CHILD, str(NATIVE), str(tmp_path), mode, *map(str, args)],
                             capture_output=True, text=True, timeout=180)
    assert process.returncode == 0, process.stderr[-2000:]
    line = [row for row in process.stdout.splitlines() if row.startswith('RESULT')][-1]
    return json.loads(line[len('RESULT'):]), process.stderr


# ── pure helpers ──

@pytest.mark.parametrize('value, expected', [(0.5, 1), (1.5, 2), (2.5, 3), (2.49, 2), (-0.5, 0), (10.5, 11)])
def test_round_half_up(value, expected):
    assert textitem.round_half_up(value) == expected


@pytest.mark.parametrize('top, line_height, ascent, descent, expected', [
    (945.6, 28.8, 18, 5, 966),         # 1vw text of a 1920-wide page, line-height 1.5
    (495.68, 80.64, 62, 16, 559),      # 3.5vw title, line-height 1.2
    (100, 23, 18, 5, 118),             # line-height normal: no leading
    (0, 10, 18, 5, 18 - 7),            # a line box smaller than the font: negative half-leading is floored
])
def test_line_baseline_rule(top, line_height, ascent, descent, expected):
    assert textitem.line_baseline(top, line_height, ascent, descent) == expected


def test_register_font_rejects_missing_file(tmp_path):
    assert textitem.register_font(str(tmp_path / 'absent.ttf')) == ''


# ── items ──

def test_items(tmp_path):
    out, _ = run_child(tmp_path, 'items')
    if not out['dejavu']:
        pytest.skip('DejaVu Sans is not installed')
    items = out['items']
    a, b = items['a'], items['b']
    k, l = items['k'], items['l']
    assert l['advance'] == pytest.approx(2 * k['advance'], rel=1e-9)            # outlines scale linearly: fractional sizes
    assert a['advance'] == int(a['advance']) and b['advance'] != int(b['advance'])   # hinted text (20 px) has whole-pixel advances
    n = items['n']                                                              # 12.8 px: hinted at 13 px, origin and baseline on whole pixels
    assert n['x'] == 13 and n['ascent'] == round(0.928 * 13) and n['advance'] == int(n['advance'])
    assert n['y'] == int(n['y']) and n['baselineOffset'] == int(n['baselineOffset'])
    assert out['items']['m_advance'] == pytest.approx(a['advance'], rel=1e-9)   # TextMetrics measures what the item draws
    for item in items.values():
        if isinstance(item, dict):
            assert item['baselineOffset'] == int(item['baselineOffset'])         # the baseline sits on a whole pixel in the item
            assert item['width'] == int(item['width']) and item['height'] == int(item['height'])
    # Blink: whole-pixel ascent/descent (18, 4 at 19.2 px drawn hinted at 19 px; 62, 16 at 67.2 px DejaVu), floored half-leading, rounded baseline
    c, d = items['c'], items['d']
    assert (c['ascent'], c['descent']) == (18, 4)
    assert c['y'] + c['baselineOffset'] == 967
    assert (d['ascent'], d['descent']) == (62, 16)
    assert d['y'] + d['baselineOffset'] == 559
    e = items['e']
    assert e['x'] == 10                                                           # the item stays on a whole pixel, the text keeps .75
    assert items['f']['advance'] > a['advance'] + 4 * 5 - 1                       # letterSpacing adds to every glyph
    g = items['g']
    assert g['y'] + g['baselineOffset'] == 100                                    # baselineY rounds to a whole pixel
    assert items['h']['pixelSizeF'] == 4096.0                                     # size clamped
    assert len(items['j']['text']) == textitem.MAX_TEXT                           # text cut
    i = items['i']
    assert i['width'] > a['width'] + 2 * 15 - 1 and i['height'] > a['height'] + 2 * 15 - 1   # room for the blur


def test_render_snaps_baseline_and_ring(tmp_path):
    out, _ = run_child(tmp_path, 'render')
    if not out['dejavu']:
        pytest.skip('DejaVu Sans is not installed')
    x0, y0, x1, y1 = out['ink_h']
    assert y1 == 199                       # baselineY 200.3 rounds to 200: the last ink row is 199, crisp (no row below)
    assert 106 <= x0 <= 108                # textX 100.5 plus the left bearing of H (6.6 px)
    assert out['red'][0] > 200 and out['red'][1] < 40
    box = out['halo_box']
    assert box is not None and box[0] < 500 - 3   # the shadow copy spreads past the glyphs
    ring = out['ring']
    assert ring['top'][:3] == [255, 255, 255] and ring['left'][:3] == [255, 255, 255]
    assert ring['bottom'][0] == 255 and ring['bottom'][1] == 0x3D and ring['bottom'][2] == 0   # the bottom quarter is the accent
    assert ring['hole'][:3] == [0, 0, 0]


def test_small_text_is_hinted_and_independent_of_the_fractional_origin(tmp_path):
    out, _ = run_child(tmp_path, 'small')
    if not out['dejavu']:
        pytest.skip('DejaVu Sans is not installed')
    assert out['p1'] == out['p2']                    # origins .1 and .9 land on whole pixels: same picture, shifted
    stem = [v for v in out['p1'] if v >= 250]
    assert len(stem) == 1                            # one fully lit column: the stem sits on the pixel grid
    i = out['p1'].index(stem[0])
    assert out['p1'][i - 1] < 60 and out['p1'][i + 1] < 60


# ── CSS timing helpers (Css.js) ──

@pytest.fixture(scope='module')
def css():
    QtQml = pytest.importorskip('PySide6.QtQml')
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    engine = QtQml.QJSEngine()
    engine.app = app
    source = (QML / 'idle' / 'Css.js').read_text().replace('.pragma library', '')
    engine.evaluate(source)
    return engine


def call(engine, name, *args):
    return engine.globalObject().property(name).call(list(args)).toNumber()


def test_css_bezier_matches_known_ease(css):
    assert call(css, 'ease', 0.5) == pytest.approx(0.8024, abs=1e-3)           # CSS `ease` at the middle
    assert call(css, 'bezier', 0.42, 0, 1, 1, 0.5) == pytest.approx(0.3153, abs=2e-3)        # CSS `ease-in`
    assert call(css, 'ease', 0) == 0 and call(css, 'ease', 1) == 1


def test_css_steps(css):
    assert call(css, 'steps', 60, 0.0) == 0
    assert call(css, 'steps', 60, 1 / 60 - 1e-6) == 0
    assert call(css, 'steps', 60, 1 / 60) == pytest.approx(1 / 60)
    assert call(css, 'steps', 15, 1) == 1


def test_welcome_timeline(css):
    assert call(css, 'gradientPosition', 0) == 0
    assert call(css, 'gradientPosition', 2.5) == pytest.approx(1.0)
    assert call(css, 'gradientPosition', 5) == pytest.approx(0.0)
    assert call(css, 'gradientPosition', 1.25) == pytest.approx(1 - call(css, 'gradientPosition', 3.75))   # the second half mirrors the first
    assert call(css, 'welcomeScale', 0) == 0.75 and call(css, 'welcomeScale', 3) == 1 and call(css, 'welcomeScale', 99) == 1
    assert call(css, 'fadeIn', 0.05, 0.1) == 0 and call(css, 'fadeIn', 0.9, 0.1) == pytest.approx(1.0)
    assert 0 < call(css, 'fadeIn', 0.5, 0.1) < 0.5                                   # cubic-bezier(.11,0,.5,0) eases in


def test_boot_timeline(css):
    assert call(css, 'ringAngle', 0) == 0
    assert call(css, 'ringAngle', 0.05) == pytest.approx(18)                         # steps(60): 18 degree steps every 50 ms
    assert call(css, 'ringAngle', 1.0) == pytest.approx(360)
    assert call(css, 'ringAngle', 3.0) == 0                                          # wraps: 1080 degrees in 3 s
    assert call(css, 'glowOpacity', 0) == 0
    assert call(css, 'glowOpacity', 1.4999) == pytest.approx(14 / 15)
    assert call(css, 'glowOpacity', 1.5) == pytest.approx(1.0)                       # alternate: runs back
    assert call(css, 'glowOpacity', 3.0) == 0
    assert math.isclose(call(css, 'glowOpacity', 1.6), 14 / 15)


# ── scenes ──

def test_idle_scenes(tmp_path):
    out, stderr = run_child(tmp_path, 'scenes', QML / 'IdleView.qml')
    if not out['dejavu']:
        pytest.skip('DejaVu Sans is not installed')
    assert 'ReferenceError' not in stderr and 'TypeError' not in stderr, stderr[-2000:]
    scenes = out['scenes']
    na = scenes['no_assets']
    assert na['corner'][:3] == [0, 0, 0]
    x0, y0, x1, y1 = na['title_ink']
    assert abs((x0 + x1) / 2 - 640) <= 2 and abs((y0 + y1) / 2 - 360) <= 12          # "No Assets" centred
    assert na['sys_ink'] is not None and na['sys_ink'][0] >= 12                       # system information at the bottom left
    start, end = scenes['welcome_start'], scenes['welcome_end']
    assert start['title_ink'] is None                                                 # title still invisible at 0 s
    assert end['title_ink'] is not None
    assert start['corner'][:3] != end['corner'][:3] or start['center'][:3] != end['center'][:3]   # the gradient moved
    assert start['sys_ink'] is not None                                               # system information is there from the start
    wifi = scenes['welcome_wifi']
    assert wifi['title_ink'] is not None and wifi['ink'][1] < end['ink'][1]           # the hotspot block pushes the title up
    small = scenes['welcome_small']
    assert small['size'] == [640, 360] and small['title_ink'] is not None
    boot = scenes['boot0']
    assert boot['corner'][:3] == [0, 0, 0]
    bx0, by0, bx1, by1 = boot['ink']
    assert abs((bx0 + bx1) / 2 - 640) <= 3 and abs((by0 + by1) / 2 - 360) <= 40       # wordmark centred
    assert (bx1 - bx0) == pytest.approx(0.58 * 1280, rel=0.03)                        # about 58 % of the width
    assert scenes['boot_ring']['ink'] is not None


def test_identify_overlay(tmp_path):
    out, _ = run_child(tmp_path, 'identify', QML / 'Identify.qml')
    if not out['dejavu']:
        pytest.skip('DejaVu Sans is not installed')
    ink = out['shown']['ink']
    assert ink is not None and abs((ink[0] + ink[2]) / 2 - 640) <= 12   # centred by advance, the ink differs by the bearings
    assert out['shown']['bg'][:3] == [0, 0, 0]
    assert out['visible'] is False                                                    # `shown` false hides it
    # with an empty caption the block keeps the margin above the (absent) line: 16vmin * 1.1 + 2vmin
    assert out['empty_caption_height'] == pytest.approx(1.1 * 16 * 7.2 + 2 * 7.2)


def test_scene_files_have_no_provisional_wording():
    for path in [NATIVE / 'textitem.py', QML / 'IdleView.qml', QML / 'Identify.qml', *QML.joinpath('idle').glob('*')]:
        text = path.read_text().lower()
        for word in ('not yet', 'for now', 'temporary', 'todo'):
            assert word not in text, f'{path.name}: {word}'


def test_textitem_is_english_ascii():
    for path in [NATIVE / 'textitem.py', *QML.joinpath('idle').glob('*'), QML / 'IdleView.qml', QML / 'Identify.qml']:
        path.read_text().encode('ascii')
