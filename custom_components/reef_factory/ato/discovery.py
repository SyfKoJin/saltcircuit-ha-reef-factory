"""Findet eine Dosing Pump ATO: wartet, bis sich ein Gerät mit passender Seriennummer meldet."""
from __future__ import annotations

import asyncio
import logging
import ssl

from homeassistant.core import HomeAssistant

from ..const import DOMAIN
from . import protocol as pr
from .coordinator import start_dns
from .relay import AtoRelay, ensure_certificate, server_context

_LOGGER = logging.getLogger(__name__)

WAIT_SECONDS = 120


class _Holder:
    dns = None


def is_serial(serial: str) -> bool:
    return serial.startswith(pr.ATO_PREFIX) and serial.isalnum()


async def wait_for_serial(hass: HomeAssistant, timeout: float = WAIT_SECONDS) -> str | None:
    """Lauscht auf den Cloud-Ports (wie später die Integration) und gibt die erste ATO-Seriennummer zurück.

    Alles wird unverändert an die echte Cloud weitergereicht; gelesen wird nur die Seriennummer.
    Wirft OSError, wenn ein Port belegt ist.
    """
    directory = hass.config.path(DOMAIN)
    cert, key = await hass.async_add_executor_job(ensure_certificate, directory)
    server_ctx = await hass.async_add_executor_job(server_context, cert, key)
    upstream_ctx = await hass.async_add_executor_job(ssl.create_default_context)
    found: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    def on_serial(serial: str) -> None:
        if is_serial(serial) and not found.done():
            _LOGGER.info("Dosing Pump ATO %s hat sich gemeldet", serial)
            found.set_result(serial)

    relay = AtoRelay(server_ctx, upstream_ctx, lambda *_: None, lambda _connected: None, on_serial=on_serial)
    await relay.start()
    holder = _Holder()
    await start_dns(hass, holder, report=False)
    _LOGGER.debug("Warte bis zu %s s auf eine Dosing Pump ATO", timeout)
    try:
        async with asyncio.timeout(timeout):
            return await found
    except TimeoutError:
        _LOGGER.debug("Keine Dosing Pump ATO gemeldet")
        return None
    finally:
        relay.stop()
        if holder.dns is not None:
            holder.dns.stop()
