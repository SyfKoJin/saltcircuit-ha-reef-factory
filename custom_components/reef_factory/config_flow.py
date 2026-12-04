"""Geräte hinzufügen: Reef Flare über die IP-Adresse, Dosing Pump ATO über die Seriennummer."""
import asyncio

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .ato import protocol as ato_pr
from .const import ATO_NAME, CONF_SERIAL, CONF_TYPE, DOMAIN, FLARE_NAME, TYPE_ATO, TYPE_FLARE
from .flare import protocol as flare_pr
from .flare.coordinator import ws_connect


class ReefFactoryFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=[TYPE_FLARE, TYPE_ATO])

    async def async_step_flare(self, user_input=None):
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            name = user_input.get(CONF_NAME, "").strip() or FLARE_NAME
            try:
                serial = await self._flare_serial(host)
            except (aiohttp.ClientError, TimeoutError, OSError):
                errors["base"] = "cannot_connect"
            else:
                if not serial.startswith(flare_pr.FLARE_PREFIXES):
                    errors["base"] = "unsupported"
                else:
                    await self.async_set_unique_id(serial)
                    self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                    return self.async_create_entry(
                        title=name, data={CONF_TYPE: TYPE_FLARE, CONF_HOST: host, CONF_NAME: name}
                    )
        return self.async_show_form(
            step_id=TYPE_FLARE,
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST): str, vol.Optional(CONF_NAME, default=FLARE_NAME): str}
            ),
            errors=errors,
        )

    async def async_step_ato(self, user_input=None):
        # alle Meldungen laufen über dieselben Ports, es kann daher nur eine ATO geben
        if any(entry.data.get(CONF_TYPE) == TYPE_ATO for entry in self._async_current_entries()):
            return self.async_abort(reason="single_ato")
        errors = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL].strip().upper()
            name = user_input.get(CONF_NAME, "").strip() or ATO_NAME
            if not (serial.startswith(ato_pr.ATO_PREFIX) and serial.isalnum()):
                errors["base"] = "invalid_serial"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=name, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: serial, CONF_NAME: name}
                )
        return self.async_show_form(
            step_id=TYPE_ATO,
            data_schema=vol.Schema(
                {vol.Required(CONF_SERIAL): str, vol.Optional(CONF_NAME, default=ATO_NAME): str}
            ),
            errors=errors,
        )

    async def _flare_serial(self, host: str) -> str:
        async with asyncio.timeout(10):
            ws = await ws_connect(async_get_clientsession(self.hass), host)
            try:
                await ws.send_bytes(flare_pr.frame_get_config())
                while True:
                    msg = await ws.receive()
                    if msg.type is not aiohttp.WSMsgType.BINARY:
                        raise OSError("no config answer")
                    frame = flare_pr.parse_frame(msg.data)
                    if frame and (info := flare_pr.parse_config(frame)):
                        return info["serial"]
            finally:
                await ws.close()
