#!/usr/bin/env python3
"""
Scheduler drag and drop in headless Chrome, with real input events (CDP):
  1. files dropped from the desktop (`Input.dispatchDragEvent` with `files`, the way an OS drop arrives): the page is not left
     (the browser would open the file), the Files card shows the drop state, every file is uploaded, folders are ignored;
  2. a file of the Files list dragged into the playlist with the mouse and with a finger (touch events): added at the drop
     position, a selection travels together, the drop target shows where it lands, a release outside the playlist adds nothing;
  3. reordering of the playlist with its handle (native drag, `Input.setInterceptDrags`) still works.
Everything it creates (playlists, uploaded files, the files on disk) is removed.

    tools/ui-files-dnd.py --host <host[:port]> --user admin --password admin [--shots DIR]
"""
import argparse
import asyncio
import importlib.util
import json
import os
import pathlib
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib

import httpx
import websockets

HERE = pathlib.Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('ui_smoke', 'ui-smoke.py')
PORT = 9349
PREFIX = 'dnd-'


def png(path, shade):
    """A 8x8 grey PNG, made by hand so the tool needs no imaging library."""
    raw = b''.join(b'\x00' + bytes([shade]) * 8 for _ in range(8))
    def chunk(kind, data):
        body = kind + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 0, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


