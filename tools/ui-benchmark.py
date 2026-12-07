#!/usr/bin/env python3
"""
Settings > Benchmark page in headless Chromium, driven over the DevTools protocol against a real manager:
  1. the page opens for the administrator and 'Run benchmark' is enabled (else its reason is printed, exit 1);
  2. a click starts the run; the progress bar shows (bounded wait); screenshot start.png at once;
  3. screenshot mid-run.png when the bar reaches 40 % or after --mid-wait seconds, with a 'Step i of n' caption;
  4. the run ends (bar gone, no failure text), the table has rows with a verdict; screenshot result.png;
  5. the download link answers 200 with a benchmark JSON of the same id; the report is deleted afterwards
     (unless --keep), and the link then answers 404.

Page hooks used: .bench-progress (progress bar), .bench-table (report table), .bench-finish (failure text),
.bench-reason (why the button is off), a[download] (download link).

    tools/ui-benchmark.py --host 192.0.2.10 --password-file PATH OUTDIR [--user admin] [--port 8443]
                          [--timeout 600] [--mid-wait 60] [--keep]

The password is read from PATH (first line), never given on the command line. Exit status 0 when every check
passes, 1 otherwise. OUTDIR receives start.png, mid-run.png and result.png (overwritten by every run).
"""
import argparse
import asyncio
import base64
import importlib.util
import json
import pathlib
import shutil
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

PORT = 9355
PAGE = '/settings/benchmark'
BROWSERS = ('chromium', 'chromium-browser', 'google-chrome')
VERDICT_LABELS = ('Smooth', 'Marginal', 'Not recommended', 'Failed', 'Aborted', 'Skipped', 'Info')
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
# JS: the page button with this text (Vuetify renders the label as the button's text)
BUTTON = "[...document.querySelectorAll('button')].find(b => b.innerText.trim().toLowerCase() === '{}'.toLowerCase())"


def browser():
    for name in BROWSERS:
        path = shutil.which(name)
        if path:
            return path
    sys.exit('no Chromium or Chrome found in PATH')


