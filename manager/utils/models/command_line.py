from ipaddress import IPv4Address
from pathlib import Path

from loguru import logger
from pydantic import Field
from pydantic_settings import BaseSettings

from utils.constants import uploads_folder


# noinspection PyDataclass
class CommandLineArgs(BaseSettings, cli_parse_args=True, frozen=True):
    no_gui: bool = False   # headless mode: start only the backend, no local webview
    bind: IPv4Address = IPv4Address("0.0.0.0")
    port: int = Field(default=80, gt=0, lt=65535)
    bind_secure: IPv4Address = IPv4Address("0.0.0.0")
    port_secure: int = Field(default=443, gt=0, lt=65535)
    # Mutual-TLS port of the link between a server and its clients (see utils/remote): certificates pinned at pairing time
    # are the only way in, unlike port_secure which any browser can reach
    bind_link: IPv4Address = IPv4Address("0.0.0.0")
    port_link: int = Field(default=4443, gt=0, lt=65535)
    assets_file: Path = Path('/etc/unitotem/assets.json')
    users_file: Path = Path('/etc/unitotem/users.json')
    remote_file: Path = Path('/etc/unitotem/remote.json')
    # Where the weekly usage report goes once the administrator agreed to share it (https URL); empty: nothing is sent
    telemetry_url: str = ''
    envfile: Path = Path('/etc/unitotem/unitotem.env')
    certfile: Path = Path('/etc/ssl/unitotem.pem')
    keyfile: Path = Path('/etc/ssl/unitotem.pem')

    uploads_folder: Path = uploads_folder
    static_folder: Path = Path(__file__).joinpath('../../../static').resolve()

logger.info("Parsing command line arguments")
cmdargs = CommandLineArgs()
