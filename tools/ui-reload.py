#!/usr/bin/env python3
"""
Reload button of the scheduler in headless Chrome, driven over the DevTools protocol:
  1. a test playlist with one web asset, shown by the viewer 'fakeviewer' (window 1): the button is enabled;
  2. one click sends exactly one ReloadPage {window_id, pane} to that viewer, no Show follows it, and the icon
     stops turning once the server has answered (the fallback of the page is 5 s, the check waits 1.5 s);
  3. two clicks within one second send one ReloadPage (the server ignores the second one);
  4. with an image as the current asset the button is disabled and a click sends nothing.
The viewer side is read from --viewer-log, the JSONL that a harness writes for every message it multicasts to a viewer;
without it those checks are skipped with a SKIP line. Everything it creates (playlist, uploaded image) is removed.

    tools/ui-reload.py --host 192.168.122.50 [--port 8443] [--viewer-log FILE] [--shot FILE.png]

--shot writes the toolbar screenshot of the enabled state to FILE and of the disabled state to FILE with
'-disabled' before the extension.
"""
import argparse
import asyncio
import base64
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

HERE = pathlib.Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('ui_smoke', 'ui-smoke.py')
dnd = load('ui_files_dnd', 'ui-files-dnd.py')
PORT = 9352
PREFIX = 'rl-test-'
VIEWER = 'fakeviewer'
WEB_NAME = 'rl-test web'
WEB_URL = 'https://example.invalid/a20-reload'
BTN = "document.querySelector('[data-test=reload-page]')"


def png(path, shade):
    dnd.png(path, shade)


