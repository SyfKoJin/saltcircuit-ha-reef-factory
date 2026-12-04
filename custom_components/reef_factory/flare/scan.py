"""Sucht Reef Flare im Heimnetz: jedes Gerät, das auf die Konfigurationsabfrage der Lampe antwortet."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Iterable

import aiohttp

from homeassistant.components import network
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import protocol as pr
from .coordinator import ws_connect

_LOGGER = logging.getLogger(__name__)

MAX_HOSTS = 1024  # höchstens vier /24-Netze
CONNECT_TIMEOUT = 1.0
ANSWER_TIMEOUT = 4.0
PARALLEL = 64


def scan_hosts(networks: Iterable[tuple[str, int]]) -> list[str]:
    """Alle Adressen der eigenen Netze (je höchstens ein /24 um die eigene Adresse)."""
    hosts: list[str] = []
    for address, prefix in networks:
        ip = ipaddress.ip_address(address)
        if ip.version != 4 or ip.is_loopback or ip.is_link_local:
            continue
        network = ipaddress.ip_network(f"{address}/{max(prefix, 24)}", strict=False)
        hosts += [str(h) for h in network.hosts() if str(h) != address and str(h) not in hosts]
    return hosts[:MAX_HOSTS]


async def probe(session: aiohttp.ClientSession, host: str) -> dict | None:
    """Fragt einen Host wie eine Lampe ab. Gibt Seriennummer und Firmware zurück oder None."""
    name, _, port = host.partition(":")
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            _, writer = await asyncio.open_connection(name, int(port or 80))
        writer.close()
    except (OSError, TimeoutError):
        return None
    try:
        async with asyncio.timeout(ANSWER_TIMEOUT):
            ws = await ws_connect(session, host)
            try:
                await ws.send_bytes(pr.frame_get_config())
                while True:
                    msg = await ws.receive()
                    if msg.type is not aiohttp.WSMsgType.BINARY:
                        return None
                    frame = pr.parse_frame(msg.data)
                    if frame and (info := pr.parse_config(frame)):
                        if info["serial"].startswith(pr.FLARE_PREFIXES):
                            return {"host": host, **info}
                        return None
            finally:
                await ws.close()
    except (aiohttp.ClientError, TimeoutError, OSError):
        return None


async def scan(session: aiohttp.ClientSession, hosts: list[str]) -> list[dict]:
    """Prüft alle Hosts, höchstens PARALLEL gleichzeitig."""
    limit = asyncio.Semaphore(PARALLEL)

    async def one(host: str):
        async with limit:
            return await probe(session, host)

    found = [r for r in await asyncio.gather(*(one(h) for h in hosts)) if r]
    _LOGGER.debug("Suche beendet: %d von %d Adressen antworten wie eine Reef Flare", len(found), len(hosts))
    return found


async def find_flares(hass: HomeAssistant) -> list[dict]:
    """Durchsucht die Netze von Home Assistant nach Reef-Flare-Lampen."""
    adapters = await network.async_get_adapters(hass)
    networks = [
        (ip["address"], ip["network_prefix"])
        for adapter in adapters
        if adapter["enabled"]
        for ip in adapter["ipv4"]
        if not ip["address"].startswith("172.30.")  # internes Netz von Home Assistant OS
    ]
    return await scan(async_get_clientsession(hass), scan_hosts(networks))


async def locate(hass: HomeAssistant, serial: str) -> str | None:
    """Aktuelle Adresse der Lampe mit dieser Seriennummer, None wenn sie nicht antwortet."""
    for found in await find_flares(hass):
        if found["serial"] == serial:
            return found["host"]
    return None
