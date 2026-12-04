"""Reef Factory (inoffiziell): Reef Flare (nur lesen) und Dosing Pump ATO (lesen und steuern)."""
import logging
from datetime import timedelta

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.helpers import discovery_flow
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .ato.coordinator import AtoCoordinator
from .const import ATO_NAME, CONF_SERIAL, CONF_TYPE, DOMAIN, FLARE_NAME, TYPE_ATO, TYPE_FLARE
from .flare import scan
from .flare.coordinator import FlareCoordinator

_LOGGER = logging.getLogger(__name__)

DISCOVERY_INTERVAL = timedelta(hours=1)

PLATFORMS = {
    TYPE_FLARE: [Platform.SENSOR],
    TYPE_ATO: [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT, Platform.SWITCH, Platform.SELECT,
               Platform.NUMBER, Platform.BUTTON],
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Sucht neue Lampen im Heimnetz und bietet sie unter "Entdeckt" an."""

    async def discover(_now=None) -> None:
        known = {entry.unique_id for entry in hass.config_entries.async_entries(DOMAIN)}
        _LOGGER.debug("Suche nach neuen Reef-Flare-Lampen im Heimnetz")
        for found in await scan.find_flares(hass):
            if found["serial"] not in known:
                _LOGGER.info("Neue Reef Flare %s unter %s gefunden, wird unter Entdeckt angeboten",
                             found["serial"], found["host"])
                discovery_flow.async_create_flow(
                    hass, DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data=found
                )

    async def start(_hass) -> None:
        hass.async_create_task(discover(), "reef_factory_discovery")
        async_track_time_interval(hass, discover, DISCOVERY_INTERVAL, cancel_on_shutdown=True)

    async_at_started(hass, start)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    kind = entry.data[CONF_TYPE]
    if kind == TYPE_FLARE:
        coordinator = FlareCoordinator(
            hass, entry, entry.data[CONF_HOST], entry.unique_id, entry.data.get(CONF_NAME, FLARE_NAME)
        )
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS[kind])
        entry.async_create_background_task(hass, coordinator.async_run(), "reef_factory_flare")
        return True

    ato = AtoCoordinator(hass, entry, entry.data[CONF_SERIAL], entry.data.get(CONF_NAME, ATO_NAME))
    try:
        await ato.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(f"Port für den Vermittler nicht verfügbar: {err}") from err
    entry.runtime_data = ato
    entry.async_on_unload(ato.stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS[kind])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS[entry.data[CONF_TYPE]])
