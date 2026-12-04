"""Nimmt die Verbindung der Dosing Pump ATO an und macht ihre Meldungen zu Werten (nur lesen)."""
from __future__ import annotations

import logging
import ssl

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import protocol as pr
from ..const import DOMAIN
from .relay import AtoRelay, ensure_certificate, server_context

_LOGGER = logging.getLogger(__name__)


class AtoCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry, serial: str, device_name: str) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {serial}", config_entry=entry)
        self.serial = serial
        self.device_name = device_name
        self.data = {"connected": False}
        self.last_update_success = False  # Werte sind erst nach der ersten Meldung gültig
        self.relay: AtoRelay | None = None
        self._warned_serial = False

    async def async_start(self) -> None:
        """Zertifikat bereitstellen und auf den Cloud-Ports lauschen (wirft OSError bei belegtem Port)."""
        directory = self.hass.config.path(DOMAIN)
        cert, key = await self.hass.async_add_executor_job(ensure_certificate, directory)
        server_ctx = await self.hass.async_add_executor_job(server_context, cert, key)
        upstream_ctx = await self.hass.async_add_executor_job(ssl.create_default_context)
        self.relay = AtoRelay(server_ctx, upstream_ctx, self._on_message, self._on_state)
        ports = await self.relay.start()
        _LOGGER.info("Vermittler für die Dosing Pump ATO lauscht auf den Ports %s", ports)

    def stop(self) -> None:
        if self.relay is not None:
            self.relay.stop()
            self.relay = None

    def _publish(self, values: dict) -> None:
        self.async_set_updated_data({**self.data, **values})

    def _on_state(self, connected: bool) -> None:
        self._publish({"connected": connected})

    def _on_message(self, serial: str, topic: str, subtopic: str, blob: bytes) -> None:
        if serial != self.serial:
            if not self._warned_serial:
                self._warned_serial = True
                _LOGGER.warning("Meldung eines anderen Geräts (%s) wird ignoriert", serial)
            return
        now = dt_util.utcnow()
        if (topic, subtopic) == pr.REPORT:
            if (values := pr.decode_report(blob)) is not None:
                self._publish({**values, "last_report": now})
        elif (topic, subtopic) == pr.DOSE:
            if (amount := pr.decode_dose(blob)) is not None:
                self._publish({"last_dose_ml": amount, "last_dose": now})
