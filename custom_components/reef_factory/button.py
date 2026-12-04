"""Button-Plattform: nur die ATO hat welche."""
from .ato.button import async_setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    async_setup_entities(entry.runtime_data, async_add_entities)