class Api:
    def __init__(self, host, user, password):
        self.host, self.user, self.password, self.frames, self.waiters = host, user, password, [], []
        self.cookies = {}

    async def __aenter__(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        async with httpx.AsyncClient(verify=False, follow_redirects=False) as http:
            r = await http.post(f'https://{self.host}/auth/token', data={'username': self.user, 'password': self.password})
            self.cookies = dict(r.cookies.items())
        cookie = '; '.join(f'{k}={v}' for k, v in self.cookies.items())
        self.ws = await websockets.connect(f'wss://{self.host}/ws', ssl=ctx, additional_headers={'Cookie': cookie}, max_size=None)
        self.task = asyncio.create_task(self._pump())
        return self

    async def __aexit__(self, *a):
        self.task.cancel()
        await self.ws.close()

    async def _pump(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            self.frames.append(msg)
            for w in list(self.waiters):
                if w[0](msg):
                    w[1].set_result(msg)
                    self.waiters.remove(w)

    async def send(self, target, **args):
        await self.ws.send(json.dumps({'target': target, **args}))

    async def call(self, target, reply=None, timeout=15, **args):
        fut = asyncio.get_running_loop().create_future()
        self.waiters.append((lambda m: m.get('target') == (reply or target), fut))
        await self.send(target, **args)
        return await asyncio.wait_for(fut, timeout)

    def upload(self, path):
        with httpx.Client(verify=False, cookies=self.cookies) as http:
            return http.post(f'https://{self.host}/api/scheduler/upload', files={'files': (path.name, path.read_bytes(), 'image/png')}).status_code


async def main(args):
    api = await Api(args.host, args.user, args.password).__aenter__()
    failures, made, files = [], [], []
    work = pathlib.Path(tempfile.mkdtemp(prefix='ui-files-dnd-'))
    shots = pathlib.Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    def check(label, ok, detail=''):
        print(('ok      ' if ok else 'FAILED  ') + label + (f'   {detail}' if detail else ''))
        if not ok:
            failures.append(label)

    async def names(playlist_id):
        return [i['name'] for i in (await api.call('Scheduler/assets', playlist_id=playlist_id)).get('items', [])]

    async def uploaded():
        return sorted(k for k in (await api.call('Scheduler/files')).get('files', {}) if k.startswith(PREFIX))

    chrome = None
    try:
        # fixtures: a playlist with 3 URL assets, and 4 uploaded images
        reply = await api.call('Scheduler/create_playlist', reply='Scheduler/playlists', name=PREFIX + 'list')
        pid = next(p['playlist_id'] for p in reply['playlists'] if p['name'] == PREFIX + 'list')
        made.append(pid)
        await api.send('Scheduler/add_url_assets', playlist_id=pid, items=[
            {'url': f'https://example.com/{PREFIX}{n}', 'name': f'{PREFIX}url-{n}', 'duration': 30, 'media_type': 0} for n in range(1, 4)])
        for n in range(1, 5):
            path = work / f'{PREFIX}up-{n}.png'
            png(path, 40 * n)
            check(f'fixture {path.name} uploaded', api.upload(path) == 201)
            files.append(path.name)
        await asyncio.sleep(2.5)
        base_urls = await names(pid)
        check('the playlist has 3 assets', len(base_urls) == 3, str(base_urls))

        chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox', '--ignore-certificate-errors',
                                   f'--user-data-dir={tempfile.mkdtemp()}', '--window-size=1500,1100', 'about:blank'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list')) if t['type'] == 'page')
                break
            except Exception:
                time.sleep(0.3)
        async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
            cdp = smoke.Cdp(ws)
            asyncio.get_running_loop().create_task(cdp.pump())
            for domain in ('Page', 'Runtime'):
                await cdp.call(f'{domain}.enable')
            base = f'https://{args.host}'
            await cdp.call('Page.navigate', url=base + '/login')
            await asyncio.sleep(2)
            await cdp.call('Runtime.evaluate', expression="fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams("
                           f"{{username:'{args.user}',password:'{args.password}'}})}}).then(r=>r.status)", awaitPromise=True)
            await cdp.call('Page.navigate', url=base + '/')
            await asyncio.sleep(5)
            await cdp.eval(f"[...document.querySelectorAll('.v-tab')].find(t => t.innerText.trim().toLowerCase() === '{PREFIX}list').click()")
            await asyncio.sleep(1.5)

            async def shot(name):
                if shots:
                    import base64
                    r = await cdp.call('Page.captureScreenshot', format='png')
                    (shots / name).write_bytes(base64.b64decode(r['data']))

            # ── 1. files from the desktop ────────────────────────────────────────────────────────────────────
            drops = [work / f'{PREFIX}drop-{n}.png' for n in (1, 2)]
            for n, path in enumerate(drops):
                png(path, 90 + n * 50)
            folder = work / f'{PREFIX}folder'
            folder.mkdir()
            png(folder / f'{PREFIX}inside.png', 200)
            url_before = await cdp.eval('location.href')
            where = await cdp.eval("(() => { const b = document.querySelector('[data-test=files-card]').getBoundingClientRect(); return {x: b.x + b.width / 2, y: b.y + 150}; })()")
            data = {'items': [], 'files': [str(p) for p in drops] + [str(folder)], 'dragOperationsMask': 1}
            await cdp.call('Input.dispatchDragEvent', type='dragEnter', x=where['x'], y=where['y'], data=data)
            await cdp.call('Input.dispatchDragEvent', type='dragOver', x=where['x'], y=where['y'], data=data)
            await asyncio.sleep(0.3)
            check('the Files card shows the drop state', await cdp.eval("!!document.querySelector('[data-test=drop-files-note]')"))
            await shot('1-drop-state.png')
            await cdp.call('Input.dispatchDragEvent', type='drop', x=where['x'], y=where['y'], data=data)
            await asyncio.sleep(3)
            check('the page was not left (the browser did not open the file)', await cdp.eval('location.href') == url_before)
            check('the drop state is gone after the drop', not await cdp.eval("!!document.querySelector('[data-test=drop-files-note]')"))
            now = await uploaded()
            wanted = sorted(files + [p.name for p in drops])
            check('both dropped files were uploaded', all(p.name in now for p in drops), str(now))
            check('the folder was ignored', f'{PREFIX}inside.png' not in now)
            files.extend(p.name for p in drops)
            shown = await cdp.eval("[...document.querySelectorAll('.files-list .v-list-item-title')].map(e => e.innerText.trim())")
            check('the page lists the dropped files at once', all(p.name in shown for p in drops), str(shown))
            # a drop that carries no file (text) is left to the page's other handlers and starts no upload
            await cdp.call('Input.dispatchDragEvent', type='dragEnter', x=where['x'], y=where['y'],
                           data={'items': [{'mimeType': 'text/plain', 'data': 'x'}], 'dragOperationsMask': 1})
            await asyncio.sleep(0.2)
            check('a text drag shows no upload state', not await cdp.eval("!!document.querySelector('[data-test=drop-files-note]')"))
            await cdp.call('Input.dispatchDragEvent', type='dragCancel', x=0, y=0, data={'items': [], 'dragOperationsMask': 1})

            # ── 2. a file of the list into the playlist ──────────────────────────────────────────────────────
            async def box(selector):
                return await cdp.eval(f"""(() => {{ const e = {selector}; if (!e) return null; e.scrollIntoView({{block: 'nearest'}});
                  const b = e.getBoundingClientRect(); return {{x: b.x, y: b.y, w: b.width, h: b.height}}; }})()""")

            file_row = lambda name: f"document.querySelector('.file-row[data-file=\"{name}\"]')"
            playlist_rows = "[...document.querySelectorAll('.playlist-list .v-list-item')]"

            async def hover(x, y):
                await cdp.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)

            async def mouse(kind, x, y):
                # while the button is down every event says so (button and buttons), or the browser never starts a native drag
                await cdp.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left',
                               buttons=1 if kind != 'mouseReleased' else 0, clickCount=1 if kind != 'mouseMoved' else 0)

            async def drag_mouse(name, to_x, to_y, release=True, hold=0.0):
                row = await box(file_row(name))
                x, y = row['x'] + row['w'] / 2, row['y'] + row['h'] / 2
                await hover(x, y)
                await mouse('mousePressed', x, y)
                for step in range(1, 11):
                    await mouse('mouseMoved', x + (to_x - x) * step / 10, y + (to_y - y) * step / 10)
                    await asyncio.sleep(0.03)
                await asyncio.sleep(hold)
                if release:
                    await mouse('mouseReleased', to_x, to_y)

            def between(rows_js, index):
                """Page y between row index-1 and row index (just above the middle of row index, or below the last)."""
                return f"""(() => {{ const r = {rows_js}; const last = r[r.length - 1].getBoundingClientRect();
                  if ({index} >= r.length) return last.bottom - 4; const b = r[{index}].getBoundingClientRect(); return b.top + 4; }})()"""

            async def drop_point(index):
                await cdp.eval(f"{playlist_rows}[0].scrollIntoView({{block: 'nearest'}})")
                y = await cdp.eval(between(playlist_rows, index))
                rows = await cdp.eval(f"(() => {{ const b = {playlist_rows}[0].getBoundingClientRect(); return b.x + b.width / 2; }})()")
                return rows, y

            # a release in the middle of the list: lands after the first asset
            up1 = files[0]
            x, y = await drop_point(1)
            await drag_mouse(up1, x, y, release=False, hold=0.2)
            check('the drag shows a ghost with the file name', await cdp.eval("document.querySelector('[data-test=file-ghost]')?.innerText.includes('up-1')"))
            check('the playlist shows where the file lands (row 1)', await cdp.eval(f"{playlist_rows}[1].classList.contains('drop-before')"))
            await shot('2-mouse-drag.png')
            await mouse('mouseReleased', x, y)
            await asyncio.sleep(2)
            got = await names(pid)
            check('the file was added as the second asset', len(got) == 4 and got[1] == up1 and got[0] == base_urls[0] and got[2:] == base_urls[1:], str(got))
            check('the page shows the same order', await cdp.eval("[...document.querySelectorAll('.playlist-list .v-list-item .font-weight-medium')].map(e => e.innerText.trim())") == got)
            check('no selection was made by the drag', await cdp.eval("document.querySelectorAll('.files-list .v-list-item--active').length") == 0)

            # a release outside the playlist: nothing is added
            side = await box("document.querySelector('[data-test=files-card]')")
            await drag_mouse(files[1], side['x'] + 20, side['y'] + side['h'] + 60 if False else side['y'] + 40)
            await asyncio.sleep(1.5)
            check('a release outside the playlist adds nothing', await names(pid) == got)

            # a selection travels together, to the end of the list
            shown = await cdp.eval("[...document.querySelectorAll('.files-list .file-row')].map(e => e.dataset.file)")
            pair = [n for n in shown if n in (files[2], files[3])]       # the list order, which is what the drag keeps
            for name in pair:
                await cdp.eval(f"{file_row(name)}.click()")
            await asyncio.sleep(0.3)
            x, y = await drop_point(len(got))
            await drag_mouse(pair[1], x, y)
            await asyncio.sleep(2)
            got2 = await names(pid)
            check('a selection of two files was added at the end, in list order', got2[:4] == got and got2[4:] == pair, str(got2))
            check('the selection is cleared after the drop', await cdp.eval("document.querySelectorAll('.files-list .v-list-item--active').length") == 0)

            # ── 3. reordering with the handle still works (before the touch part: it runs on the mouse) ───────────────────────────────────────────────────

            async def row_mid(index):
                return await cdp.eval(f"""(() => {{ const b = {playlist_rows}[{index}].getBoundingClientRect(); return {{x: b.x + 30, y: b.y + b.height / 2}}; }})()""")

            start, end = await row_mid(2), await row_mid(0)
            await hover(start['x'], start['y'])
            await asyncio.sleep(0.5)
            handle = await cdp.eval(f"""(() => {{ const h = {playlist_rows}[2].querySelector('.mdi-drag-horizontal'); if (!h) return null;
              const b = h.getBoundingClientRect(); return {{x: b.x + b.width / 2, y: b.y + b.height / 2}}; }})()""")
            check('the playlist row shows its handle', handle is not None)
            if handle:
                cdp.events.clear()
                await cdp.call('Input.setInterceptDrags', enabled=True)
                await mouse('mousePressed', handle['x'], handle['y'])
                for step in range(1, 9):
                    await mouse('mouseMoved', handle['x'], handle['y'] + (end['y'] - handle['y']) * step / 8)
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.5)
                hit = next((e for e in cdp.events if e.get('method') == 'Input.dragIntercepted'), None)
                check('the native drag of the handle started', hit is not None,
                      str(sorted({e.get('method') for e in cdp.events})) + f' handle={handle} end={end}')
                data = hit['params']['data'] if hit else {'items': [], 'dragOperationsMask': 1}
                for kind in ('dragEnter', 'dragOver', 'dragOver'):
                    await cdp.call('Input.dispatchDragEvent', type=kind, x=handle['x'], y=end['y'], data=data)
                    await asyncio.sleep(0.15)
                await cdp.call('Input.dispatchDragEvent', type='drop', x=handle['x'], y=end['y'], data=data)
                await mouse('mouseReleased', handle['x'], end['y'])
                await cdp.call('Input.setInterceptDrags', enabled=False)
                await asyncio.sleep(2)
                got4 = await names(pid)
                check('the third asset moved to the top', got4 == [got2[2], got2[0], got2[1]] + got2[3:], str(got4))
            # the same by touch: the handle starts the drag
            await cdp.call('Emulation.setTouchEmulationEnabled', enabled=True, maxTouchPoints=2)
            await cdp.call('Page.reload')
            await asyncio.sleep(5)
            await cdp.eval(f"[...document.querySelectorAll('.v-tab')].find(t => t.innerText.trim().toLowerCase() === '{PREFIX}list').click()")
            await asyncio.sleep(1.5)
            body = await box(f"{file_row(files[4])}.querySelector('.v-list-item-title')")
            bx, by = body['x'] + 10, body['y'] + body['h'] / 2
            await cdp.call('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': bx, 'y': by}])
            for step in range(1, 6):
                await cdp.call('Input.dispatchTouchEvent', type='touchMove', touchPoints=[{'x': bx - 40 * step, 'y': by - 20 * step}])
                await asyncio.sleep(0.03)
            check('touch: a finger on the row itself starts no drag (it scrolls)', not await cdp.eval("!!document.querySelector('[data-test=file-ghost]')"))
            await cdp.call('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
            await asyncio.sleep(0.5)
            row = await box(f"{file_row(files[4])}.querySelector('.file-handle')")
            sx, sy = row['x'] + row['w'] / 2, row['y'] + row['h'] / 2
            x, y = await drop_point(0)
            await cdp.call('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': sx, 'y': sy}])
            for step in range(1, 11):
                await cdp.call('Input.dispatchTouchEvent', type='touchMove', touchPoints=[{'x': sx + (x - sx) * step / 10, 'y': sy + (y - sy) * step / 10}])
                await asyncio.sleep(0.03)
            await asyncio.sleep(0.2)
            check('touch: the ghost follows the finger', await cdp.eval("!!document.querySelector('[data-test=file-ghost]')"))
            await shot('3-touch-drag.png')
            await cdp.call('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
            await asyncio.sleep(2)
            got3 = await names(pid)
            check('touch: the file was added as the first asset', got3[0] == files[4] and got3[1:] == got4, str(got3))

    finally:
        if chrome:
            chrome.terminate()
        for pid in made:
            try:
                await api.send('Scheduler/delete_playlist', playlist_id=pid)
            except Exception:
                pass
        try:
            await api.send('Scheduler/delete_files', files=[f for f in await uploaded()])
        except Exception:
            pass
        await asyncio.sleep(1)
        await api.__aexit__(None, None, None)
        for path in sorted(work.rglob('*'), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        work.rmdir()
    print('FAILED: ' + '; '.join(failures) if failures else 'all ok')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--user', default='admin')
    p.add_argument('--password', default='admin')
    p.add_argument('--shots')
    sys.exit(asyncio.run(main(p.parse_args())))
