"""Nimmt die Verbindung der Dosing Pump ATO an und macht ihre Meldungen zu Werten (nur lesen)."""
from __future__ import annotations

import datetime
import logging
import ssl

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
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
STORE_VERSION = 1
SAVE_DELAY = 120  # Sekunden: gesammelt speichern, damit der Speicher nicht ständig beschrieben wird
# Werte, die nach einem Neustart sofort wieder angezeigt werden, bis die ATO sich meldet
KEPT = ("water_level", "today_ml", "remaining_ml", "fill_percent", "mode", "delay", "max_refill", "lighting",
        "container_status", "container_reminder_days", "calib_state", "calib_coeff", "calib_reminder_days",
        "days_to_calib", "history", "last_dose_ml", "off_minutes")
KEPT_DATES = ("calib_date",)
KEPT_STAMPS = ("last_report", "last_dose", "off_since")


async def start_dns(hass: HomeAssistant, owner, report: bool = True) -> None:
    """Mini-DNS starten, damit die ATO den Vermittler findet; ist Port 53 belegt, gibt es eine Reparaturmeldung."""
    address = await network.async_get_source_ip(hass)
    helper = await hass.async_add_executor_job(DnsHelper, address)  # liest /etc/resolv.conf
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
        self.dose_ml = 10.0  # Menge für "Manuell dosieren" (Eingabefeld)
        self.pause_min = 10  # Dauer für "Pause starten" (Eingabefeld)
        self.cloud_forward = True  # Schalter "Cloud-Weiterleitung"
        self._timers: list = []
        self._store = Store(hass, STORE_VERSION, f"{DOMAIN}_ato_{serial}")

    async def async_command(self, subtopic: str, payload: dict) -> None:
        """Befehl `dpSet/<subtopic>` an die ATO; danach wird der Status neu abgefragt."""
        if (self.relay is None or not self.data.get("connected")
                or not await self.relay.send(self.serial, "dpSet", subtopic, payload)):
            raise HomeAssistantError(
                "Die Dosing Pump ATO ist gerade nicht erreichbar. Befehle gehen erst, wenn sie verbunden ist "
                "und die Cloud sich bei ihr angemeldet hat (nach einem Neustart bis zu 2 Minuten)."
            )
        self._timers.append(async_call_later(self.hass, 1.0, self._ask_status))

    def _off_since(self, values: dict, now) -> dict:
        """Zeitpunkt, seit dem die Pumpe aus ist (die ATO meldet ihn nicht; die Restzeit einer Pause rechnet HA)."""
        mode = values.get("mode")
        if mode is None:
            return {}
        if mode != pr.MODE_OFF:
            return {"off_since": None}
        changed = (self.data.get("mode") != pr.MODE_OFF or self.data.get("off_since") is None
                   or values.get("off_minutes") != self.data.get("off_minutes"))
        return {"off_since": now} if changed else {}

    async def _ask_status(self, _now) -> None:
        if self.relay is not None:
            await self.relay.send(self.serial, "dpGet", "all", None)

    async def _restore(self) -> None:
        """Letzte Werte laden: nach einem Neustart meldet sich die ATO oft erst, wenn die App sie abfragt."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        values = {k: stored[k] for k in KEPT if k in stored}
        for key in KEPT_DATES:
            if key in stored:
                try:
                    values[key] = datetime.date.fromisoformat(stored[key]) if stored[key] else None
                except ValueError:
                    pass
        for key in KEPT_STAMPS:
            if stamp := dt_util.parse_datetime(stored.get(key) or ""):
                values[key] = stamp
        if values:
            self.data = {**self.data, **values}
            self.last_update_success = True

    def _data_to_save(self) -> dict:
        out = {k: self.data[k] for k in KEPT if k in self.data}
        for key in KEPT_DATES:
            if key in self.data:
                out[key] = self.data[key].isoformat() if self.data[key] else None if self.data[key] else None
        for key in KEPT_STAMPS:
            if key in self.data:
                out[key] = self.data[key].isoformat() if self.data[key] else None
        return out

    async def async_start(self) -> None:
        """Zertifikat bereitstellen und auf den Cloud-Ports lauschen (wirft OSError bei belegtem Port)."""
        await self._restore()
        directory = self.hass.config.path(DOMAIN)
        cert, key = await self.hass.async_add_executor_job(ensure_certificate, directory)
        server_ctx = await self.hass.async_add_executor_job(server_context, cert, key)
        upstream_ctx = await self.hass.async_add_executor_job(ssl.create_default_context)
        self.relay = AtoRelay(server_ctx, upstream_ctx, self._on_message, self._on_state)
        self.relay.cloud_enabled = self.cloud_forward
        ports = await self.relay.start()
        _LOGGER.info("Vermittler für die Dosing Pump ATO lauscht auf den Ports %s", ports)
        await start_dns(self.hass, self)

    def set_cloud_forward(self, enabled: bool) -> None:
        """Weiterleitung an die Cloud ein/aus (der Wert bleibt über den Schalter erhalten)."""
        self.cloud_forward = enabled
        if self.relay is not None:
            self.relay.set_cloud_enabled(enabled)

    def stop(self) -> None:
        for cancel in self._timers:
            cancel()
        self._timers.clear()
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
                if values.get("unknown") and values["unknown"] != self.data.get("unknown"):
                    values["last_message"] = {"topic": topic, "subtopic": subtopic, "data": values["unknown"]}
                    values["last_message_at"] = now
                    _LOGGER.warning("Unbekannte Felder im Status der ATO: %s", values["unknown"])
                values.update(self._off_since(values, now))
                self._publish({**values, "last_report": now})
                self._store.async_delay_save(self._data_to_save, SAVE_DELAY)
        elif (topic, subtopic) == pr.DOSE:
            if (amount := pr.decode_dose(blob)) is not None:
                self._publish({"last_dose_ml": amount, "last_dose": now})
                self._store.async_delay_save(self._data_to_save, SAVE_DELAY)
        else:
            data = pr.describe_data(blob)
            _LOGGER.warning("Unbekannte Meldung der ATO %s/%s: %s", topic, subtopic, data)
            self._publish({"last_message": {"topic": topic, "subtopic": subtopic, "data": data},
                           "last_message_at": now})
