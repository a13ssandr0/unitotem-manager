from typing import Optional

from loguru import logger

import unitotem_node.system.network.wifi as w
from api.ws.responses import WSBroadcast, WSResponse
from api.ws.wsmanager import WSAPIBase
from utils.models import assets
from utils.models.playlists import playlists_manager
from utils.models.user import UserPerms
from unitotem_node.system.network.hotspot import is_hotspot_enabled, stop_hotspot
from utils.system.ip import default_ipv4
from unitotem_node.system.network.misc import get_default_wireless


class Network(WSAPIBase):
    """
    Hostname, wireless switch and the NetworkManager devices/connections, via DBus.

    Reads are named after the state they return and every function that changes that state broadcasts it
    under the same name, so any client looking at it is updated.
    """

    @UserPerms.requires.none
    async def hostname(self):
        from unitotem_node.system.dbus_system import get_hostname
        return WSBroadcast(hostname=await get_hostname())

    async def set_hostname(self, hostname: str):
        from unitotem_node.system.dbus_system import set_static_hostname, get_hostname
        try:
            await set_static_hostname(hostname)
            return WSBroadcast(Network.hostname, hostname=await get_hostname())
        except Exception as e:
            logger.error('set_hostname failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    def default_wlan_device():
        return WSBroadcast(device=get_default_wireless())

    @staticmethod
    async def has_wireless():
        return WSBroadcast(wireless=await w.has_wireless())

    @staticmethod
    async def wireless_enabled():
        return WSBroadcast(enabled=await w.is_wireless_enabled())

    async def set_wireless_enabled(self, enabled: bool):
        await w.set_wireless_enabled(enabled)
        return await self.wireless_enabled()

    @staticmethod
    async def wireless_networks():
        await w.scan_access_points()
        return WSBroadcast(wifis=await w.get_access_points())

    # ── NetworkManager connection/device API ──────────────────────────────

    @staticmethod
    async def devices():
        """List all network devices with state, type, IP address, and active connection."""
        from unitotem_node.system.network.networkmanager import get_devices
        try:
            return WSBroadcast(devices=await get_devices())
        except Exception as e:
            logger.error('Network.devices failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def connections():
        """List all saved connection profiles."""
        from unitotem_node.system.network.networkmanager import get_all_connections
        try:
            return WSBroadcast(connections=await get_all_connections())
        except Exception as e:
            logger.error('Network.connections failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def active_connections():
        """List active connections with state."""
        from unitotem_node.system.network.networkmanager import get_active_connections
        try:
            return WSBroadcast(active=await get_active_connections())
        except Exception as e:
            logger.error('Network.activeConnections failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def connection_details(path: str):
        """Return full (unpacked) settings for one connection."""
        from unitotem_node.system.network.networkmanager import get_connection_details
        try:
            return WSBroadcast(details=await get_connection_details(path))
        except Exception as e:
            logger.error('Network.connectionDetails failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def activate_connection(conn_path: str, dev_path: str):
        """Activate a connection on a device."""
        from unitotem_node.system.network.networkmanager import activate_connection, get_devices, get_active_connections
        try:
            await activate_connection(conn_path, dev_path)
            # If we just connected to a network, stop the fallback hotspot
            if await is_hotspot_enabled() and default_ipv4():
                await stop_hotspot()
                am = playlists_manager.default
                if am.current == assets.first_boot:
                    am.next_a()
            yield WSBroadcast(Network.devices, devices=await get_devices())
            yield WSBroadcast(Network.active_connections, active=await get_active_connections())
        except Exception as e:
            logger.error('Network.activate failed: {}', e)
            yield WSResponse(error=str(e))

    @staticmethod
    async def deactivate_connection(active_path: str):
        """Deactivate an active connection."""
        from unitotem_node.system.network.networkmanager import deactivate_connection, get_devices, get_active_connections
        try:
            await deactivate_connection(active_path)
            yield WSBroadcast(Network.devices, devices=await get_devices())
            yield WSBroadcast(Network.active_connections, active=await get_active_connections())
        except Exception as e:
            logger.error('Network.deactivate failed: {}', e)
            yield WSResponse(error=str(e))

    @staticmethod
    async def connect_wifi(ssid: str,
                          device: str,
                          password: Optional[str] = None,
                          bssid: Optional[str] = None,
                          ip_method: str = 'auto',
                          ip_address: Optional[str] = None,
                          prefix_len: int = 24,
                          gateway: Optional[str] = None,
                          dns: Optional[list] = None):
        """
        Add (or update) a WiFi profile and immediately activate it.
        Handles DHCP and static IP configurations.
        """
        from unitotem_node.system.network.networkmanager import connect_wifi, get_devices, get_active_connections, InvalidIPSettings
        from unitotem_node.system.network.wifi import InvalidWifiSettings
        try:
            uid = await connect_wifi(
                ssid=ssid, password=password,
                device_iface=device, bssid=bssid,
                ip_method=ip_method, ip_address=ip_address,
                prefix_len=prefix_len, gateway=gateway, dns=dns,
            )
            # Stop fallback hotspot once we connected
            if await is_hotspot_enabled() and default_ipv4():
                await stop_hotspot()
                am = playlists_manager.default
                if am.current == assets.first_boot:
                    am.next_a()
            yield WSBroadcast(Network.devices, devices=await get_devices())
            yield WSBroadcast(Network.active_connections, active=await get_active_connections())
            yield WSBroadcast(connected_uuid=uid)
        except InvalidIPSettings as e:
            yield WSResponse(error='Invalid IP settings', extra=str(e))
        except InvalidWifiSettings as e:
            yield WSResponse(error='Invalid Wi-Fi settings', extra=str(e))
        except Exception as e:
            logger.error('Network.connectWifi failed: {}', e)
            yield WSResponse(error=str(e))

    @staticmethod
    async def edit_connection(conn_path: str,
                             conn_id: Optional[str] = None,
                             autoconnect: Optional[bool] = None,
                             ip_method: str = 'auto',
                             ip_address: Optional[str] = None,
                             prefix_len: int = 24,
                             gateway: Optional[str] = None,
                             dns: Optional[list] = None,
                             ssid: Optional[str] = None,
                             password: Optional[str] = None,
                             unlock_bssid: bool = False):
        """Edit an existing connection profile in-place. `unlock_bssid` lets a Wi-Fi profile that was tied to one access point use the strongest one."""
        from unitotem_node.system.network.networkmanager import edit_connection, get_all_connections, InvalidIPSettings, ProtectedProfile
        from unitotem_node.system.network.wifi import InvalidWifiSettings
        try:
            await edit_connection(
                conn_path=conn_path, conn_id=conn_id,
                autoconnect=autoconnect,
                ip_method=ip_method, ip_address=ip_address,
                prefix_len=prefix_len, gateway=gateway, dns=dns,
                ssid=ssid, password=password, unlock_bssid=unlock_bssid,
            )
            return WSBroadcast(connections=await get_all_connections())
        except ProtectedProfile:
            return WSResponse(error='The default profile cannot be changed')
        except InvalidIPSettings as e:
            return WSResponse(error='Invalid IP settings', extra=str(e))
        except InvalidWifiSettings as e:
            return WSResponse(error='Invalid Wi-Fi settings', extra=str(e))
        except Exception as e:
            logger.error('Network.editConnection failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def delete_connection(conn_path: str):
        """Remove a connection profile permanently."""
        from unitotem_node.system.network.networkmanager import delete_connection, get_all_connections, ProtectedProfile
        try:
            await delete_connection(conn_path)
            return WSBroadcast(connections=await get_all_connections())
        except ProtectedProfile:
            return WSResponse(error='The default profile cannot be changed')
        except Exception as e:
            logger.error('Network.deleteConnection failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def interface_config(interface: str):
        """The IPv4 setting of a wired interface (its own profile's, or automatic): what the settings dialog starts from."""
        from unitotem_node.system.network.networkmanager import interface_config, InvalidInterface
        try:
            return WSResponse(interface=interface, config=await interface_config(interface))
        except InvalidInterface as e:
            return WSResponse(error='Invalid interface', extra=str(e))
        except Exception as e:
            logger.error('Network.interfaceConfig failed: {}', e)
            return WSResponse(error=str(e))

    @staticmethod
    async def configure_interface(interface: str,
                                  ip_method: str = 'auto',
                                  ip_address: Optional[str] = None,
                                  prefix_len: int = 24,
                                  gateway: Optional[str] = None,
                                  dns: Optional[list] = None):
        """Set the IPv4 of a wired interface (automatic or manual) with a profile of its own and connect it with that profile."""
        from unitotem_node.system.network.networkmanager import (
            configure_interface, get_all_connections, get_devices, get_active_connections, InvalidIPSettings, InvalidInterface)
        try:
            await configure_interface(interface, ip_method=ip_method, ip_address=ip_address, prefix_len=prefix_len,
                                      gateway=gateway, dns=dns)
            yield WSBroadcast(Network.connections, connections=await get_all_connections())
            yield WSBroadcast(Network.devices, devices=await get_devices())
            yield WSBroadcast(Network.active_connections, active=await get_active_connections())
            yield WSBroadcast(interface=interface, configured=True)          # on its own target: the settings dialog is done
        except InvalidInterface as e:
            yield WSResponse(error='Invalid interface', extra=str(e))
        except InvalidIPSettings as e:
            yield WSResponse(error='Invalid IP settings', extra=str(e))
        except Exception as e:
            logger.error('Network.configureInterface failed: {}', e)
            yield WSResponse(error=str(e))
