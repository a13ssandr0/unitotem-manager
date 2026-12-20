import asyncio
from typing import Optional

import aiohttp

from unitotem_node.api.display_outputs import Outputs
from unitotem_node.api.display_screens import Screens
from unitotem_node.api.display_touch import Touch
from api.ws.endpoints import WSAPIBase
from api.ws.responses import WSBroadcast, WSResponse
from utils.models.user import UserPerms
from utils.models.viewer import viewer_settings
from utils.system import vaapi
from utils.system.gpu import detect_gpu
from webview.controller import WebviewManager

# Must match native/webengine.py DEFAULT_DEBUG_PORT. Duplicated as a plain literal (rather than
# imported) because the viewer imports PySide6 at module level and this module must stay
# importable on headless nodes without it.
_CDP_PORT = 9223


def _vm() -> WebviewManager:
    # deferred: WebviewManager is initialized in main.py, after this module
    # has already been imported and instantiated by the WebSocketAPI registry
    return WebviewManager.get_instance()


class Display(WSAPIBase):
    # Settings/Display/Screens/*: kept in its own module so this one stays small, the path is the same
    Screens = Screens
    # Settings/Display/Touch/*: which output each touch screen is mapped to
    Touch = Touch
    # Settings/Display/Outputs/*: resolution and refresh rate of each output, with a timed confirmation
    Outputs = Outputs

    def displays(self, viewer_id: Optional[str] = None):
        if viewer_id:
            return WSBroadcast(displays=_vm().get_webview_screens(viewer_id))
        # Return screens grouped by webview
        return WSBroadcast(displays={
            vid: _vm().get_webview_screens(vid)
            for vid in _vm().get_webviews()
        })

    async def gpu_feature_stats(self):
        """
        Graphics Feature Status for this node's own local webview - the same
        data chrome://gpu and Electron's old app.getGPUFeatureStatus() both
        surface (both are just views onto Chromium's GPU feature status
        service). Queried via the Chrome DevTools Protocol's SystemInfo.getInfo
        (a stable, documented CDP method) against the web engine's
        loopback-only debugging port. Empty dict if no local webview is running (headless
        node, or webview not started yet) or the query fails for any reason.
        """
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f'http://127.0.0.1:{_CDP_PORT}/json/version',
                    timeout=aiohttp.ClientTimeout(total=2),
                ) as resp:
                    ws_url = (await resp.json())['webSocketDebuggerUrl']
                async with session.ws_connect(ws_url, timeout=2) as ws:
                    await ws.send_json({'id': 1, 'method': 'SystemInfo.getInfo'})
                    async for msg in ws:
                        data = msg.json()
                        if data.get('id') == 1:
                            gpu = data.get('result', {}).get('gpu', {})
                            return WSBroadcast(
                                features=gpu.get('featureStatus', {}),
                                # What Chromium reports as feature status only
                                # says whether a feature is blocklisted, not
                                # whether anything is actually offloaded -
                                # video_decode reads "enabled" on a machine
                                # with no accelerated decode profiles at all.
                                # These two go with it: the decode profiles the
                                # GPU process really advertises, and which
                                # switch profile this node was started with.
                                video_decoding=gpu.get('videoDecoding', []),
                                gpu_profile=detect_gpu().as_dict(),
                            )
        except (aiohttp.ClientError, OSError, KeyError, asyncio.TimeoutError):
            pass
        return WSBroadcast(features={}, video_decoding=[],
                           gpu_profile=detect_gpu().as_dict())

    async def video_decoders(self, refresh: bool = False):
        """Hardware video decoders of every DRM render node, as libva reports them (what the native viewer
        uses). Probed once per manager run and cached; `refresh` probes again on request. Broadcast, so every
        page shows the same state."""
        nodes = await asyncio.to_thread(vaapi.probe_nodes, bool(refresh))
        return WSBroadcast(nodes=nodes)

    @UserPerms.requires.none
    def bounds(self, viewer_id: str, window_id: int = 0):
        """Size of a window, shown in the navbar of every page."""
        windows = _vm().get_webview_windows(viewer_id)
        if window_id < len(windows):
            return WSBroadcast(**windows[window_id])
        return WSBroadcast()

    # Replies go to the requesting client only and name their window; Viewers/list tells every page of a change
    def orientation(self, viewer_id: str, window_id: int = 0):
        return WSResponse(self.orientation, viewer_id=viewer_id, window_id=window_id,
                          orientation=_vm().get_orientation(viewer_id, window_id))

    def set_orientation(self, viewer_id: str, window_id: int, orientation: int):
        asyncio.create_task(_vm().set_orientation(viewer_id, window_id, orientation))
        return WSResponse(self.orientation, viewer_id=viewer_id, window_id=window_id, orientation=orientation)

    def flip(self, viewer_id: str, window_id: int = 0):
        return WSResponse(self.flip, viewer_id=viewer_id, window_id=window_id, flip=_vm().get_flip(viewer_id, window_id))

    def set_flip(self, viewer_id: str, window_id: int, flip: int):
        asyncio.create_task(_vm().set_flip(viewer_id, window_id, flip))
        return WSResponse(self.flip, viewer_id=viewer_id, window_id=window_id, flip=flip)

    def allow_insecure_certs(self):
        """Whether the viewer displays assets whose certificate does not
        validate. Admin-only, like every other method here (a method with no
        explicit permission requires admin - see api.ws.permissions)."""
        return WSBroadcast(allow=viewer_settings.allow_insecure_certs)

    def set_allow_insecure_certs(self, allow: bool):
        """Stored now, applied by the viewer the next time it starts."""
        viewer_settings.allow_insecure_certs = allow
        viewer_settings.save()
        return WSBroadcast(self.allow_insecure_certs, allow=viewer_settings.allow_insecure_certs)
