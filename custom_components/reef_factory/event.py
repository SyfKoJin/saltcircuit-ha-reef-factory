"""Ereignis-Plattform: nur die ATO hat welche (Nachfüllung)."""
from .ato.event import async_setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    async_setup_entities(entry.runtime_data, async_add_entities)
