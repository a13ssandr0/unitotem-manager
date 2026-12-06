"""The protocol layer of the native viewer: frames, validation of every command value, the websocket client against a fake manager
(no Qt, no compositor), and the choice of the viewer backend."""
import asyncio
import json
import threading
import time
from base64 import b64encode

import pytest
import websockets

from unitotem_viewer import native, selected_backend
from unitotem_viewer.native import protocol


# ── frames ──

def test_decode_plain_and_signed_frames():
    assert protocol.decode_frame('{"target": "Show"}') == {'target': 'Show'}
    signed = b64encode(b'{"target": "Identify"}').decode() + '.c2lnbmF0dXJl'
    assert protocol.decode_frame(signed) == {'target': 'Identify'}
    assert protocol.decode_frame(b'{"a": 1}') == {'a': 1}


@pytest.mark.parametrize('raw', ['', 'not json', '[1, 2]', '"text"', '!!!.sig', b64encode(b'[1]').decode() + '.x'])
def test_decode_refuses_garbage(raw):
    with pytest.raises(ValueError):
        protocol.decode_frame(raw)


# ── Show ──

def test_show_defaults_and_main_pane():
    pane, payload = protocol.normalize_show({'src': 'https://x/a.png', 'container': 2, 'window_id': 3})
    assert pane is None
    assert payload == {'src': 'https://x/a.png', 'container': 2, 'fit': 0, 'bg': 'rgb(0,0,0)', 'volume': 1.0, 'muted': False,
                       'zoom': 1.0, 'pinch': False, 'idle': False, 'pane': None, 'window_id': 3}


def test_show_clamps_values():
    _, p = protocol.normalize_show({'src': 'a', 'container': 99, 'fit': 7, 'volume': 5, 'zoom': 100, 'muted': 1,
                                    'allow_pinch_zoom': True, 'bg_color': 'rgb(1, 2, 3)'})
    assert (p['container'], p['fit'], p['volume'], p['zoom'], p['muted'], p['pinch'], p['bg']) == \
           (4, 2, 1.0, 5.0, True, True, 'rgb(1, 2, 3)')
    _, p = protocol.normalize_show({'src': 'a', 'container': -5, 'fit': -1, 'volume': -2, 'zoom': 0})
    assert (p['container'], p['fit'], p['volume'], p['zoom']) == (-1, 0, 0.0, 0.25)


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), 'abc', None, [1], {'a': 1}, True])
def test_show_non_numbers_take_the_default(bad):
    _, p = protocol.normalize_show({'src': 'a', 'volume': bad, 'zoom': bad, 'fit': bad})
    assert (p['volume'], p['zoom'], p['fit']) == (1.0, 1.0, 0)


def test_show_colour_is_data_not_css():
    for hostile in ('red; background:url(x)', 'url(http://x)', 'x' * 100, 5, ''):
        _, p = protocol.normalize_show({'src': 'a', 'bg_color': hostile})
        assert p['bg'] == 'rgb(0,0,0)'


def test_show_refuses_what_it_cannot_place():
    assert protocol.normalize_show({'src': 5}) is None
    assert protocol.normalize_show({'src': 'x' * (protocol.MAX_SRC + 1)}) is None
    for pane in (0, -1, True, '2', 1.5):
        assert protocol.normalize_show({'src': 'a', 'pane': pane}) is None
    assert protocol.normalize_show({'src': 'a', 'pane': 4})[0] == 4


# ── layout ──

def leaf(i):
    return {'kind': 'leaf', 'id': i}


def split(a, b, direction='h', ratio=0.5):
    return {'kind': 'split', 'dir': direction, 'ratio': ratio, 'a': a, 'b': b}


def test_area_is_clamped_like_the_page():
    area = protocol.normalize_area({'left': 90, 'top': -5, 'width': 50, 'height': 1, 'margin_color': '#fff'})
    assert area == {'left': 50.0, 'top': 0.0, 'width': 50.0, 'height': 5.0, 'margin_color': '#fff'}
    assert protocol.normalize_area(None) == protocol.DEFAULT_AREA
    assert protocol.normalize_area({'margin_color': 'url(x)'})['margin_color'] == 'rgb(0,0,0)'
    assert protocol.normalize_area({'width': float('nan')})['width'] == 100


