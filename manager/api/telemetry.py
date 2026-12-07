"""
The usage-statistics choice: read and set by administrators, pushed to every administrator's page when it changes.
What is sent and when: utils/telemetry/service.py.
"""
import asyncio

from loguru import logger

from api.ws.responses import WSResponse
from api.ws.wsmanager import WSAPIBase
from utils.models.command_line import cmdargs
from utils.models.telemetry import telemetry_settings
from utils.models.user import UserPerms, user_manager
from utils.telemetry import errors, schema
from utils.telemetry.service import Telemetry as TelemetryService

telemetry = TelemetryService(telemetry_settings, lambda: cmdargs.telemetry_url)


async def push_status():
    """Tell every open administrator page the state of the choice (the one place that does it)."""
    from api.ws.endpoints import WS
    await WS.multicast(user_manager.admins(), 'Settings/Telemetry/status', **telemetry.status())


def start(loop: asyncio.AbstractEventLoop):
    """Starts the weekly report task on the manager's loop and the error-signature hooks (called once from main.py)."""
    from api.commons import SHUTDOWN_EVENT
    telemetry.bind(push_status)
    errors.install(telemetry)
    loop.create_task(telemetry.run(SHUTDOWN_EVENT), name='telemetry')


class Telemetry(WSAPIBase):
    @staticmethod
    @UserPerms.requires.none
    def status():
        """Whether the node shares anonymous statistics: null until the administrator chose."""
        return WSResponse(**telemetry.status())

    async def set_choice(self, share: bool):
        """Share (true) or do not share (false); the change reaches every administrator page at once."""
        await telemetry.set_choice(share)
        logger.info('Usage statistics {}', 'shared' if share else 'not shared')

    def payload(self):
        """The exact text of the next report."""
        try:
            return WSResponse(text=schema.dumps(telemetry.payload()).decode('ascii'), problem=None)
        except ValueError as exc:
            return WSResponse(text=None, problem=str(exc))
