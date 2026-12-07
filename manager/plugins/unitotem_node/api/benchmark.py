from api.ws.responses import WSBroadcast
from api.ws.wsmanager import WSAPIBase
from utils.models.user import UserPerms
from unitotem_node.system.benchmark import benchmark

# Settings/Benchmark/* is admin-only (the default of an endpoint without a permission) and says so explicitly.


class Benchmark(WSAPIBase):
    # Progress and the end of a run are pushed by system/benchmark.py (at most twice a second); each command also pushes the status once.

    @UserPerms.requires.admin
    def status(self):
        """What can be run now, the progress of a run, the last report and the stored ones."""
        return WSBroadcast(status=benchmark.status())

    @UserPerms.requires.admin
    async def start(self, budget_s: int = 180):
        """Start a benchmark of at most `budget_s` seconds (30 to 600); the answer says why it was refused."""
        result = await benchmark.start(budget_s)
        await self.ws.broadcast('Settings/Benchmark/status', status=benchmark.status())
        return WSBroadcast(result=result)

    @UserPerms.requires.admin
    async def abort(self):
        """Stop the running benchmark; the report keeps what was measured."""
        result = benchmark.abort()
        await self.ws.broadcast('Settings/Benchmark/status', status=benchmark.status())
        return WSBroadcast(result=result)

    @UserPerms.requires.admin
    def report(self, id: str = ''):
        """A stored report (the last one when `id` is empty)."""
        report = benchmark.report(id)
        if report is None:
            return WSBroadcast(report=None, error='There is no such report.', error_code='not-found')
        return WSBroadcast(report=report)

    @UserPerms.requires.admin
    def reports(self):
        """The stored reports, newest first."""
        return WSBroadcast(reports=benchmark.reports())

    @UserPerms.requires.admin
    async def delete(self, id: str):
        """Delete a stored report."""
        deleted = benchmark.delete(id)
        await self.ws.broadcast('Settings/Benchmark/status', status=benchmark.status())
        if not deleted:
            return WSBroadcast(deleted=False, error='There is no such report.', error_code='not-found')
        return WSBroadcast(deleted=True)
