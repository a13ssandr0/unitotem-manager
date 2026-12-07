#!/usr/bin/env python3
"""
The usage-statistics choice in headless Chrome, driven over the DevTools protocol:
  --setup   first access of a node without an administrator: the account is created, then the choice appears with two
            equal buttons (none selected) and no way to continue before answering; "Do not share" lands on the dashboard
            without a second question; Settings shows "Not sharing".
  (default) an administrator on a node where nobody answered: the question covers the page; "Share" closes it at once;
            the Settings row shows the state, "What is sent" shows the next report, the switch turns sharing off and on,
            and the server state survives a reload.
Nothing is created that stays behind except the answer itself.

    tools/ui-telemetry.py --host 127.0.0.1 --port 8443 [--setup] [--user admin --password admin] [--shot PREFIX]

--shot PREFIX writes PREFIX-<step>.png for every step.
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
spec = importlib.util.spec_from_file_location('ui_smoke', HERE / 'ui-smoke.py')
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
PORT = 9371
SETUP_PASSWORD = 'correct-horse-9'


async def main(args):
    host = f'{args.host}:{args.port}' if args.port else args.host
    base = f'https://{host}'
    failures = []

    def check(label, ok, detail=''):
        print(('PASS ' if ok else 'FAIL ') + label + (f'  {detail}' if detail else ''))
        if not ok:
            failures.append(label)

    chrome = subprocess.Popen(['google-chrome', '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox',
                               '--ignore-certificate-errors', f'--user-data-dir={tempfile.mkdtemp()}',
                               '--window-size=1280,900', 'about:blank'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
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

            async def go(path, wait=3.5):
                await cdp.call('Page.navigate', url=base + path)
                await asyncio.sleep(wait)

            async def text():
                return await cdp.eval('document.body.innerText') or ''

            async def wait_until(condition, seconds=10):
                for _ in range(int(seconds * 4)):
                    if await condition():
                        return True
                    await asyncio.sleep(0.25)
                return False

            async def wait_text(fragment, seconds=10):
                async def has():
                    return fragment in await text()
                return await wait_until(has, seconds)

            async def asked():
                return any(await buttons())

            async def wait_asked(expected, seconds=10):
                async def now():
                    return await asked() == expected
                return await wait_until(now, seconds)

            async def state():
                return await cdp.eval("document.querySelector('[data-testid=telemetry-state]')?.innerText.trim().toLowerCase()")

            async def wait_state(expected, seconds=10):
                async def now():
                    return await state() == expected
                return await wait_until(now, seconds)

            async def shot(step):
                if args.shot:
                    await asyncio.sleep(0.8)           # transitions and late styles settle
                    r = await cdp.call('Page.captureScreenshot', format='png')
                    pathlib.Path(f'{args.shot}-{step}.png').write_bytes(base64.b64decode(r['data']))

            async def click(testid):
                return await cdp.eval(f"(() => {{ const b = document.querySelector('[data-testid={testid}]'); "
                                      "if (!b) return false; b.click(); return true; })()")

            async def type_into(selector, value):
                await cdp.eval(f"(() => {{ const i = document.querySelector('{selector}'); i.focus(); i.select(); }})()")
                await cdp.call('Input.insertText', text=value)

            async def switch_on():
                return await cdp.eval("document.querySelector('[data-testid=telemetry-switch] input')?.checked")

            async def buttons():
                return await cdp.eval("""(() => ['share', 'decline'].map(k => {
                  const b = document.querySelector('[data-testid=telemetry-' + k + ']');
                  return b ? {disabled: b.disabled, cls: b.className.replace(/\\s+/g, ' ').trim()} : null; }))()""")

            if args.setup:
                await go('/setup', 2)
                check('setup page asks for the account first', 'Create a new administrator account' in await text())
                check('the choice is not shown before the account exists', not await asked())
                await shot('setup-form')
                await type_into('input[name=username]', 'boss')
                await type_into('input[name=password]', SETUP_PASSWORD)
                await type_into('input[name=password-repeat]', SETUP_PASSWORD)
                await asyncio.sleep(0.8)
                await cdp.eval("document.querySelector('button[type=submit]').click()")
                check('the choice appears after the account is created', await wait_asked(True))
                await shot('setup-choice')
                share, decline = await buttons()
                check('two equal buttons, neither selected', bool(share and decline) and share['cls'] == decline['cls']
                      and not share['disabled'] and not decline['disabled'], f'{share} {decline}')
                check('no way to continue without answering', 'continue' not in (await text()).lower())
                check('no explanatory paragraph beyond the notice', (await text()).count('\n\n') < 12)
                await click('telemetry-decline')
                await asyncio.sleep(3)
                check('the answer leads to the dashboard', (await cdp.eval('location.pathname')) == '/')
                check('no second question on the dashboard', await wait_asked(False, 3))
                await go('/settings/telemetry')
                check('Settings shows the answer', await wait_state('not sharing'))
                check('the switch is off', await switch_on() is False)
                await shot('settings-not-sharing')
            else:
                await go('/login', 2)
                await cdp.eval("fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams("
                               f"{{username:'{args.user}',password:'{args.password}'}})}}).then(r=>r.status)", True)
                await go('/')
                check('the question covers the page', await wait_asked(True))
                await shot('gate')
                check('it can be answered without leaving the page', await click('telemetry-share'))
                check('the answer closes it at once', await wait_asked(False, 6))
                await go('/settings/telemetry')
                check('Settings shows Sharing', await wait_state('sharing'))
                check('the switch is on', await switch_on() is True)
                await shot('settings-sharing')
                await click('telemetry-show')
                check('What is sent shows the next report', await wait_text('"schema": 1'))
                payload = await cdp.eval("document.querySelector('[data-testid=telemetry-payload]')?.innerText")
                try:
                    body = json.loads(payload)
                    check('the report has the allow-listed fields only',
                          set(body) == {'schema', 'week', 'version', 'build', 'arch', 'hardware', 'os', 'kernel'}, sorted(body))
                except (TypeError, ValueError):
                    check('the report is JSON', False, str(payload)[:80])
                await shot('settings-payload')
                await cdp.eval("[...document.querySelectorAll('.v-dialog button')].find(b => b.innerText.trim() === 'Close')?.click()")
                await asyncio.sleep(0.8)
                await cdp.eval("document.querySelector('[data-testid=telemetry-switch] input').click()")
                check('turning it off is shown at once', await wait_state('not sharing') and await switch_on() is False)
                await go('/settings/telemetry')
                check('the state survives a reload', await wait_state('not sharing') and await switch_on() is False)
                await cdp.eval("document.querySelector('[data-testid=telemetry-switch] input').click()")
                check('turning it on is shown at once', await wait_state('sharing') and await switch_on() is True)
                await go('/')
                check('no question again after an answer', await wait_asked(False, 3))
    finally:
        chrome.terminate()
    print('FAILED: ' + ', '.join(failures) if failures else 'ALL PASSED')
    return 1 if failures else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument('--host', required=True)
    parser.add_argument('--port', type=int, default=8443)
    parser.add_argument('--user', default='admin')
    parser.add_argument('--password', default='admin')
    parser.add_argument('--setup', action='store_true')
    parser.add_argument('--shot')
    sys.exit(asyncio.run(main(parser.parse_args())))
