from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime
from enum import IntEnum
from math import inf
from os import environ as env
from pathlib import Path
from time import time
from typing import Any, Callable, Coroutine, Optional, Union
from urllib.parse import urlsplit

from loguru import logger

from utils import changes
from pydantic import BaseModel, Field, PrivateAttr, field_serializer, field_validator, model_validator
from pydantic_core.core_schema import ValidationInfo
from pydantic_extra_types.color import Color

from api.commons import SHUTDOWN_EVENT
from utils import constants as const
from utils.async_timer import Timer
from utils.environment import environ
from utils.extras import strtobool
from utils.objs import parse_datetime
from utils.models.command_line import cmdargs

TIMERS: dict[str, dict[str, Timer]] = {}


class FitEnum(IntEnum):
    contain = 0
    cover = 1
    fill = 2


class MediaType(IntEnum):
    undefined = -1
    web = 0
    image = 1
    video = 2
    audio = 3


class Asset(BaseModel, validate_assignment=True):
    name: str = ''
    url: str
    # dynamically gets default duration value, allowing assets manager to change the default value
    duration: int = Field(default_factory=lambda: const.def_duration, ge=0)
    enabled: bool = False
    fit: FitEnum = FitEnum.contain
    bg_color: Optional[Color] = None
    # Per-asset volume of the asset's own sound (video and audio only), independent from the system volume
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    muted: bool = False
    # Web pages only: browser-style zoom of the page (the layout viewport changes, it is not just magnified), and whether
    # the visitor of a touch panel may pinch-zoom it. Both are optional in the saved files (the previous version ignores
    # unknown fields, and a file written by it simply gets the defaults).
    zoom: float = Field(default=1.0, ge=0.25, le=5.0, allow_inf_nan=False)
    allow_pinch_zoom: bool = False
    # A PDF is shown one page at a time and `duration` is how long each page stays up
    pages: int = Field(default=1, ge=1)
    media_type: MediaType = MediaType.undefined
    uuid: str = Field(default_factory=lambda: os.urandom(16).hex(), frozen=True)

    ena_date: Optional[datetime] = None
    __ena_date_old: Optional[datetime] = None

    dis_date: Optional[datetime] = None
    __dis_date_old: Optional[datetime] = None

    # The playlist that holds the asset (set by AssetsManager): told when a scheduled date changes the asset's state
    _owner: Optional[AssetsManager] = PrivateAttr(default=None)

    def __enable(self):
        self.__ena_date_old = None
        self.ena_date = None
        self.enabled = True
        self.__owner_changed()

    def __disable(self):
        self.__dis_date_old = None
        self.dis_date = None
        self.enabled = False
        self.__owner_changed()

    def __owner_changed(self):
        if self._owner is not None:
            self._owner.scheduled_change(self)

    # noinspection PyNestedDecorators
    @model_validator(mode='before')
    @classmethod
    def validator_wrapper(cls, data: Any) -> Any:
        __ena_date = parse_datetime(data['ena_date']) if 'ena_date' in data else None
        __dis_date = parse_datetime(data['dis_date']) if 'dis_date' in data else None
        __now = datetime.now()

        if __ena_date and __dis_date and __ena_date <= __now and __dis_date <= __now:
            data['enabled'] = __ena_date >= __dis_date
            data['ena_date'] = None
            data['dis_date'] = None
        elif __ena_date and __ena_date <= __now:
            data['enabled'] = True
            data['ena_date'] = None
        elif __dis_date and __dis_date <= __now:
            data['enabled'] = False
            data['dis_date'] = None

        return data

    def model_post_init(self, context: Any, /) -> None:
        self.__ena_date_old = self.ena_date
        self.__dis_date_old = self.dis_date

        TIMERS[self.uuid] = {
            'ena': Timer(self.ena_date, self.__enable),
            'dis': Timer(self.dis_date, self.__disable)
        }

    # noinspection PyNestedDecorators
    @field_validator('url')
    @classmethod
    def url_guesser(cls, v):
        url = urlsplit(v)
        scheme = ''
        if not url.scheme:
            if (url.netloc or url.path).startswith('ftp.'):
                scheme = 'ftp://'
            else:
                # noinspection HttpUrlsUsage
                scheme = 'http://'
        return scheme + v

    def update_duration(self, duration):
        self.duration = duration
        if self._owner is not None:
            self._owner.update_timer(self.uuid)

    # noinspection PyNestedDecorators
    @field_validator('media_type', mode='before')
    @classmethod
    def mime_validator(cls, v):
        if isinstance(v, str):
            if 'image' in v:
                return MediaType.image
            elif 'video' in v:
                return MediaType.video
            elif 'audio' in v:
                return MediaType.audio
            else:
                # Anything the classifier cannot place falls back to web, not
                # to undefined: the viewer maps a media type to a container by
                # index (undefined -> the boot screen), so an unrecognised type
                # would make the asset silently invisible - the logo simply
                # stays up with no error anywhere. The browser is the one
                # container that can make a decent attempt at any content.
                return MediaType.web
        else:
            return v

    # noinspection PyNestedDecorators
    @field_validator('ena_date', 'dis_date')
    @classmethod
    def validate_date(cls, v: Optional[datetime], info: ValidationInfo) -> Optional[datetime]:
        if info.data['uuid'] in TIMERS:
            # during __init__, validator gets called before timers are initialized
            # and added to their dictionary, we don't need them yet
            TIMERS[info.data['uuid']][info.field_name.removesuffix('_date')].set_timeout(v)
        return v

    @field_serializer('bg_color')
    def serialize_color(self, c: Color):
        if c is None:
            return None
        return c.as_hex('long')

    def __del__(self):
        # a model that failed validation has no uuid (and no timers)
        uuid = self.__dict__.get('uuid')
        if uuid in TIMERS:
            TIMERS[uuid]['ena'].cancel()
            TIMERS[uuid]['dis'].cancel()
            del TIMERS[uuid]

    def __bool__(self):
        return self.enabled

    #needed for easy calculation of total enabled asset count DO NOT REMOVE
    def __add__(self, other):
        if isinstance(other, self.__class__):
            other = other.enabled
        return self.enabled + other

    def __radd__(self, other):
        return self.__add__(other)

    def __eq__(self, other):
        if isinstance(other, self.__class__):
            return self.uuid == other.uuid
        else:
            return False


