#!/usr/bin/env python3
"""
Who sees and who may change the RSS ticker. The ticker follows the playlist: the `scheduler` permission decides.
Three accounts of the node under test (throwaway ones, made for the test): an administrator, a user with only
`scheduler`, a user with neither.

  API: the scheduler user calls every Ticker/* function, the user without it is refused, the area and pane tree functions stay
       administrator-only; the pushes (Ticker/sources, Ticker/settings) and the failing-source notification reach the
       administrator and the scheduler user and never the third one.
  Page (headless Chrome, real mouse): the Viewers page of each account. Administrator: sources card, window dialog with the
       area and pane editors and the ticker. Scheduler user: sources card, the ticker of the window, pane playlists, and NO area
       handles or split/close buttons. The other user: nothing of the ticker.

Everything it adds (a source, a bar setting) is removed afterwards.

    tools/ui-ticker-perms.py --host <host[:port]> --admin admin:PW --scheduler NAME:PW --plain NAME:PW [--shots DIR]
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

HERE = pathlib.Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('ui_smoke', 'ui-smoke.py')
dnd = load('ui_files_dnd', 'ui-files-dnd.py')
PORT = 9351
DEAD = 'http://127.0.0.1:9/ticker-perms.xml'      # refuses at once: a failing source without waiting for a timeout

PROBE = """(() => {
  const q = s => document.querySelectorAll(s).length
  const buttons = [...document.querySelectorAll('button')].map(b => b.innerText.trim().toLowerCase())
  return {sources_card: buttons.includes('fetch all now'), windows: q('.window-btn'),
          dialog: q('.v-dialog .v-card-text'), ticker_enable: q('[data-test=ticker-enable]'),
          ticker_configure: q('[data-test=ticker-configure]'), ticker_enable_disabled: [...document.querySelectorAll('[data-test=ticker-enable] input')].map(i => i.disabled),
          area: q('[data-test=area]'), handles: q('.handle'), split_buttons: q('[data-test^=split-]') + q('[data-test^=close-]'),
          pane_playlists: q('[data-test^=pane-playlist-]'),
          pane_playlists_disabled: [...document.querySelectorAll('[data-test^=pane-playlist-] input')].map(i => i.disabled),
          area_fields: q('[data-test^=area-]')}
})()"""


def account(text):
    name, _, password = text.partition(':')
    return name, password


async def page_probe(host, user, password, shots, tag, check):
    """Logs in as `user` in headless Chrome, opens the Viewers page and the dialog of the first window, returns the probe."""
    chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox', '--ignore-certificate-errors',
                               f'--user-data-dir={tempfile.mkdtemp()}', '--window-size=1500,1100', 'about:blank'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list')) if t['type'] == 'page')
                break
            except Exception:
                time.sleep(0.3)
        import websockets
        async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
            cdp = smoke.Cdp(ws)
            asyncio.get_running_loop().create_task(cdp.pump())
            for domain in ('Page', 'Runtime'):
                await cdp.call(f'{domain}.enable')
            base = f'https://{host}'
            await cdp.call('Page.navigate', url=base + '/login')
            await asyncio.sleep(2)
            await cdp.call('Runtime.evaluate', expression="fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams("
                           f"{{username:'{user}',password:'{password}'}})}}).then(r=>r.status)", awaitPromise=True)
            await cdp.call('Page.navigate', url=base + '/viewers')
            await asyncio.sleep(4)

            async def shot(name):
                if shots:
                    r = await cdp.call('Page.captureScreenshot', format='png')
                    (shots / f'{tag}-{name}.png').write_bytes(base64.b64decode(r['data']))

            # the telemetry question of an administrator's first visit covers the page: answered, as a person would
            await cdp.eval("[...document.querySelectorAll('button')].find(b => /do not share/i.test(b.innerText))?.click()")
            await asyncio.sleep(1)
            before = await cdp.eval(PROBE)
            await shot('viewers')
            box = await cdp.eval("""(() => { const e = document.querySelector('.window-btn'); if (!e) return null;
              const b = e.getBoundingClientRect(); return {x: b.x + b.width / 2, y: b.y + b.height / 2}; })()""")
            after = before
            if box:
                await cdp.call('Input.dispatchMouseEvent', type='mouseMoved', x=box['x'], y=box['y'])
                for kind in ('mousePressed', 'mouseReleased'):
                    await cdp.call('Input.dispatchMouseEvent', type=kind, x=box['x'], y=box['y'], button='left',
                                   buttons=1 if kind == 'mousePressed' else 0, clickCount=1)
                for _ in range(20):
                    await asyncio.sleep(0.5)
                    after = await cdp.eval(PROBE)
                    if after['dialog']:
                        break
                await asyncio.sleep(1)
                after = await cdp.eval(PROBE)
                await cdp.eval("(() => { const t = document.querySelector('.v-dialog .v-card-text'); if (t) t.scrollTop = 99999 })()")
                await asyncio.sleep(0.5)
                await shot('dialog-ticker')
                await cdp.eval("(() => { const t = document.querySelector('.v-dialog .v-card-text'); if (t) t.scrollTop = 0 })()")
                await asyncio.sleep(0.3)
                await shot('dialog-top')
            return before, after
    finally:
        chrome.terminate()
        await asyncio.sleep(1)


async def main(args):
    admin_name, admin_pw = account(args.admin)
    sched_name, sched_pw = account(args.scheduler)
    plain_name, plain_pw = account(args.plain)
    shots = pathlib.Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    failures = []

    def check(label, ok, detail=''):
        print(('ok      ' if ok else 'FAILED  ') + label + (f'   {detail}' if detail else ''))
        if not ok:
            failures.append(label)

    admin = await dnd.Api(args.host, admin_name, admin_pw).__aenter__()
    sched = await dnd.Api(args.host, sched_name, sched_pw).__aenter__()
    plain = await dnd.Api(args.host, plain_name, plain_pw).__aenter__()
    refused = lambda reply: 'Permission error' in str(reply.get('error', ''))
    source_id = None
    original = None
    ids = None
    try:
        listing = await admin.call('Viewers/list')
        viewer_id, viewer = next(iter(listing['viewers'].items()))
        ids = {'viewer_id': viewer_id, 'window_id': viewer['windows'][0]['window_id']}
        original = (await admin.call('Ticker/settings', **ids))['settings']

        # ── who may call ──
        for who, api, allowed in ((admin_name, admin, True), (sched_name, sched, True), (plain_name, plain, False)):
            for fn, args_ in (('Ticker/sources', {}), ('Ticker/preview', {}), ('Ticker/settings', ids)):
                reply = await api.call(fn, **args_)
                check(f'{who}: {fn} {"answers" if allowed else "is refused"}', (not refused(reply)) if allowed else refused(reply), str(reply.get('error', '')))
        reply = await plain.call('Ticker/add_source', url=DEAD)
        check(f'{plain_name}: Ticker/add_source is refused', refused(reply))
        reply = await plain.call('Ticker/set_settings', settings=original, **ids)
        check(f'{plain_name}: Ticker/set_settings is refused', refused(reply))
        for fn in ('Viewers/set_area', 'Viewers/split_pane', 'Viewers/close_pane', 'Viewers/set_split_ratio'):
            reply = await sched.call(fn, **ids, **({'pane_id': 0, 'direction': 'h'} if fn.endswith('split_pane') else {'pane_id': 0} if fn.endswith('close_pane') else {'path': '', 'ratio': 50} if fn.endswith('ratio') else {}))
            check(f'{sched_name}: {fn} stays administrator-only', refused(reply), str(reply.get('error', '')))

        # ── the scheduler user manages the sources; every page follows ──
        for api in (admin, sched, plain):
            api.frames.clear()
        await sched.send('Ticker/add_source', url=DEAD, name='perm-test', interval=3600)
        await asyncio.sleep(1.5)
        got = lambda api, target: [f for f in api.frames if f.get('target') == target]
        pushed = got(admin, 'Ticker/sources')
        check('the sources added by the scheduler user reach the administrator page', bool(pushed) and any(s['name'] == 'perm-test' for s in pushed[-1]['sources']))
        pushed = got(sched, 'Ticker/sources')
        check('and the scheduler user page', bool(pushed) and any(s['name'] == 'perm-test' for s in pushed[-1]['sources']))
        check(f'{plain_name} gets no Ticker/sources push', not got(plain, 'Ticker/sources'))
        source_id = next(s['id'] for s in (await sched.call('Ticker/sources'))['sources'] if s['name'] == 'perm-test')

        for api in (admin, sched, plain):
            api.frames.clear()
        await sched.send('Ticker/set_settings', settings={**original, 'enabled': not original['enabled']}, **ids)
        await asyncio.sleep(1.2)
        check('a change of the bar by the scheduler user reaches the administrator page', bool(got(admin, 'Ticker/settings')))
        check('and the scheduler user page', bool(got(sched, 'Ticker/settings')))
        check(f'{plain_name} gets no Ticker/settings push', not got(plain, 'Ticker/settings'))
        await admin.send('Ticker/set_settings', settings=original, **ids)
        await asyncio.sleep(1)

        # ── the failing-source notification ──
        for _ in range(3):
            await sched.send('Ticker/fetch_now', id=source_id)
            await asyncio.sleep(2)

        async def titles(api):
            return [n['title'] for n in (await api.call('Notifications/list'))['notifications'] if n.get('source') == 'ticker']
        check('the failing source is notified to the administrator', bool(await titles(admin)), str(await titles(admin)))
        check('and to the scheduler user', bool(await titles(sched)), str(await titles(sched)))
        check(f'{plain_name} is not told', not await titles(plain))

        # ── the pages ──
        seen = {}
        for tag, name, pw in (('admin', admin_name, admin_pw), ('scheduler', sched_name, sched_pw), ('plain', plain_name, plain_pw)):
            seen[tag] = await page_probe(args.host, name, pw, shots, tag, check)
            print(f'        {tag}: {seen[tag][1]}')
        a, s, p = seen['admin'][1], seen['scheduler'][1], seen['plain'][1]
        check('admin: sources card, ticker, area handles, split buttons', seen['admin'][0]['sources_card'] and a['ticker_enable'] == 1 and a['handles'] > 0 and a['split_buttons'] > 0 and a['area_fields'] > 0)
        check('scheduler: sources card', seen['scheduler'][0]['sources_card'])
        check('scheduler: the ticker of the window, usable', s['ticker_enable'] == 1 and s['ticker_configure'] == 1 and s['ticker_enable_disabled'] == [False])
        check('scheduler: pane playlists, usable', s['pane_playlists'] > 0 and not any(s['pane_playlists_disabled']))
        check('scheduler: no area handles, area fields, split or close buttons', s['handles'] == 0 and s['area_fields'] == 0 and s['split_buttons'] == 0)
        check('plain: no sources card and no ticker', not seen['plain'][0]['sources_card'] and p['ticker_enable'] == 0 and p['ticker_configure'] == 0)
        check('plain: no area handles, split buttons or pane playlists', p['handles'] == 0 and p['split_buttons'] == 0 and p['pane_playlists'] == 0)
    finally:
        try:
            if source_id:
                await admin.send('Ticker/delete_source', id=source_id)
            if original is not None:
                await admin.send('Ticker/set_settings', settings=original, **ids)
        except Exception:
            pass
        await asyncio.sleep(1)
        for api in (plain, sched, admin):
            await api.__aexit__(None, None, None)
    print('FAILED: ' + '; '.join(failures) if failures else 'all ok')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--admin', default='admin:admin', help='NAME:PASSWORD of an administrator')
    p.add_argument('--scheduler', required=True, help='NAME:PASSWORD of a user with only the scheduler permission')
    p.add_argument('--plain', required=True, help='NAME:PASSWORD of a user with no permission')
    p.add_argument('--shots')
    sys.exit(asyncio.run(main(p.parse_args())))
