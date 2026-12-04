"""Nimmt die Verbindung der Dosing Pump ATO an und macht ihre Meldungen zu Werten (nur lesen)."""
from __future__ import annotations

import logging
import ssl

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from homeassistant.components import network
from homeassistant.helpers import issue_registry as ir

from . import protocol as pr
from .dns import DnsHelper
from ..const import DOMAIN
from .relay import AtoRelay, ensure_certificate, server_context

_LOGGER = logging.getLogger(__name__)

ISSUE_DNS = "dns_port_busy"


async def start_dns(hass: HomeAssistant, owner, report: bool = True) -> None:
    """Mini-DNS starten, damit die ATO den Vermittler findet; ist Port 53 belegt, gibt es eine Reparaturmeldung."""
    address = await network.async_get_source_ip(hass)
    helper = DnsHelper(address)
    try:
        await helper.start()
    except OSError as err:
        _LOGGER.warning("Mini-DNS nicht gestartet (Port 53: %s): api.reeffactory.com muss dann im vorhandenen "
                        "DNS-Server auf %s zeigen", err, address)
        if report:
            ir.async_create_issue(
                hass, DOMAIN, ISSUE_DNS, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_DNS, translation_placeholders={"address": address})
        return
    if report:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_DNS)
    owner.dns = helper
    _LOGGER.info("Mini-DNS lauscht auf Port 53 und leitet %s auf %s", helper.name, address)


class AtoCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry, serial: str, device_name: str) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {serial}", config_entry=entry)
        self.serial = serial
        self.device_name = device_name
        self.data = {"connected": False}
        self.last_update_success = False  # Werte sind erst nach der ersten Meldung gültig
        self.relay: AtoRelay | None = None
        self.dns: DnsHelper | None = None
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
        await start_dns(self.hass, self)

    def stop(self) -> None:
        if self.dns is not None:
            self.dns.stop()
            self.dns = None
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_DNS)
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