no_assets = Asset(url='https://localhost/unitotem-no-assets', duration=0, media_type=MediaType.web)
first_boot = Asset(url='https://localhost/unitotem-first-boot', duration=0, media_type=MediaType.web)


def idle_asset() -> Asset:
    """What a window shows when there is nothing for it to play.

    Two situations reach this: a playlist that has run out of enabled assets,
    and a window with no playlist assigned at all. They look the same to a
    person standing in front of the totem, so they must show the same thing,
    and the first-boot precedence has to hold for both - a node that has no
    administrator yet shows the welcome screen (its address, and the hotspot
    credentials, which are the only way anybody can get into a node without a
    network), until the first-access setup creates one. Kept in one function
    precisely so the two callers cannot drift apart.
    """
    from utils.models.user import user_manager     # deferred: the user model does not need the playlists
    return no_assets if user_manager.has_admin() else first_boot


class AssetsManager(BaseModel, validate_assignment=True):
    playlist_id: str = Field(default_factory=lambda: os.urandom(8).hex())
    name: str = 'Default'
    # Default playlist only: True when a person chose the name, False when it follows the hostname, None until decided
    name_manual: Optional[bool] = None
    # default_duration MUST be validated before assets so that assets without
    # duration attribute set can get the correct value
    default_duration: int = const.def_duration
    assets: list[Asset] = Field(default_factory=list)

    # Per-instance private state (not serialized)
    _current: int = PrivateAttr(default=-1)
    _last_change_time: float = PrivateAttr(default=0.0)
    _on_assets_update: Optional[Callable] = PrivateAttr(default=None)
    _on_current_update: Optional[Callable] = PrivateAttr(default=None)
    _waiting_evt: asyncio.Event = PrivateAttr(default_factory=asyncio.Event)
    _waiting_timer: Optional[Timer] = PrivateAttr(default=None)
    _filepath: Optional[Path] = PrivateAttr(default=None)
    _page: int = PrivateAttr(default=0)

    # noinspection PyNestedDecorators
    @field_validator('default_duration')
    @classmethod
    def after_asset_validation(cls, v: int):
        # Deliberately no write to a module-level default: every playlist has its own, and a global would be
        # whatever the last playlist loaded or edited said. See `_asset` for how an asset gets it.
        return v

    def model_post_init(self, context: Any, /) -> None:
        # after initialization set the timer callback function to
        # avoid assigning later or adding overheads with if statements
        self._waiting_timer = Timer(None, self._timer_fired)

    @model_validator(mode='after')
    def _adopt_assets(self):
        # Every asset of the playlist reports to it, however it got there (construction, load, assignment)
        for asset in self.assets:
            self._adopt(asset)
        return self

    def _asset(self, obj) -> Asset:
        """Build an asset for this playlist: one that comes without a duration gets the playlist's own default."""
        if isinstance(obj, dict) and obj.get('duration') is None:
            # a file with no duration of its own (an image, a PDF) arrives with None: that is "use the default"
            obj = {**obj, 'duration': self.default_duration}
        return self._adopt(Asset.model_validate(obj))

    def _position(self, uuid: str) -> int:
        """Index of the asset with this uuid. Looked up without building an Asset: a temporary one would register
        its own timers under the same uuid and cancel those of the real asset when it is collected."""
        for i, asset in enumerate(self.assets):
            if asset.uuid == uuid:
                return i
        raise ValueError(f'No asset with uuid {uuid} in list')

    def _adopt(self, asset: Asset) -> Asset:
        asset._owner = self
        return asset

    def __getitem__(self, item):
        if isinstance(item, str):
            return self.assets[self._position(item)]
        else:
            return self.assets[item]

    def __setitem__(self, index, item):
        self.assets[index] = self._asset(item)
        self.on_assets_update()
        self.save()

    def append(self, __object):
        self.assets.append(self._asset(__object))
        self.on_assets_update()
        self.save()

    def extend(self, __iterable):
        # not the most efficient way to do it, but if it's ever going to be used
        # no realistic number of objects will ever be a performance issue
        for __object in __iterable:
            self.assets.append(self._asset(__object))
        self.on_assets_update()
        self.save()

    def insert(self, __index, __object):
        __index = min(max(__index, 0), len(self.assets))
        self.assets.insert(__index, self._asset(__object))
        if 0 <= self._current and __index <= self._current:
            self._current += 1      # the asset on show stays the same one
        self.on_assets_update()
        self.save()

    def pop(self, __index=-1):
        # see __delitem__ for explanation
        curr_uuid = self.current.uuid
        if __index <= self._current: self._current -= 1
        e = self.assets.pop(__index)

        if e.uuid == curr_uuid:
            self.next_a()

        self.on_assets_update()
        self.save()

        return e

    def remove(self, __value):
        # see __delitem__ for explanation
        curr_uuid = self.current.uuid
        if self.assets.index(__value) <= self._current: self._current -= 1
        self.assets.remove(__value)

        if __value.uuid == curr_uuid:
            self.next_a()

        self.on_assets_update()
        self.save()

    def __delitem__(self, __key):
        if isinstance(__key, str):
            uuid = __key
            try:
                __key = self._position(uuid)
            except ValueError:
                return
        else:
            uuid = self.assets[__key].uuid

        # save the uuid of the asset to remove
        curr_uuid = self.current.uuid
        if __key <= self._current: self._current -= 1
        # remove the asset
        self.assets.__delitem__(__key)

        # NOW force asset change to avoid race conditions if the only enabled
        # asset is the one we want to remove and the main controller
        # is changing asset in this exact moment
        if uuid == curr_uuid:
            self.next_a()

        self.on_assets_update()
        self.save()

    def index(self, __value, __start=0, __stop=sys.maxsize):
        """
        Return first index of asset by uuid
        """
        # the C implementation of list.index iterates all the elements of self and
        # compares them with __value using the __eq__ method,
        # so it's only necessary to create a temporary asset with the uuid
        # contained in __value and use it to make the comparison
        if isinstance(__value, str):
            for i in range(max(__start, 0), min(__stop, len(self.assets))):
                if self.assets[i].uuid == __value:
                    return i
            raise ValueError(f'No asset with uuid {__value} in list')
        return self.assets.index(__value, __start, __stop)

    def find(self, url: str):
        """Find by url"""
        return list(filter(lambda a: a.url == url, self.assets))

    def move(self, __old: int, __new: int):
        self.assets.insert(__new, self.assets.pop(__old))
        self.on_assets_update()
        if self._current in [__old, __new]:
            self.goto_a(None)
        self.save()

    def next_a(self, force=False):
        if not force and not self.has_enabled():
            temp_current = -1
        else:
            temp_current = (self._current + 1) % self.assets.__len__()
            if not force and not self.assets[temp_current].enabled:
                first = next(filter(lambda x: x.enabled, self.assets[temp_current:] + self.assets[:temp_current]))
                temp_current = self.assets.index(first)
        self.__set_current(temp_current)

    def prev_a(self, force=False):
        if not force and not self.has_enabled():
            temp_current = -1
        else:
            temp_current = (self._current - 1) % self.assets.__len__()
            if not force and not self.assets[temp_current].enabled:
                first = next(filter(lambda x: x.enabled, reversed(self.assets[temp_current:] + self.assets[:temp_current])))
                temp_current = self.assets.index(first)
        self.__set_current(temp_current)

    def goto_a(self, index: Union[None, int, str] = None):
        if index is None:
            temp_current = self._current
        elif isinstance(index, str):
            temp_current = self._position(index)
        else:
            temp_current = index % self.assets.__len__()
        self.__set_current(temp_current)

    @property
    def current(self) -> Asset:
        if 0 <= self._current < self.assets.__len__():
            return self.assets[self._current]
        return idle_asset()

    @property
    def current_page(self) -> int:
        """The page of the current asset on screen (always 0 unless it is a multi-page PDF)."""
        return self._page

    def _timer_fired(self):
        """The current step has run its time: the next page of a multi-page asset, or the next asset."""
        current = self.current
        if self._current >= 0 and self._page + 1 < current.pages:
            self._page += 1
            self.on_current_update()
            self._last_change_time = time()
            self._waiting_evt.set()
            self._waiting_evt.clear()
            self._waiting_timer.set_timeout(current.duration or inf)
        else:
            self.next_a()

    def __set_current(self, value):
        self._current = value
        self._page = 0
        self.on_current_update()
        self._last_change_time = time()
        self._waiting_evt.set()
        self._waiting_evt.clear()
        self._waiting_timer.set_timeout(self.current.duration or inf)

    def restart_current(self):
        """The current asset is shown again in place (a page reload): its duration starts over, the position stays."""
        self._last_change_time = time()
        self._waiting_timer.set_timeout(self.current.duration or inf)

    def revalidate_current(self):
        """Re-pick what should be playing after the set of enabled assets changed.

        The playback loop parks on `_waiting_evt`, and that event is only ever
        pulsed by `__set_current`. A playlist that started with nothing enabled
        therefore sits on the placeholder for good: enabling an asset later
        changes a flag nobody is watching, so the loop is never woken and the
        screen stays on the welcome page until the manager is restarted.
        Anything that adds, removes, enables or disables an asset has to come
        through here.
        """
        if not self.has_enabled():
            # Nothing left to play: stop showing an asset that is now disabled.
            if self._current >= 0:
                self.__set_current(-1)
        elif self._current < 0 or not self.assets[self._current].enabled:
            # Either the playlist was parked with nothing to show, or what it
            # was showing has just been disabled. next_a() picks the next
            # enabled asset and pulses the event, which restarts the loop.
            self.next_a()

    def count_enabled(self):
        """Count enabled assets"""
        return sum(self.assets)

    def has_enabled(self):
        return any(self.assets)

    def __len__(self):
        return self.assets.__len__()

    def __contains__(self, __key):
        return self.assets.__contains__(__key)

    def __reversed__(self):
        return self.assets.__reversed__()

    def clear(self):
        self.assets.clear()
        self.on_assets_update()
        self.save()

    def __iter__(self):
        return iter(self.assets)

    async def iter_wait(self):
        self._waiting_timer.cancel()
        # bootstrap
        self.next_a()
        while not SHUTDOWN_EVENT.is_set():
            yield self.current
            await self._waiting_evt.wait()

    def scheduled_change(self, asset: Asset):
        """A scheduled date has enabled or disabled the asset: the playback re-picks and the playlist is saved.
        An asset that has since left this playlist is ignored."""
        if not any(a is asset for a in self.assets):
            return
        self.revalidate_current()
        self.save()

    def update_timer(self, uuid):
        """Call this function each time the duration of an asset is changed"""
        if uuid == self.current.uuid:
            delta = (self.current.duration or inf) - (time() - self._last_change_time)
            if delta > 0:
                self._waiting_timer.set_timeout(delta)
            else:
                self.next_a()

    def set_on_assets_update(self, callback: Callable[[list, str | None], Coroutine]):
        self._on_assets_update = callback

    def on_assets_update(self):
        if self._on_assets_update is not None:
            asyncio.get_event_loop().create_task(
                    self._on_assets_update(
                            self.model_dump(mode='json')['assets'],
                            self.assets[self._current].uuid if self._current >= 0 else None
                    ))

    def set_on_current_update(self, callback: Callable[[dict[str, Any]], Coroutine]):
        self._on_current_update = callback

    def on_current_update(self):
        if self._on_current_update is not None:
            asyncio.get_event_loop().create_task(
                    self._on_current_update(self.current.model_dump(mode='json'))
            )

    def serialize_assets(self):
        return self.model_dump(mode='json')['assets']

    def load(self, filepath: Optional[Path] = None):
        filepath = filepath or cmdargs.assets_file
        self._filepath = Path(filepath)
        logger.info('Loading assets from {}', filepath)
        with open(filepath) as file:
            data = json.load(file)
            # Preserve playlist_id if not in file (legacy compatibility)
            data.setdefault('playlist_id', self.playlist_id)
            data.setdefault('name', self.name)
            self.__init__(**data)
            self._filepath = Path(filepath)
            logger.success('Found {} assets', len(self.assets))

    def save(self, filepath: Optional[Path] = None):
        filepath = filepath or self._filepath or cmdargs.assets_file
        self.on_assets_update()
        logger.info('Saving assets in {}', filepath)
        filepath = Path(filepath)
        changes.changed()
        # Written aside and renamed over: a power cut must never leave half a playlist behind
        tmp = filepath.with_name(filepath.name + '.tmp')
        with open(tmp, 'w') as file:
            json.dump(self.model_dump(mode='json'), file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        tmp.replace(filepath)


assets_manager = AssetsManager()