async def main(args):
    host = f'{args.host}:{args.port}' if args.port else args.host
    log = pathlib.Path(args.viewer_log) if args.viewer_log else None
    failures = []

    def check(label, ok, detail=''):
        print(('PASS ' if ok else 'FAIL ') + label + (f'  {detail}' if detail else ''))
        if not ok:
            failures.append(label)

    def calls():
        if log is None or not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]

    api = await dnd.Api(host, args.user, args.password).__aenter__()
    work = pathlib.Path(tempfile.mkdtemp(prefix='ui-reload-'))
    made_playlists, made_files, chrome = [], [], None
    try:
        # fixtures through the API: a playlist with one enabled web asset, one disabled uploaded image
        reply = await api.call('Scheduler/create_playlist', reply='Scheduler/playlists', name=PREFIX + 'list')
        pid = next(p['playlist_id'] for p in reply['playlists'] if p['name'] == PREFIX + 'list')
        made_playlists.append(pid)
        await api.send('Scheduler/add_url_assets', playlist_id=pid, items=[
            {'url': WEB_URL, 'name': WEB_NAME, 'duration': 120, 'media_type': 0, 'enabled': True}])
        image = PREFIX + 'image.png'
        png(work / image, 120)
        check('fixture image uploaded', api.upload(work / image) == 201)
        made_files.append(image)
        await api.send('Scheduler/add_file_assets', playlist_id=pid, items=[{'url': image, 'enabled': False}])
        await asyncio.sleep(1.5)
        assets = (await api.call('Scheduler/assets', playlist_id=pid)).get('items', [])
        web = next(a for a in assets if a['name'] == WEB_NAME)
        img = next(a for a in assets if a['name'] == image)
        # the playlist drives the fake viewer's main pane
        await api.send('Viewers/assign_playlist', viewer_id=VIEWER, window_id=1, playlist_id=pid)
        await asyncio.sleep(1.5)

        chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox',
                                   '--ignore-certificate-errors', f'--user-data-dir={tempfile.mkdtemp()}',
                                   '--window-size=1500,1000', 'about:blank'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        page = None
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list'))
                            if t['type'] == 'page')
                break
            except Exception:
                time.sleep(0.3)
        async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
            cdp = smoke.Cdp(ws)
            asyncio.get_running_loop().create_task(cdp.pump())
            for domain in ('Page', 'Runtime'):
                await cdp.call(f'{domain}.enable')
            base = f'https://{host}'
            await cdp.call('Page.navigate', url=base + '/login')
            await asyncio.sleep(2)
            await cdp.eval("fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams("
                           f"{{username:'{args.user}',password:'{args.password}'}})}}).then(r=>r.status)", True)
            await cdp.call('Page.navigate', url=base + '/')
            await asyncio.sleep(4)
            await cdp.eval(f"[...document.querySelectorAll('.v-tab')].find(t => t.innerText.trim().toLowerCase() === "
                           f"'{PREFIX}list'.toLowerCase())?.click()")

            async def text():
                return (await cdp.eval('document.body.innerText') or '').lower()

            async def wait_for(fragment, seconds=10):
                for _ in range(int(seconds * 4)):
                    if fragment.lower() in await text():
                        return True
                    await asyncio.sleep(0.25)
                return False

            async def button():
                return await cdp.eval(f"""(() => {{ const b = {BTN}; if (!b) return null;
                  return {{disabled: b.disabled, rotating: !!b.querySelector('.rotating')}}; }})()""")

            async def shot(path):
                r = await cdp.call('Page.captureScreenshot', format='png')
                pathlib.Path(path).write_bytes(base64.b64decode(r['data']))

            def shot_name(suffix):
                if not args.shot:
                    return None
                p = pathlib.Path(args.shot)
                return str(p.with_name(p.stem + suffix + p.suffix))

            check('the test playlist shows its web asset as current', await wait_for('Current: ' + WEB_NAME))
            # 1. enabled with a web asset
            state = await button()
            check('the reload button is enabled with a web asset', state is not None and not state['disabled'], str(state))
            if shot_name(''):
                await shot(shot_name(''))

            # 2. one click: one ReloadPage to the viewer, no Show, the icon stops turning after the answer
            if log is None:
                print('SKIP viewer checks: no --viewer-log given')
                await cdp.eval(f"{BTN}.click()")
                await asyncio.sleep(1.5)
            else:
                before = calls()
                shows = [c for c in before if c['target'] == 'Show' and c['users'] == VIEWER]
                last = shows[-1]['args'] if shows else {}
                mark = len(before)
                await cdp.eval(f"{BTN}.click()")
                await asyncio.sleep(1.5)
                new = calls()[mark:]
                reloads = [c for c in new if c['target'] == 'ReloadPage']
                check('one click sends exactly one ReloadPage to the viewer, window 1, the playlist pane',
                      len(reloads) == 1 and reloads[0]['users'] == VIEWER and reloads[0]['args'].get('window_id') == 1
                      and reloads[0]['args'].get('pane') == last.get('pane') and last.get('pane') is not None
                      and reloads[0]['nocache'] is True,
                      f'sent={[(c["users"], c["args"]) for c in reloads]} expected pane={last.get("pane")}')
                check('no command goes to another viewer', all(c['users'] == VIEWER for c in new),
                      str(sorted({c['users'] for c in new})))
                check('the Show sequence is unchanged by the click', not any(c['target'] == 'Show' for c in new),
                      str([c['target'] for c in new]))
            state = await button()
            check('the icon stops turning after the answer', state is not None and not state['rotating'], str(state))

            # 3. two clicks within one second: one command
            mark = len(calls())
            await cdp.eval(f"{BTN}.click()")
            await asyncio.sleep(0.3)
            await cdp.eval(f"{BTN}.click()")
            await asyncio.sleep(1.5)
            if log is None:
                print('SKIP rate limit check: no --viewer-log given')
            else:
                twice = [c for c in calls()[mark:] if c['target'] == 'ReloadPage']
                check('two clicks within one second send one ReloadPage', len(twice) == 1, f'sent={len(twice)}')

            # 4. an image as the current asset: disabled, nothing sent
            await api.send('Scheduler/edit_asset', uuid=web['uuid'], playlist_id=pid, enabled=False)
            await api.send('Scheduler/edit_asset', uuid=img['uuid'], playlist_id=pid, enabled=True)
            await asyncio.sleep(1.5)
            check('the playlist shows the image as current', await wait_for('Current: ' + image))
            state = await button()
            check('the reload button is disabled with an image', state is not None and state['disabled'], str(state))
            if shot_name('-disabled'):
                await shot(shot_name('-disabled'))
            if log is not None:
                mark = len(calls())
                await cdp.eval(f"{BTN}.click()")
                await asyncio.sleep(1.5)
                check('a click on the disabled button sends nothing',
                      not any(c['target'] == 'ReloadPage' for c in calls()[mark:]))
    finally:
        if chrome:
            chrome.terminate()
        for pid in made_playlists:
            await api.send('Scheduler/delete_playlist', playlist_id=pid)
        await asyncio.sleep(1)
        if made_files:
            await api.send('Scheduler/delete_files', files=made_files)
            await asyncio.sleep(1)
        await api.__aexit__(None, None, None)
        for name in made_files:
            if (work / name).exists():
                os.remove(work / name)
        os.rmdir(work)
    print('FAILED: ' + '; '.join(failures) if failures else 'all ok')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--port')
    p.add_argument('--user', default='admin')
    p.add_argument('--password', default='admin')
    p.add_argument('--viewer-log')
    p.add_argument('--shot')
    sys.exit(asyncio.run(main(p.parse_args())))