def test_tree_valid_and_leaf_order():
    tree = split(split(leaf(1), leaf(3), 'v', 0.99), leaf(2))
    clean = protocol.normalize_tree(tree)
    assert clean['a']['ratio'] == 0.9
    assert protocol.leaf_ids(clean) == [1, 3, 2]


@pytest.mark.parametrize('tree', [
    None, [], {'kind': 'leaf'}, {'kind': 'leaf', 'id': 0}, {'kind': 'leaf', 'id': True},
    split(leaf(1), leaf(1)), {'kind': 'split', 'dir': 'x', 'a': leaf(1), 'b': leaf(2)},
    {'kind': 'split', 'dir': 'h', 'a': leaf(1)},
])
def test_tree_invalid_is_refused(tree):
    assert protocol.normalize_tree(tree) is None


def test_tree_limits_leaves_and_depth():
    chain = leaf(1)
    for i in range(2, 6):        # depth 4: allowed
        chain = split(chain, leaf(i))
    assert protocol.normalize_tree(chain) is not None
    assert protocol.normalize_tree(split(chain, leaf(6))) is None       # depth 5
    wide = split(split(split(leaf(1), leaf(2)), split(leaf(3), leaf(4))),
                 split(split(leaf(5), leaf(6)), split(leaf(7), leaf(8))))
    assert protocol.normalize_tree(wide) is not None                    # 8 leaves
    assert protocol.normalize_tree(split(wide, leaf(9))) is None


# ── client against a fake manager ──

