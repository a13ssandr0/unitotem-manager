from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from loguru import logger

from api.commons import SHUTDOWN_EVENT
from utils import changes
from utils.outputs import find_renamed
from utils.models.assets import Asset, AssetsManager, MediaType, first_boot, idle_asset, no_assets
from utils.models.command_line import cmdargs
from utils.ticker import push as ticker_push
from utils.models import layout as layouts
from utils.models.layout import Area, LayoutError, WindowLayout, window_layouts
from utils.models.playlists import playlists_manager
from utils.models.viewer import KeyboardSettings, RefreshSettings, ScreensaverSettings, valid_language, viewer_settings

if TYPE_CHECKING:
    from api.ws.wsmanager import WSManager


_FIT_NAMES = ('contain', 'cover', 'fill')
RELOAD_GAP_S = 1.0     # calls of the reload button closer than this to the previous one are ignored


def show_payload(asset: Asset, window_id: int, page: int = 0, pane: Optional[int] = None) -> dict:
    """The 'Show' command for one asset on one pane of one window (`pane` None: the main pane, which is also what a viewer
    that knows nothing of panes does with it).

    Built in a single place because the playback loop, the immediate push on
    assignment and the idle push for an unassigned window all need it, and when
    it was written out twice the copies drifted apart.
    """
    url = asset.url
    container = asset.media_type + 1 if asset.media_type >= 0 else -1
    if url.startswith('file:'):
        name = url.removeprefix('file:')
        if name.lower().endswith('.pdf'):
            # One page at a time, drawn by our own page without any interface (see webui/src/pdf-view.js)
            from urllib.parse import urlencode
            bg = asset.bg_color.as_rgb() if asset.bg_color is not None else 'rgb(0,0,0)'
            url = 'https://localhost/pdf-view?' + urlencode({
                'file': name, 'page': page + 1, 'fit': _FIT_NAMES[int(asset.fit)], 'bg': bg})
            container = 1
        else:
            url = 'https://localhost/uploaded/' + name
    extra = {} if pane is None else {'pane': pane}
    return dict(
        src=url,
        window_id=window_id,
        # -1 (undefined) is passed through as "unknown": the viewer then
        # probes the URL itself and picks a container, which is how this
        # worked before the Qt/CEF migration and is the only way a plain
        # URL pointing straight at an image or a video can land anywhere
        # but an iframe.
        container=container,
        fit=asset.fit,
        # None means "no colour chosen", which the viewer needs to tell
        # apart from a deliberate black: only in the first case does it
        # sample the picture's own average colour for the letterbox bars.
        bg_color=asset.bg_color.as_rgb() if asset.bg_color is not None else None,
        # Meaningful for video and audio only, the page ignores them for everything else
        volume=asset.volume,
        muted=asset.muted,
        # Web pages only; the page ignores them for every other container
        zoom=asset.zoom,
        allow_pinch_zoom=asset.allow_pinch_zoom,
        # Nothing to play (no enabled asset, no playlist): a screensaver has nothing to show on top of its home page
        idle=asset is no_assets or asset is first_boot,
        **extra,
    )


class PlaylistLoop:
    """Runs the playback loop for a single playlist and sends assets to assigned webviews"""

    def __init__(self, playlist: AssetsManager, remote_ws: WSManager):
        self.playlist = playlist
        self.remote_ws = remote_ws
        # (webview_id, window_id, pane): a totem drives one window per screen, and
        # each window gets its own playlist - two monitors on one node can show
        # different things. A window may be divided in panes, each with a playlist of its own.
        # The same playlist may of course drive many windows and panes.
        self.assigned_webviews: set[tuple[str, int, int]] = set()
        self._task: Optional[asyncio.Task] = None

    def start(self):
        if self._task is None or self._task.done():
            # get_event_loop().create_task also works at startup, when the
            # loop is already set but not yet running in the asyncio thread
            self._task = asyncio.get_event_loop().create_task(
                self._run(), name=f'playlist_{self.playlist.playlist_id}'
            )

    def stop(self):
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None

    def assign(self, webview_id: str, window_id: int, pane: int):
        self.assigned_webviews.add((webview_id, window_id, pane))

    def unassign(self, webview_id: str, window_id: int, pane: int):
        self.assigned_webviews.discard((webview_id, window_id, pane))

    async def _run(self):
        logger.info('Starting playlist loop: {} ({})', self.playlist.name, self.playlist.playlist_id)
        try:
            async for asset in self.playlist.iter_wait():
                if SHUTDOWN_EVENT.is_set():
                    break
                if not self.assigned_webviews:
                    continue
                for webview_id, window_id, pane in list(self.assigned_webviews):
                    await self.remote_ws.multicast(
                        webview_id, 'Show', **show_payload(asset, window_id, self.playlist.current_page, pane))
        except asyncio.CancelledError:
            logger.info('Playlist loop stopped: {}', self.playlist.playlist_id)

    async def send_current(self, webview_id: str, window_id: int, pane: int):
        """Push this playlist's current asset to one pane straight away,
        so a freshly assigned screen does not sit on the boot logo until the
        next rotation."""
        await self.remote_ws.multicast(
            webview_id, 'Show', **show_payload(self.playlist.current, window_id, self.playlist.current_page, pane))


    async def send_view(self, asset: Asset):
        """Address, fit, background, zoom or pinch of `asset`, edited while it is the one on screen: every pane of this
        playlist shows it again with the new settings (a changed audio level is `send_audio`, which does not restart it)."""
        for webview_id, window_id, pane in list(self.assigned_webviews):
            await self.remote_ws.multicast(
                webview_id, 'Show', **show_payload(asset, window_id, self.playlist.current_page, pane))

    def web_page_showing(self) -> bool:
        """Whether the current asset of this playlist is a web page (a PDF is drawn by the viewer, never reloaded)."""
        if not self.playlist.has_enabled():
            return False
        asset = self.playlist.current
        if asset.media_type not in (MediaType.web, MediaType.undefined):
            return False
        return not (asset.url.startswith('file:') and asset.url.lower().endswith('.pdf'))

    async def reload_pages(self) -> int:
        """Asks every pane of this playlist to reload its page, when the current asset is a web page: the pane and the playlist
        position stay, the duration of the asset starts over. Returns the number of panes asked."""
        if not self.web_page_showing():
            return 0
        targets = sorted(self.assigned_webviews)
        for webview_id, window_id, pane in targets:
            await self.remote_ws.multicast(webview_id, 'ReloadPage', nocache=True, window_id=window_id, pane=pane)
        if targets:
            self.playlist.restart_current()     # the page is shown again: its time starts over
        return len(targets)

    async def send_audio(self, asset: Asset):
        """Volume and mute of `asset`, edited while it is the one on screen, to every pane of this playlist: the media
        keeps playing, a new Show would restart it."""
        for webview_id, window_id, pane in list(self.assigned_webviews):
            await self.remote_ws.multicast(
                webview_id, 'SetAssetAudio', window_id=window_id, pane=pane, volume=asset.volume, muted=asset.muted)


