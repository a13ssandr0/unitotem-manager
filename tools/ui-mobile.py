#!/usr/bin/env python3
"""
Test of the Terminal and Screen windows on a phone and on a desktop, in headless Chrome with device emulation (touch,
coarse pointer, mobile viewport): the window opens inside the visible area below the app bar with its title bar buttons
reachable, the Terminal does not take the focus (no on-screen keyboard) until asked, a shrinking visual viewport (the
soft keyboard) shrinks the window with it, the keyboard button and the extra keys row exist on touch only, and the
desktop layout keeps its size and position.

    tools/ui-mobile.py --host <host> --user admin --password admin
"""
import argparse
import asyncio
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

spec = importlib.util.spec_from_file_location('ui_smoke', pathlib.Path(__file__).with_name('ui-smoke.py'))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

PORT = 9349
RECTS = """(() => {
  const r = e => e && JSON.parse(JSON.stringify(e.getBoundingClientRect()));
  const v = window.visualViewport;
  const w = document.querySelector('.floating-window');
  return {vv: [v.offsetLeft, v.offsetTop, v.width, v.height], bar: r(document.querySelector('.v-app-bar')), win: r(w),
          btns: [...(w ? w.querySelectorAll('.floating-title button') : [])].map(b => ({t: b.title, r: r(b)})),
          ae: document.activeElement ? document.activeElement.className : '', coarse: matchMedia('(pointer: coarse)').matches,
          keys: !!(w && w.querySelector('.term-keys')), kbBtn: !!(w && w.querySelector('.term-btn')),
          handles: w ? w.querySelectorAll('.resize-handle').length : 0}
})()"""