class FakeManager:
    """A websocket server on a thread of its own: records headers and messages, sends what a test queues."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.received: list[dict] = []
        self.headers: list[dict] = []
        self.connections = 0
        self._sockets = []
        started = threading.Event()
        self.thread = threading.Thread(target=self._main, args=(started,), daemon=True)
        self.thread.start()
        assert started.wait(5)

    def _main(self, started):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve(started))
        self.loop.run_forever()

    async def _serve(self, started):
        async def handler(ws):
            self.connections += 1
            self.headers.append(dict(ws.request.headers))
            self._sockets.append(ws)
            try:
                async for raw in ws:
                    self.received.append(json.loads(raw))
            except websockets.ConnectionClosed:
                pass
        self.server = await websockets.serve(handler, '127.0.0.1', 0)
        self.port = self.server.sockets[0].getsockname()[1]
        started.set()

    def send(self, text):
        asyncio.run_coroutine_threadsafe(self._sockets[-1].send(text), self.loop).result(5)

    def drop(self):
        asyncio.run_coroutine_threadsafe(self._sockets[-1].close(), self.loop).result(5)

    def stop(self):
        async def close():
            self.server.close()
            await self.server.wait_closed()
        asyncio.run_coroutine_threadsafe(close(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)


def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def manager():
    server = FakeManager()
    yield server
    server.stop()


def test_client_sends_info_on_connect_and_receives_commands(manager):
    commands = []
    client = protocol.ProtocolClient(f'ws://127.0.0.1:{manager.port}/remote', 'viewer-1', 'host-a', commands.append, retry=0.05)
    info = protocol.webview_info([{'index': 0, 'name': 'HDMI-A-1', 'x': 0, 'y': 0, 'width': 1920, 'height': 1080}], [])
    client.set_info(info)         # before the connection: kept and sent on connect
    client.start()
    try:
        assert wait_for(lambda: manager.received)
        assert manager.received[0] == info
        assert manager.received[0]['layout'] is True
        assert manager.headers[0]['instance_id'] == 'viewer-1' and manager.headers[0]['hostname'] == 'host-a'

        manager.send('{"target": "Show", "src": "a"}')
        manager.send(b64encode(b'{"target": "Identify"}').decode() + '.sig')
        manager.send('garbage')                                   # ignored, the connection stays
        manager.send('[1]')
        manager.send('{"target": "RemoveWindow", "window_id": 2}')
        assert wait_for(lambda: len(commands) == 3)
        assert [c['target'] for c in commands] == ['Show', 'Identify', 'RemoveWindow']

        client.send(protocol.window_reloaded(2))
        assert wait_for(lambda: {'target': 'WindowReloaded', 'window_id': 2} in manager.received)
    finally:
        client.stop()


def test_client_reconnects_and_resends_the_latest_info(manager):
    client = protocol.ProtocolClient(f'ws://127.0.0.1:{manager.port}/', 'v', 'h', lambda c: None, retry=0.05)
    client.start()
    try:
        assert wait_for(lambda: manager.connections == 1)
        client.set_info(protocol.webview_info([], [{'window_id': 0}]))
        assert wait_for(lambda: manager.received)
        manager.drop()
        assert wait_for(lambda: manager.connections == 2)
        assert wait_for(lambda: len(manager.received) == 2)
        assert manager.received[1]['windows'] == [{'window_id': 0}]
    finally:
        client.stop()


def test_client_survives_a_failing_handler(manager):
    seen = []

    def handler(command):
        seen.append(command['n'])
        if command['n'] == 1:
            raise RuntimeError('boom')

    client = protocol.ProtocolClient(f'ws://127.0.0.1:{manager.port}/', 'v', 'h', handler, retry=0.05)
    client.start()
    try:
        assert wait_for(lambda: manager.connections == 1)
        manager.send('{"n": 1}')
        manager.send('{"n": 2}')
        assert wait_for(lambda: seen == [1, 2])
        assert manager.connections == 1
    finally:
        client.stop()


def test_client_retries_until_the_manager_is_up():
    client = protocol.ProtocolClient('ws://127.0.0.1:9/', 'v', 'h', lambda c: None, retry=0.05)
    client.start()
    time.sleep(0.2)
    assert not client.connected
    client.send({'target': 'x'})        # dropped, no error
    client.stop()


# ── backend selection ──

def test_backend_default_and_environment(monkeypatch, tmp_path):
    from utils.models.viewer import viewer_settings
    monkeypatch.setattr(type(viewer_settings), '_filepath', staticmethod(lambda: tmp_path / 'viewer_settings.json'))
    monkeypatch.delenv('UNITOTEM_VIEWER_BACKEND', raising=False)
    assert selected_backend() == 'native'                               # no file
    (tmp_path / 'viewer_settings.json').write_text(json.dumps({'viewer_backend': 'cef'}))
    assert selected_backend() == 'cef'
    (tmp_path / 'viewer_settings.json').write_text(json.dumps({'viewer_backend': 'other'}))
    assert selected_backend() == 'native'
    (tmp_path / 'viewer_settings.json').write_text('{broken')
    assert selected_backend() == 'native'
    monkeypatch.setenv('UNITOTEM_VIEWER_BACKEND', 'native')
    assert selected_backend() == 'native'
    monkeypatch.setenv('UNITOTEM_VIEWER_BACKEND', 'cef')
    assert selected_backend() == 'cef'


def test_native_package_needs_no_qt():
    assert native.__doc__


def test_show_without_chosen_colour_keeps_it_automatic():
    _, p = protocol.normalize_show({'src': 'a', 'container': 2, 'bg_color': None})
    assert p['bg'] == ''


def test_own_qt_path_for_the_native_backend_only(monkeypatch, tmp_path):
    import sys
    import unitotem_viewer
    own = tmp_path / 'python'
    own.mkdir()
    monkeypatch.setattr(sys, 'path', ['x'])
    monkeypatch.setenv('UNITOTEM_VIEWER_BACKEND', 'native')
    assert unitotem_viewer.use_own_qt(str(own)) is True
    assert sys.path[0] == str(own)
    assert unitotem_viewer.use_own_qt(str(own)) is True
    assert sys.path.count(str(own)) == 1
    assert unitotem_viewer.use_own_qt(str(tmp_path / 'absent')) is False
    monkeypatch.setattr(sys, 'path', ['x'])
    monkeypatch.setenv('UNITOTEM_VIEWER_BACKEND', 'cef')
    assert unitotem_viewer.use_own_qt(str(own)) is False
    assert sys.path == ['x']
