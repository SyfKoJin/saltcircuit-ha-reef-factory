"""One persistent, read-only connection to a Reef Flare."""
from __future__ import annotations

import asyncio
import logging
import time

import aiohttp

from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import protocol as pr
from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

RELOCATE_PAUSE = 600  # höchstens alle 10 Minuten nach einer neuen Adresse suchen
RELOCATE_AFTER = 2  # nach so vielen Fehlversuchen in Folge


def ws_connect(session: aiohttp.ClientSession, host: str):
    return session.ws_connect(
        f"ws://{host}{pr.WS_PATH}", protocols=(pr.WS_SUBPROTOCOL,), autoping=True
    )


class FlareCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry, host: str, serial: str, device_name: str) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {serial}", config_entry=entry)
        self.host = host
        self.serial = serial
        self.device_name = device_name
        self.firmware: str | None = None
        self._last_search = float("-inf")
        self.data = {}
        self.last_update_success = False

    async def _relocate(self) -> None:
        """Die Seriennummer gilt, die Adresse nur solange das Gerät dort antwortet."""
        from . import scan  # erst hier, scan importiert diese Datei

        now = time.monotonic()
        if now - self._last_search < RELOCATE_PAUSE:
            return
        self._last_search = now
        host = await scan.locate(self.hass, self.serial)
        if host and host != self.host:
            _LOGGER.info("Reef Flare %s antwortet jetzt unter %s (vorher %s)", self.serial, host, self.host)
            self.host = host
            if self.config_entry:
                self.hass.config_entries.async_update_entry(
                    self.config_entry, data={**self.config_entry.data, CONF_HOST: host}
                )

    async def async_run(self) -> None:
        """Reconnect with growing pauses; the device web server is easily overloaded."""
        delay = 10
        failures = 0
        while True:
            started = time.monotonic()
            try:
                await self._session()
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                self.async_set_update_error(UpdateFailed(f"{type(err).__name__}: {err}"))
                failures += 1
                if failures >= RELOCATE_AFTER:
                    await self._relocate()
            if time.monotonic() - started > 120:
                delay = 10
                failures = 0
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    async def _session(self) -> None:
        async with asyncio.timeout(10):
            ws = await ws_connect(async_get_clientsession(self.hass), self.host)
        subscriber = None
        try:
            await ws.send_bytes(pr.frame_get_config())
            subscriber = asyncio.create_task(self._subscribe(ws))
            last_data = time.monotonic()
            while True:
                # a receive timeout ends the session; run() reconnects
                msg = await ws.receive(timeout=pr.WATCHDOG_SECONDS)
                if time.monotonic() - last_data > pr.WATCHDOG_SECONDS:
                    raise TimeoutError("no data from device")
                if msg.type is not aiohttp.WSMsgType.BINARY:
                    if msg.type in (aiohttp.WSMsgType.PING, aiohttp.WSMsgType.PONG):
                        continue
                    raise OSError("connection closed by device")
                if (frame := pr.parse_frame(msg.data)) is None:
                    continue
                if info := pr.parse_config(frame):
                    if info["serial"] != self.serial:
                        raise OSError("another device answers at this address")
                    self.firmware = info.get("firmware")
                elif values := pr.decode_flare(frame):
                    last_data = time.monotonic()
                    merged = {**self.data, **values}
                    # program details are meaningless outside program mode
                    if merged.get("mode") != "program":
                        for key in ("program", "intensity", "points", "channels"):
                            merged.pop(key, None)
                    self.async_set_updated_data(merged)
        finally:
            if subscriber:
                subscriber.cancel()
            await ws.close()

    async def _subscribe(self, ws) -> None:
        """The device sends the full data only once per subscription."""
        try:
            while not ws.closed:
                await ws.send_bytes(pr.frame_subscribe(self.serial))
                await asyncio.sleep(pr.RESUBSCRIBE_SECONDS)
        except (aiohttp.ClientError, OSError):
            pass  # the receive loop notices the broken connection