async def main(args):
    failures = []

    def check(name, ok):
        print(('PASS ' if ok else 'FAIL ') + name)
        if not ok:
            failures.append(name)

    chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox',
                               '--ignore-certificate-errors', f'--user-data-dir={tempfile.mkdtemp()}',
                               '--window-size=1500,1000', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list')) if t['type'] == 'page')
                break
            except Exception:
                time.sleep(0.3)
        async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
            cdp = smoke.Cdp(ws)
            asyncio.get_running_loop().create_task(cdp.pump())
            for d in ('Page', 'Runtime'):
                await cdp.call(f'{d}.enable')
            base = f'https://{args.host}'
            await cdp.call('Page.navigate', url=base + '/login')
            await asyncio.sleep(2)
            await cdp.eval("fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams("
                           f"{{username:'{args.user}',password:'{args.password}'}})}}).then(r=>r.status)", True)

            await cdp.call('Emulation.setFocusEmulationEnabled', enabled=True)   # a headless page has no focus of its own

            async def device(width, height, mobile):
                await cdp.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=2 if mobile else 1,
                               mobile=mobile)
                await cdp.call('Emulation.setTouchEmulationEnabled', enabled=mobile, maxTouchPoints=5)
                await cdp.call('Emulation.setEmulatedMedia', features=[{'name': 'pointer', 'value': 'coarse' if mobile else 'fine'}])
                await cdp.call('Page.navigate', url=base + '/')
                await asyncio.sleep(4)

            async def rects():
                return await cdp.eval(RECTS)

            def inside(r, strict=True):
                vx, vy, vw, vh = r['vv']
                w = r['win']
                return (w['left'] >= vx - 0.5 and w['right'] <= vx + vw + 0.5 and w['top'] >= max(vy, r['bar']['bottom']) - 0.5
                        and w['bottom'] <= vy + vh + 0.5)

            def buttons_visible(r):
                vx, vy, vw, vh = r['vv']
                return all(b['r']['left'] >= vx and b['r']['right'] <= vx + vw for b in r['btns'] if b['t'] in ('Minimise', 'Maximise', 'Close'))

            async def close():
                await cdp.eval("document.querySelector('.floating-window .fw-btn-close').click()")
                await asyncio.sleep(0.5)

            for width, height in ((390, 844), (360, 640)):
                tag = f'phone {width}x{height}'
                await device(width, height, True)
                for button, name in (('Terminal', 'terminal'), ('Watch the screen', 'screen')):
                    await cdp.eval(f"document.querySelector('button[title=\"{button}\"]').click()")
                    await asyncio.sleep(2)
                    r = await rects()
                    check(f'{tag}: the {name} window fits the visible area below the app bar', r['win'] and inside(r))
                    check(f'{tag}: the {name} window buttons are reachable', buttons_visible(r) and len(r['btns']) >= 3)
                    check(f'{tag}: the {name} window has no resize grips', r['handles'] == 0)
                    if name == 'terminal':
                        check(f'{tag}: the pointer is coarse', r['coarse'])
                        check(f'{tag}: opening the terminal does not focus it (no keyboard)', 'xterm-helper-textarea' not in r['ae'])
                        check(f'{tag}: keyboard button on touch', r['kbBtn'])
                        await cdp.eval("document.querySelector('.floating-window .term-btn').click()")
                        await asyncio.sleep(0.5)
                        r = await rects()
                        check(f'{tag}: the keyboard button focuses the terminal', 'xterm-helper-textarea' in r['ae'])
                        check(f'{tag}: the extra keys row shows with the keyboard open', r['keys'])
                        full = r['win']['height']
                        # the soft keyboard: the visual viewport is shorter, the window follows
                        await cdp.call('Emulation.setDeviceMetricsOverride', width=width, height=height // 2 + 40,
                                       deviceScaleFactor=2, mobile=True)
                        await asyncio.sleep(0.8)
                        r = await rects()
                        check(f'{tag}: the window shrinks with the visual viewport', r['win']['height'] < full - 50 and inside(r))
                        check(f'{tag}: the title bar stays reachable with the keyboard up', buttons_visible(r))
                        await cdp.eval("document.querySelector('.floating-window .term-btn').click()")
                        await asyncio.sleep(0.3)
                        r = await rects()
                        check(f'{tag}: the keyboard button hides the keyboard again', 'xterm-helper-textarea' not in r['ae'] and not r['keys'])
                        await cdp.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=2, mobile=True)
                        await asyncio.sleep(0.8)
                        r = await rects()
                        check(f'{tag}: the window grows back', abs(r['win']['height'] - full) < 2)
                    else:
                        c = await cdp.eval("[document.querySelector('.floating-window canvas')?.getBoundingClientRect().width ?? 0, "
                                           "document.querySelector('.floating-window .floating-body').getBoundingClientRect().width]")
                        check(f'{tag}: the screen is scaled to the window', c[0] == 0 or c[0] <= c[1] + 1)
                        check(f'{tag}: the screen window is a window, not the whole page',
                              r['win']['top'] >= r['bar']['bottom'] - 0.5 and r['win']['left'] > 0)
                    await cdp.eval("document.querySelector('.floating-window button[title=Maximise]').click()")
                    await asyncio.sleep(0.5)
                    r = await rects()
                    check(f'{tag}: Maximise fills the area under the app bar', abs(r['win']['top'] - r['bar']['bottom']) < 1 and inside(r))
                    await close()

            await device(1280, 800, False)
            for button, name, size in (('Terminal', 'terminal', (760, 460)), ('Watch the screen', 'screen', (900, 560))):
                await cdp.eval(f"document.querySelector('button[title=\"{button}\"]').click()")
                await asyncio.sleep(2)
                r = await rects()
                check(f'desktop: the {name} window keeps its size', abs(r['win']['width'] - size[0]) < 1 and abs(r['win']['height'] - size[1]) < 1)
                check(f'desktop: the {name} window has resize grips and no keyboard button', r['handles'] == 8 and not r['kbBtn'])
                check(f'desktop: the {name} window is inside the page', inside(r))
                if name == 'terminal':
                    check('desktop: the terminal takes the focus at once', 'xterm-helper-textarea' in r['ae'])
                await close()
    finally:
        chrome.terminate()
    print('FAILED: ' + ', '.join(failures) if failures else 'all checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--user', default='admin')
    p.add_argument('--password', default='admin')
    sys.exit(asyncio.run(main(p.parse_args())))
