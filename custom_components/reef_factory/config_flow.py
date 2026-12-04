"""Geräte hinzufügen: Reef Flare per Suche im Heimnetz, Dosing Pump ATO über die Seriennummer."""
import asyncio
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.core import callback
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .ato import discovery as ato_discovery
from .const import ATO_NAME, CONF_SERIAL, CONF_TYPE, DOMAIN, FLARE_NAME, TYPE_ATO, TYPE_FLARE
from .flare import scan as flare_scan

_LOGGER = logging.getLogger(__name__)


class ReefFactoryFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _name = FLARE_NAME
    _found: dict[str, str] = {}
    _discovered: tuple[str, str] = ("", "")
    _ato_task: asyncio.Task | None = None
    _ato_serial: str = ""

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=[TYPE_FLARE, TYPE_ATO])

    async def async_step_flare(self, user_input=None):
        """Das Heimnetz wird durchsucht, angezeigt werden nur gefundene Lampen (keine Eingabe einer Adresse)."""
        known = {e.unique_id for e in self._async_current_entries()}
        found = [f for f in await flare_scan.find_flares(self.hass) if f["serial"] not in known]
        if not found:
            return await self.async_step_flare_none()
        self._found = {f["host"]: f["serial"] for f in found}
        return await self.async_step_flare_pick()

    async def async_step_flare_none(self, user_input=None):
        return self.async_show_menu(step_id="flare_none", menu_options=[TYPE_FLARE, "flare_manual"])

    async def async_step_flare_manual(self, user_input=None):
        """Nur wenn die Suche nichts gefunden hat: Adresse selbst eintragen."""
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            info = await flare_scan.probe(async_get_clientsession(self.hass), host)
            if info is None:
                _LOGGER.debug("Unter %s antwortet keine Reef Flare", host)
                errors["base"] = "cannot_connect"
            else:
                self._name = user_input.get(CONF_NAME, "").strip() or FLARE_NAME
                return await self._create_flare(host, info["serial"])
        return self.async_show_form(
            step_id="flare_manual",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST): str, vol.Optional(CONF_NAME, default=FLARE_NAME): str}
            ),
            errors=errors,
        )

    async def async_step_flare_pick(self, user_input=None):
        if user_input is not None:
            host = user_input[CONF_HOST]
            self._name = user_input.get(CONF_NAME, "").strip() or FLARE_NAME
            return await self._create_flare(host, self._found[host])
        options = {host: f"{serial} ({host})" for host, serial in self._found.items()}
        return self.async_show_form(
            step_id="flare_pick",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=next(iter(options))): vol.In(options),
                    vol.Optional(CONF_NAME, default=FLARE_NAME): str,
                }
            ),
        )

    async def _create_flare(self, host: str, serial: str):
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        return self.async_create_entry(
            title=self._name, data={CONF_TYPE: TYPE_FLARE, CONF_HOST: host, CONF_NAME: self._name}
        )

    async def async_step_integration_discovery(self, discovery_info):
        """Von der Hintergrundsuche gefundene Lampe."""
        serial, host = discovery_info["serial"], discovery_info["host"]
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._discovered = (host, serial)
        self.context["title_placeholders"] = {"serial": serial}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(self, user_input=None):
        host, serial = self._discovered
        if user_input is not None:
            self._name = user_input.get(CONF_NAME, "").strip() or FLARE_NAME
            return await self._create_flare(host, serial)
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_NAME, default=FLARE_NAME): str}),
            description_placeholders={"host": host, "serial": serial},
        )

    async def async_step_ato(self, user_input=None):
        """Wartet, bis sich eine ATO mit ihrer Seriennummer meldet (DNS muss auf diesen Server zeigen)."""
        # alle Meldungen laufen über dieselben Ports, es kann daher nur eine ATO geben
        if any(entry.data.get(CONF_TYPE) == TYPE_ATO for entry in self._async_current_entries()):
            return self.async_abort(reason="single_ato")
        if self._ato_task is None:
            self._ato_task = self.hass.async_create_task(ato_discovery.wait_for_serial(self.hass))
        if not self._ato_task.done():
            return self.async_show_progress(
                step_id=TYPE_ATO, progress_action="ato_search", progress_task=self._ato_task
            )
        task, self._ato_task = self._ato_task, None
        try:
            serial = task.result()
        except OSError:
            return self.async_show_progress_done(next_step_id="ato_port_busy")
        if serial is None:
            return self.async_show_progress_done(next_step_id="ato_none")
        self._ato_serial = serial
        return self.async_show_progress_done(next_step_id="ato_confirm")

    async def async_step_ato_none(self, user_input=None):
        return self.async_show_menu(step_id="ato_none", menu_options=[TYPE_ATO, "ato_manual"])

    async def async_step_ato_port_busy(self, user_input=None):
        return self.async_abort(reason="port_busy")

    async def async_step_ato_confirm(self, user_input=None):
        if user_input is not None:
            return await self._create_ato(self._ato_serial, user_input.get(CONF_NAME, ""))
        return self.async_show_form(
            step_id="ato_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_NAME, default=ATO_NAME): str}),
            description_placeholders={"serial": self._ato_serial},
        )

    async def async_step_ato_manual(self, user_input=None):
        """Nur wenn keine ATO gemeldet wurde: Seriennummer selbst eintragen."""
        errors = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL].strip().upper()
            if not ato_discovery.is_serial(serial):
                errors["base"] = "invalid_serial"
            else:
                return await self._create_ato(serial, user_input.get(CONF_NAME, ""))
        return self.async_show_form(
            step_id="ato_manual",
            data_schema=vol.Schema(
                {vol.Required(CONF_SERIAL): str, vol.Optional(CONF_NAME, default=ATO_NAME): str}
            ),
            errors=errors,
        )

    async def _create_ato(self, serial: str, name: str):
        name = name.strip() or ATO_NAME
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=name, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: serial, CONF_NAME: name}
        )

    @callback
    def async_remove(self) -> None:
        """Suche beenden, wenn der Dialog geschlossen wird (gibt die Ports wieder frei)."""
        if self._ato_task is not None:
            self._ato_task.cancel()
