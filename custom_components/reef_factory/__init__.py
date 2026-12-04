"""Reef Factory (inoffiziell, nur lesen): Reef Flare und Dosing Pump ATO."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .ato.coordinator import AtoCoordinator
from .const import ATO_NAME, CONF_SERIAL, CONF_TYPE, FLARE_NAME, TYPE_ATO, TYPE_FLARE
from .flare.coordinator import FlareCoordinator

PLATFORMS = {
    TYPE_FLARE: [Platform.SENSOR],
    TYPE_ATO: [Platform.SENSOR, Platform.BINARY_SENSOR],
}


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
