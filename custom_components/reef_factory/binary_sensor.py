"""Binärsensor-Plattform: nur die ATO hat welche (Verbindung)."""
from .ato.binary_sensor import async_setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    async_setup_entities(entry.runtime_data, async_add_entities)
