__all__ = ["Audio"]

import math
from typing import Optional

from loguru import logger
from pulsectl import PulseError
from sdbus import SdBusBaseError

from utils.models.user import UserPerms
from api.ws.responses import WSBroadcast
from api.ws.wsmanager import WSAPIBase
from unitotem_node.models.audio_keep import audio_keep
from unitotem_node.system.audio_keep import set_output
from unitotem_node.system.audio import get_audio_devices, get_default_audio_device, set_default_audio_device, set_volume, \
    set_mute


class Audio(WSAPIBase):
    @UserPerms.requires.audio
    def devices(self):
        try:
            devices = [{**d, 'keep_active': d['name'] in audio_keep.outputs} for d in get_audio_devices()]
            return WSBroadcast(self.devices, devices=devices, default=get_default_audio_device(),
                               available=True)
        except PulseError as e:
            # No sound server (a headless node, a VM without audio): an empty list, not an error on every page load
            logger.warning('Audio not available: {}', e)
            return WSBroadcast(self.devices, devices=[], default=None, available=False)

    @UserPerms.requires.audio
    def set_default_device(self, device: str):
        set_default_audio_device(device)
        return self.devices()

    @UserPerms.requires.audio
    def set_volume(self, volume: float, device: Optional[str] = None):
        """`device` None means the default one. Volume is a 0.0-1.0 level: values outside it are clamped; NaN, infinity and
        non-numbers are refused (ValueError) before anything is sent to Pulse."""
        if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not math.isfinite(volume):
            raise ValueError(f'{volume!r} is not a volume')
        set_volume(device, min(max(float(volume), 0.0), 1.0))
        return self.devices()

    @UserPerms.requires.audio
    def set_mute(self, mute: bool, device: Optional[str] = None):
        """`device` None means the default one."""
        set_mute(device, mute)
        return self.devices()

    @UserPerms.requires.audio
    async def set_keep_active(self, device: str, keep_active: bool):
        """Keep an output active (never suspended). `device` is one of the listed outputs."""
        if not isinstance(keep_active, bool):
            raise ValueError(f'{keep_active!r} is not a boolean')
        try:
            if device not in [d['name'] for d in get_audio_devices()]:
                raise ValueError(f'{device!r} is not an audio output')
            await set_output(device, keep_active)
        except PulseError as e:
            logger.warning('Audio not available: {}', e)
        except (OSError, SdBusBaseError) as e:
            logger.error('Cannot apply "keep output active" to {}: {}', device, e)
        return self.devices()          # the stored state, also when it could not be applied