class WebviewManager:
    """
    Manages webview connections and their playlist assignments.

    Each webview is a Qt6+CEF instance identified by instance_id; a single
    UniTotem instance can have several webviews connected at the same time
    (the local one plus any remote client).
    Each playlist has an independent PlaylistLoop.
    Assignments map webview_id → playlist_id.
    """

    _instance: Optional[WebviewManager] = None

    def __init__(self, remote_ws: WSManager):
        self.remote_ws = remote_ws
        self._loops: dict[str, PlaylistLoop] = {}       # playlist_id → loop
        self._reloads: dict[str, tuple[float, int]] = {}    # playlist_id → (monotonic time, panes asked) of the last page reload
        self._webviews: dict[str, dict] = {}             # instance_id → info dict
        # (instance_id, screen_name) → playlist_id. Keyed on the screen, not on
        # the viewer: one screen is one window, and a node driving two screens
        # must be able to show a different playlist on each.
        #
        # The key is the output name ('HDMI-1', 'DP-1') rather than the
        # window_id it used to be, because window_id is minted by app.py's
        # _next_id and never reused: an output that goes away and comes back -
        # which is exactly what screen power control does with
        # `wlr-randr --output X --off/--on` - returns under a NEW window_id and
        # orphaned its assignment. The spec requires the opposite ("the
        # playlist outputting to that window must be unaware of the change").
        # The output name survives that cycle; the window_id does not.
        self._assignments: dict[tuple[str, str], str] = {}
        self._pending_save: Optional[asyncio.Task] = None
        # Viewer → playlist entries read from the pre-per-window file format,
        # waiting for the viewer to connect so its windows can be resolved.
        self._legacy_assignments: dict[str, str] = {}
        # instance_id → {window_id: playlist_id}, read from the window_id-keyed
        # file format. Resolved to screen names the first time the viewer
        # reports its windows, since only then is the mapping knowable.
        self._pending_window_assignments: dict[str, dict[int, str]] = {}
        # Panes already parked on the idle page, so _restore_assignments -
        # which runs on every info update - does not reload it under them each
        # time a screen is plugged or unplugged elsewhere on the same node.
        self._idle_panes: set[tuple[str, int, int]] = set()
        # The layout (area, panes) of every window, kept per screen like the assignments; the playlist of the main pane
        # is the assignment above, the others' are in the layout
        self.layouts = window_layouts
        # (viewer id, window id) whose sound output has been sent: done once per window, when it first shows up
        self._audio_applied: set[tuple[str, int]] = set()

    @classmethod
    def get_instance(cls) -> WebviewManager:
        if cls._instance is None:
            raise RuntimeError("WebviewManager not initialized yet")
        return cls._instance

    @classmethod
    def init(cls, remote_ws: WSManager) -> WebviewManager:
        cls._instance = cls(remote_ws)
        return cls._instance

    # ── Playlist loop management ──────────────────────────────────────────

    def add_playlist_loop(self, playlist: AssetsManager):
        loop = PlaylistLoop(playlist, self.remote_ws)
        self._loops[playlist.playlist_id] = loop
        loop.start()

    def default_playlist_id(self) -> Optional[str]:
        """The default playlist, if it has a loop: what a pane with no playlist of its own plays. None otherwise."""
        pid = playlists_manager._default_id
        if pid not in playlists_manager.playlists:
            pid = next(iter(playlists_manager.playlists), None)
        return pid if pid is not None and pid in self._loops else None

    def asset_audio_changed(self, playlist_id: str, asset: Asset):
        """The volume or mute of an asset was edited: windows showing it right now follow at once."""
        loop = self._loops.get(playlist_id)
        if loop is not None and loop.playlist.current.uuid == asset.uuid:
            asyncio.create_task(loop.send_audio(asset))

    def asset_view_changed(self, playlist_id: str, asset: Asset):
        """The address, fit, background, zoom or pinch setting of an asset was edited: windows showing it right now follow
        at once."""
        loop = self._loops.get(playlist_id)
        if loop is not None and loop.playlist.current.uuid == asset.uuid:
            asyncio.create_task(loop.send_view(asset))

    def remove_playlist_loop(self, playlist_id: str):
        loop = self._loops.pop(playlist_id, None)
        if loop:
            loop.stop()
            # Unassign all webviews assigned to this playlist
            for vid, screen_name in [k for k, pid in self._assignments.items() if pid == playlist_id]:
                del self._assignments[(vid, screen_name)]
            self._save_assignments()
            # ... and the panes that showed it
            for key, layout in list(self.layouts.windows.items()):
                if playlist_id in layout.panes.values():
                    self.layouts.put(key, layouts.with_panes(
                        layout, {p: pid for p, pid in layout.panes.items() if pid != playlist_id}))
            # Deleting a playlist leaves its windows with nothing to show;
            # they must fall back to the default playlist, or to the idle
            # page when there is none, rather than freeze on the last asset.
            # Only a screen that currently has a window can be told; one
            # that is off or unplugged gets the same from
            # _restore_assignments when it comes back.
            self._sync_every_window()

    def default_changed(self):
        """The default playlist changed: the panes without a playlist of their own follow it."""
        self._sync_every_window()

    def playlists_replaced(self):
        """All playlists were replaced as a whole (backup restore): every loop is rebuilt on the new objects, and whatever
        still points at a playlist that is gone is dropped."""
        for loop in self._loops.values():
            loop.stop()
        self._loops.clear()
        for pid in list(playlists_manager.playlists):
            self.add_playlist_loop(playlists_manager.get(pid))

        changed = False
        for key in [k for k, pid in self._assignments.items() if pid not in self._loops]:
            del self._assignments[key]
            changed = True
        for key, layout in list(self.layouts.windows.items()):
            stale = [p for p, pid in layout.panes.items() if pid is not None and pid not in self._loops]
            if stale:
                self.layouts.put(key, layouts.with_panes(
                    layout, {p: pid for p, pid in layout.panes.items() if p not in stale}))
        for vid in list(self._pending_window_assignments):
            pending = self._pending_window_assignments[vid]
            for wid in [w for w, pid in pending.items() if pid not in self._loops]:
                del pending[wid]
                changed = True
            if not pending:
                del self._pending_window_assignments[vid]
        for vid in [v for v, pid in self._legacy_assignments.items() if pid not in self._loops]:
            del self._legacy_assignments[vid]
            changed = True
        if changed:
            self._save_assignments()
        self._sync_every_window()

    def _sync_every_window(self):
        """Syncs every window of every viewer, with its playlists as they are now."""
        for vid in list(self._webviews):
            for window_id, screen_name in self._windows_of(vid):
                self._sync_window(vid, window_id, screen_name)

    # ── Webview registration ───────────────────────────────────────────────

    def register_webview(self, instance_id: str, info: dict):
        logger.info('Webview connected: {} ({})', info.get('hostname', instance_id), instance_id)
        self._webviews[instance_id] = info
        # Restore what this viewer was already assigned to, whether that comes
        # from a previous run (loaded from disk at startup) or from it having
        # just dropped the connection. Without this a reboot leaves every
        # screen on the boot logo until somebody reassigns it by hand.
        self._restore_assignments(instance_id)

    async def _send_idle(self, instance_id: str, window_id: int, pane: Optional[int] = None):
        """Park one pane of a window on the idle page.

        A window with no playlist assigned would otherwise never be told
        anything at all, and would sit on boot-screen.html for as long as it
        exists - a spinner that means "loading" while nothing is loading, and
        (before the boot screen was made compositor-only) the single largest
        item in an idle node's CPU budget: 38% of a core at 1280x800, 178% at
        5120x2160, measured on a virtual machine.

        It shows the same page an assigned-but-empty playlist shows, welcome
        screen included where that still applies - see idle_asset().
        """
        await self.remote_ws.multicast(
            instance_id, 'Show', **show_payload(idle_asset(), window_id, pane=pane))

    def _windows_of(self, instance_id: str) -> list[tuple[int, Optional[str]]]:
        """(window_id, screen_name) for every window a viewer has reported.

        Both halves are needed everywhere: assignments are keyed on the screen
        name, while the command channel and the playlist loops still address a
        window by its window_id (see _assignments). This is the single place
        that reads the pairing out of the WebviewInfo payload.
        """
        return [(w['window_id'], w.get('screen_name'))
                for w in self._webviews.get(instance_id, {}).get('windows', [])]

    def _screen_of(self, instance_id: str, window_id: int) -> Optional[str]:
        """The output a window sits on, or None if the viewer never said."""
        for wid, screen_name in self._windows_of(instance_id):
            if wid == window_id:
                return screen_name
        return None

    def _window_of(self, instance_id: str, screen_name: str) -> Optional[int]:
        """The window currently on an output, or None if there is none."""
        for wid, name in self._windows_of(instance_id):
            if name == screen_name:
                return wid
        return None

    def _restore_assignments(self, instance_id: str):
        """Attach a viewer's windows to the playlists they were assigned, and
        park the rest on the idle page.

        Deliberately driven by the window list rather than by connection:
        a viewer registers before it has reported its screens, so at that
        moment there is nothing to attach to. This runs again on every info
        update and is idempotent, which is also what makes a screen plugged in
        later pick its playlist back up - and, for a window that has no
        playlist, what gets it off the boot screen. This is the only place that
        sees the whole per-window assignment picture, which is why the idle
        push belongs here rather than in the viewer or in the page.

        It is also where the two older on-disk formats are migrated, for the
        same reason: a window_id or a whole viewer can only be resolved to an
        output name once the viewer has said which windows are on which screen.
        """
        windows = self._windows_of(instance_id)
        if not windows:
            return

        # Forget windows this viewer no longer has. Closing a window never
        # detached it from its playlist loop, so the loop went on multicasting
        # Show to a window_id nothing answers to; harmless (the viewer drops a
        # command for an unknown window) but unbounded, and screen power
        # control turns an off/on cycle into an everyday operation rather than
        # a rare one. window_ids are never reused, so a stale entry can never
        # be mistaken for a live one.
        live_ids = {window_id for window_id, _ in windows}
        for loop in self._loops.values():
            for vid, window_id, pane in [k for k in loop.assigned_webviews
                                         if k[0] == instance_id and k[1] not in live_ids]:
                logger.info('Detaching gone window {} of {} from playlist {}',
                            window_id, vid, loop.playlist.playlist_id)
                loop.unassign(vid, window_id, pane)
        self._idle_panes -= {k for k in self._idle_panes if k[0] == instance_id and k[1] not in live_ids}
        self._audio_applied = {k for k in self._audio_applied if k[0] != instance_id or k[1] in live_ids}

        # assignments saved while the screens had X server names (HDMI-1) follow their output under the compositor's (HDMI-A-1)
        names = [name for _, name in windows if name]
        for key in [k for k in self._assignments if k[0] == instance_id]:
            renamed = find_renamed(key[1], names)
            if renamed is not None and (instance_id, renamed) not in self._assignments:
                logger.info('Output {} of {} is now called {}: its playlist follows', key[1], instance_id, renamed)
                self._assignments[(instance_id, renamed)] = self._assignments.pop(key)
                self._save_assignments()
            if renamed is not None:
                # the layout of the output follows it as well
                self.layouts.rename(self._audio_key(instance_id, key[1]), self._audio_key(instance_id, renamed))

        legacy = self._legacy_assignments.pop(instance_id, None)
        if legacy is not None:
            # Only now are the windows known, so an entry saved before
            # assignments were per-window can be spread over all of them,
            # which is what it meant.
            for _window_id, screen_name in windows:
                if screen_name is not None:
                    self._assignments.setdefault((instance_id, screen_name), legacy)
            self._save_assignments()

        pending = self._pending_window_assignments.get(instance_id)
        if pending:
            # Records saved when assignments were keyed on window_id. The
            # mapping is unknowable at load time (no viewer is connected yet),
            # so it is resolved here, against the windows the viewer reports.
            #
            # A record whose window does not exist right now is KEPT pending
            # rather than dropped: window numbering restarts from 0 with the
            # viewer, so a screen that is merely unplugged at this moment will
            # very likely take that same number when it is plugged back in, and
            # dropping it would silently unassign a monitor that was only
            # temporarily absent. The file is left in its old format until
            # every record has found an output, so a restart in the meantime
            # re-reads them intact instead of finding them rewritten away.
            for window_id, playlist_id in list(pending.items()):
                screen_name = self._screen_of(instance_id, window_id)
                if screen_name is None:
                    logger.info('Assignment of window {} of {} to {} stays pending: '
                                'no window with that number is on any named output yet',
                                window_id, instance_id, playlist_id)
                    continue
                current = self._assignments.get((instance_id, screen_name))
                if current is None:
                    self._assignments[(instance_id, screen_name)] = playlist_id
                elif current != playlist_id:
                    # Two records resolved onto the same output: window
                    # numbering is reused across viewer restarts, so an old
                    # record can land on a screen that has already been given a
                    # playlist by name. The named one wins, being the newer and
                    # unambiguous of the two - but say so, because from the
                    # outside it looks exactly like an assignment going missing.
                    logger.warning('Assignment of window {} of {} to {} discarded: '
                                   'that window turned out to be on {}, which is '
                                   'already assigned to {}',
                                   window_id, instance_id, playlist_id,
                                   screen_name, current)
                del pending[window_id]
            if not pending:
                del self._pending_window_assignments[instance_id]
            self._save_assignments()

        for window_id, screen_name in windows:
            # A window that has just appeared is told where to play its sound
            if (instance_id, window_id) not in self._audio_applied:
                self._audio_applied.add((instance_id, window_id))
                # the layout first: the panes the next commands talk about have to exist (the page also keeps what it is
                # told about a pane it does not know yet until the layout has come)
                if self._supports_layout(instance_id):
                    asyncio.create_task(self._push_layout(instance_id, window_id, screen_name))
                device = viewer_settings.audio_outputs.get(self._audio_key(instance_id, screen_name))
                if device:
                    asyncio.create_task(self.send_webview_command(
                        instance_id, 'SetAudioOutput', window_id=window_id, device=device))
                # how its content is turned and mirrored (a vertical panel stays vertical after a reboot)
                for field, command, saved in (('orientation', 'SetOrientation', viewer_settings.orientations),
                                              ('flip', 'SetFlip', viewer_settings.flips)):
                    value = saved.get(self._audio_key(instance_id, screen_name))
                    if value:
                        asyncio.create_task(self.send_webview_command(instance_id, command, window_id=window_id, **{field: value}))
                # and what its on-screen keyboard is like
                keyboard = viewer_settings.keyboards.get(self._audio_key(instance_id, screen_name))
                if keyboard:
                    asyncio.create_task(self.send_webview_command(
                        instance_id, 'SetKeyboard', window_id=window_id, **keyboard.model_dump()))
                # and the language its pages are told to show
                language = viewer_settings.languages.get(self._audio_key(instance_id, screen_name))
                if language:
                    asyncio.create_task(self.send_webview_command(instance_id, 'SetLanguage', window_id=window_id, language=language))
                # and its RSS bar (utils/ticker/push.py; nothing at all when the bar is off)
                if self._supports_layout(instance_id):
                    asyncio.create_task(ticker_push.window_appeared(
                        self.send_webview_command, instance_id, window_id, screen_name))
                # whether it is a touch panel with a screensaver, and whether its page is reloaded now and then
                key = self._audio_key(instance_id, screen_name)
                saver = viewer_settings.screensavers.get(key)
                if saver and saver.enabled:
                    asyncio.create_task(self.send_webview_command(
                        instance_id, 'SetScreensaver', window_id=window_id, **saver.model_dump()))
                refresh = viewer_settings.refreshes.get(key)
                if refresh and (refresh.refresh_after_idle or refresh.refresh_schedules):
                    asyncio.create_task(self.send_webview_command(
                        instance_id, 'SetRefresh', window_id=window_id, **refresh.model_dump()))
            self._sync_window(instance_id, window_id, screen_name)

    def _supports_layout(self, instance_id: str) -> bool:
        """Whether the viewer knows about panes and the area (SetWindowLayout, `pane` in Show). A viewer of an older version does
        not say so and is driven as it always was: one pane, which is the whole window."""
        return bool(self._webviews.get(instance_id, {}).get('layout'))

    def _layout_for(self, instance_id: str, screen_name: Optional[str]) -> WindowLayout:
        return self.layouts.get(self._audio_key(instance_id, screen_name)) if screen_name else WindowLayout()

    def _wanted_playlists(self, instance_id: str, screen_name: Optional[str],
                          layout: WindowLayout) -> dict[int, Optional[str]]:
        """The playlist of every pane of a window: the assignment of the screen for the main pane, the layout's for the others.
        A pane with no playlist of its own plays the default one (default_playlist_id), or None, which is the idle page."""
        default = self.default_playlist_id()
        wanted = {}
        for pane in layout.leaf_ids:
            pid = layout.panes.get(pane)
            wanted[pane] = default if pid is None else pid
        main = self._assignments.get((instance_id, screen_name)) if screen_name else None
        wanted[layout.main] = default if main is None else main
        return wanted

    def _sync_window(self, instance_id: str, window_id: int, screen_name: Optional[str]):
        """Makes the playlist loops and the idle panes of one window match what it is meant to show: every pane on its playlist
        (the current asset pushed to the ones that just got it), the others parked on the idle page. Idempotent, and the only
        place that does it: assigning, unassigning, splitting, closing and restoring all end here."""
        layout = self._layout_for(instance_id, screen_name)
        if not self._supports_layout(instance_id):
            layout = WindowLayout()             # an older viewer has one pane: the main one
        wanted = self._wanted_playlists(instance_id, screen_name, layout)
        for loop in self._loops.values():       # panes that are gone stop receiving
            for key in [k for k in loop.assigned_webviews if k[:2] == (instance_id, window_id) and k[2] not in wanted]:
                loop.unassign(*key)
        self._idle_panes -= {k for k in self._idle_panes if k[:2] == (instance_id, window_id) and k[2] not in wanted}
        for pane, playlist_id in wanted.items():
            key = (instance_id, window_id, pane)
            loop = self._loops.get(playlist_id) if playlist_id else None
            for other in self._loops.values():  # a pane plays one playlist at a time
                if other is not loop and key in other.assigned_webviews:
                    other.unassign(*key)
            if loop:
                self._idle_panes.discard(key)
                if key not in loop.assigned_webviews:
                    logger.info('Restoring pane {} of window {} ({}) of {} to playlist {}',
                                pane, window_id, screen_name, instance_id, playlist_id)
                    loop.assign(*key)
                    asyncio.create_task(loop.send_current(*key))
            elif key not in self._idle_panes:
                logger.info('Pane {} of window {} ({}) of {} has no playlist: showing the idle page',
                            pane, window_id, screen_name, instance_id)
                self._idle_panes.add(key)
                asyncio.create_task(self._send_idle(*key))

    def refresh_idle(self):
        """The idle page changed (the node has an administrator now: the welcome screen gives way to the placeholder):
        tell the windows that show it."""
        for loop in self._loops.values():
            if not loop.playlist.has_enabled():
                for vid, wid, pane in loop.assigned_webviews:
                    asyncio.create_task(loop.send_current(vid, wid, pane))
        for vid, wid, pane in self._idle_panes:
            asyncio.create_task(self._send_idle(vid, wid, pane))

    def update_webview_info(self, instance_id: str, info: dict):
        if instance_id in self._webviews:
            self._webviews[instance_id].update(info)
        else:
            self._webviews[instance_id] = info
        self._restore_assignments(instance_id)

    def window_reloaded(self, instance_id: str, window_id: int):
        """The page of a window loaded again (reload, crash recovery): it is blank, so everything that was told to the window is
        told again, the same way as for a window that just appeared."""
        logger.info('Page of window {} of {} loaded again: restoring its content', window_id, instance_id)
        self._audio_applied.discard((instance_id, window_id))
        self._idle_panes -= {k for k in self._idle_panes if k[:2] == (instance_id, window_id)}
        for loop in self._loops.values():
            for key in [k for k in loop.assigned_webviews if k[:2] == (instance_id, window_id)]:
                loop.unassign(*key)
        self._restore_assignments(instance_id)

    def unregister_webview(self, instance_id: str):
        logger.info('Webview disconnected: {}', instance_id)
        self._webviews.pop(instance_id, None)
        # A viewer that comes back has restarted its browser and is on the boot
        # screen again, so forget that its windows were ever parked - otherwise
        # they would be left spinning, with this side believing they are idle.
        self._idle_panes = {k for k in self._idle_panes if k[0] != instance_id}
        self._audio_applied = {k for k in self._audio_applied if k[0] != instance_id}
        # Detach from the loop so it stops sending assets to something that is
        # no longer there, but KEEP the assignment: a viewer that disconnects
        # has not been unassigned, it is merely absent (restarted, rebooted,
        # network blip), and it must resume its playlist when it comes back.
        # Driven off the loops rather than off _assignments because the window
        # list is gone by now (popped above), so there is nothing left to
        # resolve an output name against - and because it also clears windows
        # the assignments no longer mention.
        for loop in self._loops.values():
            for key in [k for k in loop.assigned_webviews if k[0] == instance_id]:
                loop.unassign(*key)

    # ── Assignment persistence ────────────────────────────────────────────

    @staticmethod
    def _assignments_path() -> Path:
        """Kept beside the playlists it refers to, not inside playlists.json:
        that file is rewritten by every playlist operation, and which screen
        shows what is viewer state rather than playlist state."""
        return Path(cmdargs.assets_file).parent / 'viewer_assignments.json'

    def _save_assignments(self):
        changes.changed()
        """Write the viewer -> playlist map so it survives a restart.

        Playback on a totem must come back on its own after a reboot; needing
        someone to reopen the Viewers page and reassign every screen by hand is
        not an option for a device hanging on a wall.
        """
        path = self._assignments_path()
        try:
            tmp = path.with_suffix('.tmp')
            with open(tmp, 'w') as f:
                # A list of records rather than a mapping: the key is a pair,
                # which JSON cannot express as an object key.
                #
                # Assignments still waiting to be migrated are written back in
                # the format they came in, unresolved. They belong to a viewer
                # or a screen that has not shown up yet, and any save triggered
                # in the meantime - somebody assigning an unrelated screen from
                # the web UI - would otherwise erase them. Each record carries
                # its own format, and load_assignments() reads them per record.
                records = [{'webview_id': vid, 'screen_name': name, 'playlist_id': pid}
                           for (vid, name), pid in self._assignments.items()]
                records += [{'webview_id': vid, 'window_id': wid, 'playlist_id': pid}
                            for vid, windows in self._pending_window_assignments.items()
                            for wid, pid in windows.items()]
                records += [{'webview_id': vid, 'playlist_id': pid}
                            for vid, pid in self._legacy_assignments.items()]
                json.dump(records, f, indent=4)
            tmp.replace(path)   # atomic: a power cut cannot leave a half file
        except OSError as exc:
            logger.error('Cannot save viewer assignments to {}: {}', path, exc)

    def load_assignments(self):
        """Read back the viewer -> playlist map saved by _save_assignments().

        Called at startup, before any viewer connects: the assignments simply
        sit here until the matching viewer registers, at which point
        register_webview() attaches it to its loop. Assignments pointing at a
        playlist that no longer exists are dropped.

        Three on-disk formats are accepted, because a node being updated must
        keep playing rather than come back with every screen unassigned:
          1. a mapping viewer -> playlist, from before assignments were
             per-window;
          2. a list of {webview_id, window_id, playlist_id}, from when the key
             was the window;
          3. a list of {webview_id, screen_name, playlist_id}, the current one.
        Only the third can be applied here. The other two need the viewer to
        report which windows are on which output, so they are parked and
        resolved in _restore_assignments(), which then rewrites the file.
        """
        path = self._assignments_path()
        if not path.exists():
            return
        try:
            with open(path) as f:
                stored = json.load(f)
        except (OSError, ValueError) as exc:
            logger.error('Cannot read viewer assignments from {}: {}', path, exc)
            return
        if isinstance(stored, dict):
            # Format written before assignments became per-window: one playlist
            # for the whole viewer. Read as "every window of that viewer", which
            # is what it meant, so an already-updated node keeps playing.
            stored = [{'webview_id': vid, 'window_id': None, 'playlist_id': pid}
                      for vid, pid in stored.items()]
        if not isinstance(stored, list):
            logger.error('Ignoring malformed viewer assignments in {}', path)
            return
        pending = 0
        for record in stored:
            try:
                webview_id  = record['webview_id']
                playlist_id = record['playlist_id']
                screen_name = record.get('screen_name')
                window_id   = record.get('window_id')
            except (TypeError, KeyError):
                logger.warning('Ignoring malformed assignment record: {}', record)
                continue
            if playlist_id not in self._loops:
                logger.warning('Dropping assignment of {} to unknown playlist {}',
                               webview_id, playlist_id)
                continue
            if screen_name is not None:
                self._assignments[(webview_id, screen_name)] = playlist_id
            elif 'screen_name' in record:
                # Written for a window the viewer never named - _windows_of()
                # yields None for a window whose screen_name the WebviewInfo
                # payload omitted. Keying on None would make one bucket that
                # every unnamed window of that viewer shares; treating it as
                # the oldest format instead would spread it over every screen.
                # Neither is what it meant, so drop it, loudly.
                logger.warning('Dropping assignment of {} to {}: the record names '
                               'no output', webview_id, playlist_id)
            elif window_id is not None:
                # Keyed on the window: which output that was is unknowable
                # until the viewer reports its windows.
                self._pending_window_assignments.setdefault(webview_id, {})[window_id] = playlist_id
                pending += 1
            else:
                # Oldest format: one playlist for the whole viewer, applied to
                # whatever windows it turns out to have when it registers.
                self._legacy_assignments[webview_id] = playlist_id
                pending += 1
        logger.info('Restored {} viewer assignment(s), {} awaiting migration',
                    len(self._assignments), pending)

    # ── Assignment management ─────────────────────────────────────────────

    def assign(self, webview_id: str, window_id: int, playlist_id: str, pane: Optional[int] = None):
        """Puts a pane of a window on a playlist; without a pane, the main one (what the assignments of a window always meant)."""
        # Addressed by window from the outside (that is what the web UI has to
        # hand) and stored by output name - see _assignments.
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            logger.warning('Refusing to assign window {} of {}: it is not on any '
                           'named output, so the assignment could not be restored',
                           window_id, webview_id)
            return
        layout = self._layout_for(webview_id, screen_name)
        if pane is not None and pane not in layout.leaf_ids:
            raise LayoutError(f'There is no pane {pane}')
        if pane is None or pane == layout.main:
            self._assignments[(webview_id, screen_name)] = playlist_id
            self._save_assignments()
        else:
            self.layouts.put(self._audio_key(webview_id, screen_name),
                             layouts.with_pane_playlist(layout, pane, playlist_id))
        # A pane shows one playlist at a time, so it is detached from the previous one; a playlist may drive any number of
        # panes and windows. The current asset is pushed at once, so the pane does not sit on the boot logo until the playlist
        # happens to rotate
        self._sync_window(webview_id, window_id, screen_name)

    def unassign(self, webview_id: str, window_id: int, pane: Optional[int] = None):
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            return
        layout = self._layout_for(webview_id, screen_name)
        if pane is not None and pane not in layout.leaf_ids:
            raise LayoutError(f'There is no pane {pane}')
        if pane is None or pane == layout.main:
            self._assignments.pop((webview_id, screen_name), None)
            self._save_assignments()
        else:
            self.layouts.put(self._audio_key(webview_id, screen_name), layouts.with_pane_playlist(layout, pane, None))
        # The pane keeps showing whatever the playlist last gave it unless it is told otherwise: the sync sends it back to
        # the idle page
        self._sync_window(webview_id, window_id, screen_name)

    def assign_screen(self, webview_id: str, screen_name: str, playlist_id: str):
        """Assign a playlist to an output by name, whether or not its window exists right now (the content that came with
        a node being paired or unpaired: its windows keep playing the same thing, as soon as they are there)."""
        self._assignments[(webview_id, screen_name)] = playlist_id
        self._save_assignments()
        self._restore_assignments(webview_id)

    def screen_assignments(self, viewer_id: str) -> dict[str, str]:
        """{screen name: playlist id} of the explicit assignments of a viewer."""
        return {name: pid for (vid, name), pid in self._assignments.items() if vid == viewer_id}

    def apply_screen_assignments(self, viewer_id: str, screens) -> int:
        """Applies {screen name: playlist id} to a viewer, for the screens with no explicit assignment yet; an existing one is
        never overridden. The input is untrusted: at most 64 entries, names checked, playlists must have a loop.
        Returns how many were applied."""
        if not isinstance(screens, dict):
            return 0
        applied = 0
        for name, pid in list(screens.items())[:64]:
            if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9._:+-]{1,64}', name):
                continue
            if not isinstance(pid, str) or pid not in self._loops:
                continue
            if (viewer_id, name) in self._assignments:
                continue
            self.assign_screen(viewer_id, name, pid)
            applied += 1
        logger.info('Applied {} screen assignment(s) of {}', applied, viewer_id)
        return applied

    def pane_assignments(self) -> list[tuple[str, str, int, str]]:
        """(viewer id, screen name, pane, playlist id) of every pane that is not the main one: what the main assignments do not say
        about which playlists are in use."""
        found = []
        for key, layout in self.layouts.windows.items():
            vid, _, screen = key.partition('|')
            found += [(vid, screen, pane, pid) for pane, pid in layout.panes.items()]
        return found

    def drop_viewer_assignments(self, webview_id: str, idle: bool = True):
        """Forget what every window of a viewer was assigned to (the viewer is leaving for good); its windows, if
        they are still connected, go to the idle page unless `idle` is False (they are being driven by somebody else
        already, and must not be told anything)."""
        for window_id, screen_name in self._windows_of(webview_id):
            if screen_name is not None and (webview_id, screen_name) in self._assignments:
                if idle:
                    self.unassign(webview_id, window_id)
                else:
                    loop = self._loops.get(self._assignments.pop((webview_id, screen_name)))
                    if loop:
                        for key in [k for k in loop.assigned_webviews if k[:2] == (webview_id, window_id)]:
                            loop.unassign(*key)
        for key in [k for k in self._assignments if k[0] == webview_id]:
            del self._assignments[key]
        # the layouts of a viewer that leaves go with it (its panes' playlists stay where they are: see bundle.py)
        gone = {k: v for k, v in self.layouts.windows.items() if not k.startswith(f'{webview_id}|')}
        if len(gone) != len(self.layouts.windows):
            self.layouts.replace_all(gone)
        self._pending_window_assignments.pop(webview_id, None)
        self._legacy_assignments.pop(webview_id, None)
        self._save_assignments()

    async def reload_pages(self, playlist_id: str) -> int:
        """Reloads the web page shown by every pane that plays `playlist_id`; returns how many panes were asked.
        A call within RELOAD_GAP_S of the previous one for the same playlist is ignored and answers what that one did."""
        loop = self._loops.get(playlist_id)
        if loop is None:
            raise KeyError(f'Playlist {playlist_id!r} not found')
        now = time.monotonic()
        last = self._reloads.get(playlist_id)
        if last is not None and now - last[0] < RELOAD_GAP_S:
            return last[1]
        count = await loop.reload_pages()
        self._reloads[playlist_id] = (now, count)
        return count

    def refresh_viewer(self, webview_id: str):
        """Show again, now, what each pane of a viewer is playing (its files have just arrived)."""
        for loop in self._loops.values():
            for key in [k for k in loop.assigned_webviews if k[0] == webview_id]:
                asyncio.create_task(loop.send_current(*key))

    def drop_viewer_settings(self, webview_id: str):
        """Forget the settings of the windows of a viewer that left for good (they went with it, see bundle.collect_windows)."""
        prefix = f'{webview_id}|'
        changed = False
        for field_name in ('audio_outputs', 'keyboards', 'orientations', 'flips', 'screensavers', 'refreshes', 'languages', 'modes'):
            current = getattr(viewer_settings, field_name)
            kept = {k: v for k, v in current.items() if not k.startswith(prefix)}
            if len(kept) != len(current):
                setattr(viewer_settings, field_name, kept)
                changed = True
        if changed:
            viewer_settings.save()

    def windows_arrived(self, webview_id: str):
        """The settings and layouts of the windows of a viewer were replaced (a node joined or left): its windows are told everything again."""
        self._audio_applied -= {k for k in self._audio_applied if k[0] == webview_id}
        self._restore_assignments(webview_id)

    def get_assignment(self, webview_id: str, window_id: int) -> Optional[str]:
        screen_name = self._screen_of(webview_id, window_id)
        return self._assignments.get((webview_id, screen_name)) if screen_name else None

    # ── Display / window control ──────────────────────────────────────────

    async def send_webview_command(self, webview_id: str, target: str, **kwargs):
        await self.remote_ws.multicast(webview_id, target, nocache=True, **kwargs)

    def _window_info(self, webview_id: str, window_id: int) -> Optional[dict]:
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                return window
        return None

    def get_orientation(self, webview_id: str, window_id: int) -> int:
        """Quarter turns of the content of a window: what the viewer reports, else what was stored for its screen."""
        window = self._window_info(webview_id, window_id)
        if window is None:
            return 0
        if 'orientation' in window:
            return window['orientation']
        return viewer_settings.orientations.get(self._audio_key(webview_id, window.get('screen_name')), 0)

    def get_flip(self, webview_id: str, window_id: int) -> int:
        window = self._window_info(webview_id, window_id)
        if window is None:
            return 0
        if 'flip' in window:
            return window['flip']
        return viewer_settings.flips.get(self._audio_key(webview_id, window.get('screen_name')), 0)

    async def set_orientation(self, webview_id: str, window_id: int, orientation: int):
        """Turns the content of a window (0..3 quarter turns, clockwise); kept for its screen, so it survives a restart and a replug."""
        orientation = int(orientation) % 4
        window = self._window_info(webview_id, window_id)
        if window is not None:
            window['orientation'] = orientation
            screen_name = window.get('screen_name')
            if screen_name:
                key = self._audio_key(webview_id, screen_name)
                if orientation:
                    viewer_settings.orientations[key] = orientation
                else:
                    viewer_settings.orientations.pop(key, None)
                viewer_settings.save()
        await self.send_webview_command(webview_id, 'SetOrientation',
                                       window_id=window_id, orientation=orientation)
        await self._publish_viewers()

    async def _publish_viewers(self):
        """Every page shows the turn and mirror of the windows from Viewers/list."""
        from utils.remote import viewers
        await viewers.publish(self)

    @staticmethod
    def _audio_key(webview_id: str, screen_name: Optional[str]) -> str:
        return f'{webview_id}|{screen_name}'

    async def set_audio_output(self, webview_id: str, window_id: int, device: Optional[str]):
        """Send the sound of one window to an output (by description); None goes back to the system default."""
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        key = self._audio_key(webview_id, screen_name)
        if device:
            viewer_settings.audio_outputs[key] = device
        else:
            viewer_settings.audio_outputs.pop(key, None)
        viewer_settings.save()
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                window['audio_output'] = device
        await self.send_webview_command(webview_id, 'SetAudioOutput', window_id=window_id, device=device)

    def get_keyboard(self, webview_id: str, window_id: int) -> KeyboardSettings:
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return viewer_settings.keyboards.get(self._audio_key(webview_id, screen_name), KeyboardSettings())

    async def set_keyboard(self, webview_id: str, window_id: int, settings: KeyboardSettings):
        """Sets the on-screen keyboard of one window, kept per screen like the audio output."""
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        viewer_settings.keyboards[self._audio_key(webview_id, screen_name)] = settings
        viewer_settings.save()
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                window['keyboard'] = settings.model_dump()
        await self.send_webview_command(webview_id, 'SetKeyboard', window_id=window_id, **settings.model_dump())

    def get_language(self, webview_id: str, window_id: int) -> str:
        """The language the pages of a window are told to show; '' is the language of the node."""
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return viewer_settings.languages.get(self._audio_key(webview_id, screen_name), '')

    async def set_language(self, webview_id: str, window_id: int, language: str):
        """Sets the language of the pages of one window ('' goes back to the node's), kept per screen like the audio output."""
        if language and not valid_language(language):
            raise ValueError(f'{language!r} is not a language tag')
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        key = self._audio_key(webview_id, screen_name)
        if language:
            viewer_settings.languages[key] = language
        else:
            viewer_settings.languages.pop(key, None)
        viewer_settings.save()
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                window['language'] = language
        await self.send_webview_command(webview_id, 'SetLanguage', window_id=window_id, language=language, reload=True)

    def get_screensaver(self, webview_id: str, window_id: int) -> ScreensaverSettings:
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return viewer_settings.screensavers.get(self._audio_key(webview_id, screen_name), ScreensaverSettings())

    async def set_screensaver(self, webview_id: str, window_id: int, settings: ScreensaverSettings):
        """Makes one window interactive (a home page, the playlist as its screensaver) or plain again."""
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        viewer_settings.screensavers[self._audio_key(webview_id, screen_name)] = settings
        viewer_settings.save()
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                window['screensaver'] = settings.model_dump()
        await self.send_webview_command(webview_id, 'SetScreensaver', window_id=window_id, **settings.model_dump())

    def get_refresh(self, webview_id: str, window_id: int) -> RefreshSettings:
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return viewer_settings.refreshes.get(self._audio_key(webview_id, screen_name), RefreshSettings())

    async def set_refresh(self, webview_id: str, window_id: int, settings: RefreshSettings):
        """Sets when the web page of one window is reloaded."""
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        viewer_settings.refreshes[self._audio_key(webview_id, screen_name)] = settings
        viewer_settings.save()
        for window in self._webviews.get(webview_id, {}).get('windows', []):
            if window.get('window_id') == window_id:
                window['refresh'] = settings.model_dump()
        await self.send_webview_command(webview_id, 'SetRefresh', window_id=window_id, **settings.model_dump())

    async def set_flip(self, webview_id: str, window_id: int, flip: int):
        flip = flip if flip in (1, 2) else 0
        window = self._window_info(webview_id, window_id)
        if window is not None:
            window['flip'] = flip
            screen_name = window.get('screen_name')
            if screen_name:
                key = self._audio_key(webview_id, screen_name)
                if flip:
                    viewer_settings.flips[key] = flip
                else:
                    viewer_settings.flips.pop(key, None)
                viewer_settings.save()
        await self.send_webview_command(webview_id, 'SetFlip', window_id=window_id, flip=flip)
        await self._publish_viewers()

    async def add_window(self, webview_id: str, display: int = 0, x: int = 0, y: int = 0,
                         width: int = 1920, height: int = 1080):
        await self.send_webview_command(webview_id, 'AddWindow',
                                       display=display, x=x, y=y, width=width, height=height)

    async def remove_window(self, webview_id: str, window_id: int):
        await self.send_webview_command(webview_id, 'RemoveWindow', window_id=window_id)

    # ── Layout: the area and the panes of a window ────────────────────────

    def get_layout(self, webview_id: str, window_id: int) -> WindowLayout:
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return self._layout_for(webview_id, screen_name)

    def layout_info(self, webview_id: str, window_id: int) -> dict:
        """The layout of a window as the web UI wants it: the area and tree, and the playlist of EVERY pane (the main
        one's included, so the page does not have to know which one is the main pane)."""
        screen_name = self._screen_of(webview_id, window_id)
        layout = self._layout_for(webview_id, screen_name)
        return {**layout.model_dump(mode='json', exclude={'panes', 'next_id'}), 'main': layout.main,
                'panes': {str(p): pid for p, pid in self._wanted_playlists(webview_id, screen_name, layout).items() if pid}}

    def _screen_or_raise(self, webview_id: str, window_id: int) -> str:
        screen_name = self._screen_of(webview_id, window_id)
        if screen_name is None:
            raise KeyError(f'No window {window_id} on {webview_id}')
        return screen_name

    def _commit_layout(self, webview_id: str, window_id: int, screen_name: str, layout: WindowLayout):
        """Keeps a new layout, tells the window and makes its panes play what they should."""
        self.layouts.put(self._audio_key(webview_id, screen_name), layout)
        if self._supports_layout(webview_id):
            asyncio.create_task(self._push_layout(webview_id, window_id, screen_name))
        self._sync_window(webview_id, window_id, screen_name)

    async def _push_layout(self, webview_id: str, window_id: int, screen_name: Optional[str]):
        layout = self._layout_for(webview_id, screen_name)
        await self.send_webview_command(webview_id, 'SetWindowLayout', window_id=window_id, **layout.page_payload())

    def set_area(self, webview_id: str, window_id: int, area: Area):
        screen_name = self._screen_or_raise(webview_id, window_id)
        layout = layouts.set_area(self._layout_for(webview_id, screen_name), area)
        self._commit_layout(webview_id, window_id, screen_name, layout)

    def split_pane(self, webview_id: str, window_id: int, pane: int, direction: str) -> int:
        """Divides a pane in two; the new one is idle (it has no playlist). Returns its id."""
        screen_name = self._screen_or_raise(webview_id, window_id)
        layout, new_pane = layouts.split_leaf(self._layout_for(webview_id, screen_name), pane, direction)
        self._commit_layout(webview_id, window_id, screen_name, layout)
        return new_pane

    def close_pane(self, webview_id: str, window_id: int, pane: int):
        """Closes a pane, its neighbour takes the space. Closing the main pane makes the next one the main one: the playlist
        it had becomes the assignment of the window, so nothing that stays on screen is restarted."""
        screen_name = self._screen_or_raise(webview_id, window_id)
        layout, main_changed, promoted = layouts.close_leaf(self._layout_for(webview_id, screen_name), pane)
        if main_changed:
            if promoted and promoted in self._loops:
                self._assignments[(webview_id, screen_name)] = promoted
            else:
                self._assignments.pop((webview_id, screen_name), None)
            self._save_assignments()
        self._commit_layout(webview_id, window_id, screen_name, layout)

    def set_split_ratio(self, webview_id: str, window_id: int, path: str, ratio: float):
        screen_name = self._screen_or_raise(webview_id, window_id)
        layout = layouts.set_ratio(self._layout_for(webview_id, screen_name), path, ratio)
        self._commit_layout(webview_id, window_id, screen_name, layout)

    def layouts_reloaded(self):
        """The stored layouts were replaced as a whole (restore, reset): every window of every viewer follows."""
        for vid in list(self._webviews):
            for window_id, screen_name in self._windows_of(vid):
                if self._supports_layout(vid):
                    asyncio.create_task(self._push_layout(vid, window_id, screen_name))
                self._sync_window(vid, window_id, screen_name)

    # ── Queries ───────────────────────────────────────────────────────────

    def get_webviews(self) -> dict[str, dict]:
        """Every connected viewer, with each of its windows carrying the
        playlist assigned to that window - the web UI draws one column per
        window, not per viewer."""
        return {
            vid: {
                **info,
                'windows': [
                    {**w, 'assigned_playlist': self._assignments.get((vid, w.get('screen_name'))),
                     'orientation': self.get_orientation(vid, w['window_id']),
                     'flip': self.get_flip(vid, w['window_id']),
                     'layout': self.layout_info(vid, w['window_id']),
                     'audio_output': viewer_settings.audio_outputs.get(self._audio_key(vid, w.get('screen_name'))),
                     'keyboard': viewer_settings.keyboards.get(
                         self._audio_key(vid, w.get('screen_name')), KeyboardSettings()).model_dump(),
                     'language': viewer_settings.languages.get(self._audio_key(vid, w.get('screen_name')), ''),
                     'screensaver': viewer_settings.screensavers.get(
                         self._audio_key(vid, w.get('screen_name')), ScreensaverSettings()).model_dump(),
                     'refresh': viewer_settings.refreshes.get(
                         self._audio_key(vid, w.get('screen_name')), RefreshSettings()).model_dump()}
                    for w in info.get('windows', [])
                ],
            }
            for vid, info in self._webviews.items()
        }

    def get_webview_screens(self, webview_id: str) -> list:
        return self._webviews.get(webview_id, {}).get('screens', [])

    def get_webview_windows(self, webview_id: str) -> list:
        return self._webviews.get(webview_id, {}).get('windows', [])

    def get_assignments(self) -> list[dict]:
        """Flat list, since the key is a (viewer, screen) pair and JSON has no
        way to express that as an object key."""
        return self.serialize_assignments()

    def serialize_assignments(self) -> list[dict]:
        # window_id is carried alongside screen_name, even though the
        # assignment is no longer keyed on it, because it is what the web UI
        # addresses a window by. It is None for an output with no window right
        # now - unplugged, or switched off by screen power control - which is
        # precisely the state the assignment is being kept for.
        return [
            {'webview_id': vid, 'screen_name': name,
             'window_id': self._window_of(vid, name), 'playlist_id': pid}
            for (vid, name), pid in self._assignments.items()
        ]
