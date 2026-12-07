"""Settings/Benchmark/* and the report download, over the job with a fake viewer hook."""
import asyncio
import json

import pytest
from fastapi import HTTPException

from tests.test_benchmark_job import FakeHook, HARDWARE, OUTPUT
from unitotem_node import routers_benchmark
from unitotem_node.api import benchmark as api_module
from unitotem_node.system import benchmark as bm
from utils.bench.recovery import RecoveryFile
from utils.bench.store import ReportStore
from utils.notifications import NotificationCenter


class FakeWS:
    def __init__(self):
        self.sent = []

    async def broadcast(self, target, /, nocache=False, **kwargs):
        self.sent.append((target, kwargs))


@pytest.fixture
def env(tmp_path, monkeypatch):
    job = bm.Benchmark()
    job.store = ReportStore(tmp_path / 'reports')
    job.recovery = RecoveryFile(tmp_path / 'state.json')
    job.notes = NotificationCenter(path=tmp_path / 'n.json')
    job.hook = FakeHook()
    job.hook_getter = lambda: job.hook
    job.hardware_getter = lambda: dict(HARDWARE)
    job.clips_getter = lambda: {'h264_1080p30': '/x/a.mp4'}

    async def modes(name):
        return []

    async def push(status):
        pass

    job.modes_getter, job.on_status = modes, push
    monkeypatch.setattr(api_module, 'benchmark', job)
    monkeypatch.setattr(routers_benchmark, 'benchmark', job)
    ws = FakeWS()
    return job, api_module.Benchmark(ws, ws), ws


def test_status_start_abort_and_the_pushes(env):
    job, api, ws = env

    async def scenario():
        status = api.status().kwargs['status']
        assert status['supported'] and status['available']['output'] == OUTPUT and status['reason_unavailable'] is None
        assert set(status) == {'supported', 'available', 'reason_unavailable', 'running', 'progress', 'last', 'reports'}
        result = (await api.start(budget_s=100)).kwargs['result']
        assert result == {'started': True, 'budget_s': 100}
        assert ws.sent[-1][0] == 'Settings/Benchmark/status' and ws.sent[-1][1]['status']['running'] is True
        refused = (await api.start()).kwargs['result']
        assert refused['error_code'] == 'running'
        assert (await api.abort()).kwargs['result'] == {'aborting': True}
        assert job.hook.aborted == 1
        job._run['abort_timer'].cancel()
        job._run['watchdog'].cancel()

    asyncio.run(scenario())


def test_reports_report_and_delete(env):
    job, api, ws = env
    job.recovery.begin({'budget_s': 60})
    job.recover()
    report_id = api.reports().kwargs['reports'][0]['id']
    assert api.report().kwargs['report']['id'] == report_id
    assert api.report(report_id).kwargs['report']['id'] == report_id
    missing = api.report('20000101T000000Z').kwargs
    assert missing['error_code'] == 'not-found' and missing['report'] is None
    assert api.report('../etc').kwargs['error_code'] == 'not-found'

    async def scenario():
        assert (await api.delete('bad')).kwargs['error_code'] == 'not-found'
        assert (await api.delete(report_id)).kwargs == {'deleted': True}
        assert ws.sent[-1][1]['status']['reports'] == []

    asyncio.run(scenario())


def test_every_function_is_admin_only_and_registered_under_settings():
    for name in ('status', 'start', 'abort', 'report', 'reports', 'delete'):
        assert getattr(api_module.Benchmark, name).perms == {'admin'} or \
            {p.value for p in getattr(api_module.Benchmark, name).perms} == {'admin'}
    from unitotem_node import PLUGIN
    assert ('unitotem_node.api.benchmark', 'Benchmark', 'Settings') in PLUGIN.api


def test_download_sends_the_report_as_an_attachment(env):
    job, _api, _ws = env
    job.recovery.begin({'budget_s': 60})
    job.recover()
    report_id = job.reports()[0]['id']
    response = asyncio.run(routers_benchmark.download_report(report_id))
    assert response.headers['content-disposition'] == f'attachment; filename="unitotem-benchmark-{report_id}.json"'
    assert json.loads(response.body)['id'] == report_id
    for bad in ('x', '../a', '20000101T000000Z'):
        with pytest.raises(HTTPException) as caught:
            asyncio.run(routers_benchmark.download_report(bad))
        assert caught.value.status_code == 404


def test_the_download_route_requires_an_administrator():
    route = next(r for r in routers_benchmark.router.routes if r.path == '/benchmark/report/{report_id}')
    assert route.dependencies and route.methods == {'GET'}
    from unitotem_node import _routers
    assert routers_benchmark.router in _routers()