async def main(args):
    out = pathlib.Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    password = pathlib.Path(args.password_file).read_text().split('\n')[0].strip()
    timeout = min(max(args.timeout, 60), 900)
    mid_wait = min(max(args.mid_wait, 5), 300)
    host = f'{args.host}:{args.port}' if args.port else args.host
    base = f'https://{host}'
    failures = []

    def check(label, ok, detail=''):
        print(('PASS ' if ok else 'FAIL ') + label + (f'  {detail}' if detail else ''))
        if not ok:
            failures.append(label)
        return ok

    profile = tempfile.mkdtemp(prefix='ui-benchmark-')
    chrome = subprocess.Popen([browser(), '--headless=new', f'--remote-debugging-port={PORT}', '--no-sandbox',
                               '--ignore-certificate-errors', f'--user-data-dir={profile}', '--window-size=1400,1000',
                               'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        page = None
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/list'))
                            if t['type'] == 'page')
                break
            except Exception:
                time.sleep(0.3)
        if page is None:
            print('FAIL no browser page answered')
            return 1
        async with websockets.connect(page['webSocketDebuggerUrl'], max_size=None) as ws:
            cdp = smoke.Cdp(ws)
            asyncio.get_running_loop().create_task(cdp.pump())
            for domain in ('Page', 'Runtime'):
                await cdp.call(f'{domain}.enable')
            await cdp.call('Page.navigate', url=base + '/login')
            await asyncio.sleep(2)
            login = ("fetch('/auth/token',{method:'POST',credentials:'include',body:new URLSearchParams({username:%s,password:%s})})"
                     ".then(r=>r.status)") % (json.dumps(args.user), json.dumps(password))
            status = await cdp.eval(login, True)
            if not check('login as the administrator', status in (200, 204), f'status={status}'):
                return 1
            await cdp.call('Page.navigate', url=base + PAGE)
            await asyncio.sleep(4)
            # the first-visit statistics question covers the page: decline it (a stored choice leaves no dialog)
            await cdp.eval("document.querySelector('[data-testid=telemetry-decline]')?.click()")

            async def text():
                return await cdp.eval('document.body.innerText') or ''

            async def wait_until(expression, seconds):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    if await cdp.eval(expression):
                        return True
                    await asyncio.sleep(0.5)
                return False

            async def shot(path):
                r = await cdp.call('Page.captureScreenshot', format='png')
                data = base64.b64decode(r.get('data', ''))
                path.write_bytes(data)
                return data[:8] == PNG_MAGIC and len(data) > 1000

            run_button = BUTTON.format('Run benchmark')
            if not check('the benchmark page opens', await wait_until(f'!!{run_button}', 30)):
                return 1
            await asyncio.sleep(1)
            state = await cdp.eval(f"({{disabled: {run_button}.disabled, reason: document.querySelector('.bench-reason')?.innerText ?? ''}})")
            if not check('Run benchmark is enabled', state and not state['disabled'], str(state.get('reason', '') if state else '')):
                return 1

            # 2. start; the bar and the start screenshot
            await cdp.eval(f'{run_button}.click()')
            started = await wait_until("!!document.querySelector('.bench-progress')", 30)
            check('the progress bar shows after the start', started)
            if started:
                check('start screenshot is a PNG', await shot(out / 'start.png'))

            # 3. mid-run: 40 % or the mid-wait, whichever comes first
            mid_deadline = time.monotonic() + mid_wait
            bar = None
            while started and time.monotonic() < mid_deadline:
                bar = await cdp.eval("(() => { const p = document.querySelector('.bench-progress'); if (!p) return null;"
                                     " return {now: Number(p.getAttribute('aria-valuenow')), text: p.innerText}; })()")
                if bar is None or bar['now'] >= 40:
                    break
                await asyncio.sleep(1)
            if started and bar:
                check('the bar has a test name and a step caption',
                      bool(bar['text'].strip()) and 'Step ' in bar['text'] and ' of ' in bar['text'], repr(bar['text'][:120]))
                check('mid-run screenshot is a PNG', await shot(out / 'mid-run.png'))

            # 4. the end of the run, bounded by the timeout
            finished = await wait_until("!document.querySelector('.bench-progress')", timeout)
            check('the run ends within the timeout', finished, f'timeout={timeout}s')
            rows_ok = await wait_until("document.querySelectorAll('.bench-table tbody tr').length > 0", 20)
            chips = await cdp.eval("[...document.querySelectorAll('.bench-table .v-chip')].map(c => c.innerText.trim())") or []
            check('the table has rows', rows_ok)
            check('every verdict chip is a known label', bool(chips) and all(c in VERDICT_LABELS for c in chips), str(chips))
            finish = await cdp.eval("document.querySelector('.bench-finish')?.innerText ?? ''")
            check('the run completed', not finish, finish or 'complete')
            check('no script exception on the page', not [e for e in cdp.events if e['method'] == 'Runtime.exceptionThrown'])
            check('result screenshot is a PNG', await shot(out / 'result.png'))

            # 5. the download link, then delete the report unless --keep
            href = await cdp.eval("document.querySelector('a[download]')?.getAttribute('href') ?? null")
            if check('the download link is offered', bool(href), str(href)):
                got = await cdp.eval(f"fetch({json.dumps(href)},{{credentials:'include'}}).then(async r => {{"
                                     " const j = await r.json().catch(() => null);"
                                     " return {status: r.status, kind: j && j.kind, id: j && j.id}; })", True)
                same_report = bool(got) and got.get('id') is not None and href.endswith('/' + str(got['id']))
                check('the report downloads as benchmark JSON', bool(got) and got['status'] == 200
                      and got.get('kind') == 'unitotem-benchmark' and same_report, str(got))
                if not args.keep:
                    await cdp.eval(f"{BUTTON.format('Delete')}.click()")
                    deadline = time.monotonic() + 15
                    code = None
                    while time.monotonic() < deadline:
                        code = await cdp.eval(f"fetch({json.dumps(href)},{{credentials:'include'}}).then(r => r.status)", True)
                        if code == 404:
                            break
                        await asyncio.sleep(1)
                    check('the test report is deleted', code == 404, f'status={code}')
    finally:
        chrome.terminate()
        shutil.rmtree(profile, ignore_errors=True)
    print('FAILED: ' + '; '.join(failures) if failures else 'all ok')
    return 1 if failures else 0


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', required=True)
    p.add_argument('--port')
    p.add_argument('--user', default='admin')
    p.add_argument('--password-file', required=True)
    p.add_argument('--timeout', type=int, default=600)
    p.add_argument('--mid-wait', type=int, default=60)
    p.add_argument('--keep', action='store_true')
    p.add_argument('outdir')
    sys.exit(asyncio.run(main(p.parse_args())))
