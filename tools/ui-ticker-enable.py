#!/usr/bin/env python3
"""
The ticker switch of a window, in headless Chrome with a real mouse: the Viewers page, the window's detail dialog, the
"Enabled" switch beside the ticker status. It must apply at once through Ticker/set_settings (everything else of the bar
unchanged), show what the server answers, follow a change made elsewhere without a reload, and open the settings dialog in the
state the server has. The first window of the first viewer is used; its bar is put back as it was.

    tools/ui-ticker-enable.py --host <host[:port]> --user admin --password admin [--shots DIR]
"""
import argparse
import asyncio
import base64
import importlib.util
import json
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
PORT = 9350


async def main(args):
    api = await dnd.Api(args.host, args.user, args.password).__aenter__()
    other = await dnd.Api(args.host, args.user, args.password).__aenter__()   # a second page of the administrator
    failures = []
    shots = pathlib.Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    def check(label, ok, detail=''):
        print(('ok      ' if ok else 'FAILED  ') + label + (f'   {detail}' if detail else ''))
        if not ok:
            failures.append(label)

    listing = await api.call('Viewers/list')
    viewer_id, viewer = next(iter(listing['viewers'].items()))
    window_id = viewer['windows'][0]['window_id']
    ids = {'viewer_id': viewer_id, 'window_id': window_id}
    original = (await api.call('Ticker/settings', **ids))['settings']

    async def server():
        return (await api.call('Ticker/settings', **ids))['settings']

    async def put(**changes):
        await other.send('Ticker/set_settings', settings={**original, **changes}, **ids)
        await asyncio.sleep(0.8)

    chrome = None
    try:
        await put(enabled=False, rows=2, mode='overlay')
        chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox', '--ignore-certificate-errors',
                                   f'--user-data-dir={tempfile.mkdtemp()}', '--window-size=1500,1000', 'about:blank'],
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
            await cdp.call('Page.navigate', url=base + '/viewers')
            await asyncio.sleep(4)

            async def shot(name):
                if shots:
                    r = await cdp.call('Page.captureScreenshot', format='png')
                    (shots / name).write_bytes(base64.b64decode(r['data']))

            async def click(selector):
                box = await cdp.eval(f"""(() => {{ const e = {selector}; if (!e) return null; e.scrollIntoView({{block: 'nearest'}});
                  const b = e.getBoundingClientRect(); return {{x: b.x + b.width / 2, y: b.y + b.height / 2}}; }})()""")
                if box is None:
                    return False
                await cdp.call('Input.dispatchMouseEvent', type='mouseMoved', x=box['x'], y=box['y'])
                for kind in ('mousePressed', 'mouseReleased'):
                    await cdp.call('Input.dispatchMouseEvent', type=kind, x=box['x'], y=box['y'], button='left', buttons=1 if kind == 'mousePressed' else 0, clickCount=1)
                return True

            state = lambda: cdp.eval("""(() => { const i = document.querySelector('[data-test=ticker-enable] input');
              return i ? {checked: i.checked, disabled: i.disabled, chip: document.querySelector('[data-test=ticker-status]')?.innerText.trim()} : null; })()""")

            check('the window name opens its dialog', await click("document.querySelector('.window-btn')"))
            await asyncio.sleep(1.5)
            await cdp.eval("document.querySelector('.v-dialog .v-card-text').scrollTop = 99999")
            await asyncio.sleep(0.5)
            st = await state()
            check('the ticker section carries an Enabled switch, off, status Off', st is not None and not st['checked'] and st['chip'] == 'Off', str(st))
            check('the switch is usable', st is not None and not st['disabled'])
            await shot('ticker-1-off.png')

            await click("document.querySelector('[data-test=ticker-enable] input')")
            await asyncio.sleep(1.5)
            st = await state()
            check('one click on the switch turns the bar on in the page', st['checked'] and st['chip'].startswith('On'), str(st))
            now = await server()
            check('the server has it enabled', now['enabled'] is True)
            check('nothing else of the bar changed', now == {**original, 'enabled': True, 'rows': 2, 'mode': 'overlay'}, str(now))
            check('the status shows the saved rows and mode', 'overlay' in st['chip'] and '2 rows' in st['chip'], st['chip'])
            await shot('ticker-2-on.png')

            await put(enabled=False)
            await asyncio.sleep(0.5)
            st = await state()
            check('a change made elsewhere reaches the open page at once', not st['checked'] and st['chip'] == 'Off', str(st))
            await click("document.querySelector('[data-test=ticker-enable] input')")
            await asyncio.sleep(1.5)
            await click("document.querySelector('[data-test=ticker-enable] input')")
            await asyncio.sleep(1.5)
            st = await state()
            check('a second click turns it off again', not st['checked'] and (await server())['enabled'] is False, str(st))

            await put(enabled=True)
            await click("document.querySelector('[data-test=ticker-configure]')")
            await asyncio.sleep(1)
            dialog_switch = await cdp.eval("[...document.querySelectorAll('.v-card-title .v-switch input')].map(i => i.checked)")
            check('the settings dialog opens with the state the server has', dialog_switch == [True], str(dialog_switch))
            await shot('ticker-3-dialog.png')
    finally:
        if chrome:
            chrome.terminate()
        try:
            await api.send('Ticker/set_settings', settings=original, **ids)
        except Exception:
            pass
        await asyncio.sleep(1)
        await other.__aexit__(None, None, None)
        await api.__aexit__(None, None, None)
    print('FAILED: ' + '; '.join(failures) if failures else 'all ok')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--user', default='admin')
    p.add_argument('--password', default='admin')
    p.add_argument('--shots')
    sys.exit(asyncio.run(main(p.parse_args())))
